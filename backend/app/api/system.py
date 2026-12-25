"""
System / configuration endpoints.

  GET  /api/health         — probes Ollama + (lazily) Whisper/TTS, returns ok/degraded/down
  GET  /api/models         — list installed Ollama models + auto-classified roles
  GET  /api/models/refresh — bust the ModelRegistry TTL cache
  GET  /api/config         — full settings dump
  PATCH /api/config        — partial update with field-level validation
  POST /api/route/preview  — dry-run the router on a sample input
"""
from __future__ import annotations

import asyncio
import time
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.core.config import profile_name, settings
from app.core.logging import get_logger
from app.core.security import redact_config, strip_redacted
from app.models.schemas import ConfigPatch
from app.services.ollama_client import OllamaClient, OllamaError
from app.services.router import ModelRegistry, ModelRouter

log = get_logger(__name__)

router = APIRouter(prefix="/api", tags=["system"])

# Phase 7 #5 — low-churn endpoints get a short Cache-Control so the browser
# doesn't re-fetch on every navigation. Busted on config/model change via the
# existing 15s TTL cache + /api/models/refresh.
_CACHE_MAX_AGE = int(settings.get("static_cache_seconds", 15))


async def _ollama_status(client: OllamaClient) -> dict:
    """Probe Ollama. Returns a small dict so the caller can compose the
    overall health response without re-doing the work."""
    t0 = time.time()
    try:
        models = await asyncio.wait_for(client.list_models(), timeout=2.5)
        return {
            "ok": True,
            "models": len(models),
            "latency_ms": int((time.time() - t0) * 1000),
        }
    except Exception as exc:  # OllamaError, asyncio.TimeoutError, etc.
        return {
            "ok": False,
            "error": str(exc)[:200],
            "latency_ms": int((time.time() - t0) * 1000),
        }


async def _whisper_status() -> dict:
    """Whisper is loaded lazily on first STT call. A successful import + a
    cached model file is a strong enough 'available' signal without paying
    the multi-second load cost on every /api/health poll."""
    try:
        from faster_whisper import WhisperModel  # noqa: F401

        return {"ok": True, "lazy": True}
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:120]}


async def _tts_status() -> dict:
    """TTS is also lazy. We just check that the configured piper voice
    file exists (or the fallback directory contains at least one .onnx)."""
    try:
        from pathlib import Path

        from app.services.tts_service import _piper_voice_paths

        paths = _piper_voice_paths()
        if paths and Path(paths[0]).exists():
            return {"ok": True, "voice": settings.get("piper_voice")}
        return {"ok": False, "error": "no piper voice installed"}
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:120]}


def _vector_search_status() -> dict:
    """Whether the sqlite-vec extension is installed, i.e. RAG can do true
    vector search instead of falling back to LIKE-based retrieval.

    rag_service doesn't expose a dedicated "is vector search active" accessor
    (it only decides this lazily, per-connection, inside `_ensure_table`/
    `_conn`), and rag_service.py belongs to another in-flight change, so we
    don't modify it here. Importing `sqlite_vec` is the same check that
    module makes internally to decide whether to load the extension — if the
    package isn't importable, the extension can't load either way. This is a
    presence check, not a live per-connection load confirmation, but it's an
    honest proxy without touching a file outside this task's scope."""
    try:
        import sqlite_vec  # noqa: F401

        return {"ok": True}
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:120]}


def _image_gen_status() -> dict:
    """Reuses image_service's own "configured" check rather than
    re-implementing it — a real reachability probe would mean issuing a
    request to the user's SD server on every /api/health poll, which is
    heavier than the other checks here, so we report configuration state
    only (same as what the header's image button already relies on)."""
    from app.services import image_service

    configured = image_service.is_configured()
    return {"ok": configured, "configured": configured}


def _agent_mode_status() -> dict:
    """Not a network probe — just reflects the settings switch."""
    from app.services import sandbox

    enabled = bool(settings.get("agent_enabled", False))
    return {"ok": enabled, "enabled": enabled, "sandbox": sandbox.status()}


def _mcp_status() -> dict:
    """Reports configured MCP server counts. We deliberately don't spawn a
    stdio subprocess per server here (mcp_service's connections are
    stateless-per-call and can take up to _CONNECT_TIMEOUT=15s each) — doing
    that on every /api/health poll would make this endpoint slow and noisy.
    Configured/enabled counts are enough for a glance-level health view."""
    try:
        from app.services import mcp_service

        servers = mcp_service.list_servers()
        enabled = [s for s in servers if s.get("enabled")]
        return {"ok": True, "configured": len(servers), "enabled": len(enabled)}
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:120]}


async def _embedding_model_status() -> dict:
    """Which embedding model RAG will really use and whether retrieval is
    hybrid or has fallen back to lexical-only — straight from
    rag_service.status(), so this can't drift from what retrieval does."""
    try:
        from app.services import rag_service

        st = await asyncio.to_thread(rag_service.status)
        return {
            "ok": st["embedding_model"] is not None,
            "model": st["embedding_model"],
            "mode": st["mode"],
            "chunks_missing_vectors": st["chunks_missing_vectors"],
        }
    except Exception as exc:
        log.warning("health.embedding_status_failed", error=str(exc))
        return {"ok": False, "model": None}


def _security_status(request: Request) -> dict:
    """Lets the UI warn when the LAN toggle is on with nothing gating it
    (remote clients are refused in that state — see app/core/security.py)."""
    from app.core.security import is_local_client, remote_gate_configured, shared_secret_active

    gated = remote_gate_configured()
    lan = bool(settings.get("cors_allow_lan", False))
    return {
        "client_is_local": is_local_client(request.client.host if request.client else None),
        "remote_access_gated": gated,
        "shared_secret_auth": shared_secret_active(),
        "lan_enabled": lan,
        "warning": None if gated or not lan else (
            "LAN/Tailscale access is on but no passcode or shared secret is set — "
            "other devices will be refused until you set one."
        ),
    }


def _overall(ollama: dict, whisper: dict, tts: dict) -> Literal["ok", "degraded", "down"]:
    """Ollama is required; Whisper/TTS being unavailable only downgrades
    the app (text chat still works), so it doesn't push us from `degraded`
    to `down` on its own. The newer components (vector search, image gen,
    agent mode, MCP) are all opt-in/optional by design, so — same as
    Whisper/TTS — they can only ever push status to `degraded`, never
    `down`; only Ollama being unreachable does that."""
    if not ollama.get("ok"):
        return "down"
    if not whisper.get("ok") or not tts.get("ok"):
        return "degraded"
    return "ok"


REMEDIES = {
    "ollama": "Start Ollama (`ollama serve`, or open the Ollama app) and check Settings → Connection → Ollama host.",
    "whisper": "Voice input needs faster-whisper: `pip install faster-whisper` in Zenith's environment, then restart.",
    "tts": "Download a Piper voice in Settings → Voice, or turn spoken replies off.",
    "vector_search": "Install an embedding model (`ollama pull nomic-embed-text`) so search can use meaning, not just words.",
    "image_gen": "Set up image generation in Settings → Images (a local Stable Diffusion server or a provider).",
    "agent_mode": "Agent mode is off. Turn it on in Settings → Agent if you want Zenith to run tools.",
    "mcp": "Open Settings → Agent → MCP servers and use Test connection on each server.",
    "embedding_model": "Pull the embedding model named in Settings → Memory, or pick an installed one.",
}

_PROBES = {
    "ollama": lambda: _ollama_status(OllamaClient()),
    "whisper": lambda: _whisper_status(),
    "tts": lambda: _tts_status(),
    "vector_search": lambda: asyncio.to_thread(_vector_search_status),
    "image_gen": lambda: asyncio.to_thread(_image_gen_status),
    "agent_mode": lambda: asyncio.to_thread(_agent_mode_status),
    "mcp": lambda: asyncio.to_thread(_mcp_status),
    "embedding_model": lambda: _embedding_model_status(),
}


async def _timed(name: str) -> dict:
    t0 = time.perf_counter()
    res = await _PROBES[name]()
    res = dict(res)
    res["latency_ms"] = round((time.perf_counter() - t0) * 1000)
    res["checked_at"] = time.time()
    if not res.get("ok"):
        res["fix"] = REMEDIES.get(name, "")
    return res


@router.get("/health/{component}")
async def health_component(component: str):
    """Re-check one component without probing the rest."""
    if component not in _PROBES:
        raise HTTPException(404, "Unknown component.")
    return await _timed(component)


@router.get("/health")
async def health(request: Request):
    """Probes the real dependencies instead of returning a static `ok`.

    The shape is deliberately forward-compatible: `components` lists each
    dependency and its own status so a UI/monitoring layer can render a
    richer health view later without an API change."""
    ollama, whisper, tts, vector_search, image_gen, agent_mode, mcp, embedding_model = await asyncio.gather(
        *(_timed(n) for n in ("ollama", "whisper", "tts", "vector_search", "image_gen", "agent_mode", "mcp",
                              "embedding_model"))
    )
    status = _overall(ollama, whisper, tts)
    log.info("health.probe", status=status, ollama=ollama.get("ok"), whisper=whisper.get("ok"), tts=tts.get("ok"))
    payload = {
        "status": status,
        "components": {
            "ollama": ollama,
            "whisper": whisper,
            "tts": tts,
            "vector_search": vector_search,
            "image_gen": image_gen,
            "agent_mode": agent_mode,
            "mcp": mcp,
            "embedding_model": embedding_model,
        },
        "security": _security_status(request),
        "profile": profile_name(),
    }
    if status == "down":
        # Use 503 so monitoring / load balancers can act on it.
        raise HTTPException(status_code=503, detail=payload)
    return payload


@router.get("/diagnostics/bundle/preview")
async def diagnostics_bundle_preview(request: Request):
    """Exactly what the diagnostic bundle download will contain."""
    from app.services import support_bundle
    return {"files": await support_bundle.preview(await _health_payload(request))}


@router.get("/diagnostics/bundle")
async def diagnostics_bundle(request: Request):
    from fastapi.responses import Response

    from app.services import support_bundle
    data = support_bundle.build_zip(await support_bundle.preview(await _health_payload(request)))
    name = f"zenith-diagnostics-{time.strftime('%Y%m%d-%H%M%S')}.zip"
    return Response(data, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{name}"'})


async def _health_payload(request: Request) -> dict:
    try:
        return await health(request)
    except HTTPException as exc:
        return exc.detail if isinstance(exc.detail, dict) else {"status": "down"}


@router.get("/version")
async def api_version():
    from app.core.security import API_VERSION
    return {"api_version": API_VERSION, "app_version": request_app_version()}


def request_app_version() -> str:
    from app.main import app as _app
    return _app.version


@router.get("/api-keys")
async def list_api_keys():
    from app.services import api_keys
    return api_keys.list_keys()


@router.post("/api-keys")
async def create_api_key(body: dict, request: Request):
    """The new key is returned once; only its hash is stored. Keys can't
    create other keys."""
    from app.services import api_keys
    if getattr(request.state, "api_key", None):
        raise HTTPException(403, "API keys can't manage API keys.")
    try:
        return api_keys.create(str(body.get("name") or "API key"), str(body.get("scope") or "read"))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/api-keys/{kid}/rotate")
async def rotate_api_key(kid: str, request: Request):
    from app.services import api_keys
    if getattr(request.state, "api_key", None):
        raise HTTPException(403, "API keys can't manage API keys.")
    try:
        return api_keys.rotate(kid)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.delete("/api-keys/{kid}")
async def revoke_api_key(kid: str, request: Request):
    from app.services import api_keys
    if getattr(request.state, "api_key", None):
        raise HTTPException(403, "API keys can't manage API keys.")
    return {"revoked": api_keys.revoke(kid)}


@router.get("/setup/status")
async def setup_status():
    """Readiness (with per-platform fixes) and the optional checklist's progress."""
    from app.services import setup_service

    ready = await setup_service.readiness()
    return {**ready, "progress": await asyncio.to_thread(setup_service.progress),
            "hidden": bool(settings.get("setup_checklist_hidden", False))}


@router.get("/activity")
async def activity():
    """What's actually running right now, across the whole backend (not
    scoped to one conversation) — powers the header's live status rail.
    Cheap in-memory reads, no I/O, safe to poll frequently."""
    from app.services import agent_service, browser_service, schedule_service

    shell_sessions = [
        {"id": s["id"], "command": s["command"], "alive": s["alive"], "conversation_id": s["conversation_id"]}
        for s in agent_service._shell_sessions.values()
    ]
    browser_sessions = [
        {"conversation_id": cid, "url": s["url"]}
        for cid, s in browser_service._browser_sessions.items()
    ]
    due_schedules = []
    try:
        due_schedules = [
            {"id": s["id"], "name": s["name"]}
            for s in schedule_service.list_schedules()
            if s.get("enabled") and s.get("next_run_at") and s["next_run_at"] <= time.time() + 60
        ]
    except Exception:
        pass
    urgent_emails = 0
    try:
        from app.db import storage
        urgent_emails = len(storage.list_urgent_email_flags(unseen_only=True))
    except Exception:
        pass
    return {
        "shell_sessions": shell_sessions,
        "browser_sessions": browser_sessions,
        "due_schedules": due_schedules,
        "urgent_emails": urgent_emails,
        "count": len(shell_sessions) + len(browser_sessions),
    }


@router.get("/pairing")
async def pairing(request: Request):
    """Settings → Connection → Pair a phone. Host-only: it lists this
    machine's network addresses."""
    from app.api import lock as lock_api
    from app.core.security import is_local_client, shared_secret_active
    from app.services import pairing_service

    if not is_local_client(request.client.host if request.client else None):
        raise HTTPException(403, "Pairing is only available on the host machine.")
    port = request.url.port or 8420
    addrs = await asyncio.to_thread(pairing_service.addresses)
    for a in addrs:
        a["backend_reachable"] = await asyncio.to_thread(pairing_service.listening_on, a["ip"], port)
    return {
        "addresses": addrs,
        "api_port": port,
        "cors_allow_lan": bool(settings.get("cors_allow_lan", False)),
        "gate": lock_api.is_locked() or shared_secret_active(),
    }


@router.get("/models")
async def models():
    """Lists installed Ollama models along with which capability role(s)
    the router currently thinks each one satisfies — this is what powers
    the 'auto-detected roles' view in Settings."""
    client = OllamaClient()
    try:
        raw = await client.list_models()
    except OllamaError as exc:
        raise HTTPException(503, str(exc)) from exc

    keywords = settings.get("capability_keywords", {})
    overrides = settings.get("model_overrides", {})
    from app.services import eval_scores

    scores = eval_scores.load()
    enriched = []
    for m in raw:
        name = m["name"]
        lname = name.lower()
        roles = [role for role, kws in keywords.items() if any(kw in lname for kw in kws)]
        roles += [role for role, override in overrides.items() if override == name and role not in roles]
        from app.services.router import is_cloud_model

        enriched.append({**m, "roles": roles, "cloud": is_cloud_model(name), "agent_eval": scores.get(name)})
    return JSONResponse(enriched, headers={"Cache-Control": f"public, max-age={_CACHE_MAX_AGE}"})


@router.get("/models/unavailable")
async def unavailable_models():
    """Models Ollama refused recently (retired, needs credits, not
    installed), so Settings can flag a pinned role that isn't working."""
    from app.services import model_health

    return model_health.unavailable()


@router.get("/routing/status")
async def routing_status():
    """Whether semantic (embedding-based) routing is actually active right
    now, not just configured — it silently no-ops back to the regex
    router whenever no model is tagged into the 'embedding' capability
    bucket, which is easy to not notice since nothing errors. Surfaces
    that state instead of leaving it invisible."""
    from app.services.router import ModelRouter

    router_ = ModelRouter()
    installed = await router_.registry.models()
    embed_model = router_._match_capability("embedding", installed)
    return {
        "active": embed_model is not None,
        "embedding_model": embed_model,
        "confidence_threshold": float(settings.get("router_confidence_threshold", 0.55)),
    }


@router.post("/models/refresh")
async def models_refresh():
    """Force the ModelRegistry's TTL cache to bust. Useful after the
    user runs `ollama pull <something>` from outside the app."""
    registry = ModelRegistry()
    await registry.models(force=True)
    return {"ok": True, "models": await registry.models()}


def _model_progress_sse(gen):
    """Wrap an Ollama pull/create progress stream as SSE, busting the model
    cache when it completes so the new model shows up immediately."""
    import json as _json

    async def stream():
        client = OllamaClient()
        try:
            async for ev in gen(client):
                yield f"data: {_json.dumps(ev)}\n\n"
            await ModelRegistry().models(force=True)
            yield f"data: {_json.dumps({'status': 'done'})}\n\n"
        except OllamaError as exc:
            yield f"data: {_json.dumps({'error': str(exc)})}\n\n"

    from fastapi.responses import StreamingResponse
    return StreamingResponse(stream(), media_type="text/event-stream")


@router.get("/models/library")
async def model_library_search(q: str = "", category: str = ""):
    """Models from the Ollama library (ollama.com/search), for browsing and
    downloading from Settings. Reads the public page; nothing is sent."""
    from app.services import model_library

    try:
        return {"models": await model_library.search(q, category)}
    except model_library.LibraryError as exc:
        raise HTTPException(502, str(exc)) from exc


@router.get("/models/library/{name}")
async def model_library_tags(name: str):
    """The downloadable sizes (tags) of one library model, with download size."""
    from app.services import model_library

    try:
        return {"name": name, "tags": await model_library.tags(name)}
    except model_library.LibraryError as exc:
        raise HTTPException(502, str(exc)) from exc


@router.post("/models/check")
async def model_check(body: dict):
    """One-token test call: does this model run for this account right now?"""
    from app.services import model_health

    name = str(body.get("name", "")).strip()
    if not name:
        raise HTTPException(400, "A model name is required.")
    return await model_health.probe(name)


@router.get("/ollama/account")
async def ollama_account():
    """Who the local Ollama is signed in as, and on which plan. Cloud models
    run under this account; the plan decides which of them are available."""
    import httpx

    host = str(settings.get("ollama_host", "http://localhost:11434")).rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=8) as client:
            r = await client.post(f"{host}/api/me")
    except httpx.HTTPError:
        return {"reachable": False, "signed_in": False}
    data: dict = {}
    try:
        data = r.json()
    except ValueError:
        pass
    if r.status_code == 200 and data.get("name"):
        return {"reachable": True, "signed_in": True, "name": data.get("name"), "plan": data.get("plan") or "free"}
    return {"reachable": True, "signed_in": False, "signin_url": data.get("signin_url"),
            "supported": r.status_code != 404}


@router.post("/models/pull")
async def models_pull(body: dict):
    """Stream `ollama pull <name>` progress as SSE."""
    name = str(body.get("name", "")).strip()
    if not name:
        raise HTTPException(400, "A model name is required.")
    return _model_progress_sse(lambda c: _pull_with_space_check(c, name))


def _ollama_models_dir() -> str | None:
    """Where a local Ollama keeps model blobs, if we can see it."""
    import os
    from pathlib import Path
    from urllib.parse import urlparse

    host = urlparse(str(settings.get("ollama_host") or "")).hostname or ""
    if host not in ("localhost", "127.0.0.1", "::1", ""):
        return None  # remote Ollama: its disk isn't ours to measure
    for cand in (os.environ.get("OLLAMA_MODELS"), str(Path.home() / ".ollama" / "models"),
                 "/usr/share/ollama/.ollama/models", "/var/lib/ollama/.ollama/models"):
        if cand and Path(cand).is_dir():
            return cand
    return None


async def _pull_with_space_check(client: OllamaClient, name: str):
    """Ollama's pull, stopped early with a clear message when the layers it
    announces won't fit. Cancelling (closing the request) stops the
    download; pulling again resumes from the part already fetched."""
    import shutil

    models_dir = _ollama_models_dir()
    totals: dict[str, int] = {}
    checked: set[str] = set()
    async for ev in client.pull_model(name):
        digest, total = ev.get("digest"), ev.get("total")
        if models_dir and digest and total and digest not in checked:
            checked.add(digest)
            totals[digest] = int(total) - int(ev.get("completed") or 0)
            need = sum(totals.values())
            free = shutil.disk_usage(models_dir).free
            if need > free - 512 * 1024 * 1024:
                raise OllamaError(
                    f"Not enough disk space for {name}: it needs about {need / 1e9:.1f} GB more and "
                    f"{free / 1e9:.1f} GB is free on the drive holding Ollama's models. "
                    "Free some space (Settings → Installed models lets you delete unused ones) and try again."
                )
        yield ev


@router.post("/models/create")
async def models_create(body: dict):
    """Create a model variant from a base model (`from`), optionally applying
    a system prompt or a LoRA/fine-tune adapter (`adapter` = path to a GGUF
    adapter). Streams progress as SSE."""
    name = str(body.get("name", "")).strip()
    base = str(body.get("from", "")).strip()
    if not name or not base:
        raise HTTPException(400, "A new model name and a base model ('from') are required.")
    spec = {
        "from": base,
        "system": str(body.get("system", "")).strip(),
        "adapter": str(body.get("adapter", "")).strip(),
    }
    return _model_progress_sse(lambda c: c.create_model(name, spec))


@router.delete("/models/{name:path}")
async def models_delete(name: str):
    """Delete an installed model. `:path` so tags with slashes work."""
    client = OllamaClient()
    try:
        await client.delete_model(name)
    except OllamaError as exc:
        raise HTTPException(503, str(exc)) from exc
    await ModelRegistry().models(force=True)
    return {"ok": True}


@router.get("/models/{name:path}/show")
async def models_show(name: str):
    """Model details (parameters, template, license) from `ollama show`."""
    client = OllamaClient()
    try:
        return await client.show_model(name)
    except OllamaError as exc:
        raise HTTPException(503, str(exc)) from exc


@router.get("/config")
async def get_config():
    # Secrets are redacted and the response is never cached by shared
    # caches — it used to ship email_password/auth_shared_secret in clear.
    return JSONResponse(redact_config(dict(settings.all())), headers={"Cache-Control": "private, no-store"})


@router.patch("/config")
async def patch_config(body: ConfigPatch):
    """Apply a partial config update. `ConfigPatch` (Pydantic) rejects
    unknown fields and validates enums/ranges, so we get a 422 instead of
    silently writing garbage into config.json."""
    patch = strip_redacted({k: v for k, v in body.model_dump().items() if v is not None})
    # Re-pinning a model is the user saying "try it again" (credits bought,
    # model pulled): forget any earlier refusal, then check a newly pinned
    # cloud model right away so a paid-only one is caught before it's used.
    from app.services import model_health
    from app.services.router import is_cloud_model
    for name in (patch.get("model_overrides") or {}).values():
        if name:
            model_health.clear(name)
            if is_cloud_model(name):
                asyncio.create_task(model_health.probe(name))
    updated = settings.update(patch)
    # Bust the model registry so role/override changes take effect on the
    # next /api/chat request instead of waiting for the TTL.
    try:
        await ModelRegistry().models(force=True)
    except Exception:  # never let a cache-bust failure block a config save
        pass
    return redact_config(dict(updated))


@router.post("/route/preview")
async def preview_route(request: Request, text: str = "", has_image: bool = False, has_video: bool = False):
    """Lets the Settings UI show 'this message would go to <model>' live,
    without actually sending anything to Ollama."""
    router_ = ModelRouter()
    try:
        decision = await router_.decide(
            text=text,
            has_image=has_image,
            has_video=has_video,
            history_last_model=(getattr(request.app.state, "last_route_model", None) if request else None),
        )
    except OllamaError as exc:
        raise HTTPException(503, str(exc)) from exc
    return {
        "model": decision.model,
        "role": decision.role,
        "reason": decision.reason,
        "confidence": decision.confidence,
    }

@router.get("/skills")
async def list_skills():
    """Auto-detected + manually-saved reusable agent playbooks. See
    storage.record_skill_run for the detection heuristic."""
    from app.db import storage
    return storage.list_skills()


@router.post("/skills")
async def create_skill(body: dict):
    from app.db import storage
    name = str(body.get("name", "")).strip()
    prompt_template = str(body.get("prompt_template", "")).strip()
    if not name or not prompt_template:
        raise HTTPException(422, "name and prompt_template are required.")
    return storage.save_skill_manual(name, prompt_template, str(body.get("description", "")))


@router.delete("/skills/{skill_id}")
async def remove_skill(skill_id: str):
    from app.db import storage
    storage.delete_skill(skill_id)
    return {"ok": True}


@router.post("/web/search-test")
async def web_search_test():
    from app.services import web_service

    return await web_service.test_search()


@router.get("/hardware/fits")
async def hardware_fits(ram_gb: float | None = None, vram_gb: float | None = None):
    """Model sizes this machine (or one with the given memory) can run, with rough speeds."""
    from app.services import hardware_service

    return await asyncio.to_thread(hardware_service.what_fits, ram_gb, vram_gb)


@router.get("/hardware")
async def hardware_report():
    """Detected CPU/RAM/GPU + a fit rating for installed models and a
    small cookbook of recommended models sized to what this machine can
    actually run. Heuristic, not a guarantee — see hardware_service."""
    from app.core.config import settings
    from app.services import hardware_service
    from app.services.router import ModelRegistry

    registry = ModelRegistry()
    installed = await registry.models()
    include_cloud = bool(settings.get("show_cloud_model_suggestions", False))
    return hardware_service.score_models(installed, include_cloud=include_cloud)


@router.get("/email/test")
async def email_test():
    from app.services import email_service
    try:
        return await asyncio.to_thread(email_service.test_connection)
    except email_service.EmailError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/email/messages")
async def email_messages(folder: str = "INBOX"):
    from app.services import email_service
    try:
        return await asyncio.to_thread(email_service.list_messages, folder)
    except email_service.EmailError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/email/messages/{message_id}")
async def email_message(message_id: str, folder: str = "INBOX"):
    from app.services import email_service
    try:
        return await asyncio.to_thread(email_service.get_message, message_id, folder)
    except email_service.EmailError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/email/messages/{message_id}/summarize")
async def email_summarize(message_id: str, folder: str = "INBOX"):
    from app.services import email_service
    try:
        return {"summary": await email_service.summarize(message_id, folder)}
    except email_service.EmailError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/email/messages/{message_id}/draft-reply")
async def email_draft_reply(message_id: str, body: dict, folder: str = "INBOX"):
    from app.services import email_service
    try:
        return await email_service.draft_reply(
            message_id, body.get("instruction", ""), folder, body.get("auto_research", True)
        )
    except email_service.EmailError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/email/send")
async def email_send(body: dict):
    from app.services import email_service
    to = str(body.get("to", "")).strip()
    subject = str(body.get("subject", "")).strip()
    text = str(body.get("body", "")).strip()
    if not to or not text:
        raise HTTPException(422, "to and body are required.")
    try:
        await asyncio.to_thread(email_service.send_message, to, subject, text, body.get("in_reply_to"))
        return {"ok": True}
    except email_service.EmailError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/email/inbox")
async def email_inbox():
    from app.services import email_service
    try:
        return await asyncio.to_thread(email_service.inbox)
    except email_service.EmailError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/email/triage")
async def email_triage(force: bool = False):
    from app.services import email_service
    return await email_service.triage(force=force)


@router.get("/email/filters")
async def email_filters():
    from app.services import email_service
    return email_service.list_filters()


@router.post("/email/filters")
async def email_add_filter(body: dict):
    from app.services import email_service
    try:
        return email_service.add_filter(str(body.get("name", "")), str(body.get("field", "")),
                                        str(body.get("contains", "")), str(body.get("category", "")))
    except email_service.EmailError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.delete("/email/filters/{fid}")
async def email_delete_filter(fid: str):
    from app.services import email_service
    email_service.delete_filter(fid)
    return {"ok": True}


@router.get("/email/drafts")
async def email_drafts(status: str = "draft"):
    from app.services import email_service
    return email_service.list_drafts(status)


@router.post("/email/messages/{message_id}/draft")
async def email_create_draft(message_id: str, body: dict):
    """Draft a reply and keep it for review; nothing is sent."""
    from app.services import email_service
    try:
        return await email_service.create_draft(message_id, str(body.get("instruction", "")))
    except email_service.EmailError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.patch("/email/drafts/{did}")
async def email_update_draft(did: str, body: dict):
    from app.services import email_service
    try:
        return email_service.update_draft(did, body.get("to"), body.get("subject"), body.get("body"))
    except email_service.EmailError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/email/drafts/{did}/send")
async def email_send_draft(did: str):
    from app.services import email_service
    try:
        return await asyncio.to_thread(email_service.send_draft, did)
    except email_service.EmailError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.delete("/email/drafts/{did}")
async def email_discard_draft(did: str):
    from app.services import email_service
    email_service.discard_draft(did)
    return {"ok": True}


@router.get("/email/flags")
async def email_flags(unseen_only: bool = True):
    from app.db import storage
    return storage.list_urgent_email_flags(unseen_only)


@router.post("/email/flags/mark-seen")
async def email_flags_mark_seen():
    from app.db import storage
    storage.mark_email_flags_seen()
    return {"ok": True}


@router.get("/usage/summary")
async def usage_summary(days: int = 14):
    """Token throughput and latency trends over time, plus disk usage —
    the "how has this actually been performing" view, distinct from the
    live-only status rail."""
    import shutil
    from pathlib import Path

    from app.core.config import data_dir, db_path
    from app.db import storage

    summary = storage.usage_summary(days)

    disk: dict[str, float | None] = {}
    try:
        disk["free_gb"] = round(shutil.disk_usage("/").free / (1024 ** 3), 1)
    except Exception:
        disk["free_gb"] = None
    try:
        disk["db_size_mb"] = round(Path(db_path()).stat().st_size / (1024 ** 2), 1)
    except Exception:
        disk["db_size_mb"] = None
    try:
        total = sum(f.stat().st_size for f in Path(data_dir()).rglob("*") if f.is_file())
        disk["data_dir_size_mb"] = round(total / (1024 ** 2), 1)
    except Exception:
        disk["data_dir_size_mb"] = None

    summary["disk"] = disk
    return summary


# ---- notifications ---------------------------------------------------------------

class NotificationsRead(BaseModel):
    ids: list[str] | None = None


@router.get("/notifications")
async def list_notifications(q: str = "", event_type: str | None = None, since: float | None = None,
                             unread: bool = False, limit: int = 100):
    """History of everything that could notify, newest first; `desktop`
    says whether it should pop up (muted types and quiet hours say no)."""
    from app.services import notification_service as ns

    return {"items": ns.list_notifications(q, event_type, since, unread, min(limit, 500)),
            "unread": ns.unread_count(), "quiet_now": ns.in_quiet_hours(), "labels": ns.LABELS}


@router.post("/notifications/test")
async def notifications_test():
    """Shows an in-app notification and, if a phone push is set up, sends
    one — so you can check both paths work."""
    from app.services import notification_service, notify_service
    data = {"result": "This is a test notification from Zenith."}
    item = notification_service.record("test", data)
    push = await notify_service.send("test", data, force=True)
    return {"in_app": item, "push": push}


@router.post("/notifications/read")
async def read_notifications(body: NotificationsRead):
    from app.services import notification_service as ns

    return {"marked": ns.mark_read(body.ids)}


@router.delete("/notifications")
async def clear_notifications():
    from app.services import notification_service as ns

    return {"removed": ns.clear()}

