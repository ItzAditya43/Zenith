"""Deleting moves things to the trash; restoring puts them back as they were."""
from __future__ import annotations

import time

import pytest

from app.core.config import settings
from app.db import storage
from app.services import attachments, memory_service, rag_service, share_service, trash_service


@pytest.fixture(autouse=True)
def _db(client, monkeypatch):
    monkeypatch.setenv("ZENITH_NO_BACKGROUND_REINDEX", "1")
    monkeypatch.setattr(rag_service, "_resolve_embed_model", lambda: None)


def _table(name: str) -> list[dict]:
    if name == "chunks":
        rag_service._ensure_table()
    with storage._conn() as conn:
        return [dict(r) for r in conn.execute(f"SELECT * FROM {name}")]


def _chat():
    c = storage.create_conversation("Trip plan")
    a = storage.add_message(c["id"], "user", "find the lighthouse at Zanzibar")
    b = storage.add_message(c["id"], "assistant", "It's near Stone Town.", parent_id=a["id"])
    att = attachments.save_upload("map.txt", b"the map", conversation_id=c["id"], message_id=a["id"])
    rag_service.index_message(c["id"], "user", a["content"])
    rag_service.index_document(att.id, "the map text", c["id"])
    return c, a, b, att


def test_chat_round_trip(client):
    c, a, b, att = _chat()
    before = {t: _table(t) for t in ("conversations", "messages", "attachments")}

    r = client.delete(f"/api/conversations/{c['id']}").json()
    assert r["trash_id"]
    assert storage.get_conversation(c["id"]) is None
    assert _table("messages") == [] and _table("attachments") == [] and _table("chunks") == []
    assert att.path.exists()  # kept until it's deleted for good
    listed = client.get("/api/trash").json()["items"]
    assert [(i["kind"], i["title"], i["detail"]) for i in listed] == [("chat", "Trip plan", "2 messages, 1 file")]
    assert listed[0]["expires_at"] - listed[0]["deleted_at"] == 30 * 86400
    assert client.get("/api/search/all?q=lighthouse").text.count(c["id"]) == 0

    r = client.post(f"/api/trash/{listed[0]['id']}/restore").json()
    assert r["conversation_id"] == c["id"]
    assert {t: _table(t) for t in before} == before
    assert attachments.get(att.id).path.read_bytes() == b"the map"
    assert sorted(x["source_kind"] for x in _table("chunks")) == ["document", "message"]
    assert client.get("/api/trash").json()["items"] == []
    assert c["id"] in client.get("/api/search/all?q=lighthouse").text


def test_delete_for_good_removes_files_and_history(client):
    c, *_, att = _chat()
    with storage._conn() as conn:
        conn.execute("INSERT INTO tool_calls (id, conversation_id, tool, args, risk, status, created_at)"
                     " VALUES ('t', ?, 'bash', '{}', 'high', 'executed', 1)", (c["id"],))
    tid = storage.delete_conversation(c["id"])
    assert len(_table("tool_calls")) == 1
    assert client.delete(f"/api/trash/{tid}").status_code == 200
    assert not att.path.exists() and _table("tool_calls") == [] and _table("trash") == []
    assert client.delete(f"/api/trash/{tid}").status_code == 404
    assert client.post(f"/api/trash/{tid}/restore").status_code == 404


def test_the_upload_sweeper_leaves_trashed_files_alone(client, monkeypatch):
    c, *_, att = _chat()
    storage.delete_conversation(c["id"])
    settings.update({"upload_orphan_ttl_seconds": 0})
    attachments.sweep_orphans()
    assert att.path.exists()


def test_share_link_stops_and_stays_off(client):
    c, *_ = _chat()
    token = share_service.create_snapshot(c["id"], [], [], False)
    assert client.get(f"/api/share/{token}").status_code == 200
    tid = storage.delete_conversation(c["id"])
    assert client.get(f"/api/share/{token}").status_code == 404
    trash_service.restore(tid)
    assert client.get(f"/api/share/{token}").status_code == 404
    assert storage.get_conversation(c["id"])["share_token"] is None


def test_empty_chats_skip_the_trash(client):
    c = storage.create_conversation("New chat")
    assert client.delete(f"/api/conversations/{c['id']}").json()["trash_id"] is None
    assert client.get("/api/trash").json()["items"] == []


def test_restoring_a_chat_whose_project_is_gone(client):
    p = storage.create_project("Old", None)
    c = storage.create_conversation("In a project", p["id"])
    storage.add_message(c["id"], "user", "hi")
    tid = storage.delete_conversation(c["id"])
    with storage._conn() as conn:
        conn.execute("DELETE FROM projects")
    trash_service.restore(tid)
    assert storage.get_conversation(c["id"])["project_id"] is None


def test_messages_come_back_on_their_branch(client):
    c = storage.create_conversation("Branches")
    a = storage.add_message(c["id"], "user", "one")
    b = storage.add_message(c["id"], "assistant", "two", parent_id=a["id"])
    d = storage.add_message(c["id"], "user", "three", parent_id=b["id"])
    rag_service.index_message(c["id"], "assistant", "two")
    r = client.delete(f"/api/conversations/{c['id']}/messages/{b['id']}").json()
    assert r["deleted"] == 2 and [m["content"] for m in r["messages"]] == ["one"]
    assert _table("chunks") == []
    # A new reply takes its place, then the old branch is restored.
    storage.add_message(c["id"], "assistant", "another two", parent_id=a["id"])
    client.post(f"/api/trash/{r['trash_id']}/restore")
    assert [m["id"] for m in storage.get_messages(c["id"])] == [a["id"], b["id"], d["id"]]
    assert storage.check_branches(c["id"])["ok"]
    assert len(_table("chunks")) == 1


def test_messages_need_their_chat_and_parent(client):
    c = storage.create_conversation("Order")
    a = storage.add_message(c["id"], "user", "one")
    b = storage.add_message(c["id"], "assistant", "two", parent_id=a["id"])
    _, second = storage.delete_message(c["id"], b["id"])
    _, first = storage.delete_message(c["id"], a["id"])
    r = client.post(f"/api/trash/{second}/restore")
    assert r.status_code == 409 and "Restore that one first" in r.json()["detail"]
    trash_service.restore(first)
    chat = storage.delete_conversation(c["id"])
    r = client.post(f"/api/trash/{second}/restore")
    assert r.status_code == 409 and "Restore the chat first" in r.json()["detail"]
    trash_service.restore(chat)
    trash_service.restore(second)
    assert [m["content"] for m in storage.get_messages(c["id"])] == ["one", "two"]


def test_notes_todos_events_and_memories(client):
    note = storage.create_note("first draft")
    storage.update_note(note["id"], "second draft")
    todo = storage.create_todo("water plants")
    event = storage.create_calendar_event("Dentist", 1000.0)
    mem = memory_service.add_memory("likes green tea")
    tables = ("notes", "note_versions", "todos", "calendar_events", "memories")
    before = {t: _table(t) for t in tables}
    ids = [client.delete(u).json()["trash_id"] for u in (
        f"/api/notes/{note['id']}", f"/api/todos/{todo['id']}",
        f"/api/calendar/events/{event['id']}", f"/api/memories/{mem['id']}")]
    assert all(ids) and all(_table(t) == [] for t in tables)
    assert [i["kind"] for i in client.get("/api/trash?kind=memory").json()["items"]] == ["memory"]
    assert [i["kind"] for i in client.get("/api/trash?q=first draft").json()["items"]] == ["note"]  # an earlier version
    for i in ids:
        assert client.post(f"/api/trash/{i}/restore").status_code == 200
    assert {t: _table(t) for t in tables} == before
    assert [x["source_id"] for x in _table("chunks")] == [mem["id"]]


def test_research_reports(client):
    r = storage.create_research_report(None, "cheap e-ink displays", "They cost about €30.", [])
    tid = client.delete(f"/api/research/reports/{r['id']}").json()["trash_id"]
    assert storage.get_research_report(r["id"]) is None
    trash_service.restore(tid)
    assert storage.get_research_report(r["id"])["answer"] == "They cost about €30."


def test_forget_everything_is_one_entry(client):
    memory_service.add_memory("likes green tea")
    memory_service.add_memory("works in Lisbon as a baker")
    r = client.delete("/api/memories").json()
    assert r["removed"] == 2
    trash_service.restore(r["trash_id"])
    assert len(_table("memories")) == 2
    assert client.delete("/api/trash").json()["removed"] == 0


def test_old_entries_expire(client):
    old = storage.delete_note(storage.create_note("old")["id"])
    storage.delete_note(storage.create_note("new")["id"])
    with storage._conn() as conn:
        conn.execute("UPDATE trash SET deleted_at = ? WHERE id = ?", (time.time() - 31 * 86400, old))
    assert trash_service.purge_expired() == 1
    assert [i["title"] for i in trash_service.list_items()] == ["new"]


def test_zero_days_deletes_at_once(client):
    assert client.patch("/api/config", json={"trash_days": 0}).status_code == 200
    c, *_, att = _chat()
    assert client.delete(f"/api/conversations/{c['id']}").json()["trash_id"] is None
    assert _table("trash") == [] and not att.path.exists()


def test_bulk_delete_reports_every_entry(client):
    ids = []
    for t in ("a", "b"):
        c = storage.create_conversation(t)
        storage.add_message(c["id"], "user", t)
        ids.append(c["id"])
    r = client.post("/api/conversations/bulk", json={"ids": ids, "action": "delete"}).json()
    assert len(r["trash_ids"]) == 2 and r["count"] == 2


def test_entries_from_before_a_schema_change_still_restore(client):
    """Unknown columns are dropped, so an old entry can't fail to come back."""
    import json
    note = storage.create_note("keep me")
    tid = storage.delete_note(note["id"])
    with storage._conn() as conn:
        payload = json.loads(conn.execute("SELECT payload FROM trash WHERE id = ?", (tid,)).fetchone()[0])
        payload["notes"][0]["column_removed_later"] = 1
        conn.execute("UPDATE trash SET payload = ? WHERE id = ?", (json.dumps(payload), tid))
    trash_service.restore(tid)
    assert _table("notes")[0]["content"] == "keep me"
