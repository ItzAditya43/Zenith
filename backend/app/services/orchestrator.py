"""Ties everything together for one chat turn:

  attachments -> (transcribe / extract text / sample frames)
              -> build message + image list
              -> ModelRouter picks a model
              -> OllamaClient streams the reply
              -> persisted to SQLite

This is the one place that "knows" how all the modalities become a single
list of chat messages, so routes stay thin.
"""
from __future__ import annotations

import asyncio
import tempfile
import time
from collections.abc import AsyncIterator
from pathlib import Path
from urllib.parse import urlparse

from app.core.config import settings
from app.core.logging import get_logger
from app.db import storage
from app.services import attachments as att_service
from app.services import document_service, vision_service, whisper_service
from app.services.ollama_client import OllamaClient
from app.services.router import ModelRouter, RouteDecision

log = get_logger(__name__)


class TurnContext:
    """Everything gathered from attachments for a single user turn."""

    def __init__(self) -> None:
        self.text_parts: list[str] = []
        self.images_b64: list[str] = []
        self.has_image = False
        self.has_video = False
        self.has_long_document = False
        self.attachment_summaries: list[dict] = []


async def build_turn_context(attachment_ids: list[str], user_text: str = "") -> TurnContext:
    ctx = TurnContext()
    for aid in attachment_ids:
        att = att_service.get(aid)
        if not att:
            continue

        if att.kind == "image":
            with att.opened() as path:
                ctx.images_b64.append(vision_service.encode_image(path))
                ocr = await asyncio.to_thread(vision_service.ocr_image, path) if settings.get("image_ocr", True) else ""
            ctx.has_image = True
            notes = ["sent to the vision model"]
            if ocr:
                ctx.text_parts.append(f"[Text read from image '{att.filename}' (OCR)]\n{ocr}")
                notes.append("text read with OCR")
            ctx.attachment_summaries.append({"id": aid, "kind": "image", "name": att.filename,
                                             "processing": " · ".join(notes) + " · on this machine"})

        elif att.kind == "video":
            ctx.has_video = True
            rng = vision_service.requested_range(user_text) if user_text else None
            transcript: dict | str  # or why there isn't one
            with att.opened() as path:
                timed = await asyncio.to_thread(vision_service.sample_frames_timed, path,
                                                rng[0] if rng else None, rng[1] if rng else None)
                try:
                    with tempfile.TemporaryDirectory(prefix="zenith-audio-") as tmp:
                        transcript = whisper_service.transcribe(vision_service.extract_audio(path, Path(tmp)))
                except Exception as exc:  # ffmpeg missing, no audio track, etc.
                    transcript = str(exc)
            ctx.images_b64.extend(f for _t, f in timed)
            stamps = ", ".join(vision_service.fmt_ts(t) for t, _f in timed)
            ctx.text_parts.append(
                f"[Video '{att.filename}': {len(timed)} frame(s) attached in order, taken at {stamps}"
                + (f" — sampled around the part asked about ({vision_service.fmt_ts(rng[0])}–{vision_service.fmt_ts(rng[1])})" if rng else "")
                + ". When you describe what's on screen, say which timestamp you mean.]"
            )
            transcript_note = "no transcript"
            if isinstance(transcript, str):
                ctx.text_parts.append(f"[Could not extract audio from video: {transcript}]")
            elif transcript["text"]:
                segs = transcript.get("segments") or []
                if rng:
                    segs = [sg for sg in segs if sg["end"] >= rng[0] - 5 and sg["start"] <= rng[1] + 5] or segs
                lines = "\n".join(f"[{vision_service.fmt_ts(sg['start'])}] {sg['text']}" for sg in segs) or transcript["text"]
                ctx.text_parts.append(f"[Transcript of video '{att.filename}', with timestamps]\n{lines}")
                transcript_note = "timestamped transcript"
            ctx.attachment_summaries.append(
                {"id": aid, "kind": "video", "name": att.filename, "frames": len(timed),
                 "processing": f"{len(timed)} frames ({stamps}) · {transcript_note} · on this machine"}
            )

        elif att.kind == "document":
            with att.opened() as path:
                raw = document_service.extract_text(path)
            ctx.has_long_document = len(raw) > settings.get("doc_chunk_chars", 6000)
            # Defer to multi-doc synthesizer below (handles 1+ documents
            # uniformly and labels each one for the model).
            ctx.text_parts.append(f"__DOC__:{att.filename}\n{raw}")
            ctx.attachment_summaries.append({"id": aid, "kind": "document", "name": att.filename})

        elif att.kind == "audio":
            with att.opened() as path:
                spoken = whisper_service.transcribe(path)
            ctx.text_parts.append(f"[Transcript of voice message]\n{spoken['text']}")
            ctx.attachment_summaries.append({"id": aid, "kind": "audio", "name": att.filename})

    return ctx


def _compose_user_content(
    user_text: str, ctx: TurnContext, retrieved: dict[str, str] | None = None, web_section: str = "",
) -> str:
    """The final user message: the typed text, then documents, then other
    attachment text (transcripts, OCR), then web context.

    A document with retrieved chunks in `retrieved` (name -> rendered
    chunks) is represented by those; any other document goes through the
    multi-doc synthesizer as full text. Previously retrieval overwrote the
    whole message per document, so with two documents only the last
    survived, and web context / transcripts were dropped."""
    retrieved = retrieved or {}
    raw_docs: list[dict] = []
    retrieved_sections: list[str] = []
    other_parts: list[str] = []
    for p in ctx.text_parts:
        if p.startswith("__DOC__:"):
            name, _, body = p.partition("\n")
            name = name[len("__DOC__:"):]
            if name in retrieved:
                retrieved_sections.append(retrieved[name])
            else:
                raw_docs.append({"name": name, "text": body})
        else:
            other_parts.append(p)

    sections: list[str] = list(retrieved_sections)
    if raw_docs:
        sections.append(document_service.synthesize_multi_doc(raw_docs))
    if other_parts:
        sections.append("\n\n".join(other_parts))
    if web_section:
        sections.append(web_section)
    return "\n\n".join([user_text, *sections]).strip() if sections else user_text


def _build_messages(
    history: list[dict], user_text: str, ctx: TurnContext,
    retrieved: dict[str, str] | None = None, web_section: str = "",
) -> list[dict]:
    max_msgs = settings.get("max_context_messages", 24)
    trimmed = history[-max_msgs:]
    messages = [{"role": m["role"], "content": m["content"]} for m in trimmed]
    messages.append({"role": "user", "content": _compose_user_content(user_text, ctx, retrieved, web_section)})
    return messages


async def _build_system_context(conversation_id: str, user_text: str) -> tuple[str, list[dict]]:
    """Compose the system message: user-configured persona/system prompt,
    long-term memories, and recall of relevant past-conversation excerpts.
    Any failing section is skipped. Also returns `citations` — the recalled
    chunks actually folded into context, so the UI can show "this answer
    used X" instead of the recall being invisible."""
    parts: list[str] = []
    citations: list[dict] = []
    persona_prompt = None
    try:
        from app.services import persona_service
        persona_prompt = await asyncio.to_thread(
            persona_service.get_conversation_persona_prompt, conversation_id
        )
    except Exception as exc:
        log.debug("orchestrator.persona_lookup_failed", error=str(exc))
    # A conversation-level persona overrides the one global system prompt
    # rather than stacking with it — two standing instructions competing
    # for priority would be more confusing than useful.
    custom = persona_prompt or (settings.get("system_prompt") or "").strip()
    if custom:
        parts.append(custom)
    try:
        from app.db import storage
        from app.services import memory_service
        conv = await asyncio.to_thread(storage.get_conversation, conversation_id)
        project_id = conv.get("project_id") if conv else None
        instructions = await asyncio.to_thread(storage.get_project_instructions, project_id)
        if instructions:
            parts.append(f"Instructions for this project:\n{instructions}")
        from app.services import summary_service
        history = await asyncio.to_thread(storage.get_messages, conversation_id)
        earlier = await asyncio.to_thread(summary_service.summary_block, conversation_id, history)
        if earlier:
            parts.append(earlier)
        block, used = await asyncio.to_thread(memory_service.memory_context, project_id, user_text, conversation_id)
        if block:
            parts.append(block)
            citations.extend(
                {"kind": "memory", "text": m["content"][:300], "source_id": m["id"]} for m in used
            )
        workdir = await asyncio.to_thread(storage.get_conversation_workdir, conversation_id)
        if workdir and len(user_text.strip()) >= 8:
            from app.services import project_context
            code_block, code_cites = await asyncio.to_thread(project_context.context_block, conversation_id, workdir, user_text)
            if code_block:
                parts.append(code_block)
                citations.extend(code_cites)
    except Exception as exc:
        log.debug("orchestrator.memory_block_failed", error=str(exc))
    if bool(settings.get("recall_enabled", True)) and len(user_text.strip()) >= 12:
        try:
            from app.services import rag_service
            hits = await asyncio.to_thread(
                rag_service.retrieve,
                user_text,
                None,
                int(settings.get("recall_top_k", 3)),
                "message",
                conversation_id,
            )
            if hits:
                rendered = "\n".join(f"- {h['text'][:400]}" for h in hits)
                parts.append(
                    "Possibly relevant excerpts from your past conversations "
                    "with this user (ignore if not relevant):\n" + rendered
                )
                citations.extend(
                    {"kind": "recall", "text": h["text"][:300], "source_id": h.get("source_id")}
                    for h in hits
                )
        except Exception as exc:
            log.debug("orchestrator.recall_failed", error=str(exc))
    if bool(settings.get("folder_recall_enabled", True)) and len(user_text.strip()) >= 12:
        try:
            from app.services import rag_service
            hits = await asyncio.to_thread(
                rag_service.retrieve,
                user_text, None, int(settings.get("folder_recall_top_k", 3)), "folder",
            )
            if hits:
                rendered = "\n\n".join(
                    f"[{h['source_id']}]\n{h['text'][:600]}" for h in hits
                )
                parts.append(
                    "Possibly relevant content from your watched folders "
                    "(ignore if not relevant):\n" + rendered
                )
                citations.extend(
                    {"kind": "folder", "text": h["text"][:300], "source_id": h.get("source_id")}
                    for h in hits
                )
        except Exception as exc:
            log.debug("orchestrator.folder_recall_failed", error=str(exc))
    # Notes and to-dos are otherwise invisible to chat unless you paste
    # them in — surfacing a compact summary every turn (not just in agent
    # mode, and with no LLM call needed since it's just a DB read) is what
    # makes "what's on my to-do list?" or "what did I note about X"
    # actually answerable without opening those panels yourself.
    if bool(settings.get("notes_todos_context_enabled", True)):
        try:
            from app.db import storage
            notes = await asyncio.to_thread(storage.list_notes)
            todos = await asyncio.to_thread(storage.list_todos)
            section_lines = []
            if notes:
                rendered = "\n".join(f"- [id={n['id']}] {n['content'][:200]}" for n in notes[:20])
                section_lines.append("Notes:\n" + rendered)
            open_todos = [t for t in todos if not t.get("done")]
            if open_todos:
                rendered = "\n".join(f"- [id={t['id']}] ({t.get('status', 'todo')}) {t['text']}" for t in open_todos[:30])
                section_lines.append("Open to-dos:\n" + rendered)
            if section_lines:
                parts.append(
                    "The user's own notes and to-do list (in agent mode, use the exact id "
                    "shown with note_update/note_delete/todo_update/todo_delete to modify "
                    "one):\n\n" + "\n\n".join(section_lines)
                )
        except Exception as exc:
            log.debug("orchestrator.notes_todos_context_failed", error=str(exc))
    return "\n\n".join(parts), citations


async def _gather_web_context(user_text: str, web_search: bool) -> tuple[str, list[dict]]:
    """Fetches any URLs pasted in the message (always) plus, if
    `web_search` is on, the top DuckDuckGo results for the message text.
    Returns (context_section, sources) where `sources` is what the API
    layer emits as a `sources` SSE event for the UI to render as
    citations. Best-effort throughout — network failures degrade to "no
    web context" rather than failing the turn."""
    from app.services import web_service

    max_urls = int(settings.get("web_fetch_max_urls_per_turn", 3))
    urls = web_service.extract_urls(user_text, limit=max_urls) if max_urls > 0 else []

    search_results: list[dict] = []
    if web_search:
        try:
            search_results = await web_service.search(user_text)
        except Exception as exc:
            log.warning("orchestrator.web_search_failed", error=str(exc))

    # Fetch pasted URLs plus (if searching) the top search results not
    # already covered by a pasted URL, all concurrently.
    search_urls = [r["url"] for r in search_results if r["url"] not in urls]
    to_fetch = urls + search_urls
    if not to_fetch and not web_search:
        return "", []

    pages = await asyncio.gather(
        *(web_service.fetch_url(u) for u in to_fetch), return_exceptions=True
    ) if to_fetch else []

    sections: list[str] = []
    sources: list[dict] = []
    snippet_by_url = {r["url"]: r.get("snippet", "") for r in search_results}
    checked = time.time()
    for url, page in zip(to_fetch, pages, strict=True):
        n = len(sources) + 1
        if isinstance(page, BaseException) or not page:
            # Fall back to the search snippet so a failed fetch doesn't
            # silently drop a result the user can see was found.
            if url in snippet_by_url and snippet_by_url[url]:
                sections.append(f"[{n}] {url} (search snippet only — the page couldn't be read)\n{snippet_by_url[url]}")
                sources.append({"url": url, "title": url, "n": n, "kind": web_service.classify_source(url),
                                "domain": urlparse(url).netloc.removeprefix("www."), "checked_at": checked,
                                "snippet_only": True})
            continue
        dated = ", ".join(f"{k} {page[k]}" for k in ("published", "updated") if page.get(k))
        sections.append(f"[{n}] {page['title']} — {page['url']}{f' ({dated})' if dated else ''}\n{page['text']}")
        sources.append({"url": page["url"], "title": page["title"], "n": n,
                        "kind": web_service.classify_source(page["url"]),
                        "domain": urlparse(page["url"]).netloc.removeprefix("www."),
                        "published": page.get("published"), "updated": page.get("updated"),
                        "checked_at": checked})

    if not sections:
        if web_search and not search_results:
            # A search was explicitly requested but yielded nothing usable —
            # tell the model honestly rather than letting it answer as if
            # search either wasn't tried or confirmed there's nothing to
            # find. This is the common shape of a rate-limited/blocked
            # search backend: the HTTP call itself succeeds (200 OK), it
            # just parses to zero results, so the exception-based logging
            # in web_service.search() never fires for this case.
            log.warning("orchestrator.web_search_empty", chars=len(user_text))
            return (
                "Note: a web search was attempted for this turn but returned no "
                "results (the search backend may be temporarily unavailable or "
                "rate-limited). Answer from your own knowledge and say plainly "
                "that you weren't able to verify this against the web right now.",
                [],
            )
        if urls:
            # Pasted URL(s) were given but none could be fetched (dead link,
            # blocked, timeout) — same honesty principle.
            log.warning("orchestrator.url_fetch_all_failed", urls=urls[:3])
            return (
                "Note: a link in this message could not be fetched (unreachable, "
                "blocked, or timed out). Answer from your own knowledge and say "
                "plainly that you weren't able to read that page.",
                [],
            )
        return "", []
    header = (
        f"Web content fetched for this turn (today is {time.strftime('%Y-%m-%d')}). Each source is numbered. "
        "When you state something taken from a source, cite it like [1]; when you add your own reasoning "
        "or knowledge, make that clear (\"from what I know…\"), so the user can tell retrieved facts from "
        "inference. Mention it if a source looks old for a time-sensitive question. Don't dump raw URLs.\n\n"
    )
    return header + "\n\n---\n\n".join(sections), sources


def should_think(role: str) -> bool:
    """`thinking_mode`: "auto" lets thinking models reason only on the
    reasoning route (everything else answers immediately), "on" always,
    "off" never. Models without the capability are unaffected."""
    mode = str(settings.get("thinking_mode", "auto"))
    return mode == "on" or (mode == "auto" and role == "reasoning")


async def run_turn(
    conversation_id: str,
    user_text: str,
    attachment_ids: list[str],
    history_last_model: str | None = None,
    web_search: bool = False,
    parent_message_id: str | None = None,
    parent_explicit: bool = False,
    regenerate_user_message_id: str | None = None,
    model_override: str | None = None,
    emit_thinking: bool = False,
) -> tuple[RouteDecision, AsyncIterator[str], list[dict], str]:
    """Returns the routing decision, an async generator of reply tokens,
    a list of web sources used (possibly empty), and the parent_id the
    caller should persist the assistant reply under.

    Branching (Settings has no toggle for this — it's implicit in how
    the API is called):
      - Normal send: `parent_explicit=False` -> auto-attaches under the
        conversation's current last active message.
      - Edit-and-resend: caller passes `parent_explicit=True` and the
        resolved `parent_message_id` (which is legitimately `None` when
        editing the very first message in a conversation — that's why
        this needs its own flag rather than treating `None` as "not
        specified"), and has already deactivated the old branch at that
        point — this just creates a new user message there.
      - Regenerate: caller passes `regenerate_user_message_id` instead
        of a fresh user message; the existing user turn is reused
        (no duplicate persisted) and only a new assistant sibling is
        created under it.
    """
    if regenerate_user_message_id:
        user_row = storage.get_message(regenerate_user_message_id)
        if not user_row:
            raise ValueError(f"No such message: {regenerate_user_message_id}")
        user_text = user_row["content"]
        attachment_ids = [a["id"] for a in user_row.get("attachments", [])]

    ctx = await build_turn_context(attachment_ids, user_text)
    history = storage.get_messages(conversation_id)

    web_section, web_sources = await _gather_web_context(user_text, web_search)

    # If a document is attached, do a top-k retrieval against the RAG index
    # and use those chunks instead of head+tail truncation, so the model can
    # answer questions about page 300, not just the first and last pages.
    # A document with no chunks yet (still indexing, or no RAG) keeps its
    # full text — see _compose_user_content.
    doc_citations: list[dict] = []
    retrieved: dict[str, str] = {}
    for att in ctx.attachment_summaries:
        if att.get("kind") != "document":
            continue
        try:
            from app.services import rag_service
            chunks = await asyncio.to_thread(rag_service.retrieve, user_text, att["id"])
        except Exception as exc:
            log.warning("orchestrator.rag_failed", attachment=att["id"], error=str(exc))
            continue
        if chunks:
            retrieved[att["name"]] = "\n\n".join(f"[From '{att['name']}']\n{c['text']}" for c in chunks)
            doc_citations.extend(
                {
                    "kind": "document", "text": c["text"][:300], "source_id": att["name"],
                    "attachment_id": att["id"], "chunk_index": c.get("chunk_index"),
                    "page": rag_service.page_of(c["text"]),
                }
                for c in chunks
            )

    messages = _build_messages(history, user_text, ctx, retrieved, web_section)

    # Personal-assistant context: system prompt + long-term memories +
    # recall of relevant excerpts from *other* conversations. All
    # best-effort — a failure here must never block the turn.
    system_text, recall_citations = await _build_system_context(conversation_id, user_text)
    if system_text:
        messages.insert(0, {"role": "system", "content": system_text})

    # Heuristic: pass a rough char count of the conversation (truncated
    # to max_context_messages worth) so the router can prefer a
    # larger-context model when needed.
    context_chars = sum(len(m["content"]) for m in messages)

    router = ModelRouter()
    if model_override:
        # Per-message override: skip auto-routing entirely and answer
        # with exactly the model the user picked for this one turn. Still
        # compute what auto-routing would have chosen (cheap, no network
        # hit) so a genuine override — the user disagreeing with the
        # router — can be logged as a self-tuning signal for Settings ->
        # Model routing. Best-effort: never let this block the turn.
        try:
            auto_decision = await router.decide(
                text=user_text,
                has_image=ctx.has_image,
                has_video=ctx.has_video,
                has_long_document=ctx.has_long_document,
                history_last_model=history_last_model,
                context_chars=context_chars,
            )
            if auto_decision.model != model_override:
                storage.log_routing_override(
                    user_text, auto_decision.role, auto_decision.model, model_override
                )
        except Exception as exc:
            log.debug("orchestrator.override_log_failed", error=str(exc))
        decision = RouteDecision(
            model=model_override, role="general", reason="Manually selected for this message.",
            confidence=1.0,
        )
    else:
        decision = await router.decide(
            text=user_text,
            has_image=ctx.has_image,
            has_video=ctx.has_video,
            has_long_document=ctx.has_long_document,
            history_last_model=history_last_model,
            context_chars=context_chars,
        )

    if regenerate_user_message_id:
        # The user turn already exists — only a new assistant sibling is
        # being created under it. Re-indexing/re-persisting it would
        # duplicate history.
        assistant_parent_id = regenerate_user_message_id
    else:
        parent_for_user = (
            parent_message_id if parent_explicit
            else storage.get_last_active_message_id(conversation_id)
        )
        new_user_msg = storage.add_message(
            conversation_id, "user", user_text,
            attachments=ctx.attachment_summaries, parent_id=parent_for_user,
        )
        assistant_parent_id = new_user_msg["id"]
        # The user message is embedded after the reply (chat._after_reply),
        # not here: on small GPUs embedding before generation forced Ollama to
        # swap models in and out right before the answer started.

    client = OllamaClient()
    stream = client.chat_stream(
        decision.model, messages, images_b64=ctx.images_b64 or None,
        think=should_think(decision.role), emit_thinking=emit_thinking,
    )
    all_sources = web_sources + recall_citations + doc_citations
    return decision, stream, all_sources, assistant_parent_id