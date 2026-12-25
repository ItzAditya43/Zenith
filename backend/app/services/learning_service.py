"""Suggestions learned from your corrections.

Zenith already records when you switch models by hand, thumb a reply down,
flag "wrong model", write a note on a reply, or undo an agent run. This
turns repeated patterns into concrete suggestions — pin another model for a
role, or remember a preference — each with its evidence and a button.

Nothing is applied on its own. Applying can be undone; dismissing hides a
suggestion for 60 days. It's counting, not machine learning: a pattern
needs at least three instances (two for notes) within the last 60 days.
"""
from __future__ import annotations

import hashlib
import json
import re
import time

from app.core.config import settings
from app.db.storage import _conn

WINDOW = 60 * 86400
MIN_EVIDENCE = 3
ROLES = ("general", "code", "reasoning", "small_fast", "vision")
ROLE_TEXT = {"general": "everyday chat", "code": "code", "reasoning": "hard questions", "small_fast": "quick replies", "vision": "images"}

# What people write on a bad reply -> the preference worth remembering.
_NOTE_PATTERNS: list[tuple[str, str]] = [
    (r"\b(too long|verbose|wordy|rambl\w*|shorter|concise)\b", "prefers short, direct answers"),
    (r"\b(too short|more detail|not enough detail|elaborate)\b", "prefers detailed answers with explanations"),
    (r"\bemojis?\b", "does not want emojis in answers"),
    (r"\b(bullet|bullets|lists?)\b.*\b(too many|stop|no|less)\b|\b(too many|stop|no|less)\b.*\b(bullets?|lists?)\b", "prefers prose over bullet lists"),
    (r"\b(just|only) (the )?code\b|\bwithout explanation\b", "wants code without long explanations"),
]


def _key(*parts: str) -> str:
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:12]


def _alternative(role: str, avoid: str) -> tuple[str, str] | None:
    """A better model for a role: the benchmark's pick, else the one whose
    replies you like most."""
    from app.services import benchmark_service, feedback_service, model_health
    from app.services.router import manual_allowed

    def ok(m: str) -> bool:
        return m != avoid and manual_allowed(m) and not model_health.is_unavailable(m)

    pick = benchmark_service.recommend().get(role)
    if pick and ok(pick["model"]):
        return pick["model"], f"it did best in your benchmark ({pick['why']})"
    liked = [m for m in feedback_service.summary()["models"]  # type: ignore[call-overload]
             if ok(m["model"]) and (m["up"] or 0) >= 3 and (m["approval"] or 0) >= 0.7]
    if liked:
        best = max(liked, key=lambda m: (m["approval"], m["up"]))
        return best["model"], f"you liked {best['up']} of its {best['up'] + best['down']} rated replies"
    return None


def _switches(since: float) -> list[dict]:
    with _conn() as conn:
        rows = conn.execute("SELECT auto_role, override_model, COUNT(*) AS n FROM routing_overrides WHERE created_at >= ?"
                            " GROUP BY auto_role, override_model", (since,)).fetchall()
    totals: dict[str, int] = {}
    for r in rows:
        totals[r["auto_role"]] = totals.get(r["auto_role"], 0) + r["n"]
    return [{"key": _key("pin", r["auto_role"], r["override_model"]), "kind": "pin", "role": r["auto_role"], "model": r["override_model"],
             "title": f"Use {r['override_model']} for {ROLE_TEXT[r['auto_role']]}",
             "evidence": f"You switched to it by hand {r['n']} of the last {totals[r['auto_role']]} times you overrode this.", "strength": r["n"]}
            for r in rows if r["auto_role"] in ROLES and r["n"] >= MIN_EVIDENCE and r["n"] / totals[r["auto_role"]] > 0.6]


def _bad_replies(since: float) -> list[dict]:
    with _conn() as conn:
        rows = conn.execute(
            "SELECT model, route_role, SUM(rating < 0) AS down, SUM(rating > 0) AS up, SUM(wrong_model) AS wrong"
            " FROM message_feedback WHERE created_at >= ? AND model IS NOT NULL GROUP BY model, route_role", (since,)).fetchall()
    out = []
    for r in rows:
        role = r["route_role"]
        if role not in ROLES:
            continue
        if r["wrong"] >= MIN_EVIDENCE:
            why = f"You flagged {r['model']} as the wrong model {r['wrong']} times here."
        elif r["down"] >= MIN_EVIDENCE and r["down"] > r["up"]:
            why = f"You disliked {r['down']} of {r['down'] + r['up']} rated replies from {r['model']} here."
        else:
            continue
        alt = _alternative(role, r["model"])
        strength = max(r["wrong"], r["down"])
        if alt:
            out.append({"key": _key("pin", role, alt[0]), "kind": "pin", "role": role, "model": alt[0], "strength": strength,
                        "title": f"Use {alt[0]} for {ROLE_TEXT[role]}", "evidence": f"{why} {alt[0]}: {alt[1]}."})
        else:
            out.append({"key": _key("bench", role, r["model"]), "kind": "benchmark", "role": role, "model": r["model"], "strength": strength,
                        "title": f"Find a better model for {ROLE_TEXT[role]}", "evidence": f"{why} Test your models below to see which does better."})
    return out


def _undone_runs(since: float) -> list[dict]:
    """Agent runs whose edits you put back, per model."""
    with _conn() as conn:
        rows = conn.execute(
            "SELECT m.model AS model, COUNT(DISTINCT t.run_id) AS runs,"
            " COUNT(DISTINCT CASE WHEN t.status = 'reverted' THEN t.run_id END) AS undone"
            " FROM tool_calls t JOIN messages m ON m.parent_id = t.run_id AND m.role = 'assistant'"
            " WHERE t.tool IN ('write_file', 'edit_file') AND t.status IN ('executed', 'reverted') AND t.created_at >= ?"
            " AND m.model IS NOT NULL GROUP BY m.model", (since,)).fetchall()
    out = []
    for r in rows:
        if r["undone"] < MIN_EVIDENCE or r["undone"] / r["runs"] < 0.4:
            continue
        why = f"You undid {r['undone']} of {r['runs']} agent runs by {r['model']}."
        alt = _alternative("code", r["model"])
        if alt:
            out.append({"key": _key("pin", "code", alt[0]), "kind": "pin", "role": "code", "model": alt[0], "strength": r["undone"],
                        "title": f"Use {alt[0]} for code", "evidence": f"{why} {alt[0]}: {alt[1]}."})
        else:
            out.append({"key": _key("bench", "code", r["model"]), "kind": "benchmark", "role": "code", "model": r["model"], "strength": r["undone"],
                        "title": "Find a better model for code", "evidence": f"{why} Test your models below to see which does better."})
    return out


def _notes(since: float) -> list[dict]:
    with _conn() as conn:
        notes = [r[0] for r in conn.execute("SELECT note FROM message_feedback WHERE created_at >= ? AND rating < 0 AND note IS NOT NULL", (since,))]
        known = {r[0].lower() for r in conn.execute("SELECT content FROM memories WHERE enabled = 1")}
    out = []
    for pattern, fact in _NOTE_PATTERNS:
        hits = [n for n in notes if re.search(pattern, n, re.I)]
        if len(hits) >= 2 and fact not in known:
            out.append({"key": _key("memory", fact), "kind": "memory", "text": fact, "strength": len(hits),
                        "title": f"Remember: {fact}", "evidence": f"From {len(hits)} notes on replies you disliked, like “{hits[-1][:80]}”."})
    return out


def suggestions() -> list[dict]:
    since = time.time() - WINDOW
    pinned = settings.get("model_overrides") or {}
    with _conn() as conn:
        hidden = {r["key"] for r in conn.execute(
            "SELECT key, status, at FROM learning_decisions WHERE status = 'applied' OR (status = 'dismissed' AND at >= ?)", (since,))}
    best: dict[str, dict] = {}
    for s in [*_switches(since), *_bad_replies(since), *_undone_runs(since), *_notes(since)]:
        if s["key"] in hidden or (s["kind"] == "pin" and pinned.get(s["role"]) == s["model"]):
            continue
        if s["key"] not in best or s["strength"] > best[s["key"]]["strength"]:
            best[s["key"]] = s
    return sorted(best.values(), key=lambda s: -s["strength"])


def _decide(key: str, status: str, title: str, undo: dict | None = None) -> None:
    with _conn() as conn:
        conn.execute("INSERT OR REPLACE INTO learning_decisions (key, status, title, undo, at) VALUES (?, ?, ?, ?, ?)",
                     (key, status, title, json.dumps(undo or {}), time.time()))


def _find(key: str) -> dict:
    s = next((x for x in suggestions() if x["key"] == key), None)
    if not s:
        raise LookupError("That suggestion is no longer there.")
    return s


def apply(key: str) -> dict:
    s = _find(key)
    if s["kind"] == "pin":
        overrides = dict(settings.get("model_overrides") or {})
        undo = {"role": s["role"], "model": s["model"], "previous": overrides.get(s["role"])}
        overrides[s["role"]] = s["model"]
        settings.update({"model_overrides": overrides})
    elif s["kind"] == "memory":
        from app.services import memory_service
        m = memory_service.add_memory(s["text"], "preference", force=True)
        undo = {"memory_id": m["id"] if m else None}
    else:
        raise ValueError("Nothing to apply: test your models first.")
    _decide(key, "applied", s["title"], undo)
    return s


def dismiss(key: str) -> None:
    _decide(key, "dismissed", _find(key)["title"])


def undo(key: str) -> None:
    with _conn() as conn:
        r = conn.execute("SELECT * FROM learning_decisions WHERE key = ?", (key,)).fetchone()
    if not r:
        raise LookupError("Nothing to undo.")
    data = json.loads(r["undo"] or "{}")
    if r["status"] == "applied" and data.get("role"):
        overrides = dict(settings.get("model_overrides") or {})
        if overrides.get(data["role"]) == data["model"]:  # leave it alone if you've changed it since
            if data.get("previous"):
                overrides[data["role"]] = data["previous"]
            else:
                overrides.pop(data["role"], None)
            settings.update({"model_overrides": overrides})
    elif r["status"] == "applied" and data.get("memory_id"):
        from app.services import memory_service
        memory_service.delete_memory(data["memory_id"])
    with _conn() as conn:
        conn.execute("DELETE FROM learning_decisions WHERE key = ?", (key,))


def history(limit: int = 10) -> list[dict]:
    with _conn() as conn:
        return [dict(r) for r in conn.execute("SELECT key, status, title, at FROM learning_decisions ORDER BY at DESC LIMIT ?", (limit,))]
