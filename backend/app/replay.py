"""Play a recorded agent run back through the current code (see run_tape.py).

    python -m app.replay run.json [more.json …]            does each run still go the same way?
    python -m app.replay run.json --mode auto              and in another autonomy mode?

Files come from "Download recording" in a run's review, and hold what the agent
read and wrote, so look before sending one to anybody. The exit code is 1 when
a run goes differently, which makes a recording a regression test.

Every replay runs in a process of its own with an empty data folder and no
model to reach. The app starts them the same way (`replay_run`), including from
the packaged desktop build, where `--replay <folder>` is handled first thing in
run_frozen.py.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

TIMEOUT = 60


def child(folder: str) -> int:
    """In the replay process: read request.json, write result.json."""
    root = Path(folder)
    os.environ["ZENITH_DATA_DIR"] = str(root / "data")  # before anything reads the config
    os.environ.pop("CORTEX_DATA_DIR", None)
    os.environ["OLLAMA_HOST"] = "http://127.0.0.1:9"
    request = json.loads((root / "request.json").read_text())
    try:
        result = asyncio.run(_play(request))
    except Exception as exc:  # noqa: BLE001 — a crash in the loop is a finding, so report it
        result = {"crashed": f"{type(exc).__name__}: {exc}"}
    (root / "result.json").write_text(json.dumps(result))
    return 0


async def _play(request: dict) -> dict:
    from app.core import config
    config.refresh_paths()
    config.settings.reload()
    from app.db import storage
    from app.services import agent_service, desktop_control, mcp_service, run_tape

    storage.init_db()
    rec = request["recording"]
    config.settings.update({
        **request["settings"], "agent_enabled": True, "agent_repo_map": False, "agent_record_runs": False,
        "rag_enabled": False, "memory_enabled": False, "ollama_host": "http://127.0.0.1:9"})
    policies = request.get("mcp_policy") or {}
    mcp_service.policy_for = lambda tool: policies.get(tool, "ask")  # type: ignore[assignment]
    # Whether this machine could do it doesn't matter; whether the run could does.
    desktop_control.enabled = lambda: bool(config.settings.get("desktop_control_enabled"))  # type: ignore[assignment]
    project = None
    if request.get("policy"):
        project = storage.create_project("Replay", request.get("policy_root"))["id"]
        storage.update_project(project, {"tool_policy": request["policy"]})
    chat = storage.create_conversation("Replay", project)["id"]
    if rec.get("workdir"):
        storage.set_conversation_workdir(chat, rec["workdir"])
    tape = run_tape.Tape(rec["entries"])
    events: list[dict] = []
    async for ev in agent_service.run_agent_turn(
            chat, rec.get("user_text") or "", [], model_override=rec["model"], mode_override=request["mode"], tape=tape):
        if ev["type"] != "token":
            events.append(ev)
    return {"now": run_tape.outcomes(events), "ended": tape.ended, "missing": len(tape.missing)}


def _command(folder: str) -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, "--replay", folder]
    return [sys.executable, "-m", "app.replay", "--child", folder]


def check_recording(rec: Any) -> dict:
    """Raises ValueError when it isn't a recording this version can play."""
    if not isinstance(rec, dict) or rec.get("format") != "zenith-run" or not isinstance(rec.get("entries"), dict) \
            or not isinstance(rec.get("expected"), dict) or not rec.get("model"):
        raise ValueError("That isn't a recorded agent run.")
    if not isinstance(rec.get("version"), int) or rec["version"] > 1:
        raise ValueError("That run was recorded by a newer Zenith.")
    return rec


def replay_run(rec: dict, *, settings: dict | None = None, policy: dict | None = None, policy_root: str | None = None,
               mcp_policy: dict | None = None, mode: str | None = None, current: bool = False) -> dict:
    """Play `rec` back and compare. With `current`, the given settings, project
    limits and connected-tool permissions replace the recorded ones."""
    from app.services import run_tape

    check_recording(rec)
    request = {
        "recording": rec, "mode": mode or rec.get("mode") or "manual",
        "settings": {k: v for k, v in ((settings if current else rec.get("settings")) or {}).items() if k in run_tape.SETTINGS},
        "policy": policy if current else rec.get("policy"),
        "policy_root": policy_root if current else rec.get("policy_root"),
        "mcp_policy": mcp_policy if current else rec.get("mcp_policy"),
    }
    with tempfile.TemporaryDirectory(prefix="zenith-replay-") as folder:
        (Path(folder) / "request.json").write_text(json.dumps(request))
        try:
            proc = subprocess.run(_command(folder), cwd=None if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1],
                                  stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=TIMEOUT,
                                  env={k: v for k, v in os.environ.items() if k != "ZENITH_PARENT_PID"})
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(f"The replay didn't finish within {TIMEOUT} seconds.") from exc
        out = Path(folder) / "result.json"
        if not out.exists():
            raise RuntimeError("The replay couldn't start: " + ((proc.stderr or "").strip().splitlines() or ["no output"])[-1][:300])
        result = json.loads(out.read_text())
    if "crashed" in result:
        return {"same": False, "crashed": result["crashed"], "steps": [], "end": None, "mode": request["mode"]}
    report = run_tape.compare(*run_tape.comparable(rec, result["now"], result["ended"]))
    first = next((i for i, r in enumerate(report["steps"]) if not r["same"]), None)
    return {**report, "mode": request["mode"], "recorded_mode": rec.get("mode"), "ended_early": result["ended"],
            "truncated": bool(rec.get("truncated")), "first_change": first}


def _line(step: dict | None) -> str:
    if not step:
        return "no such step"
    return f"{step['tool']} {json.dumps(step['args'])[:80]} → {'asked, ' if step['asked'] else ''}{step['outcome']}" \
           + (f" ({step['why']})" if step.get("why") else "")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.replay", description=(__doc__ or "").split("\n")[0])
    ap.add_argument("files", nargs="*")
    ap.add_argument("--mode", choices=["manual", "semi", "auto", "full", "plan"])
    ap.add_argument("--child", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if args.child:
        return child(args.child)
    if not args.files:
        ap.error("name at least one recording")
    bad = 0
    for f in args.files:
        try:
            r = replay_run(json.loads(Path(f).read_text()), mode=args.mode)
        except (OSError, ValueError, RuntimeError) as exc:
            print(f"ERROR {f}: {exc}")
            bad += 1
            continue
        print(f"{'same     ' if r['same'] else 'DIFFERENT'} {f} ({len(r['steps'])} steps)")
        if r.get("crashed"):
            print(f"  crashed: {r['crashed']}")
        for i, s in enumerate(r["steps"], 1):
            if not s["same"]:
                print(f"  step {i}\n    then: {_line(s['then'])}\n    now:  {_line(s['now'])}")
        if r["end"] and not r["end"]["same"]:
            print(f"  ending\n    then: {str(r['end']['then'])[:200]}\n    now:  {str(r['end']['now'])[:200]}")
        bad += not r["same"]
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
