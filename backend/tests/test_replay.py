"""A recorded agent run plays back the same, without a model and without
running anything; changed rules show up as differences."""
from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path

import pytest

from app import replay
from app.core.config import settings
from app.db import storage
from app.services import agent_service, run_tape, tool_policy

BIG = "qwen2.5-coder:7b"


@pytest.fixture
def chat(fake_ollama, tmp_path):
    settings.update({"agent_enabled": True, "agent_mode": "full", "agent_diagnostics": False})
    c = storage.create_conversation("t")
    work = tmp_path / "work"
    work.mkdir()
    storage.set_conversation_workdir(c["id"], str(work))
    return c["id"], work


async def _run(cid, approve=None, **kw) -> tuple[str, list[dict]]:
    events = []
    async for ev in agent_service.run_agent_turn(cid, "do the thing", [], model_override=BIG, **kw):
        events.append(ev)
        if ev["type"] in ("tool_pending", "plan_pending") and approve is not None:
            asyncio.get_running_loop().call_soon(agent_service.approve_tool_call, ev["id"], approve)
    return storage.get_messages(cid)[-1]["id"], events


async def test_plays_back_the_same_and_touches_nothing(chat, fake_ollama):
    cid, work = chat
    fake_ollama.tool("bash", command="echo one >> log.txt; cat log.txt").tool("write_file", path="a.txt", content="x" * 5000)
    fake_ollama.tool("read_file", path="a.txt").tool("nonsense").tool("bash", command="echo one >> log.txt; cat log.txt").final("All done.")
    run_id, _ = await _run(cid)
    before = {p.name: p.read_text() for p in work.iterdir()}
    rec = run_tape.load(run_id)
    assert rec["user_text"] == "do the thing" and rec["mode"] == "full"
    calls = len(fake_ollama.calls)

    r = await asyncio.to_thread(replay.replay_run, rec)
    assert r["same"], r
    assert [s["now"]["tool"] for s in r["steps"]] == ["bash", "write_file", "read_file", "bash"]
    assert "one\none" in r["steps"][3]["now"]["result"]  # the second result, not the first again
    assert {p.name: p.read_text() for p in work.iterdir()} == before
    assert len(fake_ollama.calls) == calls and len(storage.list_conversations()) == 1


async def test_shows_what_other_rules_would_have_done(chat, fake_ollama):
    cid, _ = chat
    fake_ollama.tool("bash", command="rm -f x").tool("read_file", path="a.txt").final("ok")
    run_id, _ = await _run(cid)
    rec = run_tape.load(run_id)
    r = await asyncio.to_thread(replay.replay_run, rec, mode="semi")
    assert not r["same"] and r["first_change"] == 0
    assert (r["steps"][0]["then"]["asked"], r["steps"][0]["now"]["asked"]) == (False, True)
    assert r["steps"][1]["same"]
    limits = tool_policy.clean({"commands": ["ls"]})
    r = await asyncio.to_thread(replay.replay_run, rec, current=True, settings=settings.all(), policy=limits)
    assert r["steps"][0]["now"]["outcome"] == "refused" and "isn't one of the commands" in r["steps"][0]["now"]["why"]


async def test_your_answers_are_replayed(chat, fake_ollama):
    cid, work = chat
    fake_ollama.tool("write_file", path="a.txt", content="x").final("Fine, I won't.")
    run_id, _ = await _run(cid, approve=False, mode_override="manual")
    rec = run_tape.load(run_id)
    assert rec["expected"]["steps"][0]["outcome"] == "denied"
    assert (await asyncio.to_thread(replay.replay_run, rec))["same"]
    assert not (work / "a.txt").exists()


async def test_plans_and_helpers(chat, fake_ollama):
    cid, _ = chat
    fake_ollama.queue({"plan": ["look", "write"]}).tool("spawn_subagent", task="look around").tool("list_dir", path=".")
    fake_ollama.final("nothing there").tool("write_file", path="b.txt", content="y").final("done")
    run_id, _ = await _run(cid, approve=True, mode_override="plan")
    rec = run_tape.load(run_id)
    assert [(s["tool"], s["helper"]) for s in rec["expected"]["steps"]] == [
        ("plan", False), ("spawn_subagent", False), ("list_dir", True), ("write_file", False)]
    r = await asyncio.to_thread(replay.replay_run, rec)
    assert r["same"], r


async def test_a_model_failure_is_part_of_the_run(chat, fake_ollama):
    from app.services.ollama_client import OllamaError
    cid, _ = chat
    fake_ollama.tool("list_dir", path=".").queue(OllamaError("model crashed"))
    run_id, events = await _run(cid)
    assert events[-1]["type"] == "error"
    rec = run_tape.load(run_id)
    assert rec["expected"]["error"] == "model crashed"
    assert (await asyncio.to_thread(replay.replay_run, rec))["same"]


async def test_a_stopped_run_compares_as_far_as_it_got(chat, fake_ollama):
    cid, _ = chat
    fake_ollama.tool("list_dir", path=".").tool("bash", command="echo hi").final("never reached")
    gen = agent_service.run_agent_turn(cid, "go", [], model_override=BIG)
    async for ev in gen:
        if ev["type"] == "tool_result":
            break
    await gen.aclose()
    rec = run_tape.load(storage.get_messages(cid)[-1]["id"])
    assert len(rec["expected"]["steps"]) == 1
    assert (await asyncio.to_thread(replay.replay_run, rec))["same"]


async def test_a_run_too_long_to_record_keeps_its_beginning(chat, fake_ollama, monkeypatch):
    monkeypatch.setattr(run_tape, "MAX_BYTES", 3000)
    cid, work = chat
    for i in range(6):
        fake_ollama.tool("bash", command=f"printf '%0800d' {i}")
    fake_ollama.final("done")
    run_id, _ = await _run(cid)
    rec = run_tape.load(run_id)
    assert rec["truncated"]
    r = await asyncio.to_thread(replay.replay_run, rec)
    assert r["same"] and r["truncated"] and 0 < len(r["steps"]) < 6


async def test_screen_checks_come_from_the_recording(chat, fake_ollama, monkeypatch):
    from app.services import desktop_control as dc
    monkeypatch.setattr(dc, "enabled", lambda: True)
    monkeypatch.setattr(dc, "target_label", lambda cid, t: {"4": "Send"}.get(str(t), "Next"))

    async def focused():
        return "Mail", "New message"

    async def act(tool, args, cid, max_chars):
        return "Clicked."

    monkeypatch.setattr(dc, "focused", focused)
    monkeypatch.setattr(agent_service, "_run_desktop", act)
    settings.update({"desktop_control_enabled": True})
    cid, _ = chat
    fake_ollama.tool("desktop_click", target=3).tool("desktop_click", target=4).final("sent")
    run_id, _ = await _run(cid, approve=True, mode_override="auto")
    rec = run_tape.load(run_id)
    assert [s["asked"] for s in rec["expected"]["steps"]] == [False, True]
    r = await asyncio.to_thread(replay.replay_run, rec)
    assert r["same"] and "Send" in r["steps"][1]["now"]["why"], r
    # Recorded without the check, a stricter mode can't know, so it says it would ask.
    fake_ollama.tool("desktop_keys", keys="enter").final("ok")
    run_id, _ = await _run(cid, mode_override="full")
    r = await asyncio.to_thread(replay.replay_run, run_tape.load(run_id), mode="auto")
    assert r["steps"][0]["now"]["asked"] and "recording doesn't say" in r["steps"][0]["now"]["why"]


async def test_over_the_api_and_the_command_line(chat, fake_ollama, tmp_path):
    from fastapi.testclient import TestClient

    from app.main import app
    cid, _ = chat
    fake_ollama.tool("bash", command="echo hi").final("ok")
    run_id, _ = await _run(cid)

    def use() -> None:
        with TestClient(app) as c:
            assert c.get(f"/api/agent/runs/{run_id}/review").json()["replayable"] is True
            assert c.post(f"/api/agent/runs/{run_id}/replay", json={}).json()["same"] is True
            assert c.post(f"/api/agent/runs/{run_id}/replay", json={"mode": "manual"}).json()["same"] is False
            assert c.post("/api/agent/runs/nope/replay", json={}).status_code == 404
            f = tmp_path / "run.json"
            f.write_bytes(c.get(f"/api/agent/runs/{run_id}/recording").content)
            for extra, code in (([], 0), (["--mode", "manual"], 1)):
                p = subprocess.run([sys.executable, "-m", "app.replay", str(f), *extra], capture_output=True, text=True, timeout=90)
                assert p.returncode == code, p.stdout + p.stderr
            assert "step 1" in p.stdout and "asked" in p.stdout

    await asyncio.to_thread(use)


async def test_recording_can_be_off_and_expires(chat, fake_ollama):
    cid, _ = chat
    settings.update({"agent_record_runs": False})
    fake_ollama.tool("list_dir", path=".").final("ok")
    run_id, _ = await _run(cid)
    assert run_tape.load(run_id) is None
    settings.update({"agent_record_runs": True})
    fake_ollama.tool("list_dir", path=".").final("ok")
    run_id, _ = await _run(cid)
    with storage._conn() as conn:
        conn.execute("UPDATE agent_recordings SET created_at = 1")
    assert run_tape.prune(30) == 1 and run_tape.load(run_id) is None


@pytest.mark.parametrize("bad", [None, [], {"format": "x"}, {"format": "zenith-run", "version": 1},
                                 {"format": "zenith-run", "version": 9, "entries": {}, "expected": {}, "model": "m"}])
def test_files_that_arent_recordings(bad):
    with pytest.raises(ValueError):
        replay.replay_run(bad)


async def test_a_replay_never_calls_the_real_thing():
    tape = run_tape.Tape({})

    def boom():
        raise AssertionError("called for real")

    for kind in ("tool", "approval", "commit", "auto_check", "mcp_tools"):
        await tape.call(kind, boom, "x")
    assert tape.keep("preview", boom, "x") == [None, None, None]
    with pytest.raises(run_tape.ReplayMiss):
        await tape.call("model", boom, "main")



@pytest.mark.parametrize("path", sorted((Path(__file__).parent / "data" / "recordings").glob("*.json")), ids=lambda p: p.stem)
def test_kept_recordings_still_go_the_same_way(path):
    """Runs kept as regression tests. To add one: Download recording in a run's
    review, check there's nothing private in it, and put it in that folder."""
    r = replay.replay_run(json.loads(path.read_text()))
    assert r["same"], [s for s in r["steps"] if not s["same"]] or r
