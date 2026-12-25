"""Encrypting the database and attachments on disk (see services/vault.py).

  GET  /api/encryption/status   — {on, locked, working, unavailable, plain_copies}
  POST /api/encryption/offer    — a new recovery code to show; changes nothing
  POST /api/encryption/enable   — {typed}: the end of that code, then encrypt everything
  POST /api/encryption/disable  — decrypt everything
  POST /api/encryption/code     — show the recovery code again
  POST /api/encryption/unlock   — {code}: open data whose key isn't in the keyring
  POST /api/encryption/retry    — ask the keyring again
"""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import Field

from app.core.security import _has_api_key
from app.db import engine
from app.models.schemas import StrictModel
from app.services import vault


def _not_for_keys(request: Request) -> None:
    """API keys are for scripts and other apps, which can be revoked. The
    recovery code can't, so they don't get to see it or change this."""
    if _has_api_key(request):
        raise HTTPException(403, "API keys can't manage encryption.")


router = APIRouter(prefix="/api/encryption", tags=["encryption"], dependencies=[Depends(_not_for_keys)])
WHILE_LOCKED = {"/api/encryption/status", "/api/encryption/unlock", "/api/encryption/retry"}
_opening = asyncio.Lock()


class EnableBody(StrictModel):
    typed: str = Field(min_length=1, max_length=64)


class UnlockBody(StrictModel):
    code: str = Field(min_length=1, max_length=200)


async def _do(fn: Callable[..., Any], *args: Any) -> Any:
    try:
        return await asyncio.to_thread(fn, *args)
    except (vault.VaultError, engine.Busy) as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/status")
async def status() -> dict:
    return await _do(vault.status)


@router.post("/offer")
async def offer() -> dict:
    return {"code": await _do(vault.offer)}


@router.post("/enable")
async def enable(body: EnableBody) -> dict:
    await _do(vault.enable, body.typed)
    return await _do(vault.status)


@router.post("/disable")
async def disable() -> dict:
    await _do(vault.disable)
    return await _do(vault.status)


@router.post("/code")
async def show_code() -> dict:
    return {"code": await _do(vault.code)}


async def _open(request: Request, fn: Callable[..., Any], *args: Any) -> Any:
    async with _opening:
        if not vault.locked():
            return None
        out = await _do(fn, *args)
        if not vault.locked():
            from app.main import start_services
            await start_services(request.app)
        return out


@router.post("/unlock")
async def unlock(body: UnlockBody, request: Request) -> dict:
    return {"locked": vault.locked(), "warning": await _open(request, vault.unlock, body.code)} | {"locked": vault.locked()}


@router.post("/retry")
async def retry(request: Request) -> dict:
    await _open(request, vault.start)
    return {"locked": vault.locked()}
