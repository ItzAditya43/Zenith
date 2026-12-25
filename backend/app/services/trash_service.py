"""Trash: deleted things can be put back for a while.

Deleting moves an item's rows, as JSON, into the `trash` table and removes
them from where they lived, in one transaction. So nothing else in the app has
to know about trash: a deleted chat really is gone from every list, search and
export, and restoring puts the same rows back under the same ids.

What an entry covers, by kind:
  chat      the chat, its messages, uploads, notes to self (summary, paused
            agent run), feedback, and its text in the retrieval index
  messages  one message and everything after it in that branch
  memory / memories   one memory, or all of them when you forget everything
  note      the note and its earlier versions
  todo, event, report

Uploaded files stay where they are on disk until the entry is purged. Share
links stop working when a chat is deleted and don't come back with it.
Chunks are restored without their vectors, which are rebuilt in the background.
"""
from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any

from app.core.config import settings
from app.core.logging import get_logger
from app.db.storage import _conn

log = get_logger(__name__)

DEFAULT_DAYS = 30

# Saved with a chat and put back with it, parents first.
_CHAT_TABLES = ("messages", "attachments", "agent_checkpoints", "message_feedback", "conversation_summaries")
# Not needed to restore a chat (they're left in place, keyed by its id), but
# they hold its content, so they go when it's deleted for good.
_CHAT_LEFTOVERS = ("tool_calls", "turn_traces", "background_runs", "agent_recordings")


def days() -> int:
    """How long deleted things are kept. 0 = not at all."""
    try:
        return max(0, int(settings.get("trash_days", DEFAULT_DAYS)))
    except (TypeError, ValueError):
        return DEFAULT_DAYS


def _rows(conn, sql: str, params: tuple = ()) -> list[dict]:
    return [dict(r) for r in conn.execute(sql, params)]


def _has_table(conn, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone() is not None


def _short(text: str, n: int = 120) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def _put(conn, kind: str, ref_id: str, title: str, detail: str, payload: dict[str, list[dict]]) -> str:
    tid = str(uuid.uuid4())
    conn.execute(
        "INSERT INTO trash (id, kind, ref_id, title, detail, payload, deleted_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (tid, kind, ref_id, title, detail, json.dumps(payload), time.time()))
    return tid


def _after(tid: str | None) -> str | None:
    """With trash turned off, a deleted item is purged straight away."""
    if tid and days() == 0:
        purge(tid)
        return None
    return tid


# ---- deleting ---------------------------------------------------------------

def delete_chat(conversation_id: str) -> str | None:
    """Move a chat to the trash. Returns the trash id, or None when there was
    nothing worth keeping (no such chat, or it was empty)."""
    from app.services import rag_service

    tid = None
    with _conn() as conn:
        conv = conn.execute("SELECT * FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
        payload = {t: _rows(conn, f"SELECT * FROM {t} WHERE conversation_id = ?", (conversation_id,)) for t in _CHAT_TABLES}
        if conv and (payload["messages"] or payload["attachments"]):
            payload["conversations"] = [{**dict(conv), "share_token": None}]
            if _has_table(conn, "chunks"):
                payload["chunks"] = _rows(conn, "SELECT * FROM chunks WHERE conversation_id = ?", (conversation_id,))
            n, files = len(payload["messages"]), len(payload["attachments"])
            detail = f"{n} message{'' if n == 1 else 's'}" + (f", {files} file{'' if files == 1 else 's'}" if files else "")
            tid = _put(conn, "chat", conversation_id, conv["title"] or "Untitled chat", detail, payload)
        for t in (*_CHAT_TABLES, "share_snapshots"):
            conn.execute(f"DELETE FROM {t} WHERE conversation_id = ?", (conversation_id,))
        conn.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,))
    try:
        rag_service.delete_conversation_chunks(conversation_id)
    except Exception as exc:  # the chat is gone either way; the index can be cleaned later
        log.warning("trash.chunk_cleanup_failed", error=str(exc))
    if tid is None:
        with _conn() as conn:
            for t in _CHAT_LEFTOVERS:
                conn.execute(f"DELETE FROM {t} WHERE conversation_id = ?", (conversation_id,))
    return _after(tid)


def delete_messages(conversation_id: str, message_ids: list[str]) -> str | None:
    """Move messages (a message and what follows it) to the trash. The first id
    is the one the user picked."""
    if not message_ids:
        return None
    from app.services import rag_service

    marks = ",".join("?" * len(message_ids))
    where = f"conversation_id = ? AND id IN ({marks})"
    params = (conversation_id, *message_ids)
    tid = None
    gone: list[str] = []
    with _conn() as conn:
        rows = _rows(conn, f"SELECT * FROM messages WHERE {where} ORDER BY created_at", params)
        if rows:
            # Text that another message in the chat still has stays findable.
            texts = {r["content"] for r in rows} - {r[0] for r in conn.execute(
                f"SELECT content FROM messages WHERE conversation_id = ? AND id NOT IN ({marks})", params)}
            gone = sorted(texts)
            chunks = []
            if _has_table(conn, "chunks"):
                for text in gone:
                    chunks += _rows(conn, "SELECT * FROM chunks WHERE source_kind = 'message' AND source_id = ?",
                                    (rag_service.message_source_id(conversation_id, text),))
            conv = conn.execute("SELECT title FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
            first = next((r for r in rows if r["id"] == message_ids[0]), rows[0])
            n = len(rows)
            tid = _put(conn, "messages", message_ids[0], _short(first["content"]) or "(empty message)",
                       f"{n} message{'' if n == 1 else 's'} from “{_short(conv['title'] if conv else 'a chat', 60)}”",
                       {"messages": rows, "chunks": chunks})
            conn.execute(f"DELETE FROM messages WHERE {where}", params)
            conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (time.time(), conversation_id))
    try:
        rag_service.delete_message_chunks(conversation_id, gone)
    except Exception as exc:
        log.warning("trash.chunk_cleanup_failed", error=str(exc))
    return _after(tid)


def _delete_simple(kind: str, table: str, item_id: str, title_col: str) -> str | None:
    tid = None
    with _conn() as conn:
        rows = _rows(conn, f"SELECT * FROM {table} WHERE id = ?", (item_id,))
        if rows:
            payload = {table: rows}
            if table == "notes":
                payload["note_versions"] = _rows(conn, "SELECT * FROM note_versions WHERE note_id = ?", (item_id,))
                conn.execute("DELETE FROM note_versions WHERE note_id = ?", (item_id,))
            tid = _put(conn, kind, item_id, _short(rows[0][title_col]) or "(empty)", "", payload)
            conn.execute(f"DELETE FROM {table} WHERE id = ?", (item_id,))
    return _after(tid)


def delete_note(note_id: str) -> str | None:
    return _delete_simple("note", "notes", note_id, "content")


def delete_todo(todo_id: str) -> str | None:
    return _delete_simple("todo", "todos", todo_id, "text")


def delete_event(event_id: str) -> str | None:
    return _delete_simple("event", "calendar_events", event_id, "title")


def delete_report(report_id: str) -> str | None:
    return _delete_simple("report", "research_reports", report_id, "query")


def delete_memory(memory_id: str) -> str | None:
    """Rows only; memory_service.delete_memory also clears the index."""
    return _delete_simple("memory", "memories", memory_id, "content")


def delete_all_memories() -> tuple[int, str | None]:
    tid = None
    with _conn() as conn:
        rows = _rows(conn, "SELECT * FROM memories")
        if rows:
            n = len(rows)
            tid = _put(conn, "memories", "all", f"Everything Zenith remembered ({n})", "", {"memories": rows})
            conn.execute("DELETE FROM memories")
    return len(rows), _after(tid)


# ---- looking, restoring, purging ---------------------------------------------

def list_items(kind: str | None = None, q: str = "", limit: int = 300) -> list[dict]:
    sql = "SELECT id, kind, ref_id, title, detail, deleted_at FROM trash WHERE 1 = 1"
    params: list[Any] = []
    if kind:
        kinds = {"messages": ("messages",), "memory": ("memory", "memories")}.get(kind, (kind,))
        sql += f" AND kind IN ({','.join('?' * len(kinds))})"
        params += kinds
    if q.strip():
        like = "%" + q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        sql += " AND (title LIKE ? ESCAPE '\\' OR payload LIKE ? ESCAPE '\\')"
        # The payload is JSON, so look for the text the way JSON spells it.
        params += [like, "%" + json.dumps(q.strip())[1:-1].replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"]
    keep = days()
    with _conn() as conn:
        rows = _rows(conn, sql + " ORDER BY deleted_at DESC LIMIT ?", (*params, limit))
    for r in rows:
        r["expires_at"] = r["deleted_at"] + max(1, keep) * 86400
    return rows


def _insert(conn, table: str, rows: list[dict]) -> None:
    """Columns that no longer exist (the entry is older than a migration) are
    left out; new ones get their default."""
    known = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
    for row in rows:
        cols = [c for c in row if c in known]
        conn.execute(f"INSERT OR IGNORE INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                     tuple(row[c] for c in cols))


def restore(trash_id: str) -> dict:
    """Put an item back exactly as it was. Raises LookupError if it isn't in
    the trash, ValueError if it can't go back yet."""
    from app.db import storage
    from app.services import rag_service

    with _conn() as conn:
        r = conn.execute("SELECT * FROM trash WHERE id = ?", (trash_id,)).fetchone()
        if not r:
            raise LookupError("That's no longer in the trash.")
        entry = dict(r)
        payload: dict[str, list[dict]] = json.loads(entry["payload"])
        kind = entry["kind"]
        conversation_id = None
        if kind == "chat":
            conversation_id = entry["ref_id"]
            conv = payload["conversations"][0]
            if conv.get("project_id") and not conn.execute(
                    "SELECT 1 FROM projects WHERE id = ?", (conv["project_id"],)).fetchone():
                conv["project_id"] = None  # its project was deleted meanwhile
            _insert(conn, "conversations", [conv])
            for t in _CHAT_TABLES:
                _insert(conn, t, payload.get(t, []))
        elif kind == "messages":
            rows = payload["messages"]
            conversation_id = rows[0]["conversation_id"]
            if not conn.execute("SELECT 1 FROM conversations WHERE id = ?", (conversation_id,)).fetchone():
                raise ValueError("The chat these messages were in was deleted. Restore the chat first.")
            parent = next((m["parent_id"] for m in rows if m["id"] == entry["ref_id"]), None)
            if parent and not conn.execute("SELECT 1 FROM messages WHERE id = ?", (parent,)).fetchone():
                raise ValueError("The message before these was deleted too. Restore that one first.")
            _insert(conn, "messages", rows)
        else:
            for t, rows in payload.items():
                _insert(conn, t, rows)
        conn.execute("DELETE FROM trash WHERE id = ?", (trash_id,))

    if kind == "messages":
        storage.set_active_branch(str(conversation_id), entry["ref_id"])
    try:
        if payload.get("chunks"):
            rag_service.restore_chunks(payload["chunks"])
        for m in payload.get("memories", []):
            rag_service.restore_chunks([{"source_kind": "memory", "source_id": m["id"], "conversation_id": None,
                                         "chunk_index": 0, "text": m["content"]}])
    except Exception as exc:  # the item itself is back; only recall is affected
        log.warning("trash.reindex_failed", error=str(exc))
    log.info("trash.restored", kind=kind)
    return {"kind": kind, "title": entry["title"], "ref_id": entry["ref_id"], "conversation_id": conversation_id}


def _remove_files(payload: dict[str, list[dict]]) -> None:
    for a in payload.get("attachments", []):
        try:
            p = Path(a["path"])
            for f in (p, *p.parent.glob(p.name + ".*")):
                f.unlink(missing_ok=True)
        except Exception as exc:  # one stuck file mustn't keep the rest
            log.warning("trash.file_cleanup_failed", id=a.get("id"), error=str(exc))


def purge(trash_id: str) -> bool:
    """Delete one entry for good, with its files and leftover run history."""
    with _conn() as conn:
        r = conn.execute("SELECT kind, ref_id, payload FROM trash WHERE id = ?", (trash_id,)).fetchone()
        if not r:
            return False
        payload = json.loads(r["payload"])
        if r["kind"] == "chat":
            for t in _CHAT_LEFTOVERS:
                conn.execute(f"DELETE FROM {t} WHERE conversation_id = ?", (r["ref_id"],))
        conn.execute("DELETE FROM trash WHERE id = ?", (trash_id,))
    _remove_files(payload)
    return True


def empty() -> int:
    return sum(purge(i["id"]) for i in list_items(limit=1_000_000))


def purge_expired() -> int:
    """Called by the background sweep in main.py."""
    cutoff = time.time() - days() * 86400
    with _conn() as conn:
        ids = [r[0] for r in conn.execute("SELECT id FROM trash WHERE deleted_at < ?", (cutoff,))]
    n = sum(purge(i) for i in ids)
    if n:
        log.info("trash.purged_expired", count=n)
    return n
