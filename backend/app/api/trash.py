"""Trash — see trash_service.py.

  GET    /api/trash                 what's in it, newest first (?kind=, ?q= searches the content too)
  POST   /api/trash/{id}/restore    put it back
  DELETE /api/trash/{id}            delete it for good
  DELETE /api/trash                 empty the trash
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException

from app.services import trash_service

router = APIRouter(prefix="/api/trash", tags=["trash"])


@router.get("")
async def list_trash(kind: str | None = None, q: str = ""):
    return {"days": trash_service.days(), "items": await asyncio.to_thread(trash_service.list_items, kind, q)}


@router.post("/{trash_id}/restore")
async def restore(trash_id: str):
    try:
        return await asyncio.to_thread(trash_service.restore, trash_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.delete("/{trash_id}")
async def purge(trash_id: str):
    if not await asyncio.to_thread(trash_service.purge, trash_id):
        raise HTTPException(404, "That's no longer in the trash.")
    return {"ok": True}


@router.delete("")
async def empty():
    return {"ok": True, "removed": await asyncio.to_thread(trash_service.empty)}
