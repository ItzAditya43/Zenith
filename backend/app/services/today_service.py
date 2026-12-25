"""Today: one short, ordered list of what needs you, across everything
Zenith keeps — tasks waiting for an OK, mail, to-dos, the calendar,
schedules that stopped working.

It is assembled from the local database only: opening it costs nothing,
calls no model and contacts no mail server. Every row says why it's there
and where to act on it. Dismissing hides a row until tomorrow.

`auto_draft` is the one part that uses a model, and it's off by default:
after mail triage it writes reply drafts for people waiting on an answer.
Drafts are only ever saved for review, never sent.
"""
from __future__ import annotations

import datetime as dt
import time
from collections.abc import Callable
from typing import Any

from app.core.config import settings
from app.core.logging import get_logger
from app.db.storage import _conn

log = get_logger(__name__)

MAIL_WINDOW = 3 * 86400
MAX_AUTO_DRAFTS = 3


def _item(key: str, kind: str, title: str, why: str, weight: int, action: str, ref: Any = None, **extra: Any) -> dict:
    return {"key": key, "kind": kind, "title": title[:200], "why": why, "weight": weight, "action": action, "ref": ref, **extra}


def _day(now: float) -> tuple[float, float, str]:
    local = dt.datetime.fromtimestamp(now).astimezone()
    start = local.replace(hour=0, minute=0, second=0, microsecond=0)
    # Midnight tomorrow by the calendar, so 23- and 25-hour days are right.
    end = (start.replace(tzinfo=None) + dt.timedelta(days=1)).astimezone()
    return start.timestamp(), end.timestamp(), start.date().isoformat()


def _tasks(now: float) -> list[dict]:
    with _conn() as conn:
        rows = conn.execute(
            "SELECT id, prompt, status, error FROM background_runs WHERE status = 'waiting'"
            " OR (status IN ('done', 'error', 'failed') AND reviewed_at IS NULL AND finished_at >= ?)"
            " ORDER BY created_at DESC LIMIT 10", (now - 2 * 86400,)).fetchall()
    out = []
    for r in rows:
        if r["status"] == "waiting":
            out.append(_item(f"task:{r['id']}", "task", r["prompt"], "A background task is waiting for your OK", 100, "task", r["id"]))
        elif r["status"] == "done":
            out.append(_item(f"task:{r['id']}", "task", r["prompt"], "Finished, ready for you to review", 40, "task", r["id"]))
        else:
            out.append(_item(f"task:{r['id']}", "task", r["prompt"], f"Failed: {(r['error'] or 'unknown error')[:120]}", 60, "task", r["id"]))
    return out


def _todos(now: float) -> list[dict]:
    start, end, _ = _day(now)
    with _conn() as conn:
        rows = conn.execute("SELECT id, text, due_ts, priority FROM todos WHERE done = 0 AND"
                            " ((due_ts IS NOT NULL AND due_ts < ?) OR priority = 3) ORDER BY due_ts IS NULL, due_ts LIMIT 15", (end,)).fetchall()
    out = []
    for r in rows:
        if r["due_ts"] and r["due_ts"] < start:
            days = max(1, round((start - r["due_ts"]) / 86400 + 0.49))
            why, weight = f"Overdue by {days} day{'s' if days != 1 else ''}", 75
        elif r["due_ts"]:
            why, weight = "Due today", 65
        else:
            why, weight = "High priority", 45
        out.append(_item(f"todo:{r['id']}", "todo", r["text"], why, weight + 3 * (r["priority"] or 0), "todo", r["id"]))
    return out


def _mail(now: float) -> list[dict]:
    if not settings.get("email_enabled"):
        return []
    with _conn() as conn:
        drafts = {r["message_id"]: dict(r) for r in conn.execute("SELECT id, message_id FROM email_drafts WHERE status = 'draft'")}
        answered = {r[0] for r in conn.execute("SELECT message_id FROM email_drafts WHERE status = 'sent'")}
        rows = conn.execute("SELECT message_id, subject, sender, reason, category FROM email_flags WHERE flagged_at >= ?"
                            " AND category IN ('urgent', 'reply') ORDER BY flagged_at DESC LIMIT 20", (now - MAIL_WINDOW,)).fetchall()
    out = []
    for r in rows:
        if r["message_id"] in answered:
            continue
        urgent, ready = r["category"] == "urgent", r["message_id"] in drafts
        why = ("Urgent" if urgent else "Waiting for your answer") + (f": {r['reason']}" if r["reason"] else "")
        out.append(_item(f"mail:{r['message_id']}", "mail", r["subject"] or "(no subject)", why[:200], 85 if urgent else 55, "mail",
                         r["message_id"], sender=r["sender"], draft_ready=ready))
    return out


def _schedules(_now: float) -> list[dict]:
    with _conn() as conn:
        rows = conn.execute("SELECT id, name, enabled, consecutive_failures FROM schedules WHERE deleted_at IS NULL"
                            " AND consecutive_failures >= 2").fetchall()
        hooks = conn.execute("SELECT id, url, disabled_reason FROM webhooks WHERE enabled = 0 AND disabled_reason IS NOT NULL").fetchall()
    return [_item(f"schedule:{r['id']}", "schedule", r["name"],
                  f"Failed {r['consecutive_failures']} times in a row" + ("" if r["enabled"] else " and was paused"), 50, "settings", "schedules")
            for r in rows] + [
        _item(f"webhook:{r['id']}", "schedule", r["url"], r["disabled_reason"][:160], 35, "settings", "automation") for r in hooks]


def _housekeeping(_now: float) -> list[dict]:
    with _conn() as conn:
        clashes = conn.execute("SELECT COUNT(*) FROM memory_conflicts WHERE resolved = 0").fetchone()[0]
        pending = conn.execute("SELECT COUNT(*) FROM memories WHERE status = 'pending'").fetchone()[0]
    out = []
    if clashes:
        out.append(_item("memory:conflicts", "memory", f"{clashes} memor{'y contradicts' if clashes == 1 else 'ies contradict'} another",
                         "Pick which is right", 15, "settings", "memory"))
    if pending:
        out.append(_item("memory:pending", "memory", f"{pending} new memor{'y' if pending == 1 else 'ies'} to approve",
                         "Not used until you say yes", 12, "memory"))
    return out


def _events(now: float) -> list[dict]:
    start, end, _ = _day(now)
    with _conn() as conn:
        rows = conn.execute("SELECT * FROM calendar_events WHERE start_ts < ? AND COALESCE(end_ts, start_ts + 1800) > ?"
                            " ORDER BY all_day DESC, start_ts LIMIT 20", (end, max(start, now))).fetchall()
    return [{"id": r["id"], "title": r["title"], "start_ts": r["start_ts"], "end_ts": r["end_ts"], "all_day": bool(r["all_day"]),
             "now": not r["all_day"] and r["start_ts"] <= now} for r in rows]


_SOURCES: list[Callable[[float], list[dict]]] = [_tasks, _mail, _todos, _schedules, _housekeeping]


def build(now: float | None = None) -> dict:
    """{headline, items (most pressing first), events, hidden}."""
    now = now or time.time()
    day = _day(now)[2]
    items: list[dict] = []
    for source in _SOURCES:
        try:
            items += source(now)
        except Exception as exc:  # noqa: BLE001 — one broken source must not hide the rest
            log.warning("today.source_failed", source=source.__name__, error=str(exc))
    with _conn() as conn:
        dismissed = {r[0] for r in conn.execute("SELECT key FROM today_dismissed WHERE day = ?", (day,))}
    shown = sorted((i for i in items if i["key"] not in dismissed), key=lambda i: -i["weight"])
    events = _events(now)
    need = sum(i["weight"] >= 50 for i in shown)
    parts = []
    if need:
        parts.append(f"{need} thing{'s need' if need != 1 else ' needs'} you")
    if events:
        parts.append(f"{len(events)} event{'s' if len(events) != 1 else ''} left today")
    return {"headline": ", ".join(parts) or ("Nothing urgent" if shown else "All clear"), "items": shown[:12],
            "more": max(0, len(shown) - 12), "events": events, "hidden": len(items) - len(shown), "day": day}


def dismiss(key: str, now: float | None = None) -> None:
    day = _day(now or time.time())[2]
    with _conn() as conn:
        conn.execute("DELETE FROM today_dismissed WHERE day != ?", (day,))
        conn.execute("INSERT OR IGNORE INTO today_dismissed (key, day) VALUES (?, ?)", (key[:300], day))


def restore() -> None:
    with _conn() as conn:
        conn.execute("DELETE FROM today_dismissed")


async def auto_draft() -> int:
    """After triage: draft replies for people waiting on one, if turned on."""
    if not settings.get("email_auto_drafts", False):
        return 0
    from app.services import email_service

    made = 0
    for m in [i for i in _mail(time.time()) if not i["draft_ready"]]:
        if made >= MAX_AUTO_DRAFTS:
            break
        with _conn() as conn:  # also skips ones you discarded: don't write it again
            if conn.execute("SELECT 1 FROM email_drafts WHERE message_id = ?", (m["ref"],)).fetchone():
                continue
        try:
            await email_service.create_draft(m["ref"])
            made += 1
        except Exception as exc:  # noqa: BLE001
            log.warning("today.auto_draft_failed", error=str(exc))
            break
    return made
