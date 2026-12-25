# Changelog

## [Unreleased]

## [1.5.0] — 2026-12-26

### Added
- Encryption at rest (Settings → Data): the database, search index and attachments, with the key in your computer's keyring and a recovery code for everything else. Backups made while it's on are encrypted too. Off until you turn it on.
- Trash: deleted chats (with their attachments), messages, notes, to-dos, events, memories and research reports can be put back for 30 days, or as long as you choose. Every delete offers Undo. Search looks inside deleted things too.
- Chat archives: download a chat as one zip with its files and sources, readable without Zenith, and import it into another Zenith (Settings → Data). Manage chats exports several at once.
- Agent limits per project: which other folders, commands and websites the agent may use there, and which kinds of action always ask or never happen. They hold in every autonomy mode, for helper agents and for background tasks. (Project settings → Agent limits.)
- Replay an agent run from its review: see step by step what your current settings, limits or another autonomy mode would change, without calling a model or running anything. Recordings can be downloaded for a bug report or kept as a regression test, and turned off in Settings → Data.

### Changed
- "Forget everything" can be undone. Empty the trash to be rid of memories for good.

### Fixed
- Deleting a chat or message left its text in the search index, so later answers could still quote it.
- A share link kept working after its chat was deleted.
- The sources under a reply disappeared when the chat was reopened. They're saved with it now.
- Restoring a backup on a computer with another user name or data folder lost track of its attachments.
- The log no longer contains the start of new memories, search queries or attachment names.
- Reopening a chat lost the Review button on earlier agent runs.
- On a first run, a message sent right after opening Zenith or pressing New chat could disappear from view (it was saved). New chats now open at once and nothing is cleared after you've sent something.

## [1.4.1] — 2026-12-25

### Fixed
- Zenith could start with no visible window when another program's virtual X server had taken over the display number. It now checks that the display is really the desktop's, and uses Wayland if not.
- If the app was killed or crashed, its backend kept running and the next start talked to the old one.

## [1.4.0] — 2026-12-25

### Added
- Companion (Settings → Companion): a character that floats over your desktop. Click it from any app and tell it what to do. Pick one of six or use your own picture, with a different one per mood if you like.
- "On its own" autonomy: the agent carries a task through and stops only before risky steps such as sending, buying, deleting, passwords and terminal commands, and says why it's asking.
- The agent's browser reads pages as a numbered list of buttons and fields and uses real mouse and keyboard input, which works on far more sites. It can also scroll, go back, press keys and choose from dropdowns, and can run in a window you watch and stay signed in to.
- Scrolling and waiting in desktop control.

### Changed
- Approvals name what will be clicked instead of showing its number.
- Text on screens, pages and in files is marked as information, so it can't give the agent instructions as easily.
- Starting Zenith twice brings the running one forward.

### Fixed
- The agent could click or type in Zenith's own windows, including its approval buttons. It now can't, in any mode.
- Closing any Zenith window stopped its backend.
- Desktop control didn't work on Hyprland versions configured in Lua: switching windows, opening apps and clicking all failed. Both formats are supported now.
- Some apps ignored the agent's first click.
- The app no longer crashes at startup when the X11 display is missing but Wayland is there.

## [1.3.0] — 2026-12-25

### Added
- API models first: paste a key on the home screen, in the tour or in Settings → Providers. Zenith recognises whose it is, checks it with a real reply and shows which model it will use for what. If a key's owner isn't clear it asks, and never tries the key on several companies.
- Model routing → "API models first, this machine as backup". Cheap models answer quick messages, mid-priced ones do the rest, and local models take over when an API fails.
- "What can this computer run?" in Installed models: which model sizes fit your memory, and roughly how fast.
- Test your models: short, rule-checked tasks for everyday use, code, reasoning and tool calls, with speed, and a suggested model for each role.
- Today on the home screen: tasks waiting for you, mail that needs an answer, to-dos due or overdue, failing schedules and today's events. Optionally, reply drafts written ahead for you to review.
- Suggestions learned from your corrections, each with its evidence and an undo.

### Changed
- The agent adapts to the model: a shorter tool list and an example for small local models, built-in tool calling for API and cloud models, and one retry when a model sends broken JSON.
- Voice replies start with the first sentence instead of after the whole answer, and skip code and links. Talking over a reply also stops it being written.
- A computer without Ollama is no longer shown as a problem.

### Fixed
- Newer OpenAI models that reject older request settings now work, and one retired model in a provider's list no longer fails the key check.
- An agent reply containing two tool calls was treated as unreadable. The first one now runs.
- Spoken replies left temporary audio files behind.
- Links to the docs from the website opened an old copy of the project.
- macOS installers build again (unsigned).
- Security: a crafted PDF could use up memory while being read (pypdf updated).

## [1.2.8] — 2026-11-27

### Added
- Settings → API keys: keys for your own scripts, with scopes, rotation and revocation. Example clients for Python and TypeScript, a versioned API, and docs/API.md.
- Get started: a readiness check with copyable fixes, and a checklist you can dismiss or pick up later.
- Routing policy: choose which providers auto-routing may use, a monthly spending limit, and a clear message when a provider is blocked.
- Code intelligence in the workspace: symbol search, go to definition, find references, a Problems tab with your project's type checker, and an optional check-and-fix loop for the agent.
- Project index: coding chats pull in the relevant code and docs and cite them as path:line.
- Video and images: analysis of a time range with timestamps, and OCR.
- Schedules: "every day at 08:00" or "Mon and Thu at 18:30" in your timezone, daylight-saving safe. Next run, missed runs while asleep, the model used, a notification after 3 failures and an automatic pause after 5. Deleting keeps the history.
- Passcode: a recovery code, "Forgot passcode?", lock when idle, sign out other devices. Changing the passcode now needs the current one.
- Memory contradictions: see both sides with where and when each came from, then keep one, keep both, merge or dismiss. Every choice can be undone.
- Daily digest at a set time, with chosen sources (folders, memories, schedule runs, to-dos) and the list of items each digest was built from.
- Phone pushes are private by default (only the kind of event, unless you allow details), with a test button, retry and a delivered/failed mark in notifications. Duplicate notifications are merged.
- Webhooks are signed (HMAC), retried, logged and switched off after 10 failures in a row, with a test button and secret rotation.
- Backups record version, schema and checksums; restoring shows a preview and refuses corrupt or newer backups.
- System health says how to fix each problem, shows response times and can re-check one part. A diagnostic bundle for bug reports shows every file before you download it.
- Every error shows an error ID that matches the log.
- MCP servers: allow, ask or turn off each tool, see which ones only read, and when the server was last checked.
- Watched folders: include and skip patterns with a preview, and links that point outside the folder are never followed.
- Model downloads can be cancelled (and resume later) and stop early when the disk is too full.
- To-dos: priority, project, due date and search. Notes: search, earlier versions with restore, and Markdown export.
- Automation rules have a dry run that shows exactly what would happen.
- Council: each model has its own time limit and Stop button.
- Deep research shows its plan first so you can edit it.
- PDF answers cite the page.
- Chat search understands from:me, model:, after:, before: and project:.
- Imports show a preview and can be undone as a whole.
- Terminal: Interrupt and Restart buttons; stuck shells are force-closed.
- Image generation: test the server connection and see its loaded model.
- Usage export as CSV. Traces leave out your prompts unless you turn that on.
- docs/SUPPORT.md: where data lives, what uninstalling leaves behind, and what the passcode does and doesn't protect.

### Fixed
- Restoring a crafted backup could write files outside the attachments folder.
- Code previews could reach Zenith's API. They now have no network access, and the API refuses changes from sandboxed pages.
- A malformed chunk from an OpenAI-compatible provider could end a reply. Dropped connections and timeouts now give a clear message.
- The agent's type check could report errors that were already fixed.
- Keyboard focus is visible everywhere, motion is reduced when your system asks for it, and touch targets are larger on phones.

## [1.2.7] — 2026-11-27

(1.2.6 was tagged but never published — a build problem; everything it had is here.)

### Added
- Mail (sidebar): the inbox sorted into urgent / needs reply / FYI / newsletters, your own filters first, and reply drafts that are only sent when you press Send.
- Calendar: import .ics files or a calendar's secret iCal link, export as .ics, and a clash check before adding.
- Research workspaces: notes, a claims list tying each claim to its sources, and "Check for updates" re-runs saved as new versions.
- Automations that add to-dos, to-dos as triggers, and schedules that turn results into to-dos.
- Background tasks (sidebar → Tasks): queue agent work that keeps running with the window closed, watch it live, approve steps, cancel, and get notified.
- Run review: a Review button on agent replies and tasks shows changed files with diffs, commands and checks, and the timeline, with Accept / Undo all / Continue.
- Manage chats: filter by title, tag and state, save filters, and pin, tag, archive, restore or delete in bulk.
- Answer feedback (thumbs and "wrong model?") with per-model totals under Model routing; nothing is applied automatically.
- Compare models: one prompt on 2–4 models side by side with time to first word, total time and speed; saved, with a winner.
- Notifications: a bell with a searchable history, per-kind pop-up switches and quiet hours.
- Prompt templates: quick actions with fields like {{file}} or {{tone|friendly}}; shareable packs of quick actions, personas and automation rules with an import preview.
- Safe sharing: a preview that finds emails, phone numbers, keys, IPs and home paths; the link serves a frozen redacted copy.
- Imports from Open WebUI, OpenAI-style message lists and Markdown, with duplicate skipping and source tags; export options for metadata and attachments.
- Web sources show their kind, page dates and when they were checked; answers cite [n].
- Knowledge graph search, filters and a detail pane that opens items.
- Knowledge cleanup: reviewable merges and removals for duplicate, stale and orphaned memories and index entries, with undo.

## [1.2.5] — 2026-11-26

### Added
- Conversation state: long chats are compacted into goals, decisions, constraints, facts, files, open questions and next actions, each linked to its source messages. Inspect, edit, pin or regenerate it from the chat menu; pinned items survive edits and regeneration.
- Memory browser: search, edit, re-scope (everywhere / one project / one chat), merge, turn off, forget and export memories. Uncertain or private facts wait for your approval, a never-remember list blocks topics, and each reply shows the memories it used.
- Prebuilt Docker images for amd64 and arm64 on GHCR; `docker compose pull && docker compose up -d` installs without building.

## [1.2.4] — 2026-11-24

### Added
- Workflows (sidebar → Workflows): a visual canvas where you drag Input, Agent, Memory, Web search, Human review and Output nodes onto a grid and wire them together. Run it and each step lights up as it works, with a live trace, per-node output, and a pause for your approval at review nodes. Independent branches run at the same time; a failed step skips only what depends on it. Workflows and their run history are saved locally.

## [1.2.3] — 2026-11-22

### Changed
- The Zenith logo at the top of the sidebar is a Home button: the sun rises and a new chat opens.
- Scrollbars are thin and only appear while you hover.

## [1.2.2] — 2026-11-22

### Changed
- The home screen shows the Zenith mark, animated: the ring draws, the horizon extends and the sun rises, then glows while you type.
- Notes, To-do, Calendar, Research, Usage, Health, Backups, What's new, Shortcuts, the folder and project dialogs and the command palette now share the look of Settings and the home screen.

## [1.2.1] — 2026-11-21

### Changed
- Settings is grouped (General, Models, Agent, You, Data & privacy) with a search box, restyled to match the home screen.
- Smoother motion: background animations run at the same speed on any refresh rate, render sharply on HiDPI, follow the theme colour and pause when the window is hidden; the home screen eases in.

### Fixed
- The microphone works in the Linux desktop app (it failed with "Invalid constraint").

## [1.2.0] — 2026-11-21

### Added
- A new home screen and message box, a Code entry point in the sidebar that opens your project with files, an editor and a terminal beside the chat, and a guided first-run tour of everything Zenith does (replay it from the command palette).
- Desktop control (off by default): a popout on Super+Space (Hyprland) or Ctrl+Alt+Space where you tell Zenith what to do on your desktop. It opens apps and links, switches windows and workspaces, types, presses shortcuts, reads the screen, and clicks buttons by name using the accessibility tree or on-screen text, asking you before every action. It never touches password managers.
- The desktop app installs updates itself: it checks quietly after start and from the tray, shows what's new, and on "Install and restart" downloads, verifies the signature, installs and restarts.
- Bubblewrap sandbox for agent commands on Linux: no Docker needed, starts instantly; the working folder is writable, system folders read-only, the rest of your home invisible, no network by default.
- API providers next to Ollama (Settings → Providers): OpenAI, Anthropic (Claude), Google Gemini, OpenRouter, Groq, DeepSeek, Mistral, xAI, Together, and local LM Studio / llama.cpp / vLLM servers, or any OpenAI-compatible URL. Their models appear in every model picker as `provider::model` and work in chat, agent mode, research and the rest. Keys are encrypted on this machine and never shown again. API models are never chosen automatically unless you allow cloud models in Model routing.

## [1.1.0] — 2026-11-15

### Added
- Paste images with Ctrl/Cmd+V; attachments show as thumbnails or file cards above the message box.
- Browse and download models from the Ollama library in Settings → Installed models, with sizes, download size and how each size would run on your machine.
- Your Ollama account and plan in Settings. Pinned cloud models are checked at startup and when pinned, so one your plan doesn't cover is skipped before the first message.

### Changed
- Every confirmation, prompt and dropdown is drawn by Zenith in your theme instead of by the operating system.
- The collapsed sidebar is an icon rail with tooltips.
- New Stop button; Settings is larger and no longer overflows; About shows the real version.

### Fixed
- Line breaks typed with Shift+Enter are kept in sent messages.

### Added
- Workspace drawer: the bound folder's files and a terminal open beside the chat instead of over it. CodeMirror editor with highlighting and search, a real shell in the folder, "Ask about selection" to drop code into the message box, and an open button on file steps in agent runs. Replaces the old full-screen code editor.
- Changes tab in the workspace: branch, staged and unstaged files with diffs, stage, commit, switch or create branches, push. With a GitHub remote and the `gh` CLI, open issues and pull requests are listed; "Work on it" hands an issue to the agent, and "Open PR" creates the pull request.
- After each agent edit, a quick checker (ruff or a compile check for Python, `node --check`, `gofmt`, JSON parsing) runs on the file and errors go straight back to the model.
- "New task in a separate copy": a git worktree on its own branch with its own chat, so the agent can work without touching your checkout.
- Edit selection: select lines in the workspace editor, describe the change, review it as a diff, apply.
- Optional "Commit each change" for agent mode: every file edit becomes its own commit on a `zenith/…` work branch, never on main.
- Long chats no longer forget their beginning: messages that fall outside the context window (24 by default) are folded into a short running summary that the model sees on later turns. Editing or switching branches rebuilds it. On by default (`summarize_long_chats`).
- The repo map is ranked by your request: files whose paths and function names match what you asked, and files edited recently, get their outline first. On large projects it used to fill up with bare file names.
- The agent eval has 12 tasks instead of 5: implementing a function from its tests, a bug spread across files, finding code by search, git commits and branches, structured JSON edits, and writing tests.

## [1.0.1] — 2026-11-14

### Changed
- Native Ollama tool calling is now off by default. On the agent eval, `qwen3.5:4b` scored 8/10 with Zenith's JSON protocol and 3/10 with native tool calling. Turn it back on in Settings → Agent tools.
- README: what each autonomy mode runs without asking, and a table of models tried in agent mode.

### Added
- "Undo reverts file edits, not commands" next to the autonomy picker, and a reminder on approval cards for shell commands.
- `python -m evals agent --native-tools` to compare the two tool protocols on a model.

### Fixed
- A pinned model Ollama refuses (retired, or needs paid credits) no longer traps every chat. Zenith remembers the refusal for 30 minutes, routes as if nothing were pinned, and Settings → Model routing marks the pin "Not working" with the reason. The fallback model is now always one that runs on this machine.
- Saving a model pin or routing setting now shows an error if it fails, instead of silently doing nothing.
- The desktop app no longer fails to write its embedding cache (it was written to a relative `data` folder, which is read-only in the packaged app).
- A native tool call that Ollama rejects (HTTP 500 "XML syntax error") no longer ends the agent turn; that step falls back to the JSON protocol.
- Tool calls nested inside their own arguments (`{"tool": "x", "args": {"tool": "x", "args": {...}}}`) are unwrapped instead of failing.

## [1.0.0] — 2026-11-13

First public release.

### Added
- Agent `grep` and `glob` tools: search file contents and find files by pattern without going through `bash`. They skip `node_modules`, `.git`, build output and binaries, cap their output, and run without asking in semi-auto when the search stays inside the working directory.
- Repo map: with a working directory bound, the agent starts each turn with an outline of the project's source files and the functions and classes in them, so small-context models can find code without exploring first. On by default; toggle in Settings → Agent tools.

## [0.11.1] — 2026-11-01

### Added
- Native directory picker for working directories and watched folders: browse with breadcrumbs, quick locations (Home, Desktop, Documents, Downloads…), recent working directories, or the OS's own folder dialog in the desktop app — replaces the old plain-text prompt.

### Fixed
- Model picker (composer ⚡ icon) grew past the top of the window with a realistic model list and had no way to search or tell local models from Ollama Cloud ones. Now bounded with scroll, searchable past 6 models, and grouped local-first with cloud models under their own labelled, flagged section.
- Header "More panels" menu rendered each icon above its label instead of beside it, and used CSS-generated text for labels (not reliably exposed to screen readers). Fixed the layout, added real label text and `aria-label`s, and grouped the 13 actions into Workspace / Reports & Knowledge / System.
- Every small floating menu (model picker, header-more, mode picker, slash menu, selection toolbar, status rail, model badge) now uses the same frosted-glass surface as the command palette — on the OLED theme their previous near-black background was visually indistinguishable from the page behind them.

## [0.11.0] — 2026-10-31

### Added
- Hands-free voice mode: full-screen orb, stops recording when you stop talking, talk over a reply to interrupt.
- Approve or skip each hunk of an agent file edit.
- Native Ollama tool calling for models that support it (Settings → Agent tools).
- MCP server gallery: curated servers plus search of the official MCP registry, one-click install.
- Projects as workspaces: default persona and standing instructions per project.
- Pair a phone: QR code for your Tailscale/LAN address with a checklist of what's missing.
- Slash commands in the composer (`/search`, `/research`, `/agent`, `/council`, `/image`, `/chat`).
- "Remembered: …" toast with Undo after a reply teaches Zenith something.
- Agent eval scores per model in Settings → Models.
- Capability-based routing (vision/embedding/thinking from Ollama), sticky-routing guard, background re-embed after an embedding-model switch.
- OLED night dim (optional, 22:00–07:00).

### Changed
- 45% lighter startup: panels load on demand, smaller code highlighter, CSS 83 → 18.5 kB gzip.
- Screenshot-driven UI pass: mobile header, message actions, tables, OLED replies.

### Fixed
- Whisper transcription and TTS no longer block every other request while they run.
- Background re-embedding pauses during a live reply (no model swap mid-answer on small GPUs).
- RAG database access is thread-safe (a background re-index could crash the process).
- The backend test suite no longer leaves a temp dir per test in /tmp.

## [0.10.1] — 2026-10-30

### Fixed
- Desktop API connections now use the sidecar's IPv4 loopback URL instead of deriving a fetch URL from Tauri's custom webview scheme. This fixes startup failures across Linux, Windows, and macOS.
- Desktop startup retries backend connections with capped backoff until the sidecar becomes available.

## [0.10.0] — 2026-10-30

Version numbers jump to continue the in-app "What's new" sequence (0.8, 0.9);
the 0.2.0 entry below was an internal development milestone.

### Highlights
- OLED Ember theme (default for new installs), boot splash with health checks, live "thinking" stream, status line, y/n/Esc keys, dithered empty state, trace sparklines.
- Thinking models no longer stall replies (`thinking_mode`: auto/on/off); post-reply work moved off the critical path.
- Chats never auto-route to Ollama Cloud models (`route_to_cloud_models`, off); hardware-aware model choice; specialised models kept out of the general pool.
- Desktop: sqlite-vec now bundled (vector search worked only in dev before); pinned PyInstaller toolchain fixes the hung Windows build; macOS build added.


### Security (hardening)
- Backend binds to 127.0.0.1 by default; remote clients are refused until a passcode or shared secret exists; DNS-rebinding protection (Host allowlist).
- `/api/config` no longer returns the email password, shared secret or passcode hash; settings history redacts secrets (existing rows scrubbed).
- Passcode lock: per-install salt, 600k PBKDF2, unlock tokens are HMACs (not the hash), brute-force backoff.
- Agent: optional Docker sandbox; semi-auto no longer auto-runs `git reset/clean/push`, `find -delete`, `env`, newline/`$VAR` tricks, or out-of-tree reads; model-initiated fetches can't reach loopback/LAN/metadata addresses.
- Dependency upgrades clearing all pip-audit advisories (starlette 1.x, mcp 2.x, pypdf 6, Pillow 13, lxml 6, python-multipart).

### Fixed
- Vector search never ran with real embedding models (table fixed at 384 dims); memories were never embedded; `rag_embedding_model` was ignored. New RAG status + re-embed button.
- Piper TTS wrote empty audio (piper-tts 1.4 API change).
- Attaching 2+ documents kept only the last one and dropped web/transcript context.
- "Web search returned nothing" note never fired; Deep Research step-limit reply was empty.
- Memory eviction / folder rescans deadlocked for 10s and left deleted content retrievable.
- Command-palette actions ran with stale state; router misreported semantic-match confidence; recovery skills never recorded for file-tool errors.

### Added
- Per-turn traces (routing, context, tool calls, timing) with a traces panel.
- `python -m evals`: routing, RAG recall and agent task-success benchmarks.
- Hardware-aware starter model setup (`python -m app.setup_models`, run by install scripts).
- SearXNG compose profile + settings UI, with DuckDuckGo fallback.
- Per-person profiles on a shared machine (`ZENITH_PROFILE`, `run.sh --profile`).
- Playwright end-to-end suite; strict TypeScript for the API layer and hooks; tests 114 → 330+, coverage 35% → 55%.

### Changed
- SettingsPanel split into 18 section components; App.jsx header/palette extracted.
- Remaining "Cortex" names → Zenith (`ZENITH_*` env vars; `CORTEX_*` still accepted).
- README rewritten as a short overview; full reference moved to docs/FEATURES.md.

## [0.2.0] — 2026-07-08 — Full audit implementation

### Phase 0 — Safety net
- Added `pytest` backend test suite (18 tests): app boot, health endpoint, migration runner, storage CRUD, router logic, chat round-trip, FTS5 search
- Added `schema_version` table + ordered migration runner in `migrations.py`
- Added structured JSONL logging via `structlog` replacing bare `print()` calls
- Routing decisions logged as `{timestamp, message_excerpt, chosen_model, role, reason, latency_ms}`

### Phase 1 — Critical correctness & security
- **Attachment persistence**: moved `_REGISTRY` from in-memory dict to SQLite `attachments` table (migration v2)
- **Attachment validation**: added `python-magic` content-sniffing before dispatching to parsers
- **Attachment cleanup**: background sweeper task (configurable interval) + delete-on-conversation-delete cascade
- **Health check**: `/api/health` now probes Ollama, Whisper, and TTS; returns `ok`/`degraded`/`down` with 503 on `down`
- **Router resilience**: automatic one-time retry against configured fallback model on mid-stream failure; `"downgrade"` SSE event surfaced to client
- **SSE robustness**: `:heartbeat` comment frames every `sse_heartbeat_seconds`; `Request.is_disconnected()` polling
- **Frontend stream resilience**: `AbortController`-based cancellation; interrupted bubbles show retry affordance
- **Auth**: optional shared-secret header/basic-auth middleware (config-gated, off by default); CORS tightened to configurable allowlist
- **Config validation**: `ConfigPatch` Pydantic model rejects invalid enums/ranges with 422

### Phase 2 — Smart routing
- **Embeddings-based semantic routing**: cosine-similarity fallback when embedding model configured
- **Sticky routing**: bias toward previous turn's model when no new hard constraint introduced
- **Context-window-aware routing**: queries `ollama show <model>` (cached), prefers larger-context model when needed
- **Cost/latency-aware routing**: rolling average response time per model tracked
- **Confidence + override UX**: router emits confidence score; `ModelBadge` popover shows it
- **Router unit tests**: `decide()` covered for regex, embedding, sticky, context-window, confidence threshold

### Phase 3 — Voice pipeline
- **Voice discovery UX**: `/api/voice/available_voices` endpoint; Settings UI shows "no voice installed" state
- **Streaming/chunked TTS**: sentence-by-sentence synthesis as assistant reply streams in
- **Barge-in / interrupt**: stop control while `status === "speaking"` halts playback immediately
- **Push-to-talk**: hold-to-talk (`onMouseDown`/`onMouseUp`) + spacebar hold when composer focused; click-toggle as fallback
- **Piper path caching**: `_piper_voice_paths()` cached; invalidated on voice list refresh

### Phase 4 — Multimodal depth
- **OCR fallback**: detects near-empty `pypdf.extract_text()` output, falls back to vision model or `pytesseract`
- **Scene-aware video sampling**: `ffmpeg` scene-change detection for representative frames
- **Multi-document synthesis**: proportional context budgeting across documents with source labels
- **Architecture note**: attachments/router abstraction verified for future image-gen backend

### Phase 5 — RAG / long-term memory
- **Chunking + embedding on upload**: documents chunked at upload time, embedded via `embedding` capability, stored via `sqlite-vec`
- **Retrieval-augmented turns**: top-k relevant chunks retrieved instead of naive head+tail truncation; graceful fallback if no embedding model
- **Conversation memory**: past conversations indexed for cross-conversation retrieval ("what did I discuss about X")
- **Config surface**: chunk size, overlap, top-k exposed in settings with sane defaults

### Phase 6 — Frontend UX/polish
- **Message editing & regeneration**: versioned messages, "edit and resend", "regenerate response"
- **Copy buttons**: copy-code and copy-message in `MessageBubble`
- **Streaming abort**: visible stop button during generation wired to `AbortController`
- **Conversation title auto-generation**: one-shot prompt against fastest model after first assistant response
- **Conversation search**: SQLite FTS5 full-text search surfaced in `Sidebar` (LIKE fallback)
- **Keyboard shortcuts**: Cmd/Ctrl+K search, Cmd/Ctrl+Enter send, Escape closes settings/search
- **Drag-and-drop attachments**: onto composer area
- **Mobile sidebar**: toggle + overlay/backdrop with close-on-click-outside
- **Composer auto-grow**: replaces fixed `rows={1}` overflow-scroll
- **Theme toggle**: explicit dark/light toggle, defaults to `prefers-color-scheme`
- **Loading states**: fade-in for `AmbientField`; loading skeleton for initial conversation load
- **Reduced motion**: `AmbientField` respects `prefers-reduced-motion`
- **Bundle splitting**: `three.js`, `react-syntax-highlighter`, `react-markdown` in lazy-loaded chunks
- **Router transparency popover**: popover on routing badge showing matched keyword/embedding neighbor
- **System notification**: on completed response when tab is backgrounded (Notification API)
- **Delete confirmation**: brief animation instead of instant removal

### Phase 7 — Operational maturity
- **Docker Compose**: `docker-compose.yml` with Ollama, backend, frontend services + health checks
- **Rate limiting**: per-conversation asyncio lock prevents concurrent Ollama OOM
- **Timeouts**: `OllamaClient.chat_stream` uses configurable `request_timeout_seconds` (default 600s)
- **Model pre-warming**: optional pre-load of general model on startup (config-gated, off by default)
- **Cache headers**: `Cache-Control: public, max-age=15` on `/api/config` and `/api/models`
- **`/api/models/refresh`**: explicit endpoint to bust ModelRegistry TTL cache
- **`pyproject.toml`**: moved from hard-pinned `requirements.txt` to PEP 621 with `pip-compile`-compatible deps
- **CI**: GitHub Actions workflow running backend `pytest` + frontend `npm run build` on every push/PR
- **API docs**: FastAPI tags/descriptions/examples on all route handlers
- **Full test coverage**: `router.py`, `orchestrator.py`, `document_service.py`, attachment lifecycle, RAG retrieval path
