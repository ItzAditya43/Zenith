"""The floating companion: its picture, and what it should be showing.

  GET    /api/companion                 settings, which pictures are set, current mood and task
  PUT    /api/companion/avatar?state=   upload your own picture (idle, or one per mood)
  GET    /api/companion/avatar/{state}
  DELETE /api/companion/avatar/{state}
  POST   /api/companion/ask             {prompt, mode?}: hand it a task (runs in the background)
  POST   /api/companion/frame           Hyprland: size, place and pin the floating window
  POST   /api/companion/moved           remember where it was dragged to
"""
from __future__ import annotations

import time

from fastapi import APIRouter, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import Field

from app.core.config import data_dir, settings
from app.core.security import is_local_client
from app.models.schemas import StrictModel

router = APIRouter(prefix="/api/companion", tags=["companion"])

STATES = ("idle", "working", "waiting", "done")
MAX_BYTES = 6 * 1024 * 1024
WINDOW_TITLE = "Zenith Companion"
CHAT_TITLE = "Companion"


def _kind(data: bytes) -> str | None:
    """Image type from its first bytes. SVG isn't accepted: it can carry scripts."""
    if data.startswith(b"\x89PNG\r\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def _dir():
    d = data_dir() / "companion"
    d.mkdir(exist_ok=True)
    return d


def _file(state: str):
    if state not in STATES:
        raise HTTPException(404, "Unknown picture.")
    return next(iter(sorted(_dir().glob(f"{state}.*"))), None)


def _conversation() -> str:
    """One ongoing chat holds everything you ask the companion."""
    from app.db import storage

    cid = str(settings.get("companion_conversation_id") or "")
    if not cid or not storage.get_conversation(cid):
        cid = storage.create_conversation(CHAT_TITLE)["id"]
        settings.set("companion_conversation_id", cid)
    return cid


def _mood(run: dict | None) -> str:
    if not run:
        return "idle"
    if run["status"] == "waiting":
        return "waiting"
    if run["status"] in ("queued", "running"):
        return "working"
    if time.time() - (run.get("finished_at") or 0) < 20:
        return "done" if run["status"] == "done" else "failed" if run["status"] == "failed" else "idle"
    return "idle"


@router.get("")
async def companion():
    from app.services import background_runs, sandbox

    cid = str(settings.get("companion_conversation_id") or "")
    run = next(iter(background_runs.list_runs(cid, limit=1)), None) if cid else None
    if run:
        run = background_runs.get_run(run["id"])
    others = [r for r in background_runs.list_runs(limit=20) if r["status"] == "waiting" and r["conversation_id"] != cid]
    pictures = {s: int(f.stat().st_mtime) for s in STATES if (f := _file(s))}
    return {"enabled": bool(settings.get("companion_enabled")), "avatar": settings.get("companion_avatar"),
            "name": settings.get("companion_name") or "Zen", "mode": settings.get("companion_mode"), "pictures": pictures,
            "mood": "waiting" if others and _mood(run) == "idle" else _mood(run), "run": run, "others_waiting": len(others),
            "agent_on": bool(settings.get("agent_enabled")), "desktop_on": bool(settings.get("desktop_control_enabled")),
            "sandbox_on": sandbox.enabled(), "conversation_id": cid or None}


@router.put("/avatar")
async def upload(file: UploadFile, state: str = "idle"):
    _file(state)  # validates the name
    data = await file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "That picture is over 6 MB. Try a smaller one.")
    kind = _kind(data)
    if not kind:
        raise HTTPException(415, "Use a PNG, JPG, WebP or GIF picture.")
    for old in _dir().glob(f"{state}.*"):
        old.unlink()
    (_dir() / f"{state}.{kind}").write_bytes(data)
    if state == "idle":
        settings.set("companion_avatar", "custom")
    return {"ok": True, "state": state}


@router.get("/avatar/{state}")
async def picture(state: str):
    f = _file(state) or _file("idle")
    if not f:
        raise HTTPException(404, "No picture yet.")
    return FileResponse(f, headers={"Cache-Control": "no-cache"})


@router.delete("/avatar/{state}")
async def remove(state: str):
    f = _file(state)
    if f:
        f.unlink()
    if state == "idle" and settings.get("companion_avatar") == "custom":
        settings.set("companion_avatar", "zen")
    return {"ok": True}


class Ask(StrictModel):
    prompt: str = Field(min_length=1, max_length=20000)
    mode: str | None = Field(default=None, pattern="^(manual|auto)$")


@router.post("/ask")
async def ask(body: Ask):
    from app.services import background_runs

    if not settings.get("agent_enabled"):
        raise HTTPException(409, "Turn on agent tools first.")
    return background_runs.enqueue(_conversation(), body.prompt, None, body.mode or str(settings.get("companion_mode") or "manual"))


class Frame(StrictModel):
    width: int = Field(ge=80, le=600)
    height: int = Field(ge=80, le=800)


_placed: str = ""  # the window we've already put in its spot


async def _window() -> dict | None:
    from app.services import desktop_control as dc
    return next((c for c in await dc._hypr_json("clients") or [] if c.get("title") == WINDOW_TITLE), None)  # noqa: SLF001


async def _corner(w: dict) -> tuple[int, int]:
    """Where the companion's bottom-right corner belongs: where you left it,
    if that's still on a screen, else the corner of the current screen."""
    from app.services import desktop_control as dc

    screens = await dc._hypr_json("monitors") or []  # noqa: SLF001

    def area(m: dict) -> tuple[int, int, int, int]:
        s = float(m.get("scale") or 1)
        tall = int(m.get("transform") or 0) % 2 == 1
        width, height = (m["height"], m["width"]) if tall else (m["width"], m["height"])
        return int(m["x"]), int(m["y"]), int(width / s), int(height / s)

    if w["address"] == _placed:
        r, b = w["at"][0] + w["size"][0], w["at"][1] + w["size"][1]
    else:
        r, b = (settings.get("companion_spot") or [None, None])[:2]
    for m in screens:
        x, y, wide, high = area(m)
        if r is not None and x < r <= x + wide and y < b <= y + high:
            return int(r), int(b)
    m = next((m for m in screens if m.get("focused")), screens[0])
    x, y, wide, high = area(m)
    return x + wide - 20, y + high - 20


@router.post("/frame")
async def frame(body: Frame, request: Request):
    """Size and place the floating window, growing from its bottom-right
    corner. Under Hyprland the compositor has to do this: a Wayland window
    can't move itself. {handled: false} means the desktop app should."""
    global _placed
    from app.services import desktop_control as dc

    if not is_local_client(request.client.host if request.client else None):
        raise HTTPException(403, "Only from this machine.")
    if not dc.status()["hyprland"]:
        return {"handled": False}
    try:
        w = await _window()
        if not w:
            return {"handled": False}
        at = w["address"]
        r, b = await _corner(w)
        if at != _placed:
            if not w.get("floating"):
                await dc.hypr_do("float", at)
            if not w.get("pinned"):  # on every workspace
                await dc.hypr_do("pin", at)
            for prop, value in (("border_size", "0"), ("no_shadow", "1"), ("no_glow", "1"), ("no_blur", "1"), ("rounding", "0"), ("no_anim", "1")):
                try:
                    await dc.hypr_prop(at, prop, value)
                except dc.DesktopError:
                    pass  # looks only; names differ between versions
        await dc.hypr_do("resize", at, x=body.width, y=body.height)
        await dc.hypr_do("move", at, x=max(0, r - body.width), y=max(0, b - body.height))
        _placed = at
    except dc.DesktopError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"handled": True}


@router.post("/moved")
async def moved():
    """Remember where it was dragged to."""
    from app.services import desktop_control as dc

    if dc.status()["hyprland"] and (w := await _window()):
        settings.set("companion_spot", [w["at"][0] + w["size"][0], w["at"][1] + w["size"][1]])
    return {"ok": True}
