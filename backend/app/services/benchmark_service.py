"""Benchmark your own models on this machine and use the result.

A few short tasks per area (everyday instructions, reading and writing
code, reasoning, calling tools), each checked by a rule rather than by
another model, plus speed. About twenty short requests per model: seconds
on an API, a few minutes for a slow local model.

Results are kept per model and drive two things:
  * recommend(): the best model for each routing role, for you to apply;
  * best_protocol(): whether a model calls tools better natively or with
    Zenith's JSON protocol, used by the agent automatically.

Tool calls are only inspected, never run. Code a model writes is run only
inside bubblewrap (no network, throwaway folder); without it those tasks
are skipped. These are smoke tests, not a leaderboard: scores a task or
two apart are a tie, and speed breaks ties.
"""
from __future__ import annotations

import asyncio
import json
import re
import tempfile
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core.config import data_dir, settings
from app.core.logging import get_logger

log = get_logger(__name__)

MAX_MODELS = 6
CALL_TIMEOUT = 90.0
AREAS = {"general": "Everyday", "code": "Code", "reasoning": "Reasoning", "tools": "Tools"}
_lock = asyncio.Lock()


@dataclass
class Task:
    area: str
    name: str
    prompt: str
    check: Callable[[str], bool]
    code: bool = False  # the reply is Python to run against `prompt`'s tests


def _clean(reply: str) -> str:
    return re.sub(r"<think>.*?</think>", "", reply or "", flags=re.S | re.I).strip()


def _word(expected: str) -> Callable[[str], bool]:
    return lambda r: re.sub(r"[\W_]+", " ", _clean(r)).strip().lower() == expected


def _number(expected: float) -> Callable[[str], bool]:
    def check(r: str) -> bool:
        nums = re.findall(r"-?\d+(?:\.\d+)?", _clean(r).replace(",", ""))
        return bool(nums) and float(nums[-1]) == expected
    return check


def _json_fields(**want: Any) -> Callable[[str], bool]:
    def check(r: str) -> bool:
        m = re.search(r"\{.*\}", _clean(r), re.S)
        try:
            got = json.loads(m.group(0)) if m else {}
        except json.JSONDecodeError:
            return False
        return all(str(got.get(k, "")).strip().lower() == str(v).lower() for k, v in want.items())
    return check


def _three_lines(r: str) -> bool:
    lines = [x for x in _clean(r).splitlines() if x.strip()]
    return len(lines) == 3 and all(len(x) < 40 for x in lines)


TASKS: list[Task] = [
    Task("general", "follows an exact instruction", "Reply with exactly one word: ready", _word("ready")),
    Task("general", "extracts JSON", 'Reply with only JSON like {"name": "...", "year": 0} for this text: '
         "Ada Lovelace published her notes in 1843.", _json_fields(name="ada lovelace", year=1843)),
    Task("general", "keeps to a format", "List three fruits, one per line, with nothing before or after the list.", _three_lines),
    Task("general", "reads carefully", "The meeting was planned for Paris on Monday, then moved to Lyon on Thursday. "
         "In which city is it now? Reply with the city only.", _word("lyon")),
    Task("reasoning", "arithmetic", "Pens cost 2 euros for 3. How many euros do 12 pens cost? End your reply with just the number.", _number(8)),
    Task("reasoning", "ordering", "Tom is older than Ana. Ana is older than Raj. Who is the youngest? Reply with the name only.", _word("raj")),
    Task("reasoning", "time", "A train leaves at 14:50 and arrives at 17:15 the same day. How many minutes is the trip? "
         "End your reply with just the number.", _number(145)),
    Task("reasoning", "wording trap", "A farmer has 17 sheep. All but 9 run away. How many sheep are left? "
         "End your reply with just the number.", _number(9)),
    Task("code", "predicts output", "What does this Python print? End your reply with just the number.\n\n"
         "print(sum(i for i in range(10) if i % 3 == 0))", _number(18)),
    Task("code", "understands references", "What does this Python print? End your reply with just the number.\n\n"
         "a = [1, 2, 3]\nb = a\nb.append(4)\nprint(len(a))", _number(4)),
    Task("code", "finds a bug", "Which line has the bug? End your reply with just the line number.\n\n1 def mean(xs):\n2     total = 0\n"
         "3     for x in xs:\n4         total = x\n5     return total / len(xs)", _number(4)),
    Task("code", "writes a function", "Write a Python function dedupe(items) that returns a list without duplicates, keeping the "
         "first occurrence of each. Reply with only the code.",
         lambda out: out == "ok", code=True),
    Task("code", "handles details", "Write a Python function minutes(text) that turns strings like '1h30m', '45m' or '2h' into an int "
         "number of minutes. Reply with only the code.", lambda out: out == "ok", code=True),
]
_CODE_TESTS = {
    "writes a function": "assert dedupe([3, 1, 3, 2, 1]) == [3, 1, 2]\nassert dedupe([]) == []",
    "handles details": "assert minutes('1h30m') == 90\nassert minutes('45m') == 45\nassert minutes('2h') == 120",
}

# (name, request, tool it must pick, check on the arguments)
_TOOL_TASKS: list[tuple[str, str, str, Callable[[dict], bool]]] = [
    ("reads a file", "What's in notes/todo.md?", "read_file", lambda a: str(a.get("path", "")).endswith("notes/todo.md")),
    ("runs a command", "Run the command `python --version` and tell me the result.", "bash",
     lambda a: "python --version" in str(a.get("command", ""))),
    ("edits precisely", "In config.ini, change the exact text `port = 8000` to `port = 9090`. You've already read the file; edit it now.",
     "edit_file", lambda a: "8000" in str(a.get("old_string", "")) and "9090" in str(a.get("new_string", ""))
     and str(a.get("path", "")).endswith("config.ini")),
    ("finds files", "Find every file whose name ends in .tsx in this project.", "glob", lambda a: "*.tsx" in str(a.get("pattern", ""))),
]


# ---- storage --------------------------------------------------------------------

def _path() -> Path:
    return data_dir() / "benchmarks.json"


def load() -> dict[str, dict]:
    try:
        data = json.loads(_path().read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(model: str, result: dict) -> None:
    all_ = load()
    all_[model] = result
    _path().write_text(json.dumps(all_, indent=2))


def forget(model: str) -> bool:
    all_ = load()
    if all_.pop(model, None) is None:
        return False
    _path().write_text(json.dumps(all_, indent=2))
    return True


# ---- using the results --------------------------------------------------------------

def best_protocol(model: str) -> str | None:
    """"native" or "json" if this model was benchmarked, else None."""
    p = (load().get(model) or {}).get("protocol")
    return p if p in ("native", "json") else None


def recommend(results: dict[str, dict] | None = None) -> dict[str, dict]:
    """{role: {model, why}} — best score per role; within one task of the
    best, the faster model wins. A role nobody handles gets no pick."""
    from app.services import model_health
    from app.services.router import manual_allowed

    results = load() if results is None else results
    usable = {m: r for m, r in results.items() if manual_allowed(m) and not model_health.is_unavailable(m)}
    out: dict[str, dict] = {}
    for role, area in (("general", "general"), ("code", "code"), ("reasoning", "reasoning"), ("small_fast", "general")):
        rows = []
        for m, r in usable.items():
            a = (r.get("areas") or {}).get(area) or {}
            if a.get("total"):
                rows.append({"model": m, "rate": a["passed"] / a["total"], "passed": a["passed"], "total": a["total"],
                             "tps": r.get("tps") or 0.0, "ttft": r.get("ttft_ms") or 10**6})
        top = max((x["rate"] for x in rows), default=0.0)
        if top < 0.5:
            continue
        # Quick replies trade some accuracy for speed; elsewhere only a
        # one-task gap counts as a tie.
        floor = max(0.5, top - 0.5) if role == "small_fast" else max(0.5, top - 1 / min(x["total"] for x in rows))
        close = [x for x in rows if x["rate"] >= floor - 1e-9]
        score = f"{{passed}}/{{total}} {AREAS[area].lower()} tasks"
        if role == "small_fast":
            best = min(close, key=lambda x: (x["ttft"], -x["rate"]))
            why = f"first word in {best['ttft'] / 1000:.1f}s, " + score.format(**best)
        else:
            best = max(close, key=lambda x: (x["tps"], x["rate"]))
            why = score.format(**best) + (f", {best['tps']:.0f} tokens/s" if best["tps"] else "")
        out[role] = {"model": best["model"], "why": why}
    return out


def apply(roles: list[str]) -> dict[str, str]:
    """Pin the recommended model for the chosen roles. Undo by setting the
    role back to Auto-detect."""
    rec = recommend()
    overrides = dict(settings.get("model_overrides") or {})
    done = {}
    for role in roles:
        if role in rec:
            overrides[role] = done[role] = rec[role]["model"]
    if done:
        settings.update({"model_overrides": overrides})
    return done


# ---- running -------------------------------------------------------------------------

def _extract_code(reply: str) -> str:
    text = _clean(reply)
    m = re.search(r"```(?:python|py)?\s*\n(.*?)```", text, re.S)
    return m.group(1) if m else text


async def _run_code(task: Task, reply: str) -> bool | None:
    """Run the model's function against our tests inside bubblewrap. None
    when there's no sandbox to do it in."""
    from app.services import sandbox

    if not sandbox.bwrap_path():
        return None
    with tempfile.TemporaryDirectory(prefix="zenith-bench-") as d:
        Path(d, "t.py").write_text(_extract_code(reply) + "\n\n" + _CODE_TESTS[task.name] + "\nprint('ok')\n")
        try:
            argv = sandbox.isolated_argv("timeout 8 python3 -I t.py", Path(d))
            proc = await asyncio.create_subprocess_exec(*argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            out, _ = await asyncio.wait_for(proc.communicate(), 12)
        except (TimeoutError, OSError, sandbox.SandboxError):
            return False
    return out.decode(errors="ignore").strip().endswith("ok")


async def _speed(client: Any, model: str) -> dict[str, float | None]:
    from app.services.ollama_client import ThinkingDelta

    t0, first, chars = time.perf_counter(), None, 0
    async for piece in client.chat_stream(model, [{"role": "user", "content": "Explain in about 80 words why the sky is blue."}],
                                          options={"num_predict": 400}):
        if isinstance(piece, ThinkingDelta):
            continue
        first = first or time.perf_counter()
        chars += len(piece)
    end = time.perf_counter()
    if first is None:
        return {"ttft_ms": None, "tps": None}
    return {"ttft_ms": round((first - t0) * 1000), "tps": round(chars / 4 / max(end - first, 0.05), 1)}


async def _tool_score(client: Any, model: str, native: bool) -> tuple[int, list[dict]]:
    from app.services import agent_service as ag

    names = [n for n in ag._active_tools(model) if not n.startswith("desktop_")]  # noqa: SLF001
    schema = ag._tool_step_schema(names)  # noqa: SLF001
    specs = ag._native_tool_specs(names, {}) if native else None  # noqa: SLF001
    system = ag._build_system_prompt([], model)  # noqa: SLF001
    details = []
    for name, ask, want, ok_args in _TOOL_TASKS:
        ok, got = False, ""
        try:
            step, raw = await asyncio.wait_for(ag._next_step(  # noqa: SLF001
                client, model, [{"role": "system", "content": system}, {"role": "user", "content": ask}], schema, specs), CALL_TIMEOUT)
            got = json.dumps(step)[:200] if step else (raw or "")[:200]
            ok = bool(step) and step.get("tool") == want and ok_args(step.get("args") or {})  # type: ignore[union-attr]
        except TimeoutError:
            got = "timed out"
        details.append({"area": "tools", "name": f"{name} ({'native' if native else 'json'})", "ok": ok, "got": got})
    return sum(bool(d["ok"]) for d in details), details


async def benchmark(model: str) -> AsyncIterator[dict]:
    """Events for one model: task {…}, then result {…} (also saved)."""
    from app.services.ollama_client import OllamaClient, OllamaError
    from app.services.router import is_cloud_model

    client = OllamaClient()
    areas: dict[str, dict[str, int]] = {}
    details: list[dict] = []

    def note(d: dict) -> dict:
        details.append(d)
        if d["ok"] is not None:
            a = areas.setdefault(d["area"], {"passed": 0, "total": 0})
            a["total"] += 1
            a["passed"] += bool(d["ok"])
        return {"type": "task", "model": model, **d}

    speed = await _speed(client, model)  # first, so a refused model fails fast; also loads local ones

    async def one(task: Task) -> dict:
        try:
            reply = await asyncio.wait_for(client.chat(model, [{"role": "user", "content": task.prompt}],
                                                       options={"num_predict": 1500, "temperature": 0}), CALL_TIMEOUT)
        except TimeoutError:
            return {"area": task.area, "name": task.name, "ok": False, "got": "timed out"}
        ok = await _run_code(task, reply) if task.code else task.check(reply)
        return {"area": task.area, "name": task.name, "ok": ok, "got": _clean(reply)[-200:]}

    width = 4 if is_cloud_model(model) else 1  # one at a time on this machine, a few at once on an API
    for i in range(0, len(TASKS), width):
        for d in await asyncio.gather(*(one(t) for t in TASKS[i:i + width])):
            yield note(d)

    scores: dict[str, int] = {}
    kept: dict[str, list[dict]] = {}
    modes = ["json", "native"] if "tools" in await client.capabilities(model) else ["json"]
    for mode in modes:
        try:
            scores[mode], kept[mode] = await _tool_score(client, model, mode == "native")
        except OllamaError as exc:
            log.info("benchmark.tools_failed", model=model, mode=mode, error=str(exc)[:200])
    protocol = None
    if scores:
        # A tie goes to the mode the model's kind defaults to.
        default = "native" if is_cloud_model(model) else "json"
        protocol = max(scores, key=lambda m: (scores[m], m == default))
        for d in kept[protocol]:
            yield note(d)
    result = {"areas": areas, **speed, "protocol": protocol, "tool_scores": scores, "details": details, "at": time.time(),
              "passed": sum(a["passed"] for a in areas.values()), "total": sum(a["total"] for a in areas.values())}
    _save(model, result)
    yield {"type": "result", "model": model, "result": result}


async def run(models: list[str]) -> AsyncIterator[dict]:
    """Benchmark models one after another. One failing never stops the rest."""
    from app.services.router import manual_allowed

    models = list(dict.fromkeys(m for m in models if m))[:MAX_MODELS]
    if not models:
        yield {"type": "error", "message": "Pick at least one model."}
        return
    if _lock.locked():
        yield {"type": "error", "message": "A benchmark is already running."}
        return
    async with _lock:
        yield {"type": "start", "models": models, "tasks": len(TASKS) + len(_TOOL_TASKS)}
        for m in models:
            if not manual_allowed(m):
                yield {"type": "model_error", "model": m, "error": "Remote models are off (Only this machine)."}
                continue
            yield {"type": "model_start", "model": m}
            try:
                async for ev in benchmark(m):
                    yield ev
            except Exception as exc:  # noqa: BLE001
                yield {"type": "model_error", "model": m, "error": str(exc)[:300] or type(exc).__name__}
        yield {"type": "done", "recommend": recommend()}
