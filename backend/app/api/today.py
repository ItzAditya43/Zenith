"""Today view — see today_service.py.

  GET  /api/today           what needs you, most pressing first, plus today's events
  POST /api/today/dismiss   {key}: hide one row until tomorrow
  POST /api/today/restore   show dismissed rows again
"""
from __future__ import annotations

from fastapi import APIRouter
from pydantic import Field

from app.models.schemas import StrictModel
from app.services import today_service

router = APIRouter(prefix="/api/today", tags=["today"])


class Dismiss(StrictModel):
    key: str = Field(min_length=1, max_length=300)


@router.get("")
async def today():
    return today_service.build()


@router.post("/dismiss")
async def dismiss(body: Dismiss):
    today_service.dismiss(body.key)
    return {"ok": True}


@router.post("/restore")
async def restore():
    today_service.restore()
    return {"ok": True}
