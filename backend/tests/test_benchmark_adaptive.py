"""The in-app benchmark and the agent adapting to the model driving it."""
from __future__ import annotations

import json

import pytest

from app.core.config import settings
from app.services import agent_service as ag
from app.services import benchmark_service as b


@pytest.mark.parametrize("raw,want", [
    ('{"tool": "bash", "args": {"command": "ls"}}', {"tool": "bash", "args": {"command": "ls"}}),
    ('Sure!\n```json\n{"tool": "bash", "args": {"command": "ls"}}\n```', {"tool": "bash", "args": {"command": "ls"}}),
    ('<think>{"tool": "x"}</think>{"final": "hi"}', {"final": "hi"}),
    # two calls at once: the first one runs (this used to parse as nothing)
    ('{"tool": "a", "args": {}}\n{"tool": "b", "args": {}}', {"tool": "a", "args": {}}),
    ('{"name": "read_file", "arguments": {"path": "a"}}', {"tool": "read_file", "args": {"path": "a"}}),
    ('{"function": {"name": "read_file", "arguments": "{\\"path\\": \\"a\\"}"}}', {"tool": "read_file", "args": {"path": "a"}}),
    ('{"tool": "read_file", "path": "a"}', {"tool": "read_file", "args": {"path": "a"}}),
    ('{"final": "line one\nline two"}', {"final": "line one\nline two"}),
    ("just text", None),
])
def test_parse_step_accepts_what_models_really_send(raw, want):
    assert ag._parse_step(raw) == want


async def test_broken_call_gets_one_retry(fake_ollama):
    from app.services.ollama_client import OllamaClient

    fake_ollama.queue('{"tool": "bash", "args": {"command": "ls"', '{"tool": "bash", "args": {"command": "ls"}}')
    step, _ = await ag._next_step(OllamaClient(), "llama3.2:3b", [{"role": "user", "content": "go"}], {}, None)
    assert step == {"tool": "bash", "args": {"command": "ls"}}
    fake_ollama.queue("Plain prose is an answer, not a broken call.")
    step, raw = await ag._next_step(OllamaClient(), "llama3.2:3b", [{"role": "user", "content": "go"}], {}, None)
    assert step is None and raw.startswith("Plain")


def test_small_local_models_get_a_short_tool_list(temp_data_dir):
    small, big = ag._active_tools("qwen2.5:1.5b"), ag._active_tools("qwen2.5-coder:14b")
    assert len(small) < 16 < len(big) and {"edit_file", "bash", "read_file"} <= set(small)
    assert set(ag._active_tools("gpt-oss:120b-cloud")) == set(big)
    assert "Example." in ag._build_system_prompt([], "qwen2.5:1.5b")
    assert "Example." not in ag._build_system_prompt([], "qwen2.5-coder:14b")
    settings.update({"agent_adapt_to_model": False})
    assert len(ag._active_tools("qwen2.5:1.5b")) == len(big)
    settings.update({"agent_adapt_to_model": True})


async def test_protocol_follows_measurement_then_defaults(temp_data_dir):
    class C:
        async def capabilities(self, model):
            return frozenset({"tools"}) if model != "plain:7b" else frozenset()

    async def proto(m):
        return await ag.tool_protocol(C(), m)

    assert await proto("qwen2.5:7b") == "json" and await proto("glm-5.3:cloud") == "native" and await proto("plain:7b") == "json"
    b._save("qwen2.5:7b", {"protocol": "native"})
    assert await proto("qwen2.5:7b") == "native"
    settings.update({"agent_tool_protocol": "json"})
    assert await proto("glm-5.3:cloud") == "json"
    settings.update({"agent_tool_protocol": "auto"})


def _res(gen, code, tps, ttft):
    return {"areas": {"general": {"passed": gen, "total": 4}, "code": {"passed": code, "total": 5}}, "tps": tps, "ttft_ms": ttft}


def test_recommend_scores_first_speed_breaks_ties(temp_data_dir):
    rec = b.recommend({"slow-good:9b": _res(4, 5, 10, 3000), "fast-close:4b": _res(4, 4, 60, 400), "fast-bad:1b": _res(1, 0, 200, 100)})
    assert rec["code"]["model"] == "fast-close:4b"        # one task apart is a tie, speed decides
    assert rec["small_fast"]["model"] == "fast-close:4b"  # the 1B is quicker but fails too much
    assert "reasoning" not in rec
    assert b.recommend({"useless:1b": _res(1, 1, 99, 9)}) == {}
    settings.update({"routing_policy": "local_only"})
    assert b.recommend({"big:cloud": _res(4, 5, 10, 100)}) == {}
    settings.update({"routing_policy": ""})


def test_checks_accept_right_and_reject_wrong():
    by = {t.name: t for t in b.TASKS}
    assert by["time"].check("From 14:50 to 17:15 is\n**145**") and not by["time"].check("155")
    assert by["ordering"].check("Raj.") and not by["ordering"].check("Tom")
    assert by["extracts JSON"].check('```json\n{"name": "Ada Lovelace", "year": 1843}\n```') and not by["extracts JSON"].check("{}")
    assert by["keeps to a format"].check("apple\npear\nfig") and not by["keeps to a format"].check("Here you go:\napple\npear\nfig")


async def test_model_code_only_runs_in_the_sandbox(temp_data_dir, monkeypatch):
    from app.services import sandbox

    task = next(t for t in b.TASKS if t.name == "writes a function")
    good = "```python\ndef dedupe(items):\n    return list(dict.fromkeys(items))\n```"
    real = sandbox.bwrap_path()
    monkeypatch.setattr(sandbox, "bwrap_path", lambda: None)
    assert await b._run_code(task, good) is None  # skipped, never run unsandboxed
    if real:
        monkeypatch.setattr(sandbox, "bwrap_path", lambda: real)
        if await b._run_code(task, good) is not True:
            pytest.skip("bubblewrap can't start here")
        assert await b._run_code(task, "def dedupe(items):\n    return items") is False
        assert "--share-net" not in sandbox.isolated_argv("true", temp_data_dir)


def test_run_saves_and_apply_pins(fake_ollama, client):
    answers = {"exactly one word": "ready", "only JSON": '{"name": "Ada Lovelace", "year": 1843}', "three fruits": "a\nb\nc", "Lyon": "Lyon"}

    def reply(model, messages, fmt):
        text = messages[-1]["content"]
        if "notes/todo.md" in text:
            return json.dumps({"tool": "read_file", "args": {"path": "notes/todo.md"}})
        return next((v for k, v in answers.items() if k in text), "no idea")

    fake_ollama.responder = reply
    r = client.post("/api/routing/benchmarks/run", json={"models": ["llama3.2:3b"]})
    events = [json.loads(x[6:]) for x in r.text.split("\n\n") if x.startswith("data: ")]
    assert events[0]["type"] == "start" and events[-1]["type"] == "done"
    saved = client.get("/api/routing/benchmarks").json()
    res = saved["results"]["llama3.2:3b"]
    assert res["areas"]["general"] == {"passed": 4, "total": 4} and res["areas"]["tools"]["passed"] == 1
    assert saved["recommend"]["general"]["model"] == "llama3.2:3b"
    assert client.post("/api/routing/benchmarks/apply", json={"roles": ["general", "code"]}).json()["applied"] == {"general": "llama3.2:3b"}
    assert settings.get("model_overrides")["general"] == "llama3.2:3b"
    settings.update({"model_overrides": {}})
    assert client.delete("/api/routing/benchmarks/llama3.2:3b").json()["deleted"] is True


def test_newer_openai_parameters_are_adapted():
    from app.services.providers import _adapt_body

    body = {"max_tokens": 5, "temperature": 0}
    assert _adapt_body(body, "Unsupported parameter: 'max_tokens'. Use 'max_completion_tokens' instead.") and body["max_completion_tokens"] == 5
    assert _adapt_body(body, "'temperature' does not support 0") and "temperature" not in body
    assert not _adapt_body(body, "model not found")
