"""The Today view and suggestions learned from corrections."""
from __future__ import annotations

import time
import uuid

import pytest

from app.core.config import settings
from app.db import storage
from app.db.storage import _conn
from app.services import learning_service as ls
from app.services import today_service as ts


@pytest.fixture
def db(client):
    settings.update({"model_overrides": {}, "email_enabled": True})
    yield client
    settings.update({"model_overrides": {}, "email_enabled": False, "email_auto_drafts": False})


def _mail(mid, category, subject):
    with _conn() as conn:
        conn.execute("INSERT INTO email_flags (message_id, subject, sender, reason, urgent, flagged_at, category) VALUES (?,?,?,?,0,?,?)",
                     (mid, subject, "a@example.com", "asks a question", time.time(), category))


def test_today_orders_by_urgency_and_dismisses(db):
    assert db.get("/api/today").json()["headline"] == "All clear"
    now = time.time()
    storage.create_todo("late thing", now - 3 * 86400)
    storage.create_todo("someday")
    _mail("m1", "urgent", "Sign today")
    _mail("m2", "newsletter", "50% off")
    with _conn() as conn:
        conn.execute("INSERT INTO background_runs (id, conversation_id, prompt, status, created_at) VALUES ('b1','c','clean up','waiting',?)", (now,))
    d = db.get("/api/today").json()
    assert [i["title"] for i in d["items"]] == ["clean up", "Sign today", "late thing"]
    assert d["items"][2]["why"] == "Overdue by 3 days" and d["headline"].startswith("3 things need you")
    db.post("/api/today/dismiss", json={"key": "mail:m1"})
    d = db.get("/api/today").json()
    assert "Sign today" not in [i["title"] for i in d["items"]] and d["hidden"] == 1
    # dismissed only until tomorrow
    assert any(i["key"] == "mail:m1" for i in ts.build(now + 86400)["items"])
    db.post("/api/today/restore")
    assert db.get("/api/today").json()["hidden"] == 0


def test_today_events_skip_finished_ones(db):
    import datetime as dt
    noon = dt.datetime.now().astimezone().replace(hour=12, minute=0, second=0, microsecond=0).timestamp()
    with _conn() as conn:
        for title, start, end, all_day in (("over", noon - 7200, noon - 3600, 0), ("running", noon - 600, noon + 600, 0),
                                           ("later", noon + 3600, noon + 7200, 0), ("tomorrow", noon + 86400, noon + 90000, 0)):
            conn.execute("INSERT INTO calendar_events (id, title, start_ts, end_ts, all_day, created_at) VALUES (?,?,?,?,?,?)",
                         (title, title, start, end, all_day, noon))
    ev = ts.build(noon)["events"]
    assert [(e["title"], e["now"]) for e in ev] == [("running", True), ("later", False)]


def test_one_broken_source_does_not_hide_the_rest(db, monkeypatch):
    def broken(now):
        raise RuntimeError("x")
    monkeypatch.setattr(ts, "_SOURCES", [broken, ts._todos])
    storage.create_todo("still here", time.time() - 86400)
    assert [i["title"] for i in ts.build()["items"]] == ["still here"]


async def test_auto_drafts_are_opt_in_and_not_repeated(db, monkeypatch):
    from app.services import email_service
    made = []

    async def fake(mid, instruction=""):
        made.append(mid)
        with _conn() as conn:
            conn.execute("INSERT INTO email_drafts (id, message_id, to_addr, subject, body, status, created_at, updated_at)"
                         " VALUES (?,?,'a','s','b','discarded',1,1)", (uuid.uuid4().hex, mid))
    monkeypatch.setattr(email_service, "create_draft", fake)
    _mail("m1", "reply", "Question?")
    assert await ts.auto_draft() == 0 and made == []
    settings.update({"email_auto_drafts": True})
    assert await ts.auto_draft() == 1 and await ts.auto_draft() == 0 and made == ["m1"]


def _reply(model, role="code", rating=0, wrong=0, note=None):
    c = storage.create_conversation("x")
    m = storage.add_message(c["id"], "assistant", "r", model=model, route_role=role)
    with _conn() as conn:
        conn.execute("INSERT INTO message_feedback (message_id, conversation_id, model, route_role, rating, wrong_model, note, created_at)"
                     " VALUES (?,?,?,?,?,?,?,?)", (m["id"], c["id"], model, role, rating, wrong, note, time.time()))


def test_switching_by_hand_suggests_a_pin_and_undo_restores(db):
    settings.update({"model_overrides": {"code": "old:7b"}})
    for _ in range(2):
        storage.log_routing_override("q", "code", "old:7b", "new:7b")
    assert ls.suggestions() == []  # twice isn't a pattern
    storage.log_routing_override("q", "code", "old:7b", "new:7b")
    s = db.get("/api/routing/learning").json()["suggestions"]
    assert len(s) == 1 and s[0]["model"] == "new:7b" and "3 of the last 3" in s[0]["evidence"]
    assert settings.get("model_overrides")["code"] == "old:7b"  # nothing happens until you say so
    assert db.post(f"/api/routing/learning/{s[0]['key']}/apply").status_code == 200
    assert settings.get("model_overrides")["code"] == "new:7b" and ls.suggestions() == []
    db.post(f"/api/routing/learning/{s[0]['key']}/undo")
    assert settings.get("model_overrides")["code"] == "old:7b"


def test_bad_replies_point_to_a_better_model_or_the_benchmark(db):
    from app.services import benchmark_service as b
    for _ in range(3):
        _reply("bad:7b", wrong=1, rating=-1)
    assert ls.suggestions()[0]["kind"] == "benchmark"
    assert db.post(f"/api/routing/learning/{ls.suggestions()[0]['key']}/apply").status_code == 400
    b._save("good:7b", {"areas": {"code": {"passed": 5, "total": 5}}, "tps": 20})
    s = ls.suggestions()[0]
    assert (s["kind"], s["role"], s["model"]) == ("pin", "code", "good:7b")
    ls.dismiss(s["key"])
    assert ls.suggestions() == []


def test_repeated_notes_become_a_preference(db):
    from app.services import memory_service
    _reply("m:7b", rating=-1, note="way too long")
    _reply("m:7b", rating=-1, note="Shorter please")
    s = next(x for x in ls.suggestions() if x["kind"] == "memory")
    ls.apply(s["key"])
    assert any("short, direct answers" in m["content"] for m in memory_service.list_memories())
    ls.undo(s["key"])
    assert not any("short, direct answers" in m["content"] for m in memory_service.list_memories())


def test_undone_agent_runs_count_against_the_model(db):
    for i in range(3):
        c = storage.create_conversation("a")
        u = storage.add_message(c["id"], "user", "fix")
        storage.add_message(c["id"], "assistant", "done", model="sloppy:7b", parent_id=u["id"])
        with _conn() as conn:
            conn.execute("INSERT INTO tool_calls (id, conversation_id, tool, args, status, created_at, run_id) VALUES (?,?,'edit_file','{}','reverted',?,?)",
                         (f"t{i}", c["id"], time.time(), u["id"]))
    assert "undid 3 of 3 agent runs by sloppy:7b" in ls.suggestions()[0]["evidence"]
