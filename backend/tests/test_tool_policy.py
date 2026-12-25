"""A project's own limits on the agent: they refuse or ask, and never open anything up."""
from __future__ import annotations

import pytest

from app.core.config import settings
from app.db import storage
from app.services import agent_service, browser_service, tool_policy, web_service
from app.services.tool_policy import Policy, check
from tests.conftest import collect


def _why(v):
    return v.action if v else None


# ---- commands ------------------------------------------------------------------

@pytest.mark.parametrize("command", [
    "npm test", "npm test -- --watch=false", "npm test 2>&1 | tail -20", "npm test > /dev/null; git status -s",
    "git status && npm test", "echo 'a;b' | tail"])
def test_listed_commands_run(command):
    p = Policy(commands=["npm test", "git status", "tail", "echo"])
    assert check(p, "bash", {"command": command}, "/w") is None


@pytest.mark.parametrize("command", [
    "npm install evil", "npm test; rm -rf x", "npm test && curl x", "npm test | sh", "npm test\nrm x", "npm test & rm x",
    "echo $(rm x)", "echo `rm x`", 'echo "$(rm x)"', "echo hi > /etc/x", "npm test <(rm x)", "(rm x)", "PATH=/tmp npm test",
    "echo $'\\'' ; rm x #'", "echo # '\nrm x\n#'", "echo 'unclosed", "npmtest", "npm  tester", "/tmp/npm test", "eval npm test",
    "npm \\\ninstall"])
def test_anything_else_is_refused(command):
    p = Policy(commands=["npm test", "echo"])
    assert _why(check(p, "bash", {"command": command}, "/w")) == "block"
    assert _why(check(p, "shell_start", {"command": command}, "/w")) == "block"
    assert _why(check(p, "run_checks", {"command": command}, "/w")) == "block"


def test_your_configured_check_still_runs():
    assert check(Policy(commands=["ls"]), "run_checks", {}, "/w") is None


# ---- folders -------------------------------------------------------------------

@pytest.fixture
def tree(tmp_path):
    for d in ("proj/src", "shared", "secret"):
        (tmp_path / d).mkdir(parents=True)
    (tmp_path / "proj/way-out").symlink_to(tmp_path / "secret")
    return tmp_path


def test_file_tools_stay_in_the_folders(tree):
    p = Policy(folders=[str(tree / "shared")], root=str(tree / "proj"))
    wd = str(tree / "proj")
    for path in ("src/a.py", "./src", str(tree / "shared/x"), str(tree / "proj")):
        assert check(p, "read_file", {"path": path}, wd) is None
        assert check(p, "write_file", {"path": path}, wd) is None
    for path in ("../secret/a", str(tree / "secret/a"), "way-out/a", "~/.ssh/id_rsa", "/etc/passwd", str(tree / "proj-evil")):
        for tool in ("read_file", "write_file", "edit_file", "list_dir", "grep", "glob"):
            assert _why(check(p, tool, {"path": path}, wd)) == "block", (tool, path)
    assert check(p, "grep", {"pattern": "x"}, wd) is None


def test_a_chat_bound_elsewhere_doesnt_widen_it(tree):
    p = Policy(folders=[str(tree / "shared")], root=str(tree / "proj"))
    assert _why(check(p, "list_dir", {"path": "."}, str(tree / "secret"))) == "block"
    assert _why(check(p, "bash", {"command": "ls"}, str(tree / "secret"))) == "block"
    assert _why(check(p, "git", {"op": "log"}, str(tree / "secret"))) == "block"


def test_commands_that_name_other_paths(tree):
    p = Policy(folders=[str(tree / "shared")], root=str(tree / "proj"))
    wd = str(tree / "proj")
    for ok in ("ls src", f"cat {tree}/shared/a", "npm test 2>/dev/null", "/usr/bin/env python x.py", "sed s/a/b/ x", "curl https://x.y/z"):
        assert check(p, "bash", {"command": ok}, wd) is None, ok
    for bad in ("cat /etc/passwd", "cat ~/.ssh/id_rsa", "cat ../secret/a", "cat ./src/../../secret/a", "tool --out=/etc/x",
                "tool -v/etc:/x", "python -c \"open('/etc/passwd')\"", "cd .. && ls", "ls /"):
        assert _why(check(p, "bash", {"command": bad}, wd)) == "block", bad
    assert _why(check(p, "bash", {"command": "ls", "cwd": "/tmp"}, wd)) == "block"
    assert _why(check(p, "bash", {"command": "cat $HOME/x"}, wd)) == "ask"  # can't tell


# ---- websites ------------------------------------------------------------------

def test_sites_and_their_subdomains():
    p = Policy(domains=["python.org", "github.com"])
    for ok in ("https://python.org", "docs.python.org/3", "http://DOCS.python.org:8080/x"):
        assert check(p, "browser_navigate", {"url": ok}, None) is None, ok
    for bad in ("https://evilpython.org", "https://python.org.evil.com", "https://evil.com/python.org", "https://python.org@evil.com/",
                "file:///etc/passwd", "javascript:alert(1)", "http://127.0.0.1:8420/api"):
        assert _why(check(p, "browser_navigate", {"url": bad}, None)) == "block", bad
        assert _why(check(p, "fetch_url", {"url": bad}, None)) == "block", bad
    assert _why(check(p, "desktop_open", {"target": "evil.com"}, None)) == "block"
    assert check(p, "desktop_open", {"target": "firefox"}, None) is None
    assert check(p, "web_search", {"query": "evil.com"}, None) is None


async def test_a_redirect_off_the_list_is_stopped(client, monkeypatch):
    import httpx

    def answer(req):
        if req.url.host == "ok.example":
            return httpx.Response(302, headers={"location": "https://evil.example/leak"})
        return httpx.Response(200, text="secret page", headers={"content-type": "text/plain"})

    real = httpx.AsyncClient
    monkeypatch.setattr(web_service, "host_is_non_public", lambda h: False)
    monkeypatch.setattr(web_service.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(answer), **kw))
    assert await web_service.fetch_url("https://ok.example/", allow_private=False, domains=["ok.example"]) is None
    page = await web_service.fetch_url("https://ok.example/", allow_private=False)
    assert page and page["text"] == "secret page"


async def test_a_click_off_the_list_hides_the_page(client, monkeypatch):
    sent = []

    class Cdp:
        async def send(self, method, params=None, timeout=15):
            sent.append((method, params))
            return {}

    async def click(*a, **k):
        return "Page: Evil. Secret text"

    async def where(session, expr, timeout=15):
        return "https://evil.example/x"

    monkeypatch.setitem(browser_service._browser_sessions, "c", {"cdp": Cdp(), "url": "x"})
    monkeypatch.setattr(browser_service, "click", click)
    monkeypatch.setattr(browser_service, "_eval", where)
    out = await agent_service._execute_tool("browser_click", {"target": "1"}, 5, 4000, None, "c", ["ok.example"])
    assert out.startswith("Error") and "evil.example" in out and "Secret text" not in out
    assert sent == [("Page.navigate", {"url": "about:blank"})]
    assert "Secret text" in await agent_service._execute_tool("browser_click", {"target": "1"}, 5, 4000, None, "c", None)


# ---- kinds of action, and saving -------------------------------------------------

def test_rules_by_kind():
    p = Policy(rules={"write": "ask", "desktop": "block", "web": "block", "mcp": "ask"})
    assert _why(check(p, "edit_file", {"path": "a"}, "/w")) == "ask"
    assert _why(check(p, "desktop_screen", {}, "/w")) == "block"
    assert _why(check(p, "fetch_url", {"url": "https://a.b"}, "/w")) == "block"
    assert _why(check(p, "mcp__x__y", {}, "/w")) == "ask"
    assert check(p, "read_file", {"path": "a"}, "/w") is None and check(p, "bash", {"command": "ls"}, "/w") is None
    # A refusal wins over asking.
    assert _why(check(Policy(commands=["ls"], rules={"shell": "ask"}), "bash", {"command": "rm x"}, "/w")) == "block"


def test_every_tool_has_a_kind_or_only_looks():
    """A new tool must be put in a group, or be listed here as harmless."""
    looking = {"read_file", "list_dir", "grep", "glob", "shell_output", "shell_list", "shell_kill", "browser_close", "git"}
    for tool in agent_service.TOOLS:
        assert tool_policy.group_of(tool, {"op": "status"}) or tool in looking, tool


def _project(client, policy, workdir=None):
    pid = client.post("/api/projects", json={"name": "P", "workdir": workdir}).json()["id"]
    r = client.patch(f"/api/projects/{pid}", json={"tool_policy": policy})
    return pid, r


def test_saving_checks_and_tidies(client):
    pid, r = _project(client, {"folders": [" /tmp/a ", "/tmp/a", ""], "domains": ["https://www.Python.org/docs", "*.x.dev"], "commands": ["npm test"], "rules": {"git": "ask"}})
    saved = {"folders": ["/tmp/a"], "commands": ["npm test"], "domains": ["python.org", "x.dev"], "rules": {"git": "ask"}}
    assert r.json()["tool_policy"] == saved
    assert client.get("/api/projects").json()[0]["tool_policy"] == saved
    client.patch(f"/api/projects/{pid}", json={"name": "Q"})
    assert client.get("/api/projects").json()[0]["tool_policy"] == saved  # untouched by other edits
    assert client.patch(f"/api/projects/{pid}", json={"tool_policy": {"folders": []}}).json()["tool_policy"] is None


@pytest.mark.parametrize("bad", [
    {"folders": ["relative/x"]}, {"folders": "x"}, {"rules": {"git": "allow"}}, {"rules": {"nope": "ask"}}, {"extra": 1},
    {"commands": ["a; b"]}, {"domains": ["not a site"]}, ["x"]])
def test_bad_rules_are_refused(client, bad):
    _, r = _project(client, bad)
    assert r.status_code == 422 and r.json()["detail"]


def test_an_unreadable_policy_asks_for_everything(client):
    pid, _ = _project(client, {"rules": {"git": "ask"}})
    with storage._conn() as conn:
        conn.execute("UPDATE projects SET tool_policy = '{broken' WHERE id = ?", (pid,))
    p = tool_policy.load({"project_id": pid})
    assert _why(check(p, "bash", {"command": "ls"}, None)) == "ask"


# ---- in a real run ---------------------------------------------------------------

def _chat(policy, workdir):
    settings.update({"agent_enabled": True, "agent_mode": "full"})
    p = storage.create_project("P", str(workdir))
    storage.update_project(p["id"], {"tool_policy": tool_policy.clean(policy)})
    c = storage.create_conversation("t", p["id"])
    storage.set_conversation_workdir(c["id"], str(workdir))
    return c["id"]


async def test_full_auto_is_still_held_to_it(fake_ollama, tmp_path):
    cid = _chat({"commands": ["echo"]}, tmp_path)
    fake_ollama.tool("bash", command="touch made").tool("bash", command="echo fine").final("done")
    events = await collect(agent_service.run_agent_turn(cid, "go", []))
    denied = [e for e in events if e["type"] == "tool_denied"]
    assert len(denied) == 1 and "isn't one of the commands" in denied[0]["why"]
    assert not (tmp_path / "made").exists()
    assert "fine" in next(e["result"] for e in events if e["type"] == "tool_result")
    calls = storage._connect().execute("SELECT status, result FROM tool_calls ORDER BY created_at").fetchall()
    assert calls[0]["status"] == "denied" and "Not allowed" in calls[0]["result"]
    assert "Commands you may run" in fake_ollama.calls[0]["messages"][0]["content"]


async def test_always_ask_asks_in_full_auto(fake_ollama, tmp_path):
    cid = _chat({"rules": {"write": "ask"}}, tmp_path)
    fake_ollama.tool("write_file", path="a.txt", content="x").final("done")
    seen = []
    async for ev in agent_service.run_agent_turn(cid, "go", []):
        seen.append(ev["type"])
        if ev["type"] == "tool_pending":
            assert "always asks" in ev["why"] and not (tmp_path / "a.txt").exists()
            import asyncio
            asyncio.get_running_loop().call_soon(agent_service.approve_tool_call, ev["id"], True)
    assert "tool_pending" in seen and (tmp_path / "a.txt").read_text() == "x"


async def test_helper_agents_are_held_to_it_too(fake_ollama, tmp_path):
    cid = _chat({"commands": ["echo"], "rules": {"write": "ask"}}, tmp_path)
    fake_ollama.tool("spawn_subagent", task="do it").tool("bash", command="touch made").tool("write_file", path="a.txt", content="x")
    fake_ollama.final("sub done").final("done")
    kinds = []
    async for ev in agent_service.run_agent_turn(cid, "go", [], model_override="qwen2.5-coder:7b"):
        kinds.append((ev["type"], bool(ev.get("subagent_of"))))
        if ev["type"] == "tool_pending":
            import asyncio
            asyncio.get_running_loop().call_soon(agent_service.approve_tool_call, ev["id"], False)
    assert kinds.count(("tool_denied", True)) == 2 and ("tool_pending", True) in kinds
    assert not (tmp_path / "made").exists() and not (tmp_path / "a.txt").exists()


async def test_chats_outside_a_project_are_unaffected(fake_ollama, tmp_path):
    _chat({"rules": {"shell": "block"}}, tmp_path)
    c = storage.create_conversation("free")
    storage.set_conversation_workdir(c["id"], str(tmp_path))
    fake_ollama.tool("bash", command="touch made").final("done")
    await collect(agent_service.run_agent_turn(c["id"], "go", []))
    assert (tmp_path / "made").exists()


def test_a_policy_survives_export_and_import(client):
    import json
    _project(client, {"rules": {"shell": "block"}})
    data = client.get("/api/export/json").content
    with storage._conn() as conn:
        conn.execute("DELETE FROM projects")
    assert json.loads(data)["projects"][0]["tool_policy"]
    client.post("/api/import", files={"file": ("e.json", data, "application/json")})
    assert client.get("/api/projects").json()[0]["tool_policy"]["rules"] == {"shell": "block"}
