"""Router self-tuning surface.

  GET /api/routing/override-summary — how often the user has manually
  overridden the auto-router's model pick per role, grouped and counted.
  This is the read side of `storage.log_routing_override` (written from
  `orchestrator.run_turn` whenever a per-message `model_override` actually
  differs from what the router would have auto-picked). Pure local
  frequency-counting, no ML — the UI uses this to suggest pinning a role
  to the model the user keeps switching to (Settings -> Model routing
  already has the pin mechanism via PATCH /api/config's `model_overrides`;
  this only surfaces the signal, it doesn't add a new way to pin).
"""
from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import Field

from app.db import storage
from app.models.schemas import StrictModel

router = APIRouter(prefix="/api/routing", tags=["routing"])


@router.get("/override-summary")
async def override_summary(days: int = 30):
    return {"days": days, "overrides": storage.routing_override_summary(days=days)}


class BenchmarkRun(StrictModel):
    models: list[str] = Field(min_length=1, max_length=6)


class BenchmarkApply(StrictModel):
    roles: list[str] = Field(min_length=1, max_length=6)


@router.get("/benchmarks")
async def benchmarks():
    """Saved results per model and the pick for each role."""
    from app.services import benchmark_service as b
    return {"results": b.load(), "recommend": b.recommend(), "areas": b.AREAS, "max_models": b.MAX_MODELS}


@router.post("/benchmarks/run")
async def benchmarks_run(body: BenchmarkRun):
    """Streams progress as SSE. Closing the request stops the run."""
    from app.services import benchmark_service as b

    async def gen():
        async for ev in b.run(body.models):
            yield f"data: {json.dumps(ev)}\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")


@router.post("/benchmarks/apply")
async def benchmarks_apply(body: BenchmarkApply):
    from app.services import benchmark_service as b
    return {"applied": b.apply(body.roles)}


@router.delete("/benchmarks/{model:path}")
async def benchmarks_forget(model: str):
    from app.services import benchmark_service as b
    return {"deleted": b.forget(model)}


@router.get("/learning")
async def learning():
    """Suggestions from your corrections, and what you've decided so far."""
    from app.services import learning_service as ls
    return {"suggestions": ls.suggestions(), "history": ls.history()}


@router.post("/learning/{key}/{action}")
async def learning_decide(key: str, action: str):
    """action: apply | dismiss | undo"""
    from app.services import learning_service as ls
    fn = {"apply": ls.apply, "dismiss": ls.dismiss, "undo": ls.undo}.get(action)
    if not fn:
        raise HTTPException(404, "Unknown action.")
    try:
        fn(key)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    return {"ok": True}
