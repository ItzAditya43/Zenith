"""Lightweight ordered migration runner.

Keeps `zenith.db` upgradeable across versions without dropping data. Each
migration is a tuple `(version, name, callable)` where the callable takes
a `sqlite3.Connection` and applies forward-only changes.

The first time this runs, the baseline migration records the original
schema so even pre-migration databases upgrade cleanly.
"""
from __future__ import annotations

import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from app.core.config import db_path as _db_path
from app.core.logging import get_logger

log = get_logger(__name__)


def _baseline(conn: sqlite3.Connection) -> None:
    """Captures the original conversations/messages schema. Idempotent."""
    conn.executescript(
        """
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
    )


def _attachments_table(conn: sqlite3.Connection) -> None:
    """Persist upload metadata so it survives backend restarts."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS attachments (
            id TEXT PRIMARY KEY,
            filename TEXT NOT NULL,
            path TEXT NOT NULL,
            mime_type TEXT,
            size INTEGER NOT NULL,
            kind TEXT NOT NULL,
            conversation_id TEXT,
            message_id TEXT,
            created_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_attachments_conversation
            ON attachments(conversation_id);
        """
    )


def _fts5_index(conn: sqlite3.Connection) -> None:
    """SQLite FTS5 virtual table over message content for fast
    sidebar search. The Python `sqlite3` module doesn't always have FTS5
    compiled in (e.g. some slim distros), so we probe first; if it's
    missing we record the migration as applied but skip the index — the
    search route falls back to a LIKE scan in that case."""
    try:
        conn.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5("
            "content, content_rowid='rowid', tokenize='unicode61')"
        )
    except sqlite3.OperationalError as exc:
        log.warning("migration.fts5_unavailable", error=str(exc))
        # Tag the schema with a row that lets the app know FTS5 is off.
        try:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_meta (key TEXT PRIMARY KEY, value TEXT)"
            )
            conn.execute(
                "INSERT OR REPLACE INTO schema_meta (key, value) VALUES ('fts5_available', '0')"
            )
        except sqlite3.Error as exc2:
            log.warning("migration.fts5_meta_write_failed", error=str(exc2))
        return
    # Record the success so the app can take the FTS path confidently.
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_meta (key TEXT PRIMARY KEY, value TEXT)"
        )
        conn.execute(
            "INSERT OR REPLACE INTO schema_meta (key, value) VALUES ('fts5_available', '1')"
        )
    except sqlite3.Error as exc:
        log.warning("migration.fts5_meta_write_failed", error=str(exc))
    # Triggers: separate execute calls so a single failure doesn't
    # abort the whole migration. The triggers are pure indexing glue.
    conn.execute(
        """CREATE TRIGGER IF NOT EXISTS messages_ai AFTER INSERT ON messages BEGIN
            INSERT INTO messages_fts(rowid, content) VALUES (new.rowid, new.content);
        END;"""
    )
    conn.execute(
        """CREATE TRIGGER IF NOT EXISTS messages_ad AFTER DELETE ON messages BEGIN
            DELETE FROM messages_fts WHERE rowid = old.rowid;
        END;"""
    )
    conn.execute(
        """CREATE TRIGGER IF NOT EXISTS messages_au AFTER UPDATE ON messages BEGIN
            DELETE FROM messages_fts WHERE rowid = old.rowid;
            INSERT INTO messages_fts(rowid, content) VALUES (new.rowid, new.content);
        END;"""
    )


def _memories_table(conn: sqlite3.Connection) -> None:
    """Long-term user memory: small, durable facts extracted from chats
    ("prefers metric units", "works on a project called zenith") that get
    injected into the system prompt of every turn."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS memories (
            id TEXT PRIMARY KEY,
            content TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'fact',
            source_conversation_id TEXT,
            enabled INTEGER NOT NULL DEFAULT 1,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        );
        CREATE UNIQUE INDEX IF NOT EXISTS idx_memories_content
            ON memories(content);
        """
    )


def _tool_calls_table(conn: sqlite3.Connection) -> None:
    """Full audit trail for agent tool use: every bash/file/web call the
    model makes, its args, approval status, and result. Nothing the agent
    does is invisible — this table is what backs the Settings audit log
    and the inline tool-call cards in the chat transcript."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS tool_calls (
            id TEXT PRIMARY KEY,
            conversation_id TEXT NOT NULL,
            tool TEXT NOT NULL,
            args TEXT NOT NULL,
            risk TEXT NOT NULL DEFAULT 'safe',
            status TEXT NOT NULL DEFAULT 'pending',
            result TEXT,
            created_at REAL NOT NULL,
            resolved_at REAL
        );
        CREATE INDEX IF NOT EXISTS idx_tool_calls_conversation
            ON tool_calls(conversation_id);
        """
    )


def _personas_table(conn: sqlite3.Connection) -> None:
    """Named, switchable system-prompt presets ("coding buddy", "blunt
    editor") — an alternative to the one global system prompt. A
    conversation with persona_id set uses that persona's prompt instead
    of the global one."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS personas (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            icon TEXT,
            system_prompt TEXT NOT NULL,
            created_at REAL NOT NULL
        );
        """
    )
    cur = conn.cursor()
    cols = [r[1] for r in cur.execute("PRAGMA table_info(conversations)").fetchall()]
    if "persona_id" not in cols:
        cur.execute("ALTER TABLE conversations ADD COLUMN persona_id TEXT")


def _message_branching(conn: sqlite3.Connection) -> None:
    """`parent_id` + `branch_root_id` let a conversation hold multiple
    branches: editing or regenerating a message creates a sibling under
    the same parent instead of overwriting history. `active` marks which
    sibling is currently shown in the linear view."""
    cur = conn.cursor()
    cols = [r[1] for r in cur.execute("PRAGMA table_info(messages)").fetchall()]
    if "parent_id" not in cols:
        cur.execute("ALTER TABLE messages ADD COLUMN parent_id TEXT")
    if "active" not in cols:
        cur.execute("ALTER TABLE messages ADD COLUMN active INTEGER NOT NULL DEFAULT 1")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_messages_parent ON messages(parent_id)")


def _watched_folders_table(conn: sqlite3.Connection) -> None:
    """Folders Zenith periodically re-scans and indexes into the RAG
    store, so a notes vault or repo stays searchable without manual
    upload-per-file."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS watched_folders (
            id TEXT PRIMARY KEY,
            path TEXT NOT NULL UNIQUE,
            extensions TEXT NOT NULL DEFAULT '.md,.txt,.py,.js,.ts,.json',
            enabled INTEGER NOT NULL DEFAULT 1,
            last_scanned_at REAL,
            created_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS watched_files (
            path TEXT PRIMARY KEY,
            folder_id TEXT NOT NULL,
            mtime REAL NOT NULL,
            indexed_at REAL NOT NULL
        );
        """
    )


def _schedules_table(conn: sqlite3.Connection) -> None:
    """Recurring autonomous turns ("every morning, research X and
    summarize") — a lightweight interval scheduler, not full cron syntax,
    intentionally: one number (minutes) is enough for a personal tool and
    needs no parser."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS schedules (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            prompt TEXT NOT NULL,
            mode TEXT NOT NULL DEFAULT 'chat',
            interval_minutes INTEGER NOT NULL,
            conversation_id TEXT,
            enabled INTEGER NOT NULL DEFAULT 1,
            last_run_at REAL,
            next_run_at REAL,
            created_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS schedule_runs (
            id TEXT PRIMARY KEY,
            schedule_id TEXT NOT NULL,
            started_at REAL NOT NULL,
            finished_at REAL,
            status TEXT NOT NULL DEFAULT 'running',
            summary TEXT,
            error TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_schedule_runs_schedule ON schedule_runs(schedule_id);
        """
    )


def _workflows_tables(conn: sqlite3.Connection) -> None:
    """Visual workflows: a saved node graph plus a trace of each run."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS workflows (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            graph TEXT NOT NULL,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS workflow_runs (
            id TEXT PRIMARY KEY,
            workflow_id TEXT NOT NULL,
            started_at REAL NOT NULL,
            finished_at REAL,
            status TEXT NOT NULL DEFAULT 'running',
            input TEXT,
            output TEXT,
            trace TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_workflow_runs_wf ON workflow_runs(workflow_id, started_at);
        """
    )


def _summary_state_columns(conn: sqlite3.Connection) -> None:
    """Structured, editable compaction state next to the plain summary:
    `state` is JSON {section: [{text, sources, pinned}]}; `edited_at` marks
    a user edit so the UI can say so."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(conversation_summaries)")}
    if "state" not in cols:
        conn.execute("ALTER TABLE conversation_summaries ADD COLUMN state TEXT")
    if "edited_at" not in cols:
        conn.execute("ALTER TABLE conversation_summaries ADD COLUMN edited_at REAL")


def _memory_management_columns(conn: sqlite3.Connection) -> None:
    """Memory scopes, provenance and curation: `scope` is global / project /
    conversation; `scope_conversation_id` pins a conversation-scoped memory
    to its chat; `source_message_id` is the message it was learned from;
    `confidence` is how sure extraction was; `status` is active or pending
    (waiting for the user's approval); use count and last use show which
    memories actually get used."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(memories)")}
    for name, ddl in (
        ("scope", "TEXT NOT NULL DEFAULT 'global'"),
        ("scope_conversation_id", "TEXT"),
        ("source_message_id", "TEXT"),
        ("confidence", "REAL"),
        ("status", "TEXT NOT NULL DEFAULT 'active'"),
        ("use_count", "INTEGER NOT NULL DEFAULT 0"),
        ("last_used_at", "REAL"),
    ):
        if name not in cols:
            conn.execute(f"ALTER TABLE memories ADD COLUMN {name} {ddl}")
    conn.execute("UPDATE memories SET scope = 'project' WHERE project_id IS NOT NULL AND scope = 'global'")


def _background_runs_table(conn: sqlite3.Connection) -> None:
    """Agent tasks queued to run without the window open: status, a
    persisted event log, and the run id their tool calls are grouped by."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS background_runs (
            id TEXT PRIMARY KEY,
            conversation_id TEXT NOT NULL,
            prompt TEXT NOT NULL,
            model TEXT,
            status TEXT NOT NULL DEFAULT 'queued',
            created_at REAL NOT NULL,
            started_at REAL,
            finished_at REAL,
            run_id TEXT,
            summary TEXT,
            error TEXT,
            log TEXT NOT NULL DEFAULT '[]',
            reviewed_at REAL
        );
        CREATE INDEX IF NOT EXISTS idx_background_runs_conv ON background_runs(conversation_id, created_at);
        """
    )


def _conversation_archived_column(conn: sqlite3.Connection) -> None:
    """Archived chats leave the sidebar but stay searchable and restorable."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(conversations)")}
    if "archived" not in cols:
        conn.execute("ALTER TABLE conversations ADD COLUMN archived INTEGER NOT NULL DEFAULT 0")


def _feedback_and_compare_tables(conn: sqlite3.Connection) -> None:
    """Answer feedback (thumbs and "wrong model" flags, shown in routing
    diagnostics — never applied automatically) and saved model comparisons."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS message_feedback (
            message_id TEXT PRIMARY KEY,
            conversation_id TEXT,
            model TEXT,
            route_role TEXT,
            rating INTEGER NOT NULL DEFAULT 0,
            wrong_model INTEGER NOT NULL DEFAULT 0,
            note TEXT,
            created_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_message_feedback_model ON message_feedback(model);
        CREATE TABLE IF NOT EXISTS compare_runs (
            id TEXT PRIMARY KEY,
            prompt TEXT NOT NULL,
            results TEXT NOT NULL,
            winner TEXT,
            created_at REAL NOT NULL
        );
        """
    )


def _notifications_table(conn: sqlite3.Connection) -> None:
    """Every notifiable event (schedules, background tasks, digests, urgent
    email, memory conflicts, new files) for the searchable history."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS notifications (
            id TEXT PRIMARY KEY,
            event_type TEXT NOT NULL,
            title TEXT NOT NULL,
            body TEXT,
            data TEXT,
            desktop INTEGER NOT NULL DEFAULT 0,
            read_at REAL,
            created_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_notifications_created ON notifications(created_at);
        """
    )


def _share_snapshots_table(conn: sqlite3.Connection) -> None:
    """A shared link shows a redacted copy taken when it was made, not the
    live chat: later messages and anything redacted never reach the link."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS share_snapshots (
            token TEXT PRIMARY KEY,
            conversation_id TEXT NOT NULL,
            title TEXT NOT NULL,
            messages TEXT NOT NULL,
            created_at REAL NOT NULL
        );
        """
    )


def _import_fingerprints_table(conn: sqlite3.Connection) -> None:
    """Which imported chats came from where, so re-importing the same
    export skips what's already here."""
    conn.execute(
        """CREATE TABLE IF NOT EXISTS import_fingerprints (
            fingerprint TEXT PRIMARY KEY,
            conversation_id TEXT,
            source TEXT,
            imported_at REAL
        )"""
    )


def _cleanup_log_table(conn: sqlite3.Connection) -> None:
    """Knowledge cleanups the user applied, with what's needed to undo them."""
    conn.execute(
        """CREATE TABLE IF NOT EXISTS cleanup_log (
            id TEXT PRIMARY KEY,
            applied TEXT NOT NULL,
            undo TEXT NOT NULL,
            created_at REAL NOT NULL,
            undone_at REAL
        )"""
    )


def _schedule_todo_mode(conn: sqlite3.Connection) -> None:
    """Schedules can turn their results into to-dos: none | add | checklist."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(schedules)")}
    if "todo_mode" not in cols:
        conn.execute("ALTER TABLE schedules ADD COLUMN todo_mode TEXT NOT NULL DEFAULT 'none'")


def _email_workflow_tables(conn: sqlite3.Connection) -> None:
    """Inbox triage categories, reusable filters, and reply drafts that wait
    for review before anything is sent."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(email_flags)")}
    if "category" not in cols:
        conn.execute("ALTER TABLE email_flags ADD COLUMN category TEXT")
        conn.execute("UPDATE email_flags SET category = CASE WHEN urgent = 1 THEN 'urgent' ELSE 'fyi' END")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS email_filters (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            field TEXT NOT NULL,
            contains TEXT NOT NULL,
            category TEXT NOT NULL,
            created_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS email_drafts (
            id TEXT PRIMARY KEY,
            message_id TEXT,
            to_addr TEXT NOT NULL,
            subject TEXT NOT NULL,
            body TEXT NOT NULL,
            original_from TEXT,
            original_subject TEXT,
            status TEXT NOT NULL DEFAULT 'draft',
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            sent_at REAL
        );
        """
    )


def _calendar_uid_column(conn: sqlite3.Connection) -> None:
    """iCalendar UID for imported events, so re-importing doesn't duplicate."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(calendar_events)")}
    if "uid" not in cols:
        conn.execute("ALTER TABLE calendar_events ADD COLUMN uid TEXT")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_calendar_events_uid ON calendar_events(uid) WHERE uid IS NOT NULL")


def _research_workspace_columns(conn: sqlite3.Connection) -> None:
    """Research workspaces: your notes on a report, the claims it makes with
    the sources behind each, and re-runs kept as newer versions."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(research_reports)")}
    for name, ddl in (("notes", "TEXT"), ("claims", "TEXT"), ("parent_id", "TEXT"), ("updated_at", "REAL")):
        if name not in cols:
            conn.execute(f"ALTER TABLE research_reports ADD COLUMN {name} {ddl}")


def _provider_usage_table(conn: sqlite3.Connection) -> None:
    """Tokens and (estimated) cost per API-provider call, for spend limits."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS provider_usage (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            provider TEXT NOT NULL,
            model TEXT NOT NULL,
            input_tokens INTEGER NOT NULL DEFAULT 0,
            output_tokens INTEGER NOT NULL DEFAULT 0,
            reported INTEGER NOT NULL DEFAULT 0,
            cost REAL,
            created_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_provider_usage ON provider_usage(provider, created_at);
        """
    )


def _api_keys_table(conn: sqlite3.Connection) -> None:
    """Keys for scripts and other apps using Zenith's API: only a hash is kept."""
    conn.execute(
        """CREATE TABLE IF NOT EXISTS api_keys (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            scope TEXT NOT NULL DEFAULT 'read',
            key_hash TEXT NOT NULL,
            created_at REAL NOT NULL,
            last_used_at REAL,
            revoked_at REAL
        )"""
    )


def _conversation_workdir(conn: sqlite3.Connection) -> None:
    """A per-conversation working directory — agent mode's bash cwd and
    relative file paths resolve against it, the same way Claude Code
    binds to "the current repo" so you never repeat full paths."""
    cur = conn.cursor()
    cols = [r[1] for r in cur.execute("PRAGMA table_info(conversations)").fetchall()]
    if "workdir" not in cols:
        cur.execute("ALTER TABLE conversations ADD COLUMN workdir TEXT")


def _tool_call_diff_columns(conn: sqlite3.Connection) -> None:
    """Diff preview + one-step undo for file-editing tool calls: `diff` is
    a unified diff computed before the model's edit is applied (so the
    approval card can show exactly what will change, not just raw args),
    `previous_content`/`had_previous_file` capture what the file looked
    like beforehand so a later revert can restore it exactly (including
    deleting the file again if the edit created it)."""
    cur = conn.cursor()
    cols = [r[1] for r in cur.execute("PRAGMA table_info(tool_calls)").fetchall()]
    if "diff" not in cols:
        cur.execute("ALTER TABLE tool_calls ADD COLUMN diff TEXT")
    if "previous_content" not in cols:
        cur.execute("ALTER TABLE tool_calls ADD COLUMN previous_content TEXT")
    if "had_previous_file" not in cols:
        cur.execute("ALTER TABLE tool_calls ADD COLUMN had_previous_file INTEGER")


def _agent_checkpoints_table(conn: sqlite3.Connection) -> None:
    """One saved agent-loop state per conversation, for pausing/resuming a
    long run. When an agent turn hits its iteration cap without finishing,
    the loop's message history is stashed here (as JSON) so the next turn
    resumes from exactly where it stopped instead of starting cold. DB-backed
    (not in-memory) so a checkpoint survives a backend restart — that's the
    point of a checkpoint. At most one per conversation (PK)."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS agent_checkpoints (
            conversation_id TEXT PRIMARY KEY,
            state TEXT NOT NULL,
            model TEXT,
            iterations_used INTEGER NOT NULL DEFAULT 0,
            created_at REAL NOT NULL
        );
        """
    )


def _skills_table(conn: sqlite3.Connection) -> None:
    """Reusable agent playbooks. Most are auto-detected: when the same
    ordered sequence of tool names recurs across agent-mode turns, the
    triggering prompt + tool sequence gets saved here so it can be
    replayed as a starting template instead of the agent (and user)
    re-deriving the same plan from scratch every time."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS skills (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            description TEXT,
            signature TEXT NOT NULL,
            prompt_template TEXT NOT NULL,
            tool_sequence TEXT NOT NULL,
            source_conversation_id TEXT,
            auto_detected INTEGER NOT NULL DEFAULT 1,
            use_count INTEGER NOT NULL DEFAULT 0,
            created_at REAL NOT NULL
        );
        CREATE UNIQUE INDEX IF NOT EXISTS idx_skills_signature ON skills(signature);
        """
    )


def _conversation_summaries_table(conn: sqlite3.Connection) -> None:
    """Running summary of messages that fell out of the context window
    (summary_service.py). covered_until = id of the last message folded in."""
    conn.execute(
        """CREATE TABLE IF NOT EXISTS conversation_summaries (
            conversation_id TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
            summary TEXT NOT NULL,
            covered_until TEXT NOT NULL,
            covered_count INTEGER NOT NULL,
            updated_at REAL NOT NULL
        )"""
    )


def _project_workspace_columns(conn: sqlite3.Connection) -> None:
    """Projects as workspaces: a default persona for new chats in the
    project and standing instructions added to every turn in it."""
    cols = [r[1] for r in conn.execute("PRAGMA table_info(projects)").fetchall()]
    if "persona_id" not in cols:
        conn.execute("ALTER TABLE projects ADD COLUMN persona_id TEXT")
    if "instructions" not in cols:
        conn.execute("ALTER TABLE projects ADD COLUMN instructions TEXT")


def _projects_table(conn: sqlite3.Connection) -> None:
    """Projects group conversations that share context: a default working
    directory (agent mode's bash cwd) and a memory scope (memories tagged to
    a project only surface in that project's conversations, not globally).
    A conversation's `project_id` is nullable — most conversations stay
    unscoped, same as before this migration."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS projects (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            workdir TEXT,
            created_at REAL NOT NULL
        );
        """
    )
    cur = conn.cursor()
    conv_cols = [r[1] for r in cur.execute("PRAGMA table_info(conversations)").fetchall()]
    if "project_id" not in conv_cols:
        cur.execute("ALTER TABLE conversations ADD COLUMN project_id TEXT")
    mem_cols = [r[1] for r in cur.execute("PRAGMA table_info(memories)").fetchall()]
    if "project_id" not in mem_cols:
        cur.execute("ALTER TABLE memories ADD COLUMN project_id TEXT")


def _calendar_events_table(conn: sqlite3.Connection) -> None:
    """A plain local calendar — no Google/Outlook OAuth, no external
    service. Events the agent creates from conversation ("remind me
    Tuesday at 3") land in the same table the Calendar UI reads."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS calendar_events (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            description TEXT,
            start_ts REAL NOT NULL,
            end_ts REAL,
            all_day INTEGER NOT NULL DEFAULT 0,
            source_conversation_id TEXT,
            created_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_calendar_events_start ON calendar_events(start_ts);
        """
    )


def _notes_table(conn: sqlite3.Connection) -> None:
    """Keep-style quick notes — a fast scratchpad separate from chat
    history, for the stuff you don't want buried in a conversation
    thread. No folders/tags, deliberately: pin + color is the whole
    organizing model, same as the product it's modeled on."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS notes (
            id TEXT PRIMARY KEY,
            content TEXT NOT NULL,
            color TEXT NOT NULL DEFAULT 'default',
            pinned INTEGER NOT NULL DEFAULT 0,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        );
        """
    )


def _todos_table(conn: sqlite3.Connection) -> None:
    """A dedicated to-do list, distinct from Notes (freeform scratchpad)
    and Calendar (timed events) — discrete tasks with a done/not-done
    state and an optional due date."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS todos (
            id TEXT PRIMARY KEY,
            text TEXT NOT NULL,
            done INTEGER NOT NULL DEFAULT 0,
            due_ts REAL,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        );
        """
    )


def _email_flags_table(conn: sqlite3.Connection) -> None:
    """Background inbox triage: the email scanner classifies each new
    message once and, if urgent, records it here so the UI can badge it
    without re-scanning or re-asking the model. `message_id` is unique so
    a message is only ever classified once even across many scan cycles."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS email_flags (
            message_id TEXT PRIMARY KEY,
            subject TEXT,
            sender TEXT,
            reason TEXT,
            urgent INTEGER NOT NULL DEFAULT 0,
            seen INTEGER NOT NULL DEFAULT 0,
            flagged_at REAL NOT NULL
        );
        """
    )


def _research_reports_table(conn: sqlite3.Connection) -> None:
    """Deep research gets a persistent home instead of just landing in
    the chat thread — a saved report (query, synthesized answer, sources)
    you can reopen later and ask follow-ups against, in its own panel."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS research_reports (
            id TEXT PRIMARY KEY,
            conversation_id TEXT,
            query TEXT NOT NULL,
            answer TEXT NOT NULL,
            sources TEXT NOT NULL DEFAULT '[]',
            created_at REAL NOT NULL
        );
        """
    )


def _group_chat_column(conn: sqlite3.Connection) -> None:
    """A conversation can be bound to multiple personas at once — a
    simulated group chat. NULL/empty means "normal single-assistant
    conversation" (the default, unchanged behavior). `messages.speaker_persona_id`
    tags which persona said a given group-chat reply, for the UI to render
    each speaker distinctly."""
    cur = conn.cursor()
    conv_cols = [r[1] for r in cur.execute("PRAGMA table_info(conversations)").fetchall()]
    if "group_persona_ids" not in conv_cols:
        cur.execute("ALTER TABLE conversations ADD COLUMN group_persona_ids TEXT")
    msg_cols = [r[1] for r in cur.execute("PRAGMA table_info(messages)").fetchall()]
    if "speaker_persona_id" not in msg_cols:
        cur.execute("ALTER TABLE messages ADD COLUMN speaker_persona_id TEXT")


def _tool_calls_run_id_column(conn: sqlite3.Connection) -> None:
    """Groups every tool call made during one agent turn under a shared
    `run_id` (the user message id that triggered the run) so a whole run's
    file edits can be undone in one action, not just one file at a time."""
    cur = conn.cursor()
    cols = [r[1] for r in cur.execute("PRAGMA table_info(tool_calls)").fetchall()]
    if "run_id" not in cols:
        cur.execute("ALTER TABLE tool_calls ADD COLUMN run_id TEXT")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_tool_calls_run ON tool_calls(run_id)")


def _usage_events_table(conn: sqlite3.Connection) -> None:
    """One row per completed chat turn — model, token count (SSE token-chunk
    count, same methodology the live status-rail tok/s already uses
    client-side, just persisted server-side so it survives past one
    session), and timing. Powers the usage/diagnostics dashboard: token
    throughput and latency trends over time, not just a live snapshot."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS usage_events (
            id TEXT PRIMARY KEY,
            model TEXT NOT NULL,
            role TEXT,
            token_count INTEGER NOT NULL,
            duration_ms INTEGER NOT NULL,
            first_token_ms INTEGER,
            created_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_usage_events_created ON usage_events(created_at);
        """
    )


def _conversation_pin_tags_share(conn: sqlite3.Connection) -> None:
    """Pinning, free-form tags, and shareable read-only links — all
    lightweight conversation metadata, same additive-column pattern as
    `workdir`/`project_id`. `tags` is a JSON array string (SQLite has no
    native array type); `share_token` is nullable and unique when set —
    a conversation is shareable only once a token has been issued."""
    cur = conn.cursor()
    cols = [r[1] for r in cur.execute("PRAGMA table_info(conversations)").fetchall()]
    if "pinned" not in cols:
        cur.execute("ALTER TABLE conversations ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0")
    if "tags" not in cols:
        cur.execute("ALTER TABLE conversations ADD COLUMN tags TEXT NOT NULL DEFAULT '[]'")
    if "share_token" not in cols:
        cur.execute("ALTER TABLE conversations ADD COLUMN share_token TEXT")
    cur.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_conversations_share_token "
        "ON conversations(share_token) WHERE share_token IS NOT NULL"
    )


def _project_agent_mode(conn: sqlite3.Connection) -> None:
    """Per-project autonomy override — a project can pin agent_mode to
    something different from the global default (e.g. always full-auto
    in a scratch repo, always manual in dotfiles). NULL means "use the
    global agent_mode setting", same fallback as before this migration."""
    cur = conn.cursor()
    cols = [r[1] for r in cur.execute("PRAGMA table_info(projects)").fetchall()]
    if "agent_mode" not in cols:
        cur.execute("ALTER TABLE projects ADD COLUMN agent_mode TEXT")


def _snippets_table(conn: sqlite3.Connection) -> None:
    """Reusable prompt/message snippets — inserted into the composer,
    distinct from personas (which are system-prompt-level, applied for a
    whole conversation) since these are message-level, one-off inserts."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS snippets (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            content TEXT NOT NULL,
            created_at REAL NOT NULL
        );
        """
    )


def _digests_table(conn: sqlite3.Connection) -> None:
    """Ambient daily digest — a background task (see main.py) generates
    one of these per day (when `digest_enabled`) from precise deltas
    (watched_files.indexed_at, memories.created_at since the last run),
    not fuzzy recall, so the digest names actual changed files rather
    than approximating from similarity search."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS digests (
            id TEXT PRIMARY KEY,
            content TEXT NOT NULL,
            files_changed INTEGER NOT NULL DEFAULT 0,
            memories_added INTEGER NOT NULL DEFAULT 0,
            created_at REAL NOT NULL
        );
        """
    )


def _webhooks_table(conn: sqlite3.Connection) -> None:
    """Outbound notifications for real backend events (see events.py) —
    lets your own scripts/tools on the same machine react to what Zenith
    is doing without polling."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS webhooks (
            id TEXT PRIMARY KEY,
            url TEXT NOT NULL,
            event_types TEXT NOT NULL DEFAULT '[]',
            enabled INTEGER NOT NULL DEFAULT 1,
            created_at REAL NOT NULL
        );
        """
    )


def _automation_rules_table(conn: sqlite3.Connection) -> None:
    """User-defined trigger -> action rules on top of the same event bus
    webhooks use — e.g. "when a file lands in my inbox folder, summarize
    it into my Notes project" without hand-writing a schedule prompt or
    a webhook receiver."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS automation_rules (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            trigger_type TEXT NOT NULL,
            trigger_config TEXT NOT NULL DEFAULT '{}',
            action_type TEXT NOT NULL,
            action_config TEXT NOT NULL DEFAULT '{}',
            conversation_id TEXT,
            enabled INTEGER NOT NULL DEFAULT 1,
            last_fired_at REAL,
            created_at REAL NOT NULL
        );
        """
    )


def _todo_status_column(conn: sqlite3.Connection) -> None:
    """A Kanban-style status column for the existing todos table (was
    just a done/not-done checklist) — 'todo' / 'in_progress' / 'done',
    defaulting existing rows from their current `done` flag so nothing
    already tracked silently disappears from a board view."""
    cur = conn.cursor()
    cols = [r[1] for r in cur.execute("PRAGMA table_info(todos)").fetchall()]
    if "status" not in cols:
        cur.execute("ALTER TABLE todos ADD COLUMN status TEXT NOT NULL DEFAULT 'todo'")
        cur.execute("UPDATE todos SET status = 'done' WHERE done = 1")


def _quick_actions_table(conn: sqlite3.Connection) -> None:
    """User-defined commands surfaced in the command palette (⌘K) — the
    lightweight, in-app analog to a plugin system: MCP already covers
    external tool plugins, this covers "my own reusable prompt, one
    keystroke away" without writing an MCP server for it."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS quick_actions (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            prompt_template TEXT NOT NULL,
            auto_send INTEGER NOT NULL DEFAULT 0,
            created_at REAL NOT NULL
        );
        """
    )


def _memory_conflicts_table(conn: sqlite3.Connection) -> None:
    """Flagged contradictions between two stored memories ("uses fish
    shell" vs "uses zsh") — memory only ever accumulated before this;
    a periodic review can now surface stale/conflicting facts instead of
    silently injecting both into every prompt forever."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS memory_conflicts (
            id TEXT PRIMARY KEY,
            memory_id_a TEXT NOT NULL,
            memory_id_b TEXT NOT NULL,
            reason TEXT NOT NULL,
            resolved INTEGER NOT NULL DEFAULT 0,
            created_at REAL NOT NULL
        );
        """
    )


def _routing_overrides_table(conn: sqlite3.Connection) -> None:
    """When the user manually picks a model for a turn instead of trusting
    the auto-router (`model_override` on /api/chat), that's a real signal
    the keyword/regex routing got it wrong for that kind of message. Each
    row records what the router would have auto-picked vs. what the user
    actually used, so Settings -> Model routing can surface "you keep
    overriding role X to model Y" patterns and offer a one-click pin —
    plain frequency-counting over local data, no ML."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS routing_overrides (
            id TEXT PRIMARY KEY,
            created_at REAL NOT NULL,
            message TEXT NOT NULL,
            auto_role TEXT NOT NULL,
            auto_model TEXT NOT NULL,
            override_model TEXT NOT NULL
        );
        """
    )


def _mcp_servers_table(conn: sqlite3.Connection) -> None:
    """Configured MCP servers (run as local subprocesses over stdio — no
    hosted/paid MCP services involved). Each server's advertised tools
    get merged into the agent loop's tool set at runtime."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS mcp_servers (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            command TEXT NOT NULL,
            args TEXT NOT NULL DEFAULT '[]',
            env TEXT NOT NULL DEFAULT '{}',
            enabled INTEGER NOT NULL DEFAULT 1,
            created_at REAL NOT NULL
        );
        """
    )


def _settings_history_table(conn: sqlite3.Connection) -> None:
    """Append-only log of every `config.settings.set()` call — key, old
    value, new value (both JSON-serialized text so any JSON-compatible
    type round-trips), and when it happened. Powers the Settings history
    panel: see a config change and revert it. Generic on purpose — logs
    every key uniformly rather than special-casing a curated subset."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS settings_history (
            id TEXT PRIMARY KEY,
            key TEXT NOT NULL,
            old_value TEXT,
            new_value TEXT,
            changed_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_settings_history_key ON settings_history(key);
        CREATE INDEX IF NOT EXISTS idx_settings_history_changed_at ON settings_history(changed_at);
        """
    )


def _redact_secret_history(conn: sqlite3.Connection) -> None:
    """settings_history used to record secret values verbatim (the email
    password, shared secret and passcode hash), and the history API is
    readable by the UI. Scrub them; new rows are redacted at write time
    (settings_history_service.log_change)."""
    conn.execute(
        "UPDATE settings_history SET "
        "old_value = CASE WHEN old_value IS NULL OR old_value IN ('null', '\"\"') THEN old_value ELSE '\"[redacted]\"' END, "
        "new_value = CASE WHEN new_value IS NULL OR new_value IN ('null', '\"\"') THEN new_value ELSE '\"[redacted]\"' END "
        "WHERE key IN ('email_password', 'auth_shared_secret', 'lock_pass_hash')"
    )


def _turn_traces_table(conn: sqlite3.Connection) -> None:
    """Per-turn traces (routing, retrieved context, tool calls, timing) —
    see app/services/trace_service.py."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS turn_traces (
            id TEXT PRIMARY KEY,
            conversation_id TEXT,
            mode TEXT NOT NULL,
            user_text TEXT,
            model TEXT,
            role TEXT,
            reason TEXT,
            confidence REAL,
            sources TEXT,
            tool_calls TEXT,
            token_count INTEGER,
            first_token_ms INTEGER,
            total_ms INTEGER,
            downgraded_to TEXT,
            status TEXT NOT NULL,
            error TEXT,
            created_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_turn_traces_conv ON turn_traces(conversation_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_turn_traces_created ON turn_traces(created_at);
        """
    )


# Ordered list — never reorder, only append.

def _webhook_delivery_tables(conn: sqlite3.Connection) -> None:
    """Signing secret + failure counter per webhook, and a delivery log
    (one row per attempt series) so users can see what was sent and why
    it failed."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(webhooks)")}
    if "secret" not in cols:
        conn.execute("ALTER TABLE webhooks ADD COLUMN secret TEXT")
    if "consecutive_failures" not in cols:
        conn.execute("ALTER TABLE webhooks ADD COLUMN consecutive_failures INTEGER NOT NULL DEFAULT 0")
    if "disabled_reason" not in cols:
        conn.execute("ALTER TABLE webhooks ADD COLUMN disabled_reason TEXT")
    conn.execute(
        """CREATE TABLE IF NOT EXISTS webhook_deliveries (
            id TEXT PRIMARY KEY, webhook_id TEXT, target TEXT NOT NULL, event TEXT NOT NULL,
            delivery_key TEXT NOT NULL, attempts INTEGER NOT NULL, status TEXT NOT NULL,
            http_status INTEGER, error TEXT, payload TEXT NOT NULL, created_at REAL NOT NULL)"""
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_webhook_deliveries_hook ON webhook_deliveries (webhook_id, created_at)")


def _schedule_calendar_columns(conn: sqlite3.Connection) -> None:
    """Daily/weekly schedules at a wall-clock time in a timezone, missed-run
    and failure tracking, soft delete (run history is kept), and the model
    each run used."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(schedules)")}
    for name, ddl in (
        ("kind", "TEXT NOT NULL DEFAULT 'interval'"),
        ("time_of_day", "TEXT"),
        ("weekdays", "TEXT"),
        ("timezone", "TEXT"),
        ("consecutive_failures", "INTEGER NOT NULL DEFAULT 0"),
        ("missed_runs", "INTEGER NOT NULL DEFAULT 0"),
        ("deleted_at", "REAL"),
    ):
        if name not in cols:
            conn.execute(f"ALTER TABLE schedules ADD COLUMN {name} {ddl}")
    rcols = {r[1] for r in conn.execute("PRAGMA table_info(schedule_runs)")}
    if "model" not in rcols:
        conn.execute("ALTER TABLE schedule_runs ADD COLUMN model TEXT")


def _memory_conflict_resolution(conn: sqlite3.Connection) -> None:
    """How a contradiction was resolved, and what to put back on undo."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(memory_conflicts)")}
    for name, ddl in (("resolution", "TEXT"), ("resolved_at", "REAL"), ("undo", "TEXT")):
        if name not in cols:
            conn.execute(f"ALTER TABLE memory_conflicts ADD COLUMN {name} {ddl}")


def _digest_items_and_push_log(conn: sqlite3.Connection) -> None:
    """What each digest was built from (so the UI can say why an item is
    there and link to it), and a delivery log for push notifications."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(digests)")}
    if "items" not in cols:
        conn.execute("ALTER TABLE digests ADD COLUMN items TEXT")
    ncols = {r[1] for r in conn.execute("PRAGMA table_info(notifications)")}
    if "push_status" not in ncols:
        conn.execute("ALTER TABLE notifications ADD COLUMN push_status TEXT")
    if "push_error" not in ncols:
        conn.execute("ALTER TABLE notifications ADD COLUMN push_error TEXT")


def _mcp_tool_policy(conn: sqlite3.Connection) -> None:
    """Per-tool allow/ask/off for MCP servers, plus the last connection check."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(mcp_servers)")}
    for name, ddl in (("tool_policy", "TEXT NOT NULL DEFAULT '{}'"), ("last_check_at", "REAL"),
                      ("last_check_ok", "INTEGER"), ("last_error", "TEXT"), ("tool_count", "INTEGER")):
        if name not in cols:
            conn.execute(f"ALTER TABLE mcp_servers ADD COLUMN {name} {ddl}")


def _watched_folder_patterns(conn: sqlite3.Connection) -> None:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(watched_folders)")}
    for name in ("include_patterns", "exclude_patterns"):
        if name not in cols:
            conn.execute(f"ALTER TABLE watched_folders ADD COLUMN {name} TEXT NOT NULL DEFAULT ''")


def _todo_priority_project_note_versions(conn: sqlite3.Connection) -> None:
    """To-do priority (0 none … 3 high) and project; earlier versions of notes."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(todos)")}
    if "priority" not in cols:
        conn.execute("ALTER TABLE todos ADD COLUMN priority INTEGER NOT NULL DEFAULT 0")
    if "project" not in cols:
        conn.execute("ALTER TABLE todos ADD COLUMN project TEXT")
    conn.execute(
        """CREATE TABLE IF NOT EXISTS note_versions (
            id TEXT PRIMARY KEY, note_id TEXT NOT NULL, content TEXT NOT NULL, saved_at REAL NOT NULL)"""
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_note_versions_note ON note_versions (note_id, saved_at)")


def _import_batches(conn: sqlite3.Connection) -> None:
    """Which import created each chat, so a whole import can be undone."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(import_fingerprints)")}
    if "batch_id" not in cols:
        conn.execute("ALTER TABLE import_fingerprints ADD COLUMN batch_id TEXT")


def _today_and_learning(conn: sqlite3.Connection) -> None:
    """Rows hidden from the Today view until tomorrow, and what you decided
    about suggestions learned from your corrections."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS today_dismissed (key TEXT NOT NULL, day TEXT NOT NULL, PRIMARY KEY (key, day));
        CREATE TABLE IF NOT EXISTS learning_decisions (
            key TEXT PRIMARY KEY, status TEXT NOT NULL, title TEXT NOT NULL, undo TEXT, at REAL NOT NULL);
        """
    )


def _background_run_mode(conn: sqlite3.Connection) -> None:
    """Autonomy chosen for one background task (NULL = the chat's usual)."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(background_runs)")}
    if "mode" not in cols:
        conn.execute("ALTER TABLE background_runs ADD COLUMN mode TEXT")

def _trash(conn: sqlite3.Connection) -> None:
    """Deleted items, kept as JSON rows until restored or purged (trash_service)."""
    conn.execute(
        """CREATE TABLE IF NOT EXISTS trash (
            id TEXT PRIMARY KEY, kind TEXT NOT NULL, ref_id TEXT NOT NULL, title TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT '', payload TEXT NOT NULL, deleted_at REAL NOT NULL)"""
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_trash_deleted ON trash (deleted_at)")


def _message_sources(conn: sqlite3.Connection) -> None:
    """The citations under a reply. They used to exist only in the open page."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(messages)")}
    if "sources" not in cols:
        conn.execute("ALTER TABLE messages ADD COLUMN sources TEXT")


def _project_tool_policy(conn: sqlite3.Connection) -> None:
    """A project's own limits on the agent's tools, as JSON (tool_policy.py)."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(projects)")}
    if "tool_policy" not in cols:
        conn.execute("ALTER TABLE projects ADD COLUMN tool_policy TEXT")


def _agent_recordings(conn: sqlite3.Connection) -> None:
    """Agent runs as they can be replayed: compressed JSON, see run_tape.py."""
    conn.execute(
        """CREATE TABLE IF NOT EXISTS agent_recordings (
            run_id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL, created_at REAL NOT NULL, data BLOB NOT NULL)"""
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_agent_recordings_chat ON agent_recordings (conversation_id)")


MIGRATIONS: list[tuple[int, str, Callable[[sqlite3.Connection], None]]] = [
    (1, "baseline", _baseline),
    (2, "attachments_table", _attachments_table),
    (3, "fts5_index", _fts5_index),
    (4, "memories_table", _memories_table),
    (5, "tool_calls_table", _tool_calls_table),
    (6, "personas_table", _personas_table),
    (7, "message_branching", _message_branching),
    (8, "watched_folders_table", _watched_folders_table),
    (9, "schedules_table", _schedules_table),
    (10, "mcp_servers_table", _mcp_servers_table),
    (11, "conversation_workdir", _conversation_workdir),
    (12, "tool_call_diff_columns", _tool_call_diff_columns),
    (13, "agent_checkpoints_table", _agent_checkpoints_table),
    (14, "skills_table", _skills_table),
    (15, "projects_table", _projects_table),
    (16, "calendar_events_table", _calendar_events_table),
    (17, "notes_table", _notes_table),
    (18, "todos_table", _todos_table),
    (19, "email_flags_table", _email_flags_table),
    (20, "research_reports_table", _research_reports_table),
    (21, "group_chat_column", _group_chat_column),
    (22, "tool_calls_run_id_column", _tool_calls_run_id_column),
    (23, "usage_events_table", _usage_events_table),
    (24, "conversation_pin_tags_share", _conversation_pin_tags_share),
    (25, "project_agent_mode", _project_agent_mode),
    (26, "snippets_table", _snippets_table),
    (27, "memory_conflicts_table", _memory_conflicts_table),
    (28, "digests_table", _digests_table),
    (29, "webhooks_table", _webhooks_table),
    (30, "automation_rules_table", _automation_rules_table),
    (31, "todo_status_column", _todo_status_column),
    (32, "quick_actions_table", _quick_actions_table),
    (33, "routing_overrides_table", _routing_overrides_table),
    (34, "settings_history_table", _settings_history_table),
    (35, "redact_secret_history", _redact_secret_history),
    (36, "turn_traces_table", _turn_traces_table),
    (37, "project_workspace_columns", _project_workspace_columns),
    (38, "conversation_summaries_table", _conversation_summaries_table),
    (39, "workflows_tables", _workflows_tables),
    (40, "summary_state_columns", _summary_state_columns),
    (41, "memory_management_columns", _memory_management_columns),
    (42, "background_runs_table", _background_runs_table),
    (43, "conversation_archived_column", _conversation_archived_column),
    (44, "feedback_and_compare_tables", _feedback_and_compare_tables),
    (45, "notifications_table", _notifications_table),
    (46, "share_snapshots_table", _share_snapshots_table),
    (47, "import_fingerprints_table", _import_fingerprints_table),
    (48, "cleanup_log_table", _cleanup_log_table),
    (49, "schedule_todo_mode", _schedule_todo_mode),
    (50, "email_workflow_tables", _email_workflow_tables),
    (51, "calendar_uid_column", _calendar_uid_column),
    (52, "research_workspace_columns", _research_workspace_columns),
    (53, "provider_usage_table", _provider_usage_table),
    (54, "api_keys_table", _api_keys_table),
    (55, "webhook_delivery_tables", _webhook_delivery_tables),
    (56, "schedule_calendar_columns", _schedule_calendar_columns),
    (57, "memory_conflict_resolution", _memory_conflict_resolution),
    (58, "digest_items_and_push_log", _digest_items_and_push_log),
    (59, "mcp_tool_policy", _mcp_tool_policy),
    (60, "watched_folder_patterns", _watched_folder_patterns),
    (61, "todo_priority_project_note_versions", _todo_priority_project_note_versions),
    (62, "import_batches", _import_batches),
    (63, "today_and_learning", _today_and_learning),
    (64, "background_run_mode", _background_run_mode),
    (65, "trash", _trash),
    (66, "message_sources", _message_sources),
    (67, "project_tool_policy", _project_tool_policy),
    (68, "agent_recordings", _agent_recordings),
]


def _current_version(conn: sqlite3.Connection) -> int:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_version ("
        "  version INTEGER PRIMARY KEY,"
        "  name TEXT NOT NULL,"
        "  applied_at REAL NOT NULL"
        ")"
    )
    row = conn.execute("SELECT MAX(version) AS v FROM schema_version").fetchone()
    return int(row["v"] or 0) if row else 0


def current_version(conn: sqlite3.Connection) -> int:
    """Public alias of `_current_version` so tests / external callers
    can ask the DB what schema_version it has without re-implementing."""
    return _current_version(conn)


@dataclass
class MigrationReport:
    """Outcome of one `run_migrations` call.

    `applied`  — versions that were just applied during this call.
    `skipped`  — versions that were already applied (and therefore skipped)."""
    applied: list[int] = field(default_factory=list)
    skipped: list[int] = field(default_factory=list)


def _run_migrations_on(conn: sqlite3.Connection) -> MigrationReport:
    report = MigrationReport()
    already = _current_version(conn)
    for version, name, fn in MIGRATIONS:
        if version <= already:
            report.skipped.append(version)
            continue
        log.info("migration.apply", version=version, name=name)
        fn(conn)
        conn.execute(
            "INSERT INTO schema_version (version, name, applied_at) VALUES (?, ?, ?)",
            (version, name, time.time()),
        )
        report.applied.append(version)
    conn.commit()
    return report


def run_migrations(conn: sqlite3.Connection | None = None) -> MigrationReport:
    """Apply any not-yet-applied migrations and return a report.

    When `conn` is None (the production startup path), a fresh connection
    to the default `DB_PATH` is opened and closed. Tests pass their own
    connection to share state with the rest of the suite."""
    if conn is None:
        own = sqlite3.connect(str(_db_path()))
        own.row_factory = sqlite3.Row
        try:
            return _run_migrations_on(own)
        finally:
            own.close()
    return _run_migrations_on(conn)
