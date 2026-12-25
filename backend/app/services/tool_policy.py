"""A project's own rules for the agent: which folders, commands and websites it
may use, and which kinds of action always ask or are never allowed.

A policy only ever narrows. It can refuse a step or make it ask; it can't skip
an approval the autonomy mode wants, so a mistake in one never opens anything
up. It applies in every mode, to sub-agents, and to unattended runs.

    {"folders": ["~/shared"],                 besides the project's own folder
     "commands": ["npm test", "git status"],  commands, by how they start
     "domains": ["python.org"],               sites, with their subdomains
     "rules": {"shell": "ask", "desktop": "block"}}

An empty list means no limit of that kind.

How firm each limit is:
  * file tools, git and command names are checked exactly;
  * websites are checked before a page is opened, on each redirect of a plain
    fetch, and again after every browser step, before the agent sees the page;
  * what an allowed command does once it runs can't be seen from here.
    Commands that mention a path outside the folders are refused, and ones that
    can't be read for certain ask, but `python script.py` can open any file.
    The agent sandbox is the hard wall for that.
"""
from __future__ import annotations

import json
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from app.services import sandbox

GROUPS: dict[str, str] = {
    "write": "Change files",
    "shell": "Run commands",
    "git": "Commit and branch",
    "web": "Search and read the web",
    "browser": "Use the browser",
    "desktop": "Control the desktop",
    "mcp": "Use connected tools",
    "lists": "Change notes and to-dos",
    "subagent": "Hand work to a helper agent",
}
RULES = ("ask", "block")
_MAX_ITEMS = 100

_SHELL = ("bash", "shell_start")
_PATHS = ("read_file", "write_file", "edit_file", "list_dir", "grep", "glob")
_LOOKING = {"desktop_windows", "desktop_screen", "desktop_find", "desktop_wait"}
# Where a page of an allowed site is really read from (see web_service).
_API_HOSTS = {"github.com": ("api.github.com", "raw.githubusercontent.com"), "youtu.be": ("youtube.com",)}


@dataclass
class Policy:
    folders: list[str] = field(default_factory=list)
    commands: list[str] = field(default_factory=list)
    domains: list[str] = field(default_factory=list)
    rules: dict[str, str] = field(default_factory=dict)
    root: str | None = None  # the project's own folder; always allowed

    def as_dict(self) -> dict[str, Any]:
        return {"folders": self.folders, "commands": self.commands, "domains": self.domains, "rules": self.rules}


@dataclass
class Verdict:
    action: str  # "ask" | "block"
    why: str


def _domain(value: str) -> str:
    value = value.strip().lower()
    host = urlparse(value if "://" in value else f"https://{value}").hostname or ""
    return host.removeprefix("*.").removeprefix("www.").strip(".")


def clean(data: Any) -> dict[str, Any] | None:
    """Check what came in from the settings page or an import. None = no
    policy. Raises ValueError, naming the problem."""
    if not data:
        return None
    if not isinstance(data, dict):
        raise ValueError("The project's agent rules must be an object.")
    unknown = set(data) - {"folders", "commands", "domains", "rules"}
    if unknown:
        raise ValueError(f"Unknown agent rule: {', '.join(sorted(map(str, unknown)))}.")

    def lines(key: str) -> list[str]:
        value = data.get(key) or []
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise ValueError(f"“{key}” must be a list of text.")
        out = list(dict.fromkeys(v.strip() for v in value if v.strip()))
        if len(out) > _MAX_ITEMS or any(len(v) > 500 for v in out):
            raise ValueError(f"“{key}” is too long.")
        return out

    folders = lines("folders")
    for f in folders:
        if not Path(f).expanduser().is_absolute():
            raise ValueError(f"“{f}” needs to be a full path, like /home/you/project.")
    commands = lines("commands")
    for c in commands:
        segments = _segments(c)
        if not segments or len(segments) != 1:
            raise ValueError(f"“{c}” isn't one plain command. List each one on its own line.")
    domains = []
    for d in lines("domains"):
        host = _domain(d)
        if not host or not re.fullmatch(r"[^\s/]+", host):
            raise ValueError(f"“{d}” isn't a website address.")
        domains.append(host)
    rules = data.get("rules") or {}
    if not isinstance(rules, dict) or any(k not in GROUPS or v not in RULES for k, v in rules.items()):
        raise ValueError("Each kind of action can be set to ask or block.")
    out = {"folders": folders, "commands": commands, "domains": list(dict.fromkeys(domains)), "rules": dict(rules)}
    return out if any(out.values()) else None


def load(conversation: dict | None) -> Policy | None:
    """The policy for this chat, from its project. If the saved one can't be
    read, everything is made to ask rather than quietly allowed."""
    from app.db import storage

    if not conversation or not conversation.get("project_id"):
        return None
    project = storage.get_project(conversation["project_id"])
    raw = project.get("tool_policy") if project else None
    if not project or not raw:
        return None
    try:
        data = clean(raw if isinstance(raw, dict) else json.loads(raw))
    except (ValueError, TypeError):
        return Policy(rules=dict.fromkeys(GROUPS, "ask"), root=project.get("workdir"))
    return Policy(**data, root=project.get("workdir")) if data else None


def group_of(tool: str, args: dict) -> str | None:
    """Which kind of action a tool call is; None for looking only."""
    if tool in ("write_file", "edit_file"):
        return "write"
    if tool in ("bash", "shell_start", "shell_write_stdin", "run_checks"):
        return "shell"
    if tool == "git":
        op = str(args.get("op", "")).strip()
        return None if op in ("status", "diff", "log") or (op == "branch" and not args.get("name")) else "git"
    if tool in ("web_search", "fetch_url"):
        return "web"
    if tool.startswith("browser_"):
        return None if tool == "browser_close" else "browser"
    if tool.startswith("desktop_"):
        return "desktop"
    if tool.startswith("mcp__"):
        return "mcp"
    if tool.startswith(("note_", "todo_")):
        return "lists"
    return "subagent" if tool == "spawn_subagent" else None


# ---- commands -----------------------------------------------------------------

def _segments(command: str) -> list[list[str]] | None:
    """The separate commands in a line, split into words. None when it holds
    something whose effect can't be read off: substitutions, redirects to a
    file, groups, unbalanced quotes."""
    if any(x in command for x in ("`", "$(", "<(", ">(", "$'", '$"')):
        return None
    if "#" in command and "\n" in command.strip():
        return None  # a comment can hide a quote, and so the line after it
    # Harmless plumbing: joining the streams, or throwing output away.
    command = re.sub(r"(?<!\S)(\d?>&\d|&>\s*/dev/null|\d?>\s*/dev/null)(?![^\s;|&])", " ", command)
    lexer = shlex.shlex(command.replace("\r", "\n").replace("\n", " ; "), posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        words = list(lexer)
    except ValueError:
        return None
    out: list[list[str]] = [[]]
    for w in words:
        if w in (";", "&&", "||", "|", "&", "|&"):
            out.append([])
        elif w and set(w) <= set("();<>|&"):
            return None
        else:
            out[-1].append(w)
    return [s for s in out if s]


def _command(policy: Policy, command: str) -> Verdict | None:
    if not policy.commands or not command.strip():
        return None
    segments = _segments(command)
    if segments is None:
        return Verdict("block", "Only listed commands may run in this project, and this one nests or redirects others. "
                                "Run each listed command plainly.")
    allowed = [s[0] for s in map(_segments, policy.commands) if s]
    for seg in segments:
        if not any(seg[: len(a)] == a for a in allowed):
            return Verdict("block", f"“{' '.join(seg)[:80]}” isn't one of the commands this project allows "
                                    f"({', '.join(policy.commands[:12])}).")
    return None


# ---- folders ------------------------------------------------------------------

_SYSTEM_PATHS = ("/dev/null", "/dev/stdin", "/dev/stdout", "/dev/stderr", "/usr/bin/", "/bin/", "/usr/local/bin/", "/usr/sbin/", "/sbin/")
_PATH_IN_TEXT = re.compile(r"(?:(?<![\w./~-])|(?<=\s-\w))(?:~[\w-]*(?=/|\s|$|[\"'])|/)[^\s\"'`;|&<>()]*")


def _paths_in(command: str) -> list[str]:
    """What looks like a path leading somewhere else: absolute, ~ or with ..
    in it."""
    text = re.sub(r"\w+://\S+", " ", command)
    climbing = [w for w in re.split(r"[\s\"'`;|&<>()=:,]+", text) if ".." in w.split("/")]
    return [m.group(0) for m in _PATH_IN_TEXT.finditer(text)] + climbing


def _roots(policy: Policy, workdir: str | None) -> list[Path]:
    own = policy.root or workdir
    return [Path(p).expanduser().resolve() for p in ([own] if own else []) + policy.folders]


def _inside(path: str, base: str | None, roots: list[Path]) -> bool:
    try:
        p = Path(path).expanduser()
        p = (p if p.is_absolute() else Path(base or ".") / p).resolve()
    except (OSError, RuntimeError, ValueError):
        return False
    return any(p == r or r in p.parents for r in roots)


def _outside(path: str, policy: Policy) -> Verdict:
    where = [p for p in [policy.root, *policy.folders] if p]
    return Verdict("block", f"{path[:200] or 'That folder'} is outside the folders this project allows ({', '.join(where[:8]) or 'none set'}).")


def _folders(policy: Policy, tool: str, args: dict, workdir: str | None) -> Verdict | None:
    if not policy.folders:
        return None
    roots = _roots(policy, workdir)
    if tool in _PATHS:
        path = str(args.get("path") or ("." if tool in ("list_dir", "grep", "glob") else ""))
        return None if not path or _inside(path, workdir, roots) else _outside(path, policy)
    if tool == "git":
        if not _inside(".", workdir, roots):
            return _outside(workdir or "", policy)
        path = str(args.get("path") or "")
        return None if not path or _inside(path, workdir, roots) else _outside(path, policy)
    if tool in (*_SHELL, "run_checks"):
        cwd = str(args.get("cwd") or workdir or ".")
        if not _inside(cwd, workdir, roots):
            return _outside(cwd, policy)
        if sandbox.enabled():
            return None  # paths there are the container's, and nothing else is mounted
        command = str(args.get("command") or "")
        for path in _paths_in(command):
            if path != "/" and path.startswith(_SYSTEM_PATHS):
                continue
            if not _inside(path, cwd, roots):
                return _outside(path, policy)
        if command and ("$" in command or _segments(command) is None):
            return Verdict("ask", "This project limits which folders may be used, and this command can't be checked for that.")
    return None


# ---- websites -----------------------------------------------------------------

def host_allowed(host: str, domains: list[str]) -> bool:
    host = host.lower().strip(".")
    wanted = [*domains, *(h for d in domains for h in _API_HOSTS.get(d, ()))]
    return any(host == d or host.endswith("." + d) for d in wanted)


def url_allowed(url: str, domains: list[str]) -> bool:
    """No limit, a blank page, or an address on one of the sites."""
    if not domains or url in ("", "about:blank"):
        return True
    try:
        parts = urlparse(url)
        return parts.scheme in ("http", "https") and host_allowed(parts.hostname or "", domains)
    except ValueError:
        return False


def _site(policy: Policy, tool: str, args: dict) -> Verdict | None:
    if not policy.domains:
        return None
    url = ""
    if tool in ("fetch_url", "browser_navigate"):
        url = str(args.get("url", "")).strip()
        if url and "://" not in url:
            url = "https://" + url
    elif tool == "desktop_open" and re.match(r"(https?://|www\.)|^[\w-]+(\.[\w-]+)+(/|$)", str(args.get("target", "")).strip(), re.I):
        url = str(args["target"]).strip()
        url = url if "://" in url else "https://" + url
    if not url or url_allowed(url, policy.domains):
        return None
    return Verdict("block", f"{urlparse(url).hostname or url[:80]} isn't one of the sites this project allows ({', '.join(policy.domains[:12])}).")


# ---- the check ----------------------------------------------------------------

def check(policy: Policy | None, tool: str, args: dict, workdir: str | None) -> Verdict | None:
    """What the project says about one step: refuse it, make it ask, or nothing.
    A refusal wins over asking."""
    if policy is None:
        return None
    group = group_of(tool, args)
    rule = policy.rules.get(group or "")
    if rule == "ask" and tool in _LOOKING:
        rule = None  # looking around isn't worth a question
    if rule == "block" and group:
        return Verdict("block", f"This project doesn't let the agent do this: {GROUPS[group].lower()}.")
    found = [Verdict("ask", f"This project always asks first: {GROUPS[group].lower()}.")] if rule == "ask" and group else []
    if tool in (*_SHELL, "run_checks"):
        found += filter(None, [_command(policy, str(args.get("command") or ""))])
    found += filter(None, [_folders(policy, tool, args, workdir), _site(policy, tool, args)])
    return next((v for v in found if v.action == "block"), found[0] if found else None)


def describe(policy: Policy | None) -> str:
    """The rules, for the system prompt, so the agent doesn't waste steps."""
    if policy is None:
        return ""
    lines = []
    if policy.folders:
        lines.append("Folders you may use: " + ", ".join(p for p in [policy.root, *policy.folders] if p))
    if policy.commands:
        lines.append("Commands you may run (anything else is refused; no redirects or $(…)): " + "; ".join(policy.commands))
    if policy.domains:
        lines.append("Websites you may open: " + ", ".join(policy.domains))
    never = [GROUPS[g].lower() for g, r in policy.rules.items() if r == "block"]
    if never:
        lines.append("You may not: " + ", ".join(never))
    if not lines:
        return ""
    return ("\n\nThis project's rules:\n- " + "\n- ".join(lines)
            + "\nIf the task needs something these don't allow, say so instead of working around them.")
