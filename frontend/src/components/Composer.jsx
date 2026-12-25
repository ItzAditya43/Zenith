import { useEffect, useMemo, useRef, useState } from "react";
import { useSilenceStop } from "../hooks/useVoiceActivity";
import { useVoiceRecorder } from "../hooks/useVoiceRecorder";
import { api } from "../lib/api";
import Icon from "./Icon.jsx";
import VoiceRecordingPanel from "./VoiceRecordingPanel.jsx";
import ScreenshotButton from "./ScreenshotButton.jsx";

const KIND_ICON = { image: "image", video: "video", document: "file-text", audio: "headphones", other: "paperclip" };

const MODES = [
  { id: "off", icon: "message-circle", label: "Just chat", hint: "Answer from context — no search, no tools." },
  { id: "search", icon: "search", label: "Web search", hint: "Search the web for this message." },
  { id: "research", icon: "flask", label: "Deep Research", hint: "Multi-step investigation and a written report, instead of a quick answer." },
  { id: "agent", icon: "bot", label: "Agent", hint: "Zenith can run commands and read/write files across multiple steps.", requires: "agentAvailable" },
  { id: "council", icon: "users", label: "Council", hint: "Ask all your configured models at once, compare the answers.", requires: "councilAvailable" },
  { id: "compare", icon: "layers", label: "Compare 2", hint: "Ask two specific models this one message, side by side — no Settings setup needed.", requires: "compareAvailable" },
  { id: "image", icon: "image", label: "Image", hint: "Generate an image from your prompt with a local Stable Diffusion server.", requires: "imageAvailable" },
];

// "/research how do heat pumps work" runs one message in that mode without
// touching the mode picker. Tab completes the command.
const SLASH = [
  { cmd: "/search", mode: "search", hint: "search the web for this message" },
  { cmd: "/research", mode: "research", hint: "multi-step research report" },
  { cmd: "/agent", mode: "agent", hint: "let the agent use tools", requires: "agentAvailable" },
  { cmd: "/council", mode: "council", hint: "ask all council models", requires: "councilAvailable" },
  { cmd: "/image", mode: "image", hint: "generate an image", requires: "imageAvailable" },
  { cmd: "/chat", mode: "off", hint: "plain chat, no tools" },
];

function ModePicker({ mode, setMode, agentAvailable, councilAvailable, imageAvailable, compareAvailable }) {
  const [open, setOpen] = useState(false);
  const ref = useRef(null);

  useEffect(() => {
    if (!open) return;
    const onClickOutside = (e) => {
      if (ref.current && !ref.current.contains(e.target)) setOpen(false);
    };
    const onEscape = (e) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", onClickOutside);
    document.addEventListener("keydown", onEscape);
    return () => {
      document.removeEventListener("mousedown", onClickOutside);
      document.removeEventListener("keydown", onEscape);
    };
  }, [open]);

  const availability = { agentAvailable, councilAvailable, imageAvailable, compareAvailable };
  const available = MODES.filter((m) => !m.requires || availability[m.requires]);
  const current = MODES.find((m) => m.id === mode) || MODES[0];

  return (
    <div className="mode-picker" ref={ref}>
      <button
        className={`mode-picker-btn ${mode !== "off" ? "is-active" : ""}`}
        onClick={() => setOpen((v) => !v)}
        aria-haspopup="listbox"
        aria-expanded={open}
        title={`${current.label} — ${current.hint}`}
      >
        <Icon name={current.icon} size={15} />
        <span className="mode-picker-label">{current.label}</span>
        <span className="mode-picker-caret" aria-hidden="true">
          <Icon name={open ? "chevron-up" : "chevron-down"} size={13} />
        </span>
      </button>
      {open && (
        <ul className="mode-picker-menu" role="listbox">
          {available.map((m) => (
            <li key={m.id}>
              <button
                className={`mode-picker-option ${m.id === mode ? "is-selected" : ""}`}
                role="option"
                aria-selected={m.id === mode}
                onClick={() => {
                  setMode(m.id);
                  setOpen(false);
                }}
              >
                <span className="mode-picker-option-icon" aria-hidden="true">
                  <Icon name={m.icon} size={15} />
                </span>
                <span>
                  <span className="mode-picker-option-label">{m.label}</span>
                  <span className="mode-picker-option-hint">{m.hint}</span>
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

const isCloudModel = (m) => /(^|-)cloud$/.test(m.split(":")[1] || "");

let _policyCache = null;
function ModelPicker({ models, value, onChange }) {
  const [autoHint, setAutoHint] = useState(_policyCache || "Zenith picks by capability");
  useEffect(() => {
    if (_policyCache) return;
    api.getConfig().then((c) => {
      const pol = c.routing_policy || (c.route_to_cloud_models ? "allow_selected" : "manual_remote");
      _policyCache = pol === "local_only" ? "Picks by capability · only this machine"
        : pol === "api_first" ? "Picks by capability · API models first"
        : pol === "allow_selected" ? `Picks by capability · may use ${(c.routing_allowed_providers || []).join(", ") || "remote providers"}`
        : "Picks by capability · stays on this machine";
      setAutoHint(_policyCache);
    }).catch(() => {});
  }, []);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const ref = useRef(null);
  const searchRef = useRef(null);

  useEffect(() => {
    if (!open) return;
    const onClickOutside = (e) => {
      if (ref.current && !ref.current.contains(e.target)) setOpen(false);
    };
    const onEscape = (e) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", onClickOutside);
    document.addEventListener("keydown", onEscape);
    return () => {
      document.removeEventListener("mousedown", onClickOutside);
      document.removeEventListener("keydown", onEscape);
    };
  }, [open]);

  useEffect(() => {
    // Autofocus without stealing the composer's own focus ring on open.
    // Query reset happens in the toggle handler below, not here, so this
    // effect only touches the DOM (focus), never component state.
    if (open) requestAnimationFrame(() => searchRef.current?.focus());
  }, [open]);

  const q = query.trim().toLowerCase();
  const filtered = q ? models.filter((m) => m.toLowerCase().includes(q)) : models;
  const local = filtered.filter((m) => !isCloudModel(m));
  const cloud = filtered.filter(isCloudModel);
  const showAuto = !q || "auto".includes(q);

  const pick = (m) => {
    onChange(m);
    setOpen(false);
  };

  return (
    <div className="mode-picker" ref={ref}>
      <button
        className={`model-override-btn ${value ? "is-active" : ""}`}
        onClick={() => {
          setOpen((v) => !v);
          setQuery("");
        }}
        aria-haspopup="listbox"
        aria-expanded={open}
        title={value ? `Model: ${value}` : "Auto (model routing)"}
        aria-label={value ? `Model: ${value}` : "Auto (model routing)"}
      >
        <Icon name="bolt" size={15} />
        <span className="model-override-label">{value ? (value.includes("::") ? value.split("::")[1] : value.split(":")[0]) : "Auto"}</span>
        <span className="mode-picker-caret" aria-hidden="true">
          <Icon name={open ? "chevron-up" : "chevron-down"} size={13} />
        </span>
      </button>
      {open && (
        <div className="mode-picker-menu model-override-menu" role="listbox" aria-label="Choose a model">
          {models.length > 6 && (
            <div className="model-override-search">
              <Icon name="search" size={13} aria-hidden="true" />
              <input
                ref={searchRef}
                type="text"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Search models…"
                aria-label="Search models"
              />
            </div>
          )}
          <ul className="model-override-list">
            {showAuto && (
              <li>
                <button
                  className={`mode-picker-option ${!value ? "is-selected" : ""}`}
                  role="option"
                  aria-selected={!value}
                  onClick={() => pick("")}
                >
                  <span className="mode-picker-option-text">
                    <span className="mode-picker-option-label">Auto</span>
                    <span className="mode-picker-option-hint">{autoHint}</span>
                  </span>
                </button>
              </li>
            )}
            {local.length > 0 && (
              <li className="model-override-group-label" role="presentation">
                <Icon name="hard-drive" size={11} aria-hidden="true" /> Local — stays on this machine
              </li>
            )}
            {local.map((m) => (
              <li key={m}>
                <button
                  className={`mode-picker-option ${m === value ? "is-selected" : ""}`}
                  role="option"
                  aria-selected={m === value}
                  title={m}
                  onClick={() => pick(m)}
                >
                  <span className="mode-picker-option-label">{m}</span>
                </button>
              </li>
            ))}
            {cloud.length > 0 && (
              <li className="model-override-group-label model-override-group-label-cloud" role="presentation">
                <Icon name="cloud" size={11} aria-hidden="true" /> Ollama Cloud — leaves this machine
              </li>
            )}
            {cloud.map((m) => (
              <li key={m}>
                <button
                  className={`mode-picker-option ${m === value ? "is-selected" : ""}`}
                  role="option"
                  aria-selected={m === value}
                  title={m}
                  onClick={() => pick(m)}
                >
                  <span className="mode-picker-option-label">{m}</span>
                </button>
              </li>
            ))}
            {!showAuto && local.length === 0 && cloud.length === 0 && (
              <li className="model-override-empty" role="presentation">No models match "{query}"</li>
            )}
          </ul>
        </div>
      )}
    </div>
  );
}

export default function Composer({
  onSend,
  onStop,
  disabled,
  conversationId = null,
  isStreaming = false,
  agentAvailable = false,
  councilAvailable = false,
  imageAvailable = false,
  onError = () => {},
  seedText = null,
  continuousVoice = false,
  autoListenNonce = null,
  voiceStopNonce = null,
  onVoicePhase,
  installedModels = [],
  centered = false,
  messages = [],
  contextWindow = 8192,
  maxContextMessages = 24,
  statusModel = null,
  tokPerSec = null,
  runFlags = { agentMode: "manual", sandbox: false },
}) {
  const [text, setText] = useState("");
  const [modelOverride, setModelOverride] = useState("");
  const [pending, setPending] = useState([]); // [{id, filename, kind, uploading}]
  const [transcribing, setTranscribing] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [micError, setMicError] = useState(null);
  const [mode, setMode] = useState("off");
  const activeMode = mode;
  const [compareA, setCompareA] = useState("");
  const [compareB, setCompareB] = useState("");

  useEffect(() => {
    if (mode === "compare" && installedModels.length >= 2 && !compareA && !compareB) {
      setCompareA(installedModels[0]);
      setCompareB(installedModels[1]);
    }
  // oxlint-disable-next-line react-hooks/exhaustive-deps -- seed the pickers only when entering compare mode, not on every pick
  }, [mode, installedModels]);
  const fileInputRef = useRef(null);
  const textareaRef = useRef(null);
  const { recording, error: recorderError, supported, stream, start, stop, cancel } = useVoiceRecorder();

  // Surface recorder errors inline (replaces the old alert()).
  useEffect(() => {
    if (recorderError) setMicError(recorderError.message);
  }, [recorderError]);

  // Seeded from a "quick action" on selected text elsewhere in the app
  // (BranchTree switches don't seed; only explicit quote/explain actions do).
  useEffect(() => {
    if (!seedText) return;
    setText((t) => (t ? `${t}\n${seedText.text}` : seedText.text));
    textareaRef.current?.focus();
  }, [seedText]);

  // Auto-grow textarea (Tier 6 #9)
  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = Math.min(el.scrollHeight, 200) + "px";
  }, [text]);

  const transcribeAndInsert = async (blob) => {
    if (!blob) return;
    setTranscribing(true);
    setMicError(null);
    try {
      const result = await api.transcribe(blob);
      // Continuous mode is a hands-free loop: skip the "review before
      // sending" step and go straight to send, same as a typed Enter.
      if (continuousVoice && result.text?.trim()) {
        onSend(result.text.trim(), [], null, false, false, false, null);
      } else {
        setText((t) => (t ? `${t} ${result.text}` : result.text));
      }
    } catch (err) {
      setMicError(`Transcription failed: ${err.message}`);
    } finally {
      setTranscribing(false);
    }
  };

  // Continuous voice mode: once the assistant's spoken reply finishes,
  // App.jsx bumps this nonce to hand the mic back automatically.
  useEffect(() => {
    if (autoListenNonce == null || !continuousVoice) return;
    setMicError(null);
    start().catch(() => {});
  // oxlint-disable-next-line react-hooks/exhaustive-deps -- fire only when App hands the mic back (nonce bump), not when start/continuousVoice identities change
  }, [autoListenNonce]);

  const handleFiles = async (files) => {
    for (const file of files) {
      const localId = `local-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
      // Images get a local preview straight away, before the upload finishes.
      const preview = file.type?.startsWith("image/") ? URL.createObjectURL(file) : null;
      setPending((p) => [...p, {
        id: localId, filename: file.name, kind: preview ? "image" : "other", uploading: true, preview, size: file.size,
      }]);
      try {
        const result = await api.upload(file, conversationId);
        setPending((p) =>
          p.map((a) => (a.id === localId ? { ...result, uploading: false, preview, size: file.size } : a))
        );
      } catch (err) {
        if (preview) URL.revokeObjectURL(preview);
        setPending((p) => p.filter((a) => a.id !== localId));
        onError(`Upload failed: ${err.message}`);
      }
    }
  };

  // Ctrl/Cmd+V with an image (or files) on the clipboard attaches them,
  // like pasting a screenshot into any chat app. Plain text pastes as usual.
  const handlePaste = (e) => {
    const items = Array.from(e.clipboardData?.items || []);
    const files = items.filter((it) => it.kind === "file").map((it) => it.getAsFile()).filter(Boolean);
    if (!files.length) return;
    e.preventDefault();
    const stamp = new Date().toISOString().replace(/[:.]/g, "-").slice(0, 19);
    handleFiles(files.map((f, i) => {
      if (f.name && f.name !== "image.png") return f;
      const ext = (f.type.split("/")[1] || "png").replace("jpeg", "jpg");
      return new File([f], `pasted-${stamp}${files.length > 1 ? `-${i + 1}` : ""}.${ext}`, { type: f.type });
    }));
  };

  const removeAttachment = (id) =>
    setPending((p) => {
      const gone = p.find((a) => a.id === id);
      if (gone?.preview) URL.revokeObjectURL(gone.preview);
      return p.filter((a) => a.id !== id);
    });

  const slashAvailable = SLASH.filter(
    (s) => !s.requires || { agentAvailable, councilAvailable, imageAvailable }[s.requires]
  );
  const slashMatches =
    text.startsWith("/") && !/\s/.test(text) ? slashAvailable.filter((s) => s.cmd.startsWith(text.toLowerCase())) : [];

  const handleSend = () => {
    if (disabled) return;
    if (!text.trim() && pending.length === 0) return;
    if (pending.some((a) => a.uploading)) return;
    let body = text.trim();
    let mode = activeMode;
    const slash = /^\/(\w+)\s+([\s\S]+)$/.exec(body);
    const hit = slash && slashAvailable.find((s) => s.cmd === `/${slash[1].toLowerCase()}`);
    if (hit) {
      mode = hit.mode;
      body = slash[2].trim();
    }
    const isCompare = mode === "compare" && compareA && compareB && compareA !== compareB;
    onSend(
      body,
      pending.map((a) => a.id),
      null,
      mode === "search",
      mode === "agent" && agentAvailable,
      mode === "research",
      null,
      (mode === "council" && councilAvailable) || isCompare,
      mode === "image" && imageAvailable,
      modelOverride || null,
      isCompare ? [compareA, compareB] : null
    );
    setText("");
    setPending([]);
    setModelOverride(""); // one-shot: back to auto-routing next message
  };

  const handleKeyDown = (e) => {
    if (e.key === "Tab" && slashMatches.length > 0) {
      e.preventDefault();
      setText(`${slashMatches[0].cmd} `);
      return;
    }
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      handleSend();
    }
  };

  // --- Microphone: push-to-talk (hold) is the primary interaction. ---
  // We deliberately do NOT also bind onClick to start/stop — doing both made
  // a single click start a recording, stop it, then start a second orphaned
  // recording. Hold = record, release = transcribe. A plain click toggles
  // record on/off for trackpad/touch users.
  const handleMicDown = async (e) => {
    e.preventDefault();
    if (recording) return;
    setMicError(null);
    try {
      await start();
    } catch {
      /* error is surfaced via recorderError -> micError */
    }
  };

  const handleMicUp = async (e) => {
    e.preventDefault();
    if (!recording) return;
    const blob = await stop();
    await transcribeAndInsert(blob);
  };

  const handleMicClick = async () => {
    // Only treat as a toggle if the pointer didn't already do a down/up cycle
    // (i.e. a genuine click without drag). Guard against double-triggering.
    if (recording) {
      const blob = await stop();
      await transcribeAndInsert(blob);
    } else {
      setMicError(null);
      try {
        await start();
      } catch {
        /* surfaced via micError */
      }
    }
  };

  const handleMicStopFromPanel = async () => {
    if (!recording) return;
    const blob = await stop();
    await transcribeAndInsert(blob);
  };

  // Hands-free: end the turn on its own once you stop talking.
  useSilenceStop(continuousVoice && recording ? stream : null, handleMicStopFromPanel);

  useEffect(() => {
    if (voiceStopNonce != null) handleMicStopFromPanel();
  // oxlint-disable-next-line react-hooks/exhaustive-deps -- fire only on the nonce bump from the voice orb
  }, [voiceStopNonce]);

  useEffect(() => {
    onVoicePhase?.(recording ? "listening" : transcribing ? "transcribing" : null);
  }, [recording, transcribing, onVoicePhase]);

  const handleMicCancel = () => {
    cancel();
    setMicError(null);
  };

  // Spacebar hold-to-talk when the composer area is focused but the textarea
  // is not (Tier 3 #4).
  const handleComposerKeyDown = (e) => {
    if (e.code === "Space" && e.target !== textareaRef.current && !recording) {
      e.preventDefault();
      handleMicDown(e);
    }
  };
  const handleComposerKeyUp = (e) => {
    if (e.code === "Space" && recording) {
      e.preventDefault();
      handleMicUp(e);
    }
  };

  // Rough estimate only (chars/4, same ballpark heuristic used across the
  // industry for a quick gauge — actual tokenization is model-specific).
  // Mirrors the backend's own truncation window (max_context_messages) so
  // the percentage roughly tracks what will actually get sent.
  const contextUsage = useMemo(() => {
    const recent = messages.slice(-maxContextMessages);
    const chars = recent.reduce((sum, m) => sum + (m.content?.length || 0), 0) + text.length;
    const tokens = Math.ceil(chars / 4);
    const limit = contextWindow || 8192;
    return { tokens, limit, pct: Math.round((tokens / limit) * 100) };
  }, [messages, text, maxContextMessages, contextWindow]);

  const micTitle = !supported
    ? "Microphone not supported"
    : recording
    ? "Release to stop (hold to talk)"
    : "Voice input — hold to talk, click to toggle";

  return (
    <div
      className={`composer ${dragging ? "composer-dragging" : ""} ${centered ? "composer-centered" : ""}`}
      onDragOver={(e) => {
        e.preventDefault();
        setDragging(true);
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={(e) => {
        e.preventDefault();
        setDragging(false);
        if (e.dataTransfer.files?.length) handleFiles(Array.from(e.dataTransfer.files));
      }}
      onKeyDown={handleComposerKeyDown}
      onKeyUp={handleComposerKeyUp}
    >
      {dragging && <div className="composer-drop-overlay">Drop files to attach</div>}

      {micError && (
        <div className="composer-mic-error" role="alert">
          <span>{micError}</span>
          <button onClick={() => setMicError(null)} title="Dismiss" aria-label="Dismiss">
            <Icon name="x" size={13} />
          </button>
        </div>
      )}

      {pending.length > 0 && (
        <div className="composer-attachments" aria-label="Attachments">
          {pending.map((a) =>
            a.preview ? (
              <div className={`attach-thumb ${a.uploading ? "is-uploading" : ""}`} key={a.id} title={a.filename}>
                <img src={a.preview} alt={a.filename} />
                {a.uploading && <span className="attach-spinner" aria-label="Uploading" />}
                <button className="attach-remove" onClick={() => removeAttachment(a.id)} aria-label={`Remove ${a.filename}`}>
                  <Icon name="x" size={11} />
                </button>
              </div>
            ) : (
              <div className={`attach-file ${a.uploading ? "is-uploading" : ""}`} key={a.id} title={a.filename}>
                <span className="attach-file-icon">
                  {a.uploading ? <span className="attach-spinner" aria-label="Uploading" /> : <Icon name={KIND_ICON[a.kind] || "paperclip"} size={15} />}
                </span>
                <span className="attach-file-meta">
                  <span className="attach-file-name">{a.filename}</span>
                  <span className="attach-file-sub">
                    {(a.filename.split(".").pop() || "file").toUpperCase()}
                    {a.size ? ` · ${a.size < 1024 * 1024 ? `${Math.max(1, Math.round(a.size / 1024))} KB` : `${(a.size / 1024 / 1024).toFixed(1)} MB`}` : ""}
                  </span>
                </span>
                <button className="attach-remove" onClick={() => removeAttachment(a.id)} aria-label={`Remove ${a.filename}`}>
                  <Icon name="x" size={11} />
                </button>
              </div>
            )
          )}
        </div>
      )}

      {recording || transcribing ? (
        <VoiceRecordingPanel
          stream={stream}
          transcribing={transcribing}
          onStop={handleMicStopFromPanel}
          onCancel={handleMicCancel}
        />
      ) : (
      <div className="composer-row">
        {slashMatches.length > 0 && (
          <ul className="slash-menu" role="listbox" aria-label="Commands">
            {slashMatches.map((s) => (
              <li key={s.cmd}>
                <button type="button" role="option" aria-selected="false" onClick={() => setText(`${s.cmd} `)}>
                  <span className="slash-cmd">{s.cmd}</span> <span className="slash-hint">{s.hint}</span>
                </button>
              </li>
            ))}
            <li className="slash-tip" aria-hidden="true">tab to complete</li>
          </ul>
        )}
        <input
          ref={fileInputRef}
          type="file"
          multiple
          hidden
          onChange={(e) => {
            handleFiles(Array.from(e.target.files));
            e.target.value = "";
          }}
        />
        <textarea
          ref={textareaRef}
          className="composer-input"
          placeholder={
            recording
              ? "Listening… release to stop"
              : transcribing
              ? "Transcribing…"
              : typeof window !== "undefined" && window.innerWidth < 560
              ? "Message Zenith"
              : "Ask anything, or paste an image…"
          }
          aria-label="Message"
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={handleKeyDown}
          onPaste={handlePaste}
          rows={1}
          disabled={transcribing}
        />
        <div className="composer-controls">
          <div className="composer-controls-left">
            <button
              className="composer-icon-btn"
              onClick={() => fileInputRef.current?.click()}
              title="Attach image, document, or video"
              aria-label="Attach image, document, or video"
            >
              <Icon name="paperclip" size={17} />
            </button>
            <ScreenshotButton
              onCapture={async (dataUrl) => {
                try {
                  const res = await fetch(dataUrl);
                  const blob = await res.blob();
                  const file = new File([blob], `screenshot-${Date.now()}.png`, { type: "image/png" });
                  await handleFiles([file]);
                } catch (err) {
                  onError(`Screenshot capture failed: ${err.message}`);
                }
              }}
            />
            <ModePicker
              mode={mode}
              setMode={setMode}
              agentAvailable={agentAvailable}
              councilAvailable={councilAvailable}
              imageAvailable={imageAvailable}
              compareAvailable={installedModels.length >= 2}
            />
            {mode === "compare" && installedModels.length >= 2 && (
              <>
                <ModelPicker models={installedModels} value={compareA} onChange={setCompareA} />
                <span className="compare-vs">vs</span>
                <ModelPicker models={installedModels} value={compareB} onChange={setCompareB} />
              </>
            )}
            {mode !== "compare" && installedModels.length > 0 && (
              <ModelPicker models={installedModels} value={modelOverride} onChange={setModelOverride} />
            )}
          </div>
          <div className="composer-controls-right">

            {!isStreaming && (
              <button
                className={`composer-icon-btn mic-btn ${recording ? "mic-btn-active" : ""}`}
                onMouseDown={handleMicDown}
                onMouseUp={handleMicUp}
                onMouseLeave={() => recording && handleMicUp({ preventDefault() {} })}
                onClick={handleMicClick}
                disabled={!supported}
                title={micTitle}
                aria-label={micTitle}
              >
                <Icon name={recording ? "square" : "mic"} size={16} />
              </button>
            )}

            {/* One slot: send morphs into stop while a reply streams. */}
            <button
              className={`composer-send-btn ${isStreaming ? "is-stop" : ""}`}
              onClick={isStreaming ? onStop : handleSend}
              disabled={!isStreaming && (disabled || (!text.trim() && pending.length === 0))}
              title={isStreaming ? "Stop generating (Esc)" : "Send (Enter)"}
              aria-label={isStreaming ? "Stop generating" : "Send"}
            >
              {isStreaming ? <span className="stop-glyph" aria-hidden="true" /> : <Icon name="send" size={16} />}
            </button>
          </div>
        </div>
      </div>
      )}
      {!recording && !transcribing && (
        <div className="composer-status-line" aria-label="Session status">
          {statusModel && (
            <span><span className="composer-status-mark" aria-hidden="true">◆</span> {statusModel}</span>
          )}
          {mode === "agent" && (
            <span title="Undo reverts file edits, not commands.">
              {runFlags.agentMode === "semi" ? "semi-auto" : runFlags.agentMode === "auto" ? "on its own" : runFlags.agentMode === "plan" ? "plan-first" : runFlags.agentMode}
              {runFlags.sandbox ? " · sandbox ◉" : " · no sandbox"}
            </span>
          )}
          <span
            className="composer-status-ctx"
            data-level={contextUsage.pct >= 90 ? "high" : contextUsage.pct >= 70 ? "medium" : "low"}
            title={`~${contextUsage.tokens.toLocaleString()} tokens of an estimated ${contextUsage.limit.toLocaleString()}-token context window (rough estimate — actual tokenization varies by model)`}
          >
            ctx <span aria-hidden="true">{"▰".repeat(Math.min(10, Math.round(contextUsage.pct / 10)))}{"▱".repeat(10 - Math.min(10, Math.round(contextUsage.pct / 10)))}</span> {contextUsage.pct}%
          </span>
          {isStreaming && tokPerSec > 0 && <span className="composer-status-speed">⌁ {tokPerSec.toFixed(0)} tok/s</span>}
          <span className="composer-status-keys">{isStreaming ? "esc stop" : "↵ send · ⇧↵ newline"}</span>
        </div>
      )}
    </div>
  );
}
