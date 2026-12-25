from __future__ import annotations

import asyncio
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.api import (
    agent,
    automation,
    backup,
    batch,
    chat,
    companion,
    desktop,
    digest,
    documents,
    encryption,
    export,
    feedback,
    files,
    folders,
    git,
    graph,
    images,
    jobs,
    lock,
    mcp,
    memory,
    metrics,
    providers,
    rag_sources,
    routing,
    schedules,
    settings_history,
    sync,
    system,
    terminal,
    today,
    traces,
    trash,
    upload,
    usage_stats,
    voice,
    workflows,
)
from app.core.config import settings
from app.core.logging import get_logger
from app.core.security import ApiKeyAuth, NetworkGuard, SharedSecretAuth
from app.db import engine
from app.db.storage import init_db
from app.services import jobs_registry, vault
from app.services.attachments import sweep_orphans
from app.services.ollama_client import OllamaClient

log = get_logger(__name__)


async def _orphan_sweeper(interval_seconds: int) -> None:
    """Periodically purge attachments not bound to any conversation.

    Runs forever in the background; cancellation is handled by FastAPI's
    shutdown (the surrounding `asyncio.create_task` is cancelled at exit)."""
    try:
        while True:
            _t0 = time.monotonic()
            try:
                removed = await asyncio.to_thread(sweep_orphans)
                from app.services import run_tape, trace_service, trash_service
                await asyncio.to_thread(trace_service.prune, int(settings.get("trace_retention_days", 30)))
                await asyncio.to_thread(run_tape.prune, int(settings.get("trace_retention_days", 30)))
                await asyncio.to_thread(trash_service.purge_expired)
                if removed:
                    log.info("upload.sweeper_tick", removed=removed)
                jobs_registry.record_run("orphan_sweeper", "success", (time.monotonic() - _t0) * 1000)
            except Exception as exc:  # never let the sweeper die silently
                log.warning("upload.sweeper_error", error=str(exc))
                jobs_registry.record_run("orphan_sweeper", "error", (time.monotonic() - _t0) * 1000, detail=str(exc))
            await asyncio.sleep(interval_seconds)
    except asyncio.CancelledError:
        log.info("upload.sweeper_stopped")
        raise


async def _folder_scanner(interval_seconds: int) -> None:
    """Periodically re-scans all enabled watched folders. Same
    fire-and-forget pattern as the orphan sweeper — a single bad folder
    (deleted, permission error) is logged and skipped, never crashes
    the loop."""
    from app.services.folder_service import scan_all_enabled

    try:
        while True:
            _t0 = time.monotonic()
            try:
                await scan_all_enabled()
                jobs_registry.record_run("folder_scanner", "success", (time.monotonic() - _t0) * 1000)
            except Exception as exc:
                log.warning("folder.scanner_error", error=str(exc))
                jobs_registry.record_run("folder_scanner", "error", (time.monotonic() - _t0) * 1000, detail=str(exc))
            await asyncio.sleep(interval_seconds)
    except asyncio.CancelledError:
        log.info("folder.scanner_stopped")
        raise


async def _schedule_runner(interval_seconds: int) -> None:
    """Checks for due schedules and runs them. Same fire-and-forget
    pattern as the orphan sweeper / folder scanner — one schedule
    erroring never stops the loop; schedule_service.run_due_schedules
    already isolates per-schedule failures into their run records."""
    from app.services.schedule_service import run_due_schedules

    try:
        while True:
            _t0 = time.monotonic()
            try:
                await run_due_schedules()
                jobs_registry.record_run("schedule_runner", "success", (time.monotonic() - _t0) * 1000)
            except Exception as exc:
                log.warning("schedule.runner_error", error=str(exc))
                jobs_registry.record_run("schedule_runner", "error", (time.monotonic() - _t0) * 1000, detail=str(exc))
            await asyncio.sleep(interval_seconds)
    except asyncio.CancelledError:
        log.info("schedule.runner_stopped")
        raise


async def _digest_runner(interval_seconds: int) -> None:
    """Checks whether an ambient daily digest is due and generates one if
    so. Off entirely unless `digest_enabled` — digest_service.maybe_run_digest
    checks that itself, same no-op-when-off pattern as the other loops."""
    from app.services.digest_service import maybe_run_digest

    try:
        while True:
            _t0 = time.monotonic()
            try:
                await maybe_run_digest()
                jobs_registry.record_run("digest_runner", "success", (time.monotonic() - _t0) * 1000)
            except Exception as exc:
                log.warning("digest.runner_error", error=str(exc))
                jobs_registry.record_run("digest_runner", "error", (time.monotonic() - _t0) * 1000, detail=str(exc))
            await asyncio.sleep(interval_seconds)
    except asyncio.CancelledError:
        log.info("digest.runner_stopped")
        raise


async def _email_triage_runner(interval_seconds: int) -> None:
    """Background inbox scan: flags urgent messages so you don't have to
    keep the inbox open to catch a signature deadline. Same fire-and-forget
    pattern as the other background loops — off entirely unless email is
    configured (scan_for_urgent no-ops immediately in that case)."""
    from app.services.email_service import scan_for_urgent

    try:
        while True:
            _t0 = time.monotonic()
            try:
                await scan_for_urgent()
                jobs_registry.record_run("email_triage_runner", "success", (time.monotonic() - _t0) * 1000)
            except Exception as exc:
                log.warning("email.triage_runner_error", error=str(exc))
                jobs_registry.record_run("email_triage_runner", "error", (time.monotonic() - _t0) * 1000, detail=str(exc))
            await asyncio.sleep(interval_seconds)
    except asyncio.CancelledError:
        log.info("email.triage_runner_stopped")
        raise


async def _prewarm() -> None:
    """Load the general-role model into Ollama's memory so the first turn
    doesn't pay the multi-second cold-load cost. Best-effort, off the
    startup critical path (runs as a background task)."""
    try:
        from app.services.router import ModelRegistry, ModelRouter

        registry = ModelRegistry()
        installed = await registry.models()
        cfg = settings.get("fallback_model", "general")
        # `fallback_model` is either an exact installed name or a role.
        if cfg in installed:
            model = cfg
        else:
            model = ModelRouter(registry=registry)._match_capability(  # noqa: SLF001
                cfg or "general", installed
            )
        if not model:
            log.info("prewarm.skipped", reason="no matching model installed")
            return
        await OllamaClient().preload(model)
        log.info("prewarm.done", model=model)
    except Exception as exc:
        log.warning("prewarm.failed", error=str(exc))


async def start_services(app: FastAPI) -> None:
    """Everything that needs the database. Runs at startup, or once the
    recovery code was entered if the data was locked."""
    init_db()
    interval = int(settings.get("upload_sweep_interval_seconds", 30 * 60))
    sweeper = asyncio.create_task(_orphan_sweeper(interval))
    folder_interval = int(settings.get("folder_scan_interval_seconds", 600))
    folder_scanner = asyncio.create_task(_folder_scanner(folder_interval))
    schedule_interval = int(settings.get("schedule_check_interval_seconds", 60))
    schedule_runner = asyncio.create_task(_schedule_runner(schedule_interval))
    email_triage_runner = asyncio.create_task(_email_triage_runner(300))
    digest_interval = int(settings.get("digest_check_interval_seconds", 3600))
    digest_runner = asyncio.create_task(_digest_runner(digest_interval))
    # Track the last model used in this process so the router can be
    # "sticky" — see ModelRouter.decide() and the /api/route/preview docstring.
    app.state.last_route_model = None
    # Phase 7 #4 — optionally pre-load the configured general model on
    # startup to cut first-turn latency. Off by default on low-VRAM setups.
    # Check pinned cloud models once at startup: one that now needs credits
    # (or was retired) is skipped from the first message, not after it fails.
    async def _probe_pinned_cloud() -> None:
        from app.services import model_health
        from app.services.router import is_cloud_model
        for name in set((settings.get("model_overrides") or {}).values()):
            if name and is_cloud_model(name):
                await model_health.probe(name)
    asyncio.create_task(_probe_pinned_cloud())
    # Background agent runs: mark ones cut off by the last shutdown, then
    # pick up anything still queued.
    try:
        from app.services import background_runs
        background_runs.recover_interrupted()
        background_runs._kick()  # noqa: SLF001
    except Exception as exc:
        log.warning("background.startup_failed", error=str(exc))
    if bool(settings.get("prewarm_model_on_startup", False)):
        asyncio.create_task(_prewarm())
    app.state.loops = [sweeper, folder_scanner, schedule_runner, email_triage_runner, digest_runner]


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.loops = []
    await asyncio.to_thread(vault.start)
    if why := vault.locked():
        log.warning("vault.locked", reason=why)
    else:
        await start_services(app)
    try:
        yield
    finally:
        for task in app.state.loops:
            task.cancel()
        from app.services import terminal_service
        terminal_service.kill_all()
        for task in app.state.loops:
            try:
                await task
            except asyncio.CancelledError:
                pass


app = FastAPI(
    title="Zenith",
    version="1.4.1",
    lifespan=lifespan,
    description="Local-first AI chat with a small router over local Ollama models.",
)


def _cors_origins() -> list[str]:
    """Resolve the CORS allowlist from settings, falling back to safe
    localhost defaults. The previous hard-coded `*` is gone: tighten
    the list in the Settings panel (cors_allow_origins) if you expose
    the backend beyond localhost."""
    origins = settings.get("cors_allow_origins")
    if not origins:
        return [
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:8000",
            "http://127.0.0.1:8000",
            # The desktop app's webview — Tauri v2 serves the frontend from
            # its own custom scheme, not localhost, so without these the
            # bundled backend silently CORS-blocks every request from the
            # installed app (config/models/schedules all "fail to load").
            "tauri://localhost",
            "http://tauri.localhost",
            "https://tauri.localhost",
        ]
    return list(origins)


# Opt-in LAN/Tailscale origin matching for multi-device access. Matches
# http(s)://{localhost|private-IP|*.ts.net}[:port] — private ranges are
# 10/8, 192.168/16, 172.16-31/12. Off unless cors_allow_lan is set.
_LAN_ORIGIN_REGEX = (
    r"^https?://("
    r"localhost|127\.0\.0\.1|"
    r"10\.\d{1,3}\.\d{1,3}\.\d{1,3}|"
    r"192\.168\.\d{1,3}\.\d{1,3}|"
    r"172\.(1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}|"
    r"[a-zA-Z0-9-]+(\.[a-zA-Z0-9-]+)*\.ts\.net"
    r")(:\d+)?$"
)

# --- Gates, outermost first: CORS -> NetworkGuard -> SharedSecretAuth ->
# PasscodeLock -> routes. Starlette runs the last-added middleware first, so
# they're added in reverse. CORS must be outermost so 401/403/423 responses
# still carry CORS headers and the UI can actually read them.


class PasscodeLock(BaseHTTPMiddleware):
    """App-level passcode gate (separate from the deploy-time shared secret).
    Checked live per-request so it takes effect the moment a user sets a
    passcode, without a restart. Requests must carry X-Zenith-Unlock with the
    token issued by /api/lock/verify."""

    _ALLOW = {"/api/health", "/docs", "/openapi.json", "/redoc"}

    async def dispatch(self, request: Request, call_next):
        from app.api import lock as lock_api

        path = request.url.path
        from app.core.security import _has_api_key

        if (
            request.method == "OPTIONS"
            or _has_api_key(request)
            or path in self._ALLOW
            or path.startswith("/docs")
            or path.startswith("/api/lock/")  # status/verify/set/disable stay reachable
            or (vault.locked() and path in encryption.WHILE_LOCKED)
            or path.startswith("/api/share/")  # public read-only shared-conversation links
            or not path.startswith("/api/")
        ):
            return await call_next(request)
        if lock_api.is_locked() and not lock_api.token_valid(request.headers.get("x-zenith-unlock", "")):
            return JSONResponse({"detail": "Locked — unlock with your passcode."}, status_code=423)
        return await call_next(request)


class VaultGate(BaseHTTPMiddleware):
    """While the data is encrypted and its key is missing, only what's needed
    to open it answers."""

    _ALLOW = {"/api/health", *encryption.WHILE_LOCKED}

    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if vault.locked() and request.method != "OPTIONS" and path.startswith("/api/") and path not in self._ALLOW:
            return JSONResponse({"detail": "Zenith's data is encrypted and locked.", "code": "encryption_locked"}, status_code=423)
        return await call_next(request)


app.add_middleware(PasscodeLock)
app.add_middleware(SharedSecretAuth)
app.add_middleware(NetworkGuard)
app.add_middleware(ApiKeyAuth)
app.add_middleware(VaultGate)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins(),
    allow_origin_regex=_LAN_ORIGIN_REGEX if bool(settings.get("cors_allow_lan", False)) else None,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID", "X-Zenith-API-Version"],
)
# Outermost: every response (including CORS/auth rejections) gets an ID.
from app.core.request_context import RequestContext, unhandled_error  # noqa: E402

app.add_middleware(RequestContext)
app.add_exception_handler(Exception, unhandled_error)


@app.exception_handler(engine.Busy)
async def _database_busy(_request: Request, exc: engine.Busy) -> JSONResponse:
    return JSONResponse({"detail": str(exc)}, status_code=503)


app.include_router(chat.router)
app.include_router(memory.router)
app.include_router(agent.router)
app.include_router(export.router)
app.include_router(documents.router)
app.include_router(files.router)
app.include_router(graph.router)
app.include_router(digest.router)
app.include_router(automation.router)
app.include_router(folders.router)
app.include_router(schedules.router)
app.include_router(mcp.router)
app.include_router(upload.router)
app.include_router(voice.router)
app.include_router(system.router)
app.include_router(lock.router)
app.include_router(images.router)
app.include_router(sync.router)
app.include_router(routing.router)
app.include_router(settings_history.router)
app.include_router(rag_sources.router)
app.include_router(usage_stats.router)
app.include_router(batch.router)
app.include_router(jobs.router)
app.include_router(metrics.router)
app.include_router(traces.router)
app.include_router(backup.router)
app.include_router(terminal.router)
app.include_router(git.router)
app.include_router(providers.router)
app.include_router(desktop.router)
app.include_router(workflows.router)
app.include_router(feedback.router)
app.include_router(today.router)
app.include_router(companion.router)
app.include_router(trash.router)
app.include_router(encryption.router)
