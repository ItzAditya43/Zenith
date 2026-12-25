"""Chat archives: one zip that is readable anywhere and imports into another
Zenith.

  chat.md            the chat as plain Markdown, linking to its files
  chat.json          the same thing for Zenith to read back
  attachments/       the files that were in it

Several chats go in one zip as folders, each laid out like that.

An archive is made to be handed to someone, so it holds what's on screen: the
branch you're looking at, its files, and citations to web pages and to those
files. Memories, other chats and local files a reply drew on are left out.
"""
from __future__ import annotations

import io
import json
import re
import time
import zipfile
from datetime import datetime
from pathlib import PurePosixPath
from typing import Any

from app.core.logging import get_logger
from app.db import storage
from app.services import attachments as attachment_store

log = get_logger(__name__)

FORMAT = "zenith-chat"
VERSION = 1
# Limits on what an archive may unpack to; a few KB of zip can claim gigabytes.
MAX_UNPACKED = 1024 * 1024 * 1024
MAX_FILES = 5000
_WEB_SOURCE_KEYS = ("url", "title", "n", "kind", "published", "updated", "checked_at", "snippet_only")


def safe_name(title: str, fallback: str) -> str:
    return (re.sub(r"[^\w\- .]", "", title or "").strip(" .") or fallback)[:80]


def _when(ts: float | None) -> str | None:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M") if ts else None


def _link(text: str, target: str) -> str:
    text = re.sub(r"[\[\]\n]", " ", text).strip()
    return f"[{text}](<{target}>)"


def _sources(message: dict, files: dict[str, str]) -> list[dict]:
    out: list[dict] = []
    for s in message.get("sources") or []:
        if s.get("url"):
            out.append({k: s[k] for k in _WEB_SOURCE_KEYS if s.get(k) is not None})
        elif s.get("kind") == "document" and s.get("attachment_id") in files:
            out.append({"kind": "document", "title": s.get("source_id"), "file": files[s["attachment_id"]],
                        "page": s.get("page"), "text": s.get("text")})
    return out


def _markdown(chat: dict) -> str:
    made = _when(chat.get("created_at"))
    lines = [f"# {chat['title']}", ""]
    about = [x for x in (f"Created {made}" if made else "", f"tags: {', '.join(chat['tags'])}" if chat["tags"] else "") if x]
    if about:
        lines += [f"_{' · '.join(about)}_", ""]
    for m in chat["messages"]:
        extra = [x for x in (m.get("model"), _when(m.get("created_at"))) if x]
        lines += [f"## {m['role'].capitalize()}" + (f" ({' · '.join(extra)})" if extra else ""), "", m["content"], ""]
        if m["attachments"]:
            lines += ["*Attachments: " + ", ".join(
                _link(a["name"], a["file"]) if a.get("file") else f"{a['name']} (not included)" for a in m["attachments"]) + "*", ""]
        if m["sources"]:
            lines += ["*Sources:*", ""]
            for i, s in enumerate(m["sources"], 1):
                name = s.get("title") or s.get("url") or "source"
                page = f", p. {s['page']}" if s.get("page") else ""
                lines.append(f"{s.get('n') or i}. {_link(name, s.get('url') or s['file'])}{page}")
            lines.append("")
    return "\n".join(lines)


def _add_chat(zf: zipfile.ZipFile, conversation_id: str, folder: str) -> None:
    conv = storage.get_conversation(conversation_id)
    if not conv:
        raise LookupError("No such conversation.")
    messages = storage.get_messages(conversation_id)
    files: dict[str, str] = {}  # attachment id -> its path in this chat's folder
    for m in messages:
        for a in m.get("attachments") or []:
            aid = a.get("id")
            att = attachment_store.get(aid) if aid and aid not in files else None
            if att and att.path.exists():
                files[aid] = f"attachments/{len(files) + 1}-{safe_name(att.filename, 'file')}"
                zf.writestr(folder + files[aid], att.read())
    chat: dict[str, Any] = {
        "format": FORMAT, "version": VERSION, "exported_at": time.time(),
        "title": conv["title"], "created_at": conv.get("created_at"), "tags": conv.get("tags") or [],
        "messages": [{
            "role": m["role"], "content": m["content"], "model": m.get("model"), "created_at": m.get("created_at"),
            "attachments": [{"name": a.get("name") or a.get("filename") or "file", "kind": a.get("kind"), "file": files.get(a.get("id") or "")}
                            for a in m.get("attachments") or []],
            "sources": _sources(m, files),
        } for m in messages],
    }
    zf.writestr(folder + "chat.json", json.dumps(chat, indent=2, ensure_ascii=False))
    zf.writestr(folder + "chat.md", _markdown(chat))


def build(conversation_ids: list[str]) -> tuple[bytes, str]:
    """The zip and a file name for it. LookupError if a chat doesn't exist."""
    buf = io.BytesIO()
    titles = {cid: (storage.get_conversation(cid) or {}).get("title") or "chat" for cid in conversation_ids}
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        if len(conversation_ids) == 1:
            _add_chat(zf, conversation_ids[0], "")
        else:
            for i, cid in enumerate(conversation_ids, 1):
                _add_chat(zf, cid, f"{i:03d}-{safe_name(titles[cid], 'chat')}/")
    name = safe_name(titles[conversation_ids[0]], "chat") if len(conversation_ids) == 1 else f"{len(conversation_ids)} chats"
    return buf.getvalue(), f"{name}.zenith.zip"


# ---- reading ----------------------------------------------------------------

def _number(v: Any) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _text(v: Any, limit: int = 2000) -> str:
    return v[:limit] if isinstance(v, str) else ""


def _web_url(v: Any) -> str | None:
    """Only links that are safe to click: an archive may come from a stranger."""
    return v[:2000] if isinstance(v, str) and re.match(r"https?://", v, re.I) else None


def parse(data: bytes) -> list[dict]:
    """Read an archive into what import_service.import_conversations takes.
    Attachment bytes are read from the zip here and nothing is unpacked to disk
    under a name the archive chose. Raises ValueError if it isn't one."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
        infos = {i.filename: i for i in zf.infolist() if not i.is_dir()}
    except (zipfile.BadZipFile, ValueError) as exc:
        raise ValueError("That zip file is damaged.") from exc
    if len(infos) > MAX_FILES or sum(i.file_size for i in infos.values()) > MAX_UNPACKED:
        raise ValueError("That archive is too large to import.")
    manifests = sorted(n for n in infos if PurePosixPath(n).name == "chat.json" and len(PurePosixPath(n).parts) <= 2)
    if not manifests:
        raise ValueError("That zip isn't a Zenith chat archive (there's no chat.json in it). "
                         "Full backups are restored under Backup & restore.")

    def read(name: str) -> bytes:
        try:
            with zf.open(infos[name]) as f:
                body = f.read(infos[name].file_size + 1)
        except (zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError, OSError) as exc:
            raise ValueError(f"“{name}” in that archive can't be read.") from exc
        if len(body) > infos[name].file_size:
            raise ValueError("That archive's sizes don't add up, so it wasn't imported.")
        return body

    out = []
    for name in manifests:
        folder = name[: -len("chat.json")]
        try:
            chat = json.loads(read(name))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ValueError("The archive's chat.json is damaged.") from exc
        if not isinstance(chat, dict) or chat.get("format") != FORMAT or not isinstance(chat.get("messages"), list):
            raise ValueError("That zip isn't a Zenith chat archive.")
        if not isinstance(chat.get("version"), int) or chat["version"] > VERSION:
            raise ValueError("That archive was made by a newer Zenith. Update this one, then import it.")
        messages = []
        for m in chat["messages"]:
            if not isinstance(m, dict) or m.get("role") not in ("user", "assistant") or not isinstance(m.get("content"), str):
                continue
            atts = []
            for a in m.get("attachments") or []:
                if isinstance(a, dict) and isinstance(a.get("name"), str):
                    f = a.get("file")
                    f = f if isinstance(f, str) and f.startswith("attachments/") and folder + f in infos else None
                    atts.append({"name": PurePosixPath(a["name"].replace("\\", "/")).name[:200] or "file",
                                 "kind": _text(a.get("kind"), 20) or "other", "file": f, "data": read(folder + f) if f else None})
            sources = []
            for s in m.get("sources") or []:
                if not isinstance(s, dict):
                    continue
                if url := _web_url(s.get("url")):
                    clean = {k: s[k] for k in _WEB_SOURCE_KEYS if isinstance(s.get(k), (str, int, float, bool))}
                    sources.append({**clean, "url": url, "title": _text(s.get("title"), 300) or url})
                elif s.get("kind") == "document" and isinstance(s.get("file"), str):
                    page = s.get("page")
                    sources.append({"kind": "document", "file": s["file"], "source_id": _text(s.get("title"), 300) or "file",
                                    "page": page if isinstance(page, (str, int)) else None, "text": _text(s.get("text"), 500)})
            messages.append({"role": m["role"], "content": m["content"], "model": _text(m.get("model"), 200) or None,
                             "created_at": _number(m.get("created_at")), "attachments": atts, "sources": sources})
        if messages:
            tags = [t[:40] for t in chat.get("tags") or [] if isinstance(t, str)][:18]
            out.append({"title": _text(chat.get("title"), 200).strip() or "Imported chat", "created_at": _number(chat.get("created_at")),
                        "tags": tags, "messages": messages})
    return out
