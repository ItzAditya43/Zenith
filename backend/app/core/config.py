"""
Central configuration for Zenith.

Everything here can be overridden by environment variables or by editing
`data/config.json` at runtime through the Settings panel in the UI.
"""
import json
import os
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent.parent


def env(name: str, default: str | None = None) -> str | None:
    """Read `ZENITH_<name>`, falling back to the pre-rename `CORTEX_<name>`
    so existing deployments and desktop installs keep working."""
    val = os.environ.get(f"ZENITH_{name}")
    if val is None:
        val = os.environ.get(f"CORTEX_{name}")
    return default if val is None else val


def _resolve_data_dir() -> Path:
    """Resolve the data directory at access time so monkeypatched
    `ZENITH_DATA_DIR` env vars in tests take effect."""
    d = env("DATA_DIR")
    base = Path(d) if d else BASE_DIR / "data"
    # ZENITH_PROFILE=<name>: a fully separate install (database, config,
    # uploads, passcode, memories) under <data>/profiles/<name>. One backend
    # process serves one profile; run several on different ports to give
    # each person on a shared machine their own Zenith (see MULTIDEVICE.md).
    profile = profile_name()
    return base / "profiles" / profile if profile else base


def profile_name() -> str | None:
    import re

    raw = (os.environ.get("ZENITH_PROFILE") or "").strip()
    if not raw:
        return None
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}", raw):
        raise ValueError(f"Invalid ZENITH_PROFILE {raw!r}: use letters, digits, '-' or '_' (max 40).")
    return raw


def data_dir() -> Path:
    d = _resolve_data_dir()
    d.mkdir(parents=True, exist_ok=True)
    return d


def upload_dir() -> Path:
    p = data_dir() / "uploads"
    p.mkdir(parents=True, exist_ok=True)
    return p


def db_path() -> Path:
    return data_dir() / "zenith.db"


def config_path() -> Path:
    return data_dir() / "config.json"


# Module-level constants — set at import time from the current env.
# Most call sites can use the functions above for late binding. These
# exist for `from app.core.config import DB_PATH` style imports.
DB_PATH = db_path()
CONFIG_PATH = config_path()
UPLOAD_DIR = upload_dir()
DATA_DIR = data_dir()


def refresh_paths() -> None:
    """Re-evaluate DB_PATH / DATA_DIR / etc. from the current
    `ZENITH_DATA_DIR` env var. Useful for tests that set the env var
    after config.py was first imported. Call this from the test fixture
    right after `monkeypatch.setenv('ZENITH_DATA_DIR', ...)`."""
    global DB_PATH, CONFIG_PATH, UPLOAD_DIR, DATA_DIR
    DB_PATH = db_path()
    CONFIG_PATH = config_path()
    UPLOAD_DIR = upload_dir()
    DATA_DIR = data_dir()


DEFAULT_CONFIG: dict[str, Any] = {
    # --- Ollama ---
    "ollama_host": os.environ.get("OLLAMA_HOST", "http://localhost:11434"),
    # Capability keywords used to auto-classify models pulled from
    # `GET /api/tags`. First matching keyword wins. Order matters.
    # Users can add/rename/reorder these from Settings without touching code.
    "capability_keywords": {
        "vision": ["llava", "bakllava", "moondream", "llama3.2-vision", "minicpm-v", "qwen2-vl", "qwen2.5vl"],
        "code": ["coder", "codellama", "starcoder", "codegemma", "deepseek-coder"],
        "reasoning": ["deepseek-r1", "qwq", "o1", "reasoner"],
        "embedding": ["embed", "nomic-embed", "bge", "mxbai-embed"],
        "small_fast": ["phi3", "phi-3", "gemma2:2b", "qwen2.5:0.5b", "qwen2.5:1.5b", "tinyllama"],
        "general": ["llama3", "llama2", "mistral", "gemma", "qwen", "command-r"],
    },
    # Explicit user overrides: {"role": "exact-model-name"} always wins over
    # keyword auto-detection. Populated from the Settings UI.
    "model_overrides": {
        "vision": None,
        "code": None,
        "reasoning": None,
        "embedding": None,
        "small_fast": None,
        "general": None,
    },
    # Fallback when the chosen model fails mid-stream (Tier 1 #5).
    # Resolved by capability role: a role name (e.g. "general") or an
    # exact model name. Default role-based fallback.
    "fallback_model": env("FALLBACK_MODEL", "general"),
    # --- STT / TTS ---
    "whisper_model_size": os.environ.get("WHISPER_MODEL_SIZE", "small"),
    "whisper_device": os.environ.get("WHISPER_DEVICE", "cpu"),
    "whisper_compute_type": os.environ.get("WHISPER_COMPUTE_TYPE", "int8"),
    "tts_engine": os.environ.get("TTS_ENGINE", "piper"),  # "piper" | "pyttsx3"
    "piper_voice": os.environ.get("PIPER_VOICE", "en_US-lessac-medium"),
    "piper_voices_dir": os.environ.get("PIPER_VOICES_DIR", str(data_dir() / "piper_voices")),
    # --- Streaming behaviour ---
    "sse_heartbeat_seconds": 15,
    "stream_idle_timeout_seconds": 120,
    # --- Attachments ---
    "upload_orphan_ttl_seconds": 24 * 3600,
    "upload_sweep_interval_seconds": 30 * 60,
    "upload_max_bytes": 200 * 1024 * 1024,
    # --- Router ---
    "max_context_messages": 24,
    "summarize_long_chats": True,    # fold messages beyond the window into a running summary
    "default_context_window": 8192,
    "router_confidence_threshold": 0.55,
    "router_show_confidence": True,
    # Semantic (embedding) routing must beat the runner-up role by this much.
    "router_semantic_margin": 0.05,
    # Ollama Cloud models run on Ollama's servers. Off: automatic routing and
    # every background pick use local models only; a cloud model you pin
    # yourself (role override / per-message pick) still works.
    "route_to_cloud_models": False,
    # Thinking models: "auto" = reason only on the reasoning route (fast
    # answers elsewhere), "on" = always, "off" = never. See orchestrator.should_think.
    "thinking_mode": "auto",
    # --- Auth (off by default — see Tier1 #8) ---
    "auth_enabled": False,
    "auth_shared_secret": "",
    # --- Image generation (local Stable Diffusion server, off until set) ---
    "image_gen_url": "",             # e.g. http://localhost:7860 (AUTOMATIC1111 --api)
    "image_gen_steps": 20,
    "image_gen_size": 512,
    "image_gen_timeout_seconds": 180,
    # --- Email (IMAP/SMTP over your own account — no third-party mail API,
    # runs the same "everything stays on your machine" way as the rest of
    # the app). Off until configured. Credentials are stored in plaintext
    # in config.json, same trust model as the rest of local settings — this
    # is a personal-use app, not a multi-tenant one. Use an app password,
    # not your real account password, where the provider supports it. ---
    "email_enabled": False,
    "email_auto_drafts": False,   # write reply drafts for mail that needs an answer (saved for review, never sent)
    "email_imap_host": "",
    "email_imap_port": 993,
    "email_smtp_host": "",
    "email_smtp_port": 587,
    "email_username": "",
    "email_password": "",
    "email_fetch_count": 20,
    # --- App-level passcode lock (gates the UI/API on a shared machine —
    # not at-rest encryption; the SQLite file itself is still readable by
    # anyone with filesystem access). Off until the user sets a passcode. ---
    "lock_enabled": False,
    "lock_pass_hash": "",
    "lock_recovery_hash": "",
    "lock_auto_minutes": 0,
    "lock_session_epoch": 0,
    "cors_allow_origins": [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:8000",
        "http://127.0.0.1:8000",
        # The desktop app's webview — Tauri v2 serves the frontend from its
        # own custom scheme, not localhost, so without these the bundled
        # backend silently CORS-blocks every request from the installed app.
        "tauri://localhost",
        "http://tauri.localhost",
        "https://tauri.localhost",
    ],
    # Multi-device access: when on, also accept requests from private-LAN and
    # Tailscale (*.ts.net) origins so you can open Zenith from a phone/laptop
    # on the same network. Off by default — it widens who can reach the API,
    # so pair it with the passcode lock or shared-secret auth. See MULTIDEVICE.md.
    "cors_allow_lan": False,
    # Extra hostnames a *local* client may use in its Host header (DNS-
    # rebinding protection — see app/core/security.py). localhost, *.localhost
    # and literal IPs are always allowed; add e.g. a reverse-proxy name here.
    "allowed_hosts": [],
    # --- Operational ---
    "log_level": "INFO",
    "request_timeout_seconds": 600,
    "prewarm_model_on_startup": False,
    "trace_store_prompts": False,  # traces show "(prompt hidden)" unless this is on
    "trash_days": 30,  # deleted chats, notes, memories… can be restored this long; 0 = delete at once
    "trace_retention_days": 30,  # per-turn traces (trace_service) older than this are pruned
    # --- Agent tool use (bash/files/web) ---
    "agent_enabled": False,          # master switch — off until you opt in
    "agent_mode": "manual",          # "manual" | "semi" | "auto" | "full" | "plan"
    "agent_browser_visible": False,  # agent browser: a real window with its own kept profile, instead of headless
    # The floating companion on the desktop (see api/companion.py).
    "companion_enabled": False,
    "companion_avatar": "zen",       # a built-in character, or "custom" for your own picture
    "companion_name": "Zen",
    "companion_conversation_id": "",
    "companion_spot": None,          # [right, bottom] of the window on screen, once you've moved it
    "companion_mode": "manual",      # "manual": asks before each action · "auto": works alone, asks for the risky ones
    "agent_record_runs": True,       # keep recent runs replayable (run_tape.py), for as long as traces
    "agent_background_concurrency": 1,
    "agent_type_check": False,        # after each edit, run the project's type checker and feed errors back
    "agent_type_check_rounds": 3,     # at most this many type-check rounds per agent run  # background tasks running at once (never two in one chat)
    "agent_max_iterations": 40,      # tool-call rounds before forcing a final answer
    "agent_command_timeout_seconds": 60,
    "agent_output_max_chars": 4000,  # cap per tool result fed back to the model
    "agent_approval_timeout_seconds": 600,  # auto-deny if you don't respond
    "agent_subagent_max_iterations": 8,  # step budget for a spawn_subagent delegation
    "agent_check_command": "",       # e.g. "pytest -q" or "npm test" — run_checks default
    "agent_auto_check": False,
    # Off by default: on the agent eval, qwen3.5:4b scored 8/10 with the JSON
    # protocol and 3/10 with Ollama's native `tools` API (2026-11-13).
    "agent_tool_protocol": "auto",   # "auto" | "native" | "json" — how the agent asks a model for tool calls
    "agent_adapt_to_model": True,    # shorter tool list and a worked example for local models of ~4B or less
    "agent_native_tools": False,     # use Ollama's `tools` API on models that support it       # auto-run the check command after each file edit
    "terminal_allow_remote": False,
    "desktop_control_enabled": False,  # agent may act on the real desktop (desktop_control.py)
    "providers": [],                 # API model providers (providers.py); keys encrypted
    "provider_context_window": 128000,
    "agent_git_commits": False,
    "agent_diagnostics": True,       # quick syntax/undefined-name check after each agent edit      # commit each agent file edit on a zenith/* work branch  # workspace terminal from other devices (LAN/Tailscale)
    "agent_repo_map": True,          # outline of the working directory in the agent's prompt
    "agent_repo_map_max_chars": 4000,
    "agent_check_timeout_seconds": 180,  # tests/lint can be slower than a plain command
    # Optional container sandbox for bash/run_checks/shell_start — see
    # app/services/sandbox.py. "off" runs as your OS user (the default).
    "agent_sandbox": "off",          # "off" | "docker" | "bwrap"
    "agent_sandbox_image": "python:3.12-slim",
    "agent_sandbox_network": "none",  # "none" | "bridge"
    "agent_sandbox_memory": "2g",
    "agent_sandbox_cpus": "2",
    # --- Scheduled/recurring turns ---
    "schedule_check_interval_seconds": 60,  # how often the scanner checks for due schedules
    # --- Folder watcher ---
    "folder_scan_interval_seconds": 600,  # 10 min between background re-scans
    "folder_recall_enabled": True,
    "folder_recall_top_k": 3,
    # --- Council of models ---
    "council_models": [],  # model names to query together when Council mode is on
    # --- Deep Research (multi-step search/read/synthesize) ---
    "research_max_iterations": 10,
    # --- Web search / URL reading ---
    # "duckduckgo" (default, no setup) or "searxng" (self-hosted, more
    # stable — DDG's HTML endpoint is unofficial and can break on a redesign).
    "web_search_backend": "duckduckgo",
    "searxng_url": "",  # e.g. http://localhost:8080, only used when backend is "searxng"
    "web_search_max_results": 5,
    "web_fetch_max_chars": 4000,
    "web_fetch_timeout_seconds": 8,
    "web_fetch_max_urls_per_turn": 3,
    # Model-initiated fetches (agent fetch_url, Deep Research) are blocked
    # from loopback/private/link-local addresses — see web_service.fetch_url.
    # Turn on only if you want the agent to read your LAN / localhost services.
    "agent_fetch_allow_private": False,
    # --- Personal assistant / memory ---
    "memory_enabled": True,          # extract + inject long-term user facts
    "memory_max_items": 200,
    "memory_recall_top_k": 12,       # above this many stored memories, inject only the most relevant instead of all
    "memory_require_approval": False,  # every new memory waits for approval, not just uncertain/sensitive ones
    "memory_approval_threshold": 0.6,  # below this extraction confidence a memory waits for approval
    "memory_exclusions": [],
    "saved_chat_filters": [],
    # Where automatic picks may run (manual picks are separate):
    #   "manual_remote"  — automatic = this machine only; you can still pick a remote model yourself (default)
    #   "allow_selected" — automatic may also use the remote providers listed below ("ollama-cloud" = Ollama Cloud)
    #   "api_first"      — chat, code and background work use the allowed API
    #                      providers; local models take over when an API fails
    #                      and keep handling embeddings
    #   "local_only"     — nothing leaves this machine, even if picked by hand
    "setup_checklist_hidden": False,
    "api_key_rate_per_minute": 120,    # per API key   # "Don't show again" on the home-screen Get started card
    "routing_policy": "",
    "routing_allowed_providers": [],          # Manage chats: [{name, q, tag, show}]           # words/topics never to remember (matched case-insensitively)
    "system_prompt": "",             # user persona / standing instructions
    "recall_enabled": True,          # cross-conversation retrieval
    "notes_todos_context_enabled": True,  # surface notes/open to-dos in every turn's context
    "recall_top_k": 3,
    # --- RAG / long-term memory ---
    "rag_enabled": True,
    "rag_chunk_chars": 1200,
    "rag_chunk_overlap": 200,
    "rag_top_k": 5,
    "rag_embedding_model": "",
    "embedding_timeout_seconds": 120,  # see OllamaClient.embeddings — model swaps on small GPUs are slow  # blank => use the auto-classified "embedding" role
    "rag_rerank_enabled": False,  # second-pass cross-encoder-style rerank via Ollama; off by default (extra latency)
    "show_cloud_model_suggestions": False,  # opt-in: surface Ollama Cloud (":cloud") model suggestions in Settings — these run on Ollama's servers, not this machine; off by default per "no hosted APIs" philosophy
    "rag_rerank_model": "",  # blank => reuse the router's installed general/chat model
    "rag_rerank_pool": 15,   # max fused candidates sent through rerank (latency cap)
    "rag_rerank_timeout_seconds": 12,
    # --- Voice (Tier 3) ---
    "voice_chunk_sentences": True,
    # --- Wake word (background listening, opt-in) ---
    "wake_word_enabled": False,  # off by default — user must explicitly opt in to continuous mic listening
    "wake_word_phrase": "hey zenith",  # compared case-insensitively against transcribed short bursts
    # --- Document OCR fallback (Tier 4) ---
    "image_ocr": True,          # read text in attached images with tesseract when it's installed
    "doc_ocr_fallback": False,  # off by default — requires tesseract
    "doc_ocr_min_text_chars": 40,
    # --- Multimodal (Tier 4) ---
    "video_frame_sample_seconds": 4,
    "video_max_frames": 8,
    "video_scene_threshold": 0.3,
    # --- Document chunking ---
    "doc_chunk_chars": 6000,
    # --- Attachment TTL (also drives the sweeper) ---
    "attachment_ttl_hours": 72,
    # --- Ambient daily digest ---
    "council_member_timeout_seconds": 240,
    "research_plan_first": True,  # show an editable plan before deep research runs
    "digest_enabled": False,     # off by default — an unprompted background LLM call
    "digest_interval_hours": 24,
    "digest_time": "",           # "HH:MM" local — once a day at/after this time; "" = every digest_interval_hours
    "digest_sources": ["files", "memories", "schedules", "todos"],
    "digest_check_interval_seconds": 3600,  # how often the background task checks if one's due
    # --- Push notifications (ntfy.sh — free, keyless, self-hostable).
    # Off by default: unlike webhooks (which only reach your own LAN
    # scripts), this leaves your machine to a third-party relay, same
    # "explicit opt-in" posture as web search / Ollama Cloud. Point
    # notify_ntfy_url at a self-hosted ntfy instance if you'd rather
    # not use the public one. ---
    "notify_ntfy_enabled": False,
    "notify_ntfy_url": "https://ntfy.sh",
    "notify_ntfy_topic": "",
    "notify_ntfy_include_content": False,  # off: phone gets "<event> — open Zenith", nothing private leaves
    "notify_event_types": [],
    # Desktop pop-ups (the in-app history keeps everything regardless).
    # Event types listed here never pop up; quiet hours hold back pop-ups
    # and ntfy pushes ("HH:MM" local time, empty = off; may wrap midnight).
    "notify_desktop_muted": [],
    "notify_quiet_start": "",
    "notify_quiet_end": "",
    "notify_history_days": 30,
    # --- Frontend / experimental ---
    "ui_experimental": False,
}


def _decrypt_sensitive(data: dict[str, Any]) -> None:
    """In-place: sensitive fields are encrypted on disk, plaintext in
    memory — see crypto_service.py. Every other line of code that calls
    `settings.get("email_password")` etc. never needs to know this
    happens; it's transparent at the load/save boundary."""
    try:
        from app.services.crypto_service import SENSITIVE_KEYS, decrypt, is_encrypted
        for key in SENSITIVE_KEYS:
            val = data.get(key)
            if isinstance(val, str) and is_encrypted(val):
                data[key] = decrypt(val)
    except ImportError as exc:
        from app.core.logging import get_logger
        get_logger(__name__).debug("config.crypto_unavailable", error=str(exc))
        # crypto_service unavailable at very-early import time — degrade to plaintext


def _env_bool(raw: str) -> bool:
    return raw.strip().lower() in {"1", "true", "yes", "on"}


# Deploy-time overrides (docker-compose / systemd). Applied only when the
# variable is set and non-empty, so an unset var never clobbers a value the
# user chose in Settings. Env wins over config.json when present.
_ENV_OVERRIDES: dict[str, tuple[tuple[str, ...], Any]] = {
    "auth_enabled": (("ZENITH_AUTH_ENABLED", "AUTH_ENABLED"), _env_bool),
    "auth_shared_secret": (("ZENITH_AUTH_SHARED_SECRET", "AUTH_SHARED_SECRET"), str),
    "cors_allow_origins": (
        ("ZENITH_CORS_ALLOW_ORIGINS", "CORS_ALLOW_ORIGINS"),
        lambda raw: [o.strip() for o in raw.split(",") if o.strip()],
    ),
    "cors_allow_lan": (("ZENITH_CORS_ALLOW_LAN",), _env_bool),
    "searxng_url": (("ZENITH_SEARXNG_URL",), str),
    "web_search_backend": (("ZENITH_WEB_SEARCH_BACKEND",), str),
}


def _apply_env_overrides(data: dict[str, Any]) -> set[str]:
    applied = set()
    # Pointing at a SearXNG instance implies using it.
    if os.environ.get("ZENITH_SEARXNG_URL", "").strip() and not os.environ.get("ZENITH_WEB_SEARCH_BACKEND"):
        data["web_search_backend"] = "searxng"
        applied.add("web_search_backend")
    for key, (names, parse) in _ENV_OVERRIDES.items():
        for name in names:
            raw = os.environ.get(name, "")
            if raw.strip():
                data[key] = parse(raw)
                applied.add(key)
                break
    return applied


def _load_file() -> dict[str, Any]:
    cp = config_path()
    if cp.exists():
        try:
            stored = json.loads(cp.read_text())
            merged = json.loads(json.dumps(DEFAULT_CONFIG))  # deep copy
            merged.update({k: v for k, v in stored.items() if k in merged})
            # deep-merge nested dicts so new default keys aren't lost on upgrade
            for key in ("capability_keywords", "model_overrides"):
                if key in stored and isinstance(stored[key], dict):
                    merged[key] = {**merged[key], **stored[key]}
            _decrypt_sensitive(merged)
            return merged
        except (OSError, json.JSONDecodeError, TypeError, AttributeError) as exc:
            from app.core.logging import get_logger
            get_logger(__name__).warning("config.load_failed", error=str(exc))
    return json.loads(json.dumps(DEFAULT_CONFIG))


class Settings:
    """Thin mutable wrapper so the whole app can share live config state."""

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._env_keys: set[str] = set()
        self.reload()

    def get(self, key: str, default=None):
        return self._data.get(key, default)

    def all(self) -> dict[str, Any]:
        return self._data

    def update(self, patch: dict[str, Any]) -> dict[str, Any]:
        old_values = {k: self.get(k) for k in patch}
        for key in ("capability_keywords", "model_overrides"):
            if key in patch and isinstance(patch[key], dict):
                self._data.setdefault(key, {})
                self._data[key].update(patch[key])
                patch = {k: v for k, v in patch.items() if k != key}
        self._data.update(patch)
        self.save()
        for key, old_value in old_values.items():
            self._log_change(key, old_value, self._data.get(key))
        return self._data

    def save(self) -> None:
        to_write = dict(self._data)
        if self._env_keys:
            # Env-supplied values live only in memory; keep whatever the
            # file had so unsetting the variable restores the user's choice.
            on_disk = _load_file()
            for key in self._env_keys:
                to_write[key] = on_disk.get(key)
        try:
            from app.services.crypto_service import SENSITIVE_KEYS, encrypt
            for key in SENSITIVE_KEYS:
                val = to_write.get(key)
                if isinstance(val, str) and val:
                    to_write[key] = encrypt(val)
        except Exception as exc:
            from app.core.logging import get_logger
            get_logger(__name__).warning("config.encrypt_on_save_failed", error=str(exc))
        config_path().write_text(json.dumps(to_write, indent=2))

    def reload(self) -> None:
        """Re-read `config.json` from disk into memory.

        Useful after the file was edited out-of-band (Settings UI,
        tests with monkeypatched ZENITH_DATA_DIR, etc.)."""
        self._data = _load_file()
        self._env_keys = _apply_env_overrides(self._data)

    def set(self, key: str, value: Any) -> None:
        """Convenience: set one key and persist. Lets tests / callers
        mutate a single field without rebuilding the whole patch dict."""
        old_value = self.get(key)
        self._data[key] = value
        self.save()
        self._log_change(key, old_value, value)

    def _log_change(self, key: str, old_value: Any, new_value: Any) -> None:
        """Best-effort history log for one key's change — shared by
        `set()` and `update()` so both a single-key change and a
        multi-key PATCH /api/config get recorded identically."""
        if old_value == new_value:
            return
        try:
            # Lazy import: settings_history_service -> app.db.storage ->
            # app.db.migrations -> app.core.config would be circular at
            # module load time otherwise.
            from app.services import settings_history_service
            settings_history_service.log_change(key, old_value, new_value)
        except ImportError as exc:
            from app.core.logging import get_logger
            get_logger(__name__).debug("config.history_log_unavailable", error=str(exc))
            # never let history logging break the real config write


settings = Settings()