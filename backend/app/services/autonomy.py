"""When the agent works on its own ("auto" mode), what must still wait for you.

Between semi-auto (asks before every change) and full-auto (never asks):
the agent opens apps, looks, clicks, types, browses and edits files in its
folder without stopping, and pauses for steps that are hard to take back or
that act on your behalf towards other people:

  * sending, posting, buying, paying, deleting, signing up, granting access,
    judged by the name of the button or link about to be pressed;
  * pressing Enter in chat and mail apps, or in a form with a long text box;
  * passwords and card details;
  * terminal commands, unless the agent sandbox contains them;
  * writing outside the working folder, and connected (MCP) tools you
    haven't set to run without asking.

`why_ask()` returns the reason to show, or None to go ahead. Anything it
doesn't recognise asks. These are rules of thumb over names and window
classes, not a guarantee: an unlabelled button that sends mail looks like
any other. Password managers and Zenith's own windows are refused outright
in desktop_control, in every mode.
"""
from __future__ import annotations

import re

from app.services import run_tape, sandbox

COMMITS = re.compile(
    r"\b(send|post|publish|submit|share|reply|tweet|comment|invite|delete|remove|discard|erase|trash|uninstall|reset|format|"
    r"buy|purchase|pay|order|checkout|check out|place bid|donate|book|reserve|transfer|withdraw|deposit|confirm|"
    r"subscribe|unsubscribe|sign up|register|create account|apply|accept|agree|allow|authori[sz]e|grant|install|"
    r"log ?out|sign out|deactivate|close account|merge|deploy|release|call)\b", re.I)
TERMINALS = re.compile(r"kitty|alacritty|foot|konsole|terminal|wezterm|ghostty|xterm|urxvt|tilix|terminator|\bst\b|warp|ptyxis", re.I)
EDITORS = re.compile(r"^code|vscodium|cursor|jetbrains|zed|sublime", re.I)  # may have a terminal focused
MESSAGING = re.compile(r"slack|discord|telegram|whatsapp|signal|teams|messenger|messages|thunderbird|outlook|gmail|\bmail\b|inbox|"
                       r"geary|evolution|element|matrix|linkedin|instagram|x\.com|twitter|zulip|mattermost", re.I)
_GO_AHEAD = {"desktop_open", "desktop_focus", "desktop_workspace", "desktop_move_window", "desktop_scroll", "desktop_wait",
             "browser_navigate", "browser_back", "browser_scroll", "browser_snapshot"}
_DANGER_KEYS = re.compile(r"(^|\+)(delete|f4)$|^super\+q$|^ctrl\+(alt\+)?(delete|w|q)$", re.I)


def _committing(label: str) -> str | None:
    m = COMMITS.search(label or "")
    return f"It's about to press “{label.strip()[:60]}”." if m else None


async def _desktop(tool: str, args: dict, conversation_id: str) -> str | None:
    from app.services import desktop_control as dc

    cls, title = await run_tape.probe("focused", "", dc.focused)
    where = f"{cls} {title}"
    if tool == "desktop_click":
        label = await run_tape.probe("label", str(args.get("target")), lambda: dc.target_label(conversation_id, args.get("target")))
        if not label:
            return "It wants to click something without a name."
        return _committing(label)
    if tool == "desktop_type":
        text = str(args.get("text", ""))
        if TERMINALS.search(cls):
            return "It's about to type into a terminal."
        if "\n" in text and (MESSAGING.search(where) or EDITORS.search(cls)):
            return "Its text includes Enter, which may send or run it."
        return None
    if tool == "desktop_keys":
        keys = str(args.get("keys", "")).replace(" ", "").lower()
        if TERMINALS.search(cls):
            return "It's about to press keys in a terminal."
        if _DANGER_KEYS.search(keys):
            return f"{keys} can close or delete something."
        if keys.endswith(("enter", "return")) and ("+" in keys or MESSAGING.search(where) or EDITORS.search(cls)):
            return "Enter may send or run something here."
        return None
    return "This changes something on your desktop."


async def _browser(tool: str, args: dict, conversation_id: str) -> str | None:
    from app.services import browser_service as bs

    target = str(args.get("target") or args.get("selector") or "")
    if tool == "browser_press":
        if str(args.get("key", "")).strip().lower() not in ("enter", "return", "space"):
            return None
        el = await run_tape.probe("element", "", lambda: bs.describe_target(conversation_id, ""))
    else:
        el = await run_tape.probe("element", target, lambda: bs.describe_target(conversation_id, target))
        if not el:
            return None  # nothing there: the tool will say so
    form = el.get("form") or {}
    if tool == "browser_type":
        if el.get("sensitive"):
            return "It's about to fill in a password or card details."
        if not args.get("submit"):
            return None
    presses_form = tool != "browser_click" or el.get("type") == "submit"
    label = str(el.get("label") or "")
    if tool == "browser_click":
        if not label:
            return "It wants to click something without a name."
        if _committing(label):
            return _committing(label)
    if tool == "browser_press" and el.get("tag") in ("button", "a") and _committing(label):
        return _committing(label)
    if presses_form and not form.get("search"):
        if form.get("sensitive"):
            return "This sends a form with a password or card details."
        if form.get("long") or el.get("long"):
            return "This may send what's written in the form."
        if form and _committing(form.get("submit") or ""):
            return _committing(form["submit"])
    return None


async def why_ask(tool: str, args: dict, risk: str, workdir: str | None, conversation_id: str) -> str | None:
    """The reason this step needs your OK in auto mode, or None."""
    from app.core.config import settings
    from app.services.agent_service import _within

    if risk == "safe" or tool in _GO_AHEAD:
        return None
    if tool in ("write_file", "edit_file"):
        return None if _within(str(args.get("path", "")), workdir) else "This file is outside the working folder."
    if tool in ("bash", "shell_start", "shell_write_stdin"):
        return None if sandbox.enabled() else "Terminal commands ask first unless the agent sandbox is on (Settings → Agent tools)."
    if tool == "run_checks":
        own = str(args.get("command") or "").strip()
        return None if sandbox.enabled() or (settings.get("agent_check_command") and own in ("", settings.get("agent_check_command"))) \
            else "This runs a command that isn't your configured check."
    if tool == "git":
        return None  # structured status/diff/log/commit/branch: local and reversible, never pushes
    if tool.startswith("desktop_"):
        return await _desktop(tool, args, conversation_id)
    if tool in ("browser_click", "browser_type", "browser_press"):
        return await _browser(tool, args, conversation_id)
    if tool == "spawn_subagent":
        return "A helper agent would work without any checks."
    if tool.startswith("mcp__"):
        return "This connected tool is set to ask first."
    return "This can't be undone automatically."
