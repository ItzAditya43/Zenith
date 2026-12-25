"""Recordings of agent runs, and playing them back.

While the agent works, a tape keeps everything that came from outside its own
code: each reply from the model, each tool result, your answers to approvals,
what was on screen when a click was judged. Played back, those are fed to the
same agent loop in the same order, so the run repeats exactly without a model
and without touching anything. Whatever comes out differently is due to a
change in Zenith's code, the settings, or the project's limits.

Playing back happens in a separate process with an empty data folder (see
app/replay.py). A replaying tape never calls the real thing: if it has no
answer, it says so.
"""
from __future__ import annotations

import contextlib
import contextvars
import inspect
import json
import time
import zlib
from collections import deque
from collections.abc import Callable, Iterator
from typing import Any

from app.core.logging import get_logger
from app.db.storage import _conn

log = get_logger(__name__)

VERSION = 1
MAX_BYTES = 4_000_000  # of JSON per run; longer runs keep their beginning
KEEP_RUNS = 200
# Settings that decide how a run goes. No secrets among them.
SETTINGS = ("agent_mode", "agent_max_iterations", "agent_output_max_chars", "agent_subagent_max_iterations", "agent_check_command",
            "agent_auto_check", "agent_tool_protocol", "agent_adapt_to_model", "agent_native_tools", "agent_type_check",
            "agent_type_check_rounds", "agent_git_commits", "agent_diagnostics", "agent_sandbox", "agent_sandbox_network",
            "agent_browser_visible", "desktop_control_enabled")

# What a replay gets when the recording has no answer for that step.
_MISSING: dict[str, Any] = {
    "tool": "(The recording has no result for this step.)", "approval": True, "hunks": [], "preview": [None, None, None],
    "diagnostics": "", "mcp_tools": [], "protocol": "json", "auto_check": "(The recording has no result for this check.)",
    "commit": {}, "type_check": {"problems": [], "ran": []},
}


class ReplayMiss(RuntimeError):
    """The recording can't answer this."""


class Tape:
    """`entries` maps "kind|key" to the values seen for it, in order."""

    def __init__(self, entries: dict[str, list] | None = None):
        self.replaying = entries is not None
        self.entries: dict[str, list] = {}
        self._left = {k: deque(v) for k, v in (entries or {}).items()}
        self._steps: dict[str, int] = {}
        self.size = 0
        self.truncated = False
        self.ended = False      # the replay asked for more than was recorded
        self.missing: list[str] = []
        self.run_id: str | None = None
        self.about: dict[str, Any] = {}

    def step(self, who: str) -> str:
        """The name of `who`'s next tool call: the same in the run and in its
        replay, whatever happened to the steps before."""
        self._steps[who] = self._steps.get(who, 0) + 1
        return f"{who}#{self._steps[who]}"

    def _add(self, name: str, entry: dict) -> None:
        if self.truncated:
            return
        try:
            self.size += len(json.dumps(entry))
        except (TypeError, ValueError):
            entry = {"value": str(entry.get("value"))}
            self.size += len(entry["value"])
        if self.size > MAX_BYTES:
            self.truncated = True
            return
        self.entries.setdefault(name, []).append(entry)

    def _take(self, kind: str, name: str) -> Any:
        left = self._left.get(name)
        if not left:
            self.missing.append(name)
            if kind == "model":
                self.ended = True
            if kind in _MISSING:
                return _MISSING[kind]
            raise ReplayMiss("The recording doesn't cover this step.")
        entry = left.popleft()
        if "error" in entry:
            raise _error(entry)
        return entry.get("value")

    async def call(self, kind: str, fn: Callable[[], Any], key: str = "") -> Any:
        """Run `fn` and remember what it gave, or give what it gave last time."""
        name = f"{kind}|{key}"
        if self.replaying:
            return self._take(kind, name)
        try:
            value = fn()
            if inspect.isawaitable(value):
                value = await value
        except Exception as exc:
            self._add(name, {"error": type(exc).__name__, "message": str(exc)[:2000]})
            raise
        self._add(name, {"value": value})
        return value

    def keep(self, kind: str, fn: Callable[[], Any], key: str = "") -> Any:
        """`call` for something that isn't awaited."""
        name = f"{kind}|{key}"
        if self.replaying:
            return self._take(kind, name)
        value = fn()
        self._add(name, {"value": value})
        return value

    @contextlib.contextmanager
    def at(self, step: str) -> Iterator[None]:
        """Let `probe` below record on this tape, for this step."""
        token = _active.set((self, step))
        try:
            yield
        finally:
            _active.reset(token)


_active: contextvars.ContextVar[tuple[Tape, str] | None] = contextvars.ContextVar("run_tape", default=None)


async def probe(kind: str, key: str, fn: Callable[[], Any]) -> Any:
    """Look at something outside (the screen, a page) from deep inside a check,
    through the tape if a run is being recorded or replayed."""
    active = _active.get()
    if active is None:
        value = fn()
        return await value if inspect.isawaitable(value) else value
    tape, step = active
    return await tape.call(kind, fn, f"{step}:{key}")


def _error(entry: dict) -> Exception:
    from app.services.git_workspace import GitError
    from app.services.ollama_client import OllamaError

    kinds: dict[str, type[Exception]] = {"OllamaError": OllamaError, "GitError": GitError}
    return kinds.get(entry["error"], RuntimeError)(entry.get("message", ""))


class TapeClient:
    """An OllamaClient whose replies go through a tape."""

    def __init__(self, client: Any, tape: Tape, who: str):
        self._client, self._tape, self._who = client, tape, who

    async def _ask(self, fn: Callable[[], Any]) -> Any:
        from app.services.ollama_client import OllamaError
        try:
            return await self._tape.call("model", fn, self._who)
        except ReplayMiss as exc:
            raise OllamaError("The recording ends here.") from exc

    async def chat(self, *args: Any, **kwargs: Any) -> Any:
        return await self._ask(lambda: self._client.chat(*args, **kwargs))

    async def chat_tools(self, *args: Any, **kwargs: Any) -> Any:
        return await self._ask(lambda: self._client.chat_tools(*args, **kwargs))

    async def capabilities(self, model: str) -> Any:
        return await self._client.capabilities(model)


# ---- what a run did, from its events --------------------------------------------

def outcomes(events: list[dict]) -> dict[str, Any]:
    """The decisions in a run, for comparing two of them."""
    steps: dict[str, dict] = {}
    final = error = None
    for ev in events:
        kind, at = ev.get("type"), steps.get(str(ev.get("id")))
        if kind == "tool_call":
            steps[str(ev["id"])] = {"tool": ev["tool"], "args": ev.get("args") or {}, "risk": ev.get("risk"), "asked": False,
                                    "outcome": "ran", "why": None, "helper": bool(ev.get("subagent_of")), "result": None}
        elif kind == "tool_pending" and at:
            at.update(asked=True, why=ev.get("why"))
        elif kind == "tool_denied" and at:
            at.update(outcome="refused" if ev.get("why") else "denied", why=ev.get("why") or at["why"])
        elif kind == "tool_result" and at:
            at["result"] = str(ev.get("result") or "")[:2000]
        elif kind == "plan_pending":
            steps[str(ev["id"])] = {"tool": "plan", "args": {"plan": ev.get("plan")}, "risk": None, "asked": True, "outcome": "ran",
                                    "why": None, "helper": False, "result": None}
        elif kind == "plan_rejected" and at:
            at["outcome"] = "denied"
        elif kind == "error":
            error = ev.get("message")
        elif kind == "done":
            final = ev.get("full_text")
    return {"steps": list(steps.values()), "final": final, "error": error}


def comparable(rec: dict, now: dict, ended: bool) -> tuple[dict, dict]:
    """A run that was stopped halfway, or was too long to record whole, is
    compared as far as the recording goes."""
    then = {**rec["expected"], "steps": list(rec["expected"]["steps"])}
    now = {**now, "steps": list(now["steps"])}
    stopped = then["final"] is None and then["error"] is None
    if stopped:
        while then["steps"] and then["steps"][-1]["outcome"] == "ran" and then["steps"][-1]["result"] is None:
            then["steps"].pop()
    elif not (rec.get("truncated") and ended):
        return then, now
    n = len(then["steps"]) if stopped and not rec.get("truncated") else min(len(then["steps"]), max(0, len(now["steps"]) - 1))
    if ended or stopped:
        now.update(final=then["final"], error=then["error"])
    then["steps"], now["steps"] = then["steps"][:n], now["steps"][:n]
    return then, now


_COMPARED = ("tool", "args", "asked", "outcome", "helper", "result")


def compare(then: dict, now: dict) -> dict[str, Any]:
    """Line the steps of a run up with its replay and say what changed."""
    rows = []
    for i in range(max(len(then["steps"]), len(now["steps"]))):
        a = then["steps"][i] if i < len(then["steps"]) else None
        b = now["steps"][i] if i < len(now["steps"]) else None
        changed = [k for k in _COMPARED if a and b and a[k] != b[k]] if a and b else ["missing"]
        rows.append({"then": a, "now": b, "same": not changed, "changed": changed})
    end_same = then["final"] == now["final"] and then["error"] == now["error"]
    return {"same": end_same and all(r["same"] for r in rows), "steps": rows,
            "end": {"then": then["final"] or then["error"], "now": now["final"] or now["error"], "same": end_same}}


# ---- storage --------------------------------------------------------------------

def save(tape: Tape, conversation_id: str, events: list[dict]) -> None:
    if not tape.run_id or tape.replaying:
        return
    data = {"format": "zenith-run", "version": VERSION, "run_id": tape.run_id, "created_at": time.time(), **tape.about,
            "truncated": tape.truncated, "entries": tape.entries, "expected": outcomes(events)}
    with _conn() as conn:
        conn.execute("INSERT OR REPLACE INTO agent_recordings (run_id, conversation_id, created_at, data) VALUES (?, ?, ?, ?)",
                     (tape.run_id, conversation_id, data["created_at"], zlib.compress(json.dumps(data).encode(), 6)))


def load(run_id: str) -> dict | None:
    with _conn() as conn:
        r = conn.execute("SELECT data, conversation_id FROM agent_recordings WHERE run_id = ?", (run_id,)).fetchone()
    return {**json.loads(zlib.decompress(r["data"])), "conversation_id": r["conversation_id"]} if r else None


def prune(keep_days: int = 30) -> int:
    with _conn() as conn:
        return conn.execute(
            "DELETE FROM agent_recordings WHERE created_at < ? OR run_id NOT IN"
            " (SELECT run_id FROM agent_recordings ORDER BY created_at DESC LIMIT ?)",
            (time.time() - keep_days * 86400, KEEP_RUNS)).rowcount
