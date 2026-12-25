"""Minimal SQLite persistence for conversations/messages — no ORM needed
for a schema this small, keeps startup instant and the file portable."""
from __future__ import annotations

import json
import re
import sqlite3
import time
import uuid
from contextlib import contextmanager
from typing import Any

from app.core.config import db_path as _db_path
from app.core.logging import get_logger
from app.db.migrations import run_migrations

log = get_logger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    model TEXT,
    route_role TEXT,
    route_reason TEXT,
    attachments TEXT,
    created_at REAL NOT NULL,
    FOREIGN KEY (conversation_id) REFERENCES conversations(id)
);
"""


# Public accessor for tests / external callers. Caller owns the
# connection (and must close it).
def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(str(_db_path()), timeout=10)
    conn.row_factory = sqlite3.Row
    # WAL lets a reader (e.g. history fetch mid-stream) coexist with a
    # writer (message insert / orphan sweeper) without "database is locked".
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@contextmanager
def _conn():
    """One transaction per call: commits (or rolls back) and closes."""
    conn = _connect()
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init_db() -> None:
    # Run ordered migrations (idempotent; tracks schema_version internally).
    # The baseline migration records the current schema as-is.
    run_migrations()


def create_conversation(title: str = "New chat", project_id: str | None = None) -> dict:
    cid = str(uuid.uuid4())
    now = time.time()
    workdir = None
    with _conn() as conn:
        conn.execute(
            "INSERT INTO conversations (id, title, created_at, updated_at, project_id) VALUES (?, ?, ?, ?, ?)",
            (cid, title, now, now, project_id),
        )
        if project_id:
            proj = conn.execute("SELECT workdir, persona_id FROM projects WHERE id = ?", (project_id,)).fetchone()
            if proj and proj["workdir"]:
                workdir = proj["workdir"]
                conn.execute("UPDATE conversations SET workdir = ? WHERE id = ?", (workdir, cid))
            if proj and proj["persona_id"]:
                conn.execute("UPDATE conversations SET persona_id = ? WHERE id = ?", (proj["persona_id"], cid))
    return {
        "id": cid, "title": title, "created_at": now, "updated_at": now,
        "project_id": project_id, "workdir": workdir, "pinned": False,
        "tags": [], "share_token": None,
    }


def set_conversation_project(conversation_id: str, project_id: str | None) -> None:
    with _conn() as conn:
        conn.execute("UPDATE conversations SET project_id = ? WHERE id = ?", (project_id, conversation_id))
        if project_id:
            proj = conn.execute("SELECT workdir FROM projects WHERE id = ?", (project_id,)).fetchone()
            if proj and proj["workdir"]:
                conn.execute("UPDATE conversations SET workdir = ? WHERE id = ?", (proj["workdir"], conversation_id))


def create_project(name: str, workdir: str | None = None) -> dict:
    pid = str(uuid.uuid4())
    now = time.time()
    with _conn() as conn:
        conn.execute(
            "INSERT INTO projects (id, name, workdir, created_at) VALUES (?, ?, ?, ?)",
            (pid, name, workdir, now),
        )
    return {"id": pid, "name": name, "workdir": workdir, "created_at": now}


def create_memory_conflict(memory_id_a: str, memory_id_b: str, reason: str) -> dict:
    cid = str(uuid.uuid4())
    now = time.time()
    with _conn() as conn:
        conn.execute(
            "INSERT INTO memory_conflicts (id, memory_id_a, memory_id_b, reason, resolved, created_at) "
            "VALUES (?, ?, ?, ?, 0, ?)",
            (cid, memory_id_a, memory_id_b, reason, now),
        )
    return {"id": cid, "memory_id_a": memory_id_a, "memory_id_b": memory_id_b, "reason": reason, "resolved": False, "created_at": now}


def list_memory_conflicts(unresolved_only: bool = True) -> list[dict]:
    with _conn() as conn:
        sql = "SELECT * FROM memory_conflicts"
        if unresolved_only:
            sql += " WHERE resolved = 0"
        sql += " ORDER BY created_at DESC"
        rows = conn.execute(sql).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["resolved"] = bool(d["resolved"])
            out.append(d)
        return out


def resolve_memory_conflict(conflict_id: str) -> None:
    with _conn() as conn:
        conn.execute("UPDATE memory_conflicts SET resolved = 1 WHERE id = ?", (conflict_id,))


def clear_memory_conflicts_for(memory_id: str) -> None:
    """Called when a memory is deleted/disabled — a conflict referencing
    a memory that no longer exists (or is no longer active) isn't
    actionable, so drop it rather than leave a dangling reference."""
    with _conn() as conn:
        conn.execute(
            "DELETE FROM memory_conflicts WHERE resolved = 0 AND (memory_id_a = ? OR memory_id_b = ?)",
            (memory_id, memory_id),
        )


def recently_indexed_files(since_ts: float) -> list[dict]:
    """Files the folder watcher (re-)indexed since `since_ts`, joined
    with their folder — the precise delta the daily digest is built
    from, not a fuzzy recall approximation."""
    with _conn() as conn:
        rows = conn.execute(
            "SELECT wf.path, wf.folder_id, wf.indexed_at, f.path AS folder_path "
            "FROM watched_files wf JOIN watched_folders f ON f.id = wf.folder_id "
            "WHERE wf.indexed_at >= ? ORDER BY wf.indexed_at DESC",
            (since_ts,),
        ).fetchall()
        return [dict(r) for r in rows]


def recent_memories(since_ts: float) -> list[dict]:
    with _conn() as conn:
        rows = conn.execute(
            "SELECT * FROM memories WHERE created_at >= ? AND enabled = 1 ORDER BY created_at DESC",
            (since_ts,),
        ).fetchall()
        return [dict(r) for r in rows]


def _digest_row(r) -> dict:
    d = dict(r)
    try:
        d["items"] = json.loads(d.get("items") or "[]")
    except ValueError:
        d["items"] = []
    return d


def create_digest(content: str, files_changed: int, memories_added: int, items: list[dict] | None = None) -> dict:
    did = str(uuid.uuid4())
    now = time.time()
    with _conn() as conn:
        conn.execute(
            "INSERT INTO digests (id, content, files_changed, memories_added, created_at, items) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (did, content, files_changed, memories_added, now, json.dumps(items or [])),
        )
    return {"id": did, "content": content, "files_changed": files_changed,
            "memories_added": memories_added, "created_at": now, "items": items or []}


def list_digests(limit: int = 30) -> list[dict]:
    with _conn() as conn:
        rows = conn.execute(
            "SELECT * FROM digests ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
        return [_digest_row(r) for r in rows]


def latest_digest() -> dict | None:
    with _conn() as conn:
        row = conn.execute("SELECT * FROM digests ORDER BY created_at DESC LIMIT 1").fetchone()
        return _digest_row(row) if row else None


def _row_to_webhook(r) -> dict:
    d = dict(r)
    d["event_types"] = json.loads(d["event_types"] or "[]")
    d["enabled"] = bool(d["enabled"])
    d["has_secret"] = bool(d.pop("secret", None))
    return d


def list_webhooks(enabled_only: bool = False) -> list[dict]:
    with _conn() as conn:
        sql = "SELECT * FROM webhooks" + (" WHERE enabled = 1" if enabled_only else "") + " ORDER BY created_at DESC"
        rows = conn.execute(sql).fetchall()
        return [_row_to_webhook(r) for r in rows]


def create_webhook(url: str, event_types: list[str]) -> dict:
    """The signing secret is returned once, here, and never listed again."""
    import secrets as _secrets

    wid = str(uuid.uuid4())
    now = time.time()
    secret = "whsec_" + _secrets.token_urlsafe(24)
    with _conn() as conn:
        conn.execute(
            "INSERT INTO webhooks (id, url, event_types, enabled, created_at, secret) VALUES (?, ?, ?, 1, ?, ?)",
            (wid, url, json.dumps(event_types), now, secret),
        )
    return {"id": wid, "url": url, "event_types": event_types, "enabled": True, "created_at": now,
            "secret": secret, "has_secret": True, "consecutive_failures": 0, "disabled_reason": None}


def webhook_secret(webhook_id: str) -> str | None:
    with _conn() as conn:
        r = conn.execute("SELECT secret FROM webhooks WHERE id = ?", (webhook_id,)).fetchone()
        return r["secret"] if r else None


def rotate_webhook_secret(webhook_id: str) -> str | None:
    import secrets as _secrets

    secret = "whsec_" + _secrets.token_urlsafe(24)
    with _conn() as conn:
        cur = conn.execute("UPDATE webhooks SET secret = ? WHERE id = ?", (secret, webhook_id))
        return secret if cur.rowcount else None


def set_webhook_enabled(webhook_id: str, enabled: bool) -> None:
    with _conn() as conn:
        conn.execute(
            "UPDATE webhooks SET enabled = ?, consecutive_failures = CASE WHEN ? THEN 0 ELSE consecutive_failures END,"
            " disabled_reason = NULL WHERE id = ?",
            (1 if enabled else 0, 1 if enabled else 0, webhook_id),
        )


def delete_webhook(webhook_id: str) -> None:
    with _conn() as conn:
        conn.execute("DELETE FROM webhooks WHERE id = ?", (webhook_id,))


def _row_to_rule(r) -> dict:
    d = dict(r)
    d["trigger_config"] = json.loads(d["trigger_config"] or "{}")
    d["action_config"] = json.loads(d["action_config"] or "{}")
    d["enabled"] = bool(d["enabled"])
    return d


def list_automation_rules(enabled_only: bool = False) -> list[dict]:
    with _conn() as conn:
        sql = "SELECT * FROM automation_rules" + (" WHERE enabled = 1" if enabled_only else "") + " ORDER BY created_at DESC"
        rows = conn.execute(sql).fetchall()
        return [_row_to_rule(r) for r in rows]


def create_automation_rule(name: str, trigger_type: str, trigger_config: dict,
                            action_type: str, action_config: dict) -> dict:
    rid = str(uuid.uuid4())
    now = time.time()
    with _conn() as conn:
        conn.execute(
            "INSERT INTO automation_rules "
            "(id, name, trigger_type, trigger_config, action_type, action_config, enabled, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, 1, ?)",
            (rid, name, trigger_type, json.dumps(trigger_config), action_type, json.dumps(action_config), now),
        )
    return {"id": rid, "name": name, "trigger_type": trigger_type, "trigger_config": trigger_config,
            "action_type": action_type, "action_config": action_config, "conversation_id": None,
            "enabled": True, "last_fired_at": None, "created_at": now}


def set_automation_rule_conversation(rule_id: str, conversation_id: str) -> None:
    with _conn() as conn:
        conn.execute("UPDATE automation_rules SET conversation_id = ? WHERE id = ?", (conversation_id, rule_id))


def set_automation_rule_enabled(rule_id: str, enabled: bool) -> None:
    with _conn() as conn:
        conn.execute("UPDATE automation_rules SET enabled = ? WHERE id = ?", (1 if enabled else 0, rule_id))


def delete_automation_rule(rule_id: str) -> None:
    with _conn() as conn:
        conn.execute("DELETE FROM automation_rules WHERE id = ?", (rule_id,))


def mark_automation_rule_fired(rule_id: str) -> None:
    with _conn() as conn:
        conn.execute("UPDATE automation_rules SET last_fired_at = ? WHERE id = ?", (time.time(), rule_id))


def list_quick_actions() -> list[dict]:
    with _conn() as conn:
        rows = conn.execute("SELECT * FROM quick_actions ORDER BY created_at DESC").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["auto_send"] = bool(d["auto_send"])
            out.append(d)
        return out


def create_quick_action(name: str, prompt_template: str, auto_send: bool) -> dict:
    qid = str(uuid.uuid4())
    now = time.time()
    with _conn() as conn:
        conn.execute(
            "INSERT INTO quick_actions (id, name, prompt_template, auto_send, created_at) VALUES (?, ?, ?, ?, ?)",
            (qid, name, prompt_template, 1 if auto_send else 0, now),
        )
    return {"id": qid, "name": name, "prompt_template": prompt_template, "auto_send": auto_send, "created_at": now}


def delete_quick_action(quick_action_id: str) -> None:
    with _conn() as conn:
        conn.execute("DELETE FROM quick_actions WHERE id = ?", (quick_action_id,))


def list_all_attachments() -> list[dict]:
    """Every attachment with a filename and its owning conversation —
    powers the knowledge-graph view's document nodes/edges. Orphaned
    attachments (conversation_id NULL, awaiting the sweeper) are excluded,
    same as they'd be invisible everywhere else in the UI."""
    with _conn() as conn:
        rows = conn.execute(
            "SELECT id, filename, kind, conversation_id, created_at FROM attachments "
            "WHERE conversation_id IS NOT NULL ORDER BY created_at DESC"
        ).fetchall()
        return [dict(r) for r in rows]


_PROJECT_FIELDS = ("name", "workdir", "persona_id", "instructions", "tool_policy")


def _row_to_project(r: sqlite3.Row) -> dict:
    d = dict(r)
    if d.get("tool_policy"):
        try:
            d["tool_policy"] = json.loads(d["tool_policy"])
        except ValueError:
            pass  # left as text: tool_policy.load makes everything ask
    return d


def get_project(project_id: str) -> dict | None:
    with _conn() as conn:
        row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
    return _row_to_project(row) if row else None


def update_project(project_id: str, fields: dict) -> dict | None:
    """`tool_policy` must already be checked (tool_policy.clean)."""
    sets = {k: (v or None) for k, v in fields.items() if k in _PROJECT_FIELDS}
    if sets.get("tool_policy"):
        sets["tool_policy"] = json.dumps(sets["tool_policy"])
    if sets.get("name") is None:
        sets.pop("name", None)  # a project always keeps a name
    with _conn() as conn:
        if sets:
            conn.execute(
                f"UPDATE projects SET {', '.join(f'{k} = ?' for k in sets)} WHERE id = ?",  # noqa: S608 — keys are whitelisted
                (*sets.values(), project_id),
            )
        row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
    return _row_to_project(row) if row else None


def get_project_instructions(project_id: str | None) -> str | None:
    if not project_id:
        return None
    with _conn() as conn:
        row = conn.execute("SELECT instructions FROM projects WHERE id = ?", (project_id,)).fetchone()
    return (row["instructions"] or "").strip() or None if row else None


def list_projects() -> list[dict]:
    with _conn() as conn:
        return [_row_to_project(r) for r in conn.execute("SELECT * FROM projects ORDER BY created_at DESC").fetchall()]


def delete_project(project_id: str) -> None:
    with _conn() as conn:
        conn.execute("UPDATE conversations SET project_id = NULL WHERE project_id = ?", (project_id,))
        conn.execute("UPDATE memories SET project_id = NULL WHERE project_id = ?", (project_id,))
        conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))


def _row_to_conversation(r: sqlite3.Row) -> dict:
    d = dict(r)
    try:
        d["tags"] = json.loads(d.get("tags") or "[]")
    except (TypeError, ValueError):
        d["tags"] = []
    d["pinned"] = bool(d.get("pinned"))
    d["archived"] = bool(d.get("archived"))
    return d


def set_conversations_archived(ids: list[str], archived: bool) -> int:
    with _conn() as conn:
        cur = conn.executemany("UPDATE conversations SET archived = ? WHERE id = ?",
                               [(1 if archived else 0, i) for i in ids])
        return cur.rowcount


def get_conversation(conversation_id: str) -> dict | None:
    with _conn() as conn:
        row = conn.execute("SELECT * FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
        return _row_to_conversation(row) if row else None


def list_conversations() -> list[dict]:
    with _conn() as conn:
        rows = conn.execute(
            # Pinned conversations float to the top, most-recent-first
            # within each group.
            "SELECT * FROM conversations ORDER BY pinned DESC, updated_at DESC"
        ).fetchall()
        return [_row_to_conversation(r) for r in rows]


def set_conversation_pinned(conversation_id: str, pinned: bool) -> None:
    with _conn() as conn:
        conn.execute("UPDATE conversations SET pinned = ? WHERE id = ?", (1 if pinned else 0, conversation_id))


def set_conversation_tags(conversation_id: str, tags: list[str]) -> None:
    with _conn() as conn:
        conn.execute("UPDATE conversations SET tags = ? WHERE id = ?", (json.dumps(tags), conversation_id))


def create_share_link(conversation_id: str) -> str:
    """Issues a fresh share token, replacing any previous one — resharing
    a conversation invalidates its old link rather than accumulating
    live tokens nobody remembers granting."""
    token = uuid.uuid4().hex
    with _conn() as conn:
        conn.execute("UPDATE conversations SET share_token = ? WHERE id = ?", (token, conversation_id))
    return token


def revoke_share_link(conversation_id: str) -> None:
    with _conn() as conn:
        conn.execute("UPDATE conversations SET share_token = NULL WHERE id = ?", (conversation_id,))


def get_conversation_by_share_token(token: str) -> dict | None:
    with _conn() as conn:
        row = conn.execute("SELECT * FROM conversations WHERE share_token = ?", (token,)).fetchone()
        return _row_to_conversation(row) if row else None


def get_project_agent_mode(project_id: str | None) -> str | None:
    if not project_id:
        return None
    with _conn() as conn:
        row = conn.execute("SELECT agent_mode FROM projects WHERE id = ?", (project_id,)).fetchone()
        return row["agent_mode"] if row else None


def set_project_agent_mode(project_id: str, agent_mode: str | None) -> None:
    with _conn() as conn:
        conn.execute("UPDATE projects SET agent_mode = ? WHERE id = ?", (agent_mode, project_id))


def list_snippets() -> list[dict]:
    with _conn() as conn:
        rows = conn.execute("SELECT * FROM snippets ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]


def create_snippet(title: str, content: str) -> dict:
    sid = str(uuid.uuid4())
    now = time.time()
    with _conn() as conn:
        conn.execute(
            "INSERT INTO snippets (id, title, content, created_at) VALUES (?, ?, ?, ?)",
            (sid, title, content, now),
        )
    return {"id": sid, "title": title, "content": content, "created_at": now}


def delete_snippet(snippet_id: str) -> None:
    with _conn() as conn:
        conn.execute("DELETE FROM snippets WHERE id = ?", (snippet_id,))


def _row_to_message(r: sqlite3.Row) -> dict:
    d = dict(r)
    d["attachments"] = json.loads(d["attachments"]) if d["attachments"] else []
    d["sources"] = json.loads(d["sources"]) if d.get("sources") else []
    return d


def get_messages(conversation_id: str, active_only: bool = True) -> list[dict]:
    """Returns the conversation's messages in creation order. With
    `active_only` (the default, and what every existing call site wants:
    context-building, RAG indexing, title generation) this is the
    *current branch* — edited-away or regenerated-over messages are
    hidden. Pass `active_only=False` to see the full tree, e.g. for the
    branch switcher."""
    with _conn() as conn:
        sql = "SELECT * FROM messages WHERE conversation_id = ?"
        if active_only:
            sql += " AND active = 1"
        sql += " ORDER BY created_at ASC"
        rows = conn.execute(sql, (conversation_id,)).fetchall()
        return [_row_to_message(r) for r in rows]


def agent_steps(conversation_id: str) -> dict[str, int]:
    """How many tool calls each agent run in this chat made, by run id (the
    message that started it)."""
    with _conn() as conn:
        rows = conn.execute("SELECT run_id, COUNT(*) AS n FROM tool_calls WHERE conversation_id = ? AND run_id IS NOT NULL"
                            " GROUP BY run_id", (conversation_id,)).fetchall()
    return {r["run_id"]: r["n"] for r in rows}


def get_message(message_id: str) -> dict | None:
    with _conn() as conn:
        row = conn.execute("SELECT * FROM messages WHERE id = ?", (message_id,)).fetchone()
        return _row_to_message(row) if row else None


def get_last_active_message_id(conversation_id: str) -> str | None:
    with _conn() as conn:
        row = conn.execute(
            "SELECT id FROM messages WHERE conversation_id = ? AND active = 1 "
            "ORDER BY created_at DESC LIMIT 1",
            (conversation_id,),
        ).fetchone()
        return row["id"] if row else None


def get_siblings(conversation_id: str, parent_id: str | None) -> list[dict]:
    """All versions of "the message at this point" — every message
    sharing `parent_id`, active or not, oldest first. Length > 1 means
    there's a branch here."""
    with _conn() as conn:
        if parent_id is None:
            rows = conn.execute(
                "SELECT * FROM messages WHERE conversation_id = ? AND parent_id IS NULL "
                "ORDER BY created_at ASC",
                (conversation_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM messages WHERE conversation_id = ? AND parent_id = ? "
                "ORDER BY created_at ASC",
                (conversation_id, parent_id),
            ).fetchall()
        return [_row_to_message(r) for r in rows]


def list_branch_points(conversation_id: str) -> dict[str, list[dict]]:
    """Every point in the tree with more than one version, keyed by
    parent_id ("root" for top-of-conversation branches). Powers the
    branch-switcher UI: it only needs to render at points that actually
    branch."""
    with _conn() as conn:
        rows = conn.execute(
            "SELECT * FROM messages WHERE conversation_id = ? ORDER BY created_at ASC",
            (conversation_id,),
        ).fetchall()
    groups: dict[str, list[dict]] = {}
    for r in rows:
        d = _row_to_message(r)
        key = d["parent_id"] or "root"
        groups.setdefault(key, []).append(d)
    return {k: v for k, v in groups.items() if len(v) > 1}


def _deactivate_subtree(conn: sqlite3.Connection, root_parent_id: str) -> None:
    """Hides an old branch: deactivates every message reachable from
    `root_parent_id` (its children, their children, ...). Does not touch
    `root_parent_id` itself — the caller decides that message's fate."""
    frontier = [root_parent_id]
    while frontier:
        rows = conn.execute(
            "SELECT id FROM messages WHERE parent_id IN ({})".format(
                ",".join("?" * len(frontier))
            ),
            frontier,
        ).fetchall()
        ids = [r["id"] for r in rows]
        if not ids:
            return
        conn.execute(
            "UPDATE messages SET active = 0 WHERE id IN ({})".format(",".join("?" * len(ids))),
            ids,
        )
        frontier = ids


def deactivate_subtree(root_parent_id: str) -> None:
    """Public wrapper: hides every message below `root_parent_id` (used
    before creating a new branch there — edit-and-resend, regenerate)."""
    with _conn() as conn:
        _deactivate_subtree(conn, root_parent_id)


def deactivate_root(conversation_id: str) -> None:
    """Same idea as `deactivate_subtree`, for the special case of editing
    the very first message in a conversation — there's no real parent_id
    to pass (it's NULL), so root-level messages need their own path."""
    with _conn() as conn:
        rows = conn.execute(
            "SELECT id FROM messages WHERE conversation_id = ? AND parent_id IS NULL",
            (conversation_id,),
        ).fetchall()
        for r in rows:
            conn.execute("UPDATE messages SET active = 0 WHERE id = ?", (r["id"],))
            _deactivate_subtree(conn, r["id"])


def check_branches(conversation_id: str, repair: bool = False) -> dict:
    """Branch-tree integrity: messages whose parent is missing (or in another
    chat), and levels with zero or several active siblings. With repair,
    orphans are re-attached to the last message before them and each level
    is left with exactly one active message (the newest on the active path)."""
    problems: list[str] = []
    with _conn() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT id, parent_id, active, created_at FROM messages WHERE conversation_id = ? ORDER BY created_at",
            (conversation_id,))]
        ids = {r["id"] for r in rows}
        orphans = [r for r in rows if r["parent_id"] and r["parent_id"] not in ids]
        for o in orphans:
            problems.append(f"message {o['id'][:8]} points at a parent that isn't in this chat")
            if repair:
                before = [r for r in rows if r["created_at"] < o["created_at"] and r["id"] != o["id"]]
                conn.execute("UPDATE messages SET parent_id = ? WHERE id = ?",
                             (before[-1]["id"] if before else None, o["id"]))
                o["parent_id"] = before[-1]["id"] if before else None
        by_parent: dict[str | None, list[dict]] = {}
        for r in rows:
            by_parent.setdefault(r["parent_id"], []).append(r)
        # walk the active path from the root
        level: str | None = None
        seen: set[str] = set()
        while True:
            kids = by_parent.get(level) or []
            if not kids:
                break
            active = [k for k in kids if k["active"]]
            if len(active) != 1:
                problems.append(f"{len(active)} active replies at one point in the chat (should be 1)")
                if repair:
                    keep = active[-1] if active else kids[-1]
                    for k in kids:
                        conn.execute("UPDATE messages SET active = ? WHERE id = ?", (1 if k is keep else 0, k["id"]))
                    active = [keep]
                else:
                    active = active[-1:] or kids[-1:]
            nxt = active[0]["id"]
            if nxt in seen:
                problems.append("the branch tree loops back on itself")
                break
            seen.add(nxt)
            level = nxt
    return {"ok": not problems, "problems": problems, "repaired": bool(problems) and repair}


def set_active_branch(conversation_id: str, message_id: str) -> None:
    """Switches the current branch to `message_id`: activates it,
    deactivates its siblings (and their whole subtrees), then restores
    the continuation *below* it by walking forward and re-activating the
    most-recently-created child at each level — i.e. resuming whatever
    was last being viewed down that path, not just the single message."""
    with _conn() as conn:
        row = conn.execute("SELECT parent_id FROM messages WHERE id = ?", (message_id,)).fetchone()
        if not row:
            return
        parent_id = row["parent_id"]
        siblings = get_siblings(conversation_id, parent_id)
        for sib in siblings:
            if sib["id"] == message_id:
                conn.execute("UPDATE messages SET active = 1 WHERE id = ?", (message_id,))
            else:
                conn.execute("UPDATE messages SET active = 0 WHERE id = ?", (sib["id"],))
                _deactivate_subtree(conn, sib["id"])

        current = message_id
        while True:
            children = conn.execute(
                "SELECT id FROM messages WHERE parent_id = ? ORDER BY created_at DESC",
                (current,),
            ).fetchall()
            if not children:
                break
            latest = children[0]["id"]
            conn.execute("UPDATE messages SET active = 1 WHERE id = ?", (latest,))
            for other in children[1:]:
                conn.execute("UPDATE messages SET active = 0 WHERE id = ?", (other["id"],))
                _deactivate_subtree(conn, other["id"])
            current = latest


def add_message(
    conversation_id: str,
    role: str,
    content: str,
    model: str | None = None,
    route_role: str | None = None,
    route_reason: str | None = None,
    attachments: list | None = None,
    parent_id: str | None = None,
    created_at: float | None = None,
    speaker_persona_id: str | None = None,
    sources: list[dict] | None = None,
) -> dict:
    mid = str(uuid.uuid4())
    now = created_at if created_at is not None else time.time()
    with _conn() as conn:
        conn.execute(
            """INSERT INTO messages
               (id, conversation_id, role, content, model, route_role, route_reason,
                attachments, created_at, parent_id, active, speaker_persona_id, sources)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)""",
            (mid, conversation_id, role, content, model, route_role, route_reason,
             json.dumps(attachments or []), now, parent_id, speaker_persona_id, json.dumps(sources) if sources else None),
        )
        conn.execute(
            "UPDATE conversations SET updated_at = ? WHERE id = ?", (now, conversation_id)
        )
    return {
        "id": mid, "conversation_id": conversation_id, "role": role, "content": content,
        "model": model, "route_role": route_role, "route_reason": route_reason,
        "attachments": attachments or [], "created_at": now, "parent_id": parent_id, "active": 1,
        "speaker_persona_id": speaker_persona_id, "sources": sources or [],
    }


def rename_conversation(conversation_id: str, title: str) -> None:
    with _conn() as conn:
        conn.execute(
            "UPDATE conversations SET title = ?, updated_at = ? WHERE id = ?",
            (title, time.time(), conversation_id),
        )


def set_conversation_workdir(conversation_id: str, workdir: str | None) -> None:
    with _conn() as conn:
        conn.execute(
            "UPDATE conversations SET workdir = ? WHERE id = ?", (workdir, conversation_id)
        )


def get_conversation_workdir(conversation_id: str) -> str | None:
    with _conn() as conn:
        row = conn.execute(
            "SELECT workdir FROM conversations WHERE id = ?", (conversation_id,)
        ).fetchone()
        return row["workdir"] if row else None


def save_agent_checkpoint(conversation_id: str, state: str, model: str | None, iterations_used: int) -> None:
    import time
    with _conn() as conn:
        conn.execute(
            """INSERT INTO agent_checkpoints (conversation_id, state, model, iterations_used, created_at)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(conversation_id) DO UPDATE SET
                 state = excluded.state, model = excluded.model,
                 iterations_used = excluded.iterations_used, created_at = excluded.created_at""",
            (conversation_id, state, model, iterations_used, time.time()),
        )


def get_agent_checkpoint(conversation_id: str) -> dict | None:
    with _conn() as conn:
        row = conn.execute(
            "SELECT * FROM agent_checkpoints WHERE conversation_id = ?", (conversation_id,)
        ).fetchone()
        return dict(row) if row else None


def clear_agent_checkpoint(conversation_id: str) -> None:
    with _conn() as conn:
        conn.execute("DELETE FROM agent_checkpoints WHERE conversation_id = ?", (conversation_id,))


def delete_conversation(conversation_id: str) -> str | None:
    """Every delete below goes to the trash and returns the trash entry's id
    (None if there was nothing to keep). See trash_service."""
    from app.services import trash_service
    return trash_service.delete_chat(conversation_id)


def delete_message(conversation_id: str, message_id: str) -> tuple[int, str | None]:
    """Delete a message and everything downstream of it (its whole subtree in
    the parent/active branching model) — you can't keep a reply whose prompt
    is gone. Returns the number deleted and the trash entry's id. FTS is kept
    in sync by the messages_fts delete trigger."""
    from app.services import trash_service
    with _conn() as conn:
        # BFS the subtree by parent_id.
        to_delete: list[str] = []
        frontier = [message_id]
        while frontier:
            mid = frontier.pop()
            to_delete.append(mid)
            rows = conn.execute(
                "SELECT id FROM messages WHERE conversation_id = ? AND parent_id = ?",
                (conversation_id, mid),
            ).fetchall()
            frontier.extend(r["id"] for r in rows)
    return len(to_delete), trash_service.delete_messages(conversation_id, to_delete)


def record_skill_run(
    conversation_id: str, signature: str, tool_sequence: list[str], prompt_template: str
) -> dict | None:
    """Called once per completed agent turn with that turn's ordered tool-name
    signature. The first time a signature is seen it's just noted; the second
    time the exact same sequence recurs, it's auto-promoted into a saved
    skill — that repetition is the signal a real reusable playbook exists.
    Returns the newly-created skill dict, or None if nothing new was saved."""
    with _conn() as conn:
        existing = conn.execute("SELECT * FROM skills WHERE signature = ?", (signature,)).fetchone()
        if existing:
            conn.execute(
                "UPDATE skills SET use_count = use_count + 1 WHERE signature = ?", (signature,)
            )
            return None
        # Heuristic promotion: a distinctive (2+ step) sequence recurring at
        # all is worth surfacing; single-tool sequences are too generic.
        if len(tool_sequence) < 2:
            return None
        seen_before = conn.execute(
            "SELECT value FROM schema_meta WHERE key = ?", (f"skillseen:{signature}",)
        ).fetchone()
        if not seen_before:
            conn.execute(
                "INSERT OR REPLACE INTO schema_meta (key, value) VALUES (?, ?)",
                (f"skillseen:{signature}", conversation_id),
            )
            return None
        skill_id = str(uuid.uuid4())
        name = " → ".join(tool_sequence[:4]) + ("…" if len(tool_sequence) > 4 else "")
        now = time.time()
        conn.execute(
            """INSERT INTO skills
               (id, name, description, signature, prompt_template, tool_sequence,
                source_conversation_id, auto_detected, use_count, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, 1, 2, ?)""",
            (skill_id, name, f"Auto-detected: repeats the {len(tool_sequence)}-step "
             f"{'/'.join(tool_sequence)} sequence.", signature, prompt_template,
             json.dumps(tool_sequence), conversation_id, now),
        )
        return {
            "id": skill_id, "name": name, "signature": signature,
            "prompt_template": prompt_template, "tool_sequence": tool_sequence,
            "source_conversation_id": conversation_id, "auto_detected": 1,
            "use_count": 2, "created_at": now,
        }


def record_skill_correction(
    conversation_id: str, failure: str, recovery_sequence: list[str], prompt_template: str
) -> dict | None:
    """Error-driven self-scripting: a tool call failed mid-turn, but the
    agent kept going and still reached a real answer via some other
    sequence. That recovery path — what actually worked after the
    failure — is saved immediately (no repeat-detection wait, since the
    within-turn recovery is itself the valuable signal), so a similar
    future task can skip straight past the dead end."""
    if not failure or len(recovery_sequence) < 1:
        return None
    signature = f"correction:{failure[:60]}|{'|'.join(recovery_sequence)}"
    with _conn() as conn:
        existing = conn.execute("SELECT id FROM skills WHERE signature = ?", (signature,)).fetchone()
        if existing:
            conn.execute("UPDATE skills SET use_count = use_count + 1 WHERE signature = ?", (signature,))
            return None
        skill_id = str(uuid.uuid4())
        name = f"Recovery: {failure.split(':')[0]} failed → {' → '.join(recovery_sequence[:3])}"
        now = time.time()
        conn.execute(
            """INSERT INTO skills
               (id, name, description, signature, prompt_template, tool_sequence,
                source_conversation_id, auto_detected, use_count, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, 1, 1, ?)""",
            (skill_id, name, f"Auto-detected correction: after '{failure}' failed, "
             f"this sequence worked instead: {'/'.join(recovery_sequence)}.",
             signature, prompt_template, json.dumps(recovery_sequence), conversation_id, now),
        )
        return {
            "id": skill_id, "name": name, "signature": signature,
            "prompt_template": prompt_template, "tool_sequence": recovery_sequence,
            "source_conversation_id": conversation_id, "auto_detected": 1,
            "use_count": 1, "created_at": now,
        }


def list_skills() -> list[dict]:
    with _conn() as conn:
        rows = conn.execute("SELECT * FROM skills ORDER BY use_count DESC, created_at DESC").fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["tool_sequence"] = json.loads(d["tool_sequence"])
        out.append(d)
    return out


def delete_skill(skill_id: str) -> None:
    with _conn() as conn:
        conn.execute("DELETE FROM skills WHERE id = ?", (skill_id,))


def save_skill_manual(name: str, prompt_template: str, description: str = "") -> dict:
    with _conn() as conn:
        skill_id = str(uuid.uuid4())
        signature = f"manual:{skill_id}"
        now = time.time()
        conn.execute(
            """INSERT INTO skills
               (id, name, description, signature, prompt_template, tool_sequence,
                source_conversation_id, auto_detected, use_count, created_at)
               VALUES (?, ?, ?, ?, ?, '[]', NULL, 0, 0, ?)""",
            (skill_id, name, description, signature, prompt_template, now),
        )
    return {
        "id": skill_id, "name": name, "description": description, "signature": signature,
        "prompt_template": prompt_template, "tool_sequence": [], "auto_detected": 0,
        "use_count": 0, "created_at": now,
    }


def create_calendar_event(
    title: str, start_ts: float, end_ts: float | None = None, description: str = "",
    all_day: bool = False, source_conversation_id: str | None = None,
) -> dict:
    eid = str(uuid.uuid4())
    now = time.time()
    with _conn() as conn:
        conn.execute(
            """INSERT INTO calendar_events
               (id, title, description, start_ts, end_ts, all_day, source_conversation_id, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (eid, title, description, start_ts, end_ts, 1 if all_day else 0, source_conversation_id, now),
        )
    return {
        "id": eid, "title": title, "description": description, "start_ts": start_ts,
        "end_ts": end_ts, "all_day": 1 if all_day else 0,
        "source_conversation_id": source_conversation_id, "created_at": now,
    }


def list_calendar_events(from_ts: float | None = None, to_ts: float | None = None) -> list[dict]:
    with _conn() as conn:
        sql = "SELECT * FROM calendar_events WHERE 1=1"
        params: list = []
        if from_ts is not None:
            sql += " AND (end_ts IS NULL AND start_ts >= ? OR end_ts >= ?)"
            params += [from_ts, from_ts]
        if to_ts is not None:
            sql += " AND start_ts <= ?"
            params.append(to_ts)
        sql += " ORDER BY start_ts ASC"
        return [dict(r) for r in conn.execute(sql, params).fetchall()]


def delete_calendar_event(event_id: str) -> str | None:
    from app.services import trash_service
    return trash_service.delete_event(event_id)


def create_note(content: str, color: str = "default") -> dict:
    nid = str(uuid.uuid4())
    now = time.time()
    with _conn() as conn:
        conn.execute(
            "INSERT INTO notes (id, content, color, pinned, created_at, updated_at) VALUES (?, ?, ?, 0, ?, ?)",
            (nid, content, color, now, now),
        )
    return {"id": nid, "content": content, "color": color, "pinned": 0, "created_at": now, "updated_at": now}


def list_notes(q: str = "") -> list[dict]:
    with _conn() as conn:
        if q.strip():
            rows = conn.execute("SELECT * FROM notes WHERE lower(content) LIKE ? ORDER BY pinned DESC, updated_at DESC",
                                (f"%{q.strip().lower()}%",)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM notes ORDER BY pinned DESC, updated_at DESC").fetchall()
        return [dict(r) for r in rows]


NOTE_VERSIONS_KEPT = 20


def note_versions(note_id: str) -> list[dict]:
    with _conn() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM note_versions WHERE note_id = ? ORDER BY saved_at DESC", (note_id,))]


def restore_note_version(note_id: str, version_id: str) -> bool:
    with _conn() as conn:
        r = conn.execute("SELECT content FROM note_versions WHERE id = ? AND note_id = ?", (version_id, note_id)).fetchone()
    if not r:
        return False
    update_note(note_id, content=r["content"])
    return True


def update_note(note_id: str, content: str | None = None, color: str | None = None, pinned: bool | None = None) -> None:
    fields: list[str] = []
    params: list[Any] = []
    if content is not None:
        # Keep the text being replaced, so an edit can be undone later.
        with _conn() as conn:
            prev = conn.execute("SELECT content, updated_at FROM notes WHERE id = ?", (note_id,)).fetchone()
            if prev and prev["content"] != content:
                conn.execute("INSERT INTO note_versions (id, note_id, content, saved_at) VALUES (?, ?, ?, ?)",
                             (str(uuid.uuid4()), note_id, prev["content"], prev["updated_at"]))
                conn.execute(
                    "DELETE FROM note_versions WHERE note_id = ? AND id NOT IN (SELECT id FROM note_versions"
                    " WHERE note_id = ? ORDER BY saved_at DESC LIMIT ?)", (note_id, note_id, NOTE_VERSIONS_KEPT))
        fields.append("content = ?")
        params.append(content)
    if color is not None:
        fields.append("color = ?")
        params.append(color)
    if pinned is not None:
        fields.append("pinned = ?")
        params.append(1 if pinned else 0)
    if not fields:
        return
    fields.append("updated_at = ?")
    params.append(time.time())
    params.append(note_id)
    with _conn() as conn:
        conn.execute(f"UPDATE notes SET {', '.join(fields)} WHERE id = ?", params)


def delete_note(note_id: str) -> str | None:
    from app.services import trash_service
    return trash_service.delete_note(note_id)


TODO_STATUSES = ("todo", "in_progress", "done")


def create_todo(text: str, due_ts: float | None = None, status: str = "todo", priority: int = 0,
                project: str | None = None) -> dict:
    tid = str(uuid.uuid4())
    now = time.time()
    done = 1 if status == "done" else 0
    priority = max(0, min(3, int(priority or 0)))
    project = (project or "").strip() or None
    with _conn() as conn:
        conn.execute(
            "INSERT INTO todos (id, text, done, due_ts, created_at, updated_at, status, priority, project)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (tid, text, done, due_ts, now, now, status, priority, project),
        )
    return {"id": tid, "text": text, "done": done, "due_ts": due_ts, "created_at": now,
            "updated_at": now, "status": status, "priority": priority, "project": project}


def list_todos(q: str = "", project: str | None = None) -> list[dict]:
    sql = "SELECT * FROM todos WHERE 1=1"
    args: list[Any] = []
    if q.strip():
        sql += " AND lower(text) LIKE ?"
        args.append(f"%{q.strip().lower()}%")
    if project:
        sql += " AND project = ?"
        args.append(project)
    sql += " ORDER BY done ASC, priority DESC, (due_ts IS NULL), due_ts ASC, created_at DESC"
    with _conn() as conn:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]


def todo_projects() -> list[str]:
    with _conn() as conn:
        return [r[0] for r in conn.execute("SELECT DISTINCT project FROM todos WHERE project IS NOT NULL ORDER BY project")]


def update_todo(todo_id: str, text: str | None = None, done: bool | None = None,
                 due_ts: float | str | None = "__unset__", status: str | None = None,
                 priority: int | None = None, project: str | None = "__unset__") -> None:
    # due_ts's default is the sentinel string "__unset__", not None, so
    # "explicitly clear the due date" (None) can be distinguished from
    # "caller didn't touch this field at all" — both app/api/chat.py and
    # app/services/agent_service.py pass this exact literal when the
    # field is absent from their request/args, so it's a real external
    # contract, not just an internal default.
    fields: list[str] = []
    params: list[Any] = []
    if text is not None:
        fields.append("text = ?")
        params.append(text)
    if status is not None:
        # The Kanban status and the legacy done checkbox stay in sync —
        # dragging a card to "Done" checks it off, checking it off moves
        # it to "Done", regardless of which UI made the change.
        fields.append("status = ?")
        params.append(status)
        fields.append("done = ?")
        params.append(1 if status == "done" else 0)
    elif done is not None:
        fields.append("done = ?")
        params.append(1 if done else 0)
        fields.append("status = ?")
        params.append("done" if done else "todo")
    if due_ts != "__unset__":
        fields.append("due_ts = ?")
        params.append(due_ts)
    if priority is not None:
        fields.append("priority = ?")
        params.append(max(0, min(3, int(priority))))
    if project != "__unset__":
        fields.append("project = ?")
        params.append((project or "").strip() or None)
    if not fields:
        return
    fields.append("updated_at = ?")
    params.append(time.time())
    params.append(todo_id)
    with _conn() as conn:
        conn.execute(f"UPDATE todos SET {', '.join(fields)} WHERE id = ?", params)


def delete_todo(todo_id: str) -> str | None:
    from app.services import trash_service
    return trash_service.delete_todo(todo_id)


def is_email_flagged_seen(message_id: str) -> bool:
    with _conn() as conn:
        row = conn.execute("SELECT 1 FROM email_flags WHERE message_id = ?", (message_id,)).fetchone()
        return row is not None


def record_email_flag(message_id: str, subject: str, sender: str, reason: str, urgent: bool) -> None:
    with _conn() as conn:
        conn.execute(
            """INSERT OR IGNORE INTO email_flags
               (message_id, subject, sender, reason, urgent, seen, flagged_at)
               VALUES (?, ?, ?, ?, ?, 0, ?)""",
            (message_id, subject, sender, reason, 1 if urgent else 0, time.time()),
        )


def list_urgent_email_flags(unseen_only: bool = True) -> list[dict]:
    with _conn() as conn:
        sql = "SELECT * FROM email_flags WHERE urgent = 1"
        if unseen_only:
            sql += " AND seen = 0"
        sql += " ORDER BY flagged_at DESC"
        return [dict(r) for r in conn.execute(sql).fetchall()]


def mark_email_flags_seen() -> None:
    with _conn() as conn:
        conn.execute("UPDATE email_flags SET seen = 1 WHERE seen = 0")


def create_research_report(conversation_id: str | None, query: str, answer: str, sources: list[dict],
                           parent_id: str | None = None) -> dict:
    rid = str(uuid.uuid4())
    now = time.time()
    with _conn() as conn:
        conn.execute(
            "INSERT INTO research_reports (id, conversation_id, query, answer, sources, created_at, parent_id, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (rid, conversation_id, query, answer, json.dumps(sources), now, parent_id, now),
        )
    return get_research_report(rid)  # type: ignore[return-value]


def _research_row(row) -> dict:
    d = dict(row)
    d["sources"] = json.loads(d["sources"])
    try:
        d["claims"] = json.loads(d["claims"]) if d.get("claims") else None
    except (TypeError, ValueError):
        d["claims"] = None
    return d


def update_research_report(report_id: str, notes: str | None = None, claims: list | None = None) -> None:
    sets: list[str] = ["updated_at = ?"]
    args: list[Any] = [time.time()]
    if notes is not None:
        sets.append("notes = ?")
        args.append(notes)
    if claims is not None:
        sets.append("claims = ?")
        args.append(json.dumps(claims))
    with _conn() as conn:
        conn.execute(f"UPDATE research_reports SET {', '.join(sets)} WHERE id = ?", (*args, report_id))


def list_research_reports() -> list[dict]:
    with _conn() as conn:
        rows = conn.execute("SELECT * FROM research_reports ORDER BY created_at DESC").fetchall()
    return [_research_row(r) for r in rows]


def get_research_report(report_id: str) -> dict | None:
    with _conn() as conn:
        row = conn.execute("SELECT * FROM research_reports WHERE id = ?", (report_id,)).fetchone()
    return _research_row(row) if row else None


def delete_research_report(report_id: str) -> str | None:
    from app.services import trash_service
    return trash_service.delete_report(report_id)


def set_group_personas(conversation_id: str, persona_ids: list[str] | None) -> None:
    value = json.dumps(persona_ids) if persona_ids else None
    with _conn() as conn:
        conn.execute("UPDATE conversations SET group_persona_ids = ? WHERE id = ?", (value, conversation_id))


def get_group_personas(conversation_id: str) -> list[str]:
    with _conn() as conn:
        row = conn.execute(
            "SELECT group_persona_ids FROM conversations WHERE id = ?", (conversation_id,)
        ).fetchone()
    if not row or not row["group_persona_ids"]:
        return []
    try:
        return json.loads(row["group_persona_ids"])
    except (json.JSONDecodeError, TypeError):
        return []


def record_usage_event(
    model: str, role: str | None, token_count: int, duration_ms: int, first_token_ms: int | None
) -> None:
    with _conn() as conn:
        conn.execute(
            """INSERT INTO usage_events (id, model, role, token_count, duration_ms, first_token_ms, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (str(uuid.uuid4()), model, role, token_count, duration_ms, first_token_ms, time.time()),
        )


def usage_summary(days: int = 14) -> dict:
    """Aggregates usage_events into: overall totals, a per-model
    breakdown, and a daily time series — token throughput and latency
    trends, not just a live snapshot."""
    since = time.time() - days * 86400
    with _conn() as conn:
        totals = conn.execute(
            """SELECT COUNT(*) AS turns, COALESCE(SUM(token_count), 0) AS tokens,
                      COALESCE(AVG(duration_ms), 0) AS avg_duration_ms,
                      COALESCE(AVG(first_token_ms), 0) AS avg_first_token_ms
               FROM usage_events WHERE created_at >= ?""",
            (since,),
        ).fetchone()
        by_model = conn.execute(
            """SELECT model, COUNT(*) AS turns, COALESCE(SUM(token_count), 0) AS tokens,
                      COALESCE(AVG(duration_ms), 0) AS avg_duration_ms
               FROM usage_events WHERE created_at >= ?
               GROUP BY model ORDER BY turns DESC""",
            (since,),
        ).fetchall()
        daily = conn.execute(
            """SELECT date(created_at, 'unixepoch') AS day, COUNT(*) AS turns,
                      COALESCE(SUM(token_count), 0) AS tokens,
                      COALESCE(AVG(duration_ms), 0) AS avg_duration_ms
               FROM usage_events WHERE created_at >= ?
               GROUP BY day ORDER BY day ASC""",
            (since,),
        ).fetchall()
    return {
        "totals": dict(totals),
        "by_model": [dict(r) for r in by_model],
        "daily": [dict(r) for r in daily],
    }


def usage_latency_percentiles(days: int = 14) -> dict:
    """p50/p90/p99 turn latency (duration_ms) across usage events in the
    window. SQLite has no native percentile function, so this fetches the
    sorted values and indexes into them in Python — fine at the "recent
    usage" scale this table sees; not meant to scale to millions of rows."""
    since = time.time() - days * 86400
    with _conn() as conn:
        rows = conn.execute(
            """SELECT duration_ms FROM usage_events
               WHERE created_at >= ? AND duration_ms IS NOT NULL
               ORDER BY duration_ms ASC""",
            (since,),
        ).fetchall()
    values = [r["duration_ms"] for r in rows]
    n = len(values)
    if n == 0:
        return {"count": 0, "p50_ms": None, "p90_ms": None, "p99_ms": None}

    def pct(p: float) -> int:
        idx = min(n - 1, max(0, int(round(p * (n - 1)))))
        return values[idx]

    return {
        "count": n,
        "p50_ms": pct(0.50),
        "p90_ms": pct(0.90),
        "p99_ms": pct(0.99),
    }


def usage_by_model(days: int = 14) -> list[dict]:
    """Per-model comparison: turn count, avg latency, and avg tokens/sec
    (derived from token_count and duration_ms) — sorted by turn count
    descending, real data from recorded usage events."""
    since = time.time() - days * 86400
    with _conn() as conn:
        rows = conn.execute(
            """SELECT model, COUNT(*) AS turns,
                      COALESCE(SUM(token_count), 0) AS tokens,
                      COALESCE(AVG(duration_ms), 0) AS avg_duration_ms,
                      COALESCE(SUM(CASE WHEN duration_ms > 0 THEN token_count * 1000.0 / duration_ms ELSE 0 END), 0) AS tps_sum,
                      COALESCE(SUM(CASE WHEN duration_ms > 0 THEN 1 ELSE 0 END), 0) AS tps_n
               FROM usage_events WHERE created_at >= ?
               GROUP BY model ORDER BY turns DESC""",
            (since,),
        ).fetchall()
    result = []
    for r in rows:
        d = dict(r)
        tps_n = d.pop("tps_n")
        tps_sum = d.pop("tps_sum")
        d["avg_tokens_per_sec"] = round(tps_sum / tps_n, 2) if tps_n else None
        result.append(d)
    return result


def log_routing_override(message: str, auto_role: str, auto_model: str, override_model: str) -> dict:
    """Records that the router auto-picked `auto_model` for `auto_role` but
    the user actually sent the turn to `override_model` instead — the
    self-tuning signal behind Settings -> Model routing's override panel.
    Caller is expected to only call this when the two models actually
    differ (a no-op override isn't a signal)."""
    oid = str(uuid.uuid4())
    now = time.time()
    with _conn() as conn:
        conn.execute(
            """INSERT INTO routing_overrides
               (id, created_at, message, auto_role, auto_model, override_model)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (oid, now, message, auto_role, auto_model, override_model),
        )
    return {
        "id": oid, "created_at": now, "message": message,
        "auto_role": auto_role, "auto_model": auto_model, "override_model": override_model,
    }


def routing_override_summary(days: int = 30) -> list[dict]:
    """Groups recent overrides by (role, auto-picked model, model the user
    switched to) with a count — "for role X, you overrode Y to Z N times
    in the last `days` days", newest/most-frequent first. Pure
    frequency-counting over locally stored data, no ML involved."""
    since = time.time() - days * 86400
    with _conn() as conn:
        rows = conn.execute(
            """SELECT auto_role, auto_model, override_model, COUNT(*) AS count,
                      MAX(created_at) AS last_seen
               FROM routing_overrides
               WHERE created_at >= ?
               GROUP BY auto_role, auto_model, override_model
               ORDER BY count DESC, last_seen DESC""",
            (since,),
        ).fetchall()
        return [dict(r) for r in rows]


def dominant_override_model(role: str, days: int = 30, min_count: int = 3) -> str | None:
    """Looks for a repeated, consistent override pattern for `role`: if one
    `override_model` accounts for at least `min_count` overrides AND a clear
    majority (>60%) of all overrides recorded for that role in the last
    `days` days, returns that model name so the router can learn from it.
    Deliberately conservative — a single override, or a role with overrides
    split across several different models, returns None so a fresh install
    (or a noisy history) doesn't change routing behavior at all."""
    since = time.time() - days * 86400
    with _conn() as conn:
        rows = conn.execute(
            """SELECT override_model, COUNT(*) AS count
               FROM routing_overrides
               WHERE auto_role = ? AND created_at >= ?
               GROUP BY override_model
               ORDER BY count DESC""",
            (role, since),
        ).fetchall()
    if not rows:
        return None
    total = sum(r["count"] for r in rows)
    top = rows[0]
    if top["count"] < min_count:
        return None
    if top["count"] / total <= 0.6:
        return None
    return top["override_model"]


_FILTER = re.compile(r"\b(from|model|after|before|project):(\"[^\"]+\"|\S+)", re.I)


def parse_search(q: str) -> tuple[str, str, list]:
    """Split filter words out of a search: from:me|zenith, model:<name>,
    after:/before:YYYY-MM-DD, project:<name>. Returns (text, extra SQL, args)."""
    import datetime as _dt

    sql: str = ""
    args: list[object] = []
    for key, val in _FILTER.findall(q or ""):
        key, val = key.lower(), val.strip('"')
        if key == "from":
            role = "user" if val.lower() in ("me", "user", "you") else "assistant"
            sql += " AND m.role = ?"
            args.append(role)
        elif key == "model":
            sql += " AND lower(COALESCE(m.model, '')) LIKE ?"
            args.append(f"%{val.lower()}%")
        elif key in ("after", "before"):
            try:
                ts = _dt.datetime.fromisoformat(val).timestamp()
            except ValueError:
                continue
            sql += " AND m.created_at >= ?" if key == "after" else " AND m.created_at < ?"
            args.append(ts if key == "after" else ts + 86400)
        elif key == "project":
            sql += " AND c.project_id IN (SELECT id FROM projects WHERE lower(name) LIKE ?)"
            args.append(f"%{val.lower()}%")
    text = " ".join(_FILTER.sub(" ", q or "").split())
    return text, sql, args


def search_conversations(q: str) -> list[dict]:
    """Full-text search over message content. Returns distinct
    conversations with the matching snippet and message count. Uses
    SQLite FTS5 when available, falling back to a LIKE scan otherwise
    (or when FTS5 returns no hits for a prefix/stemming mismatch).
    Filter words narrow it down — see parse_search."""
    if not q or not q.strip():
        return []
    term, fsql, fargs = parse_search(q)
    if not term and not fsql:
        return []
    with _conn() as conn:
        if not term:
            rows = conn.execute(
                f"""SELECT m.conversation_id, c.title, substr(m.content, 1, 200) AS snip,
                       COUNT(*) AS hits, MAX(m.created_at) AS last_at
                FROM messages m JOIN conversations c ON c.id = m.conversation_id
                WHERE 1=1 {fsql} GROUP BY m.conversation_id ORDER BY last_at DESC LIMIT 50""",  # noqa: S608
                fargs).fetchall()
            return [dict(r) for r in rows]
        # FTS5 path (prefix match so "tomato" finds "tomatoes").
        try:
            fts_query = term.replace('"', '""')
            rows = conn.execute(
                f"""
                SELECT m.conversation_id, c.title, snippet(messages_fts, 0, '<mark>', '</mark>', '…', 12) AS snip,
                       COUNT(*) AS hits, MAX(m.created_at) AS last_at
                FROM messages_fts
                JOIN messages m ON m.rowid = messages_fts.rowid
                JOIN conversations c ON c.id = m.conversation_id
                WHERE messages_fts MATCH ? {fsql}
                GROUP BY m.conversation_id
                ORDER BY last_at DESC
                LIMIT 50
                """,
                (fts_query, *fargs),
            ).fetchall()
            if rows:
                return [dict(r) for r in rows]
        except sqlite3.Error as exc:
            log.debug("search.fts5_query_failed", error=str(exc))
        # Fallback: LIKE scan (also covers no-FTS5 builds and zero FTS hits).
        like = f"%{term}%"
        rows = conn.execute(
            f"""
            SELECT m.conversation_id, c.title, substr(m.content, 1, 200) AS snip,
                   COUNT(*) AS hits, MAX(m.created_at) AS last_at
            FROM messages m
            JOIN conversations c ON c.id = m.conversation_id
            WHERE m.content LIKE ? {fsql}
            GROUP BY m.conversation_id
            ORDER BY last_at DESC
            LIMIT 50
            """,
            (like, *fargs),
        ).fetchall()
        return [dict(r) for r in rows]


def search_documents(q: str) -> list[dict]:
    """Match uploaded documents by filename or by the text of their indexed
    chunks (source_kind='document', source_id=attachment id). Returns one
    row per document with a snippet from the first matching chunk."""
    if not q or not q.strip():
        return []
    like = f"%{q.strip()}%"
    with _conn() as conn:
        rows = conn.execute(
            """
            SELECT a.id, a.filename, a.kind, a.conversation_id,
                   (SELECT substr(ch.text, 1, 160) FROM chunks ch
                    WHERE ch.source_kind = 'document' AND ch.source_id = a.id
                      AND ch.text LIKE ? LIMIT 1) AS snip
            FROM attachments a
            WHERE a.filename LIKE ?
               OR EXISTS (SELECT 1 FROM chunks ch
                          WHERE ch.source_kind = 'document' AND ch.source_id = a.id
                            AND ch.text LIKE ?)
            ORDER BY a.created_at DESC
            LIMIT 20
            """,
            (like, like, like),
        ).fetchall()
        return [dict(r) for r in rows]


def search_memories(q: str) -> list[dict]:
    """Match stored memories by content."""
    if not q or not q.strip():
        return []
    like = f"%{q.strip()}%"
    with _conn() as conn:
        rows = conn.execute(
            """
            SELECT id, content, category, enabled
            FROM memories
            WHERE content LIKE ?
            ORDER BY updated_at DESC
            LIMIT 20
            """,
            (like,),
        ).fetchall()
        return [dict(r) for r in rows]


def search_notes(q: str) -> list[dict]:
    if not q or not q.strip():
        return []
    like = f"%{q.strip()}%"
    with _conn() as conn:
        rows = conn.execute(
            "SELECT id, content, color, pinned FROM notes WHERE content LIKE ? ORDER BY updated_at DESC LIMIT 20",
            (like,),
        ).fetchall()
        return [dict(r) for r in rows]


def search_todos(q: str) -> list[dict]:
    if not q or not q.strip():
        return []
    like = f"%{q.strip()}%"
    with _conn() as conn:
        rows = conn.execute(
            "SELECT id, text, done, due_ts FROM todos WHERE text LIKE ? ORDER BY created_at DESC LIMIT 20",
            (like,),
        ).fetchall()
        return [dict(r) for r in rows]


def search_calendar_events(q: str) -> list[dict]:
    if not q or not q.strip():
        return []
    like = f"%{q.strip()}%"
    with _conn() as conn:
        rows = conn.execute(
            """SELECT id, title, description, start_ts FROM calendar_events
               WHERE title LIKE ? OR description LIKE ? ORDER BY start_ts DESC LIMIT 20""",
            (like, like),
        ).fetchall()
        return [dict(r) for r in rows]


def search_research_reports(q: str) -> list[dict]:
    if not q or not q.strip():
        return []
    like = f"%{q.strip()}%"
    with _conn() as conn:
        rows = conn.execute(
            """SELECT id, query, answer, created_at FROM research_reports
               WHERE query LIKE ? OR answer LIKE ? ORDER BY created_at DESC LIMIT 20""",
            (like, like),
        ).fetchall()
        return [dict(r) for r in rows]


def search_all(q: str) -> dict:
    """Unified search: conversations (message content), documents (filename
    + chunk text), memories, notes, to-dos, calendar events, and research
    reports — everything the sidebar search bar can jump you to, in one call."""
    text, fsql, _ = parse_search(q)
    other = "" if fsql else text  # filter words only narrow chats
    return {
        "conversations": search_conversations(q),
        "documents": search_documents(other) if other else [],
        "memories": search_memories(other) if other else [],
        "notes": search_notes(other) if other else [],
        "todos": search_todos(other) if other else [],
        "calendar_events": search_calendar_events(other) if other else [],
        "research_reports": search_research_reports(other) if other else [],
    }
