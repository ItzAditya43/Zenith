import { useEffect, useState } from "react";
import ModelBadge from "./ModelBadge";
import MarkdownRenderer from "./MarkdownRenderer";
import { api } from "../lib/api";
import Icon from "./Icon.jsx";
import { openInWorkspace, openMemoryBrowser, openRunReview } from "../lib/uiEvents.js";
import DiffView from "./DiffView.jsx";
import RegenerationDiff from "./RegenerationDiff.jsx";
import DocumentPreview from "./DocumentPreview.jsx";
import { confirmDialog, promptDialog } from "../lib/dialogs.js";

const KIND_ICON = { image: "image", video: "video", document: "file-text", audio: "headphones" };
const TOOL_ICON = {
  bash: "terminal", read_file: "book-open", write_file: "file-pen", list_dir: "folder-open",
  grep: "search", glob: "search",
  web_search: "search", fetch_url: "link",
  shell_start: "terminal", shell_output: "terminal", shell_write_stdin: "terminal",
  shell_kill: "square", shell_list: "layers", spawn_subagent: "bot",
  browser_navigate: "globe", browser_click: "globe", browser_type: "globe",
  browser_get_text: "globe", browser_close: "globe", git: "git-branch",
  run_checks: "check-circle",
};
// Tools whose effects the per-edit Revert / "Undo whole run" can't reverse.
const NO_UNDO_TOOLS = new Set(["bash", "shell_start", "shell_write_stdin", "run_checks", "git"]);
const EDITABLE_DOC_EXTS = [".txt", ".md", ".csv", ".json"];

// Reasoning models (deepseek-r1, qwq, …) emit their scratch-work wrapped in
// <think>...</think> before the real answer. Split it out so it renders as
// a collapsible trace instead of dumping raw reasoning into the reply —
// handles an unterminated tag too (still streaming mid-thought).
function splitThinking(content) {
  if (!content || !content.includes("<think>")) return { trace: null, rest: content };
  const start = content.indexOf("<think>") + "<think>".length;
  const endIdx = content.indexOf("</think>");
  if (endIdx === -1) {
    return { trace: content.slice(start), rest: "", thinking: true };
  }
  const trace = content.slice(start, endIdx);
  const rest = content.slice(0, content.indexOf("<think>")) + content.slice(endIdx + "</think>".length);
  return { trace, rest };
}

// The backend gives up on a truly stuck model after stream_idle_timeout_
// seconds (120s default) and reports a clear error — but 2 minutes of
// silence with zero feedback is a long time to just stare at three dots.
// This is a much earlier, purely informational heads-up; it never
// cancels anything itself (Composer's Stop button already does that).
function SlowReplyHint() {
  const [elapsedMs, setElapsedMs] = useState(0);
  useEffect(() => {
    const start = Date.now();
    const id = setInterval(() => setElapsedMs(Date.now() - start), 1000);
    return () => clearInterval(id);
  }, []);
  if (elapsedMs < 15000) return null;
  return (
    <div className="slow-reply-hint">
      Taking longer than usual ({Math.round(elapsedMs / 1000)}s) — possibly a model too large
      for your GPU/RAM. You can stop and try a smaller one in Settings → Model routing.
    </div>
  );
}

const STAR_FRAMES = ["·", "✢", "✳", "✶", "✻", "✽", "✻", "✶", "✳", "✢"];

/** "✻ Thinking… (12s · esc to stop)" — a cycling glyph and a light sweep
 * across the verb while a reply hasn't started. Static under reduced motion. */
export function StarSpinner({ verb = "Thinking", role }) {
  const [tick, setTick] = useState(0);
  const [secs, setSecs] = useState(0);
  useEffect(() => {
    const start = Date.now();
    const id = setInterval(() => {
      setTick((t) => t + 1);
      setSecs(Math.floor((Date.now() - start) / 1000));
    }, 120);
    return () => clearInterval(id);
  }, []);
  return (
    <span className="star-spinner" data-role={role} role="status" aria-label={`${verb}…`}>
      <span className="star-spinner-glyph" aria-hidden="true">{STAR_FRAMES[Math.floor(tick / 1.5) % STAR_FRAMES.length]}</span>
      <span className="star-spinner-verb">{verb}…</span>
      <span className="star-spinner-meta">({secs}s · esc to stop)</span>
    </span>
  );
}

/** Reasoning streamed from a thinking model (the `thinking` SSE event):
 * live and expandable while it thinks, then "Thought for Ns". */
function LiveThinking({ text, thoughtMs, active }) {
  const [open, setOpen] = useState(false);
  const label = active ? "Thinking" : `Thought for ${Math.max(1, Math.round((thoughtMs || 0) / 1000))}s`;
  return (
    <div className="thinking-trace live-thinking">
      <button className="thinking-trace-toggle" onClick={() => setOpen((v) => !v)} aria-expanded={open}>
        <Icon name={open ? "chevron-down" : "chevron-right"} size={12} />
        {active ? <StarSpinner verb={label} /> : label}
      </button>
      {open && <pre className="thinking-trace-body">{text}</pre>}
    </div>
  );
}

function ThinkingTrace({ trace, thinking }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="thinking-trace">
      <button className="thinking-trace-toggle" onClick={() => setOpen((v) => !v)}>
        <Icon name={open ? "chevron-down" : "chevron-right"} size={12} />
        {thinking ? "Thinking…" : "Reasoning"}
      </button>
      {open && <pre className="thinking-trace-body">{trace}</pre>}
    </div>
  );
}

function DocumentChip({ attachment: a }) {
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState(null); // { filename, download_url } | { error }
  const [previewOpen, setPreviewOpen] = useState(false);
  const editable = a.kind === "document" && EDITABLE_DOC_EXTS.some((ext) => a.name?.toLowerCase().endsWith(ext));

  const handleEdit = async () => {
    const instruction = await promptDialog({ title: `Edit ${a.name}`, message: "Describe the change you want.", placeholder: "e.g. fix the typos in the second paragraph", confirmLabel: "Edit", multiline: true });
    if (!instruction || !instruction.trim()) return;
    setBusy(true);
    setResult(null);
    try {
      const edited = await api.editDocument(a.id, instruction.trim());
      setResult({ filename: edited.filename, download_url: edited.download_url });
    } catch (err) {
      setResult({ error: err.message });
    } finally {
      setBusy(false);
    }
  };

  if (!a.id) {
    return (
      <div className="doc-chip-wrap">
        <span className="msg-attachment-chip" title="This file wasn't in the imported chat"><Icon name="paperclip" size={14} /> {a.name}</span>
      </div>
    );
  }
  if (a.kind === "image") {
    return (
      <a
        className="msg-image-attachment"
        href={`${api.base}/api/attachments/${a.id}/download`}
        target="_blank"
        rel="noopener noreferrer"
        title={a.processing ? `${a.name} — ${a.processing}` : a.name}
      >
        <img src={`${api.base}/api/attachments/${a.id}/download`} alt={a.name} loading="lazy" />
        {a.processing && <span className="msg-attachment-processing">{a.processing}</span>}
      </a>
    );
  }

  return (
    <div className="doc-chip-wrap">
      <span className="msg-attachment-chip" onClick={() => setPreviewOpen(true)} style={{ cursor: "pointer" }}>
        <Icon name={KIND_ICON[a.kind] || "paperclip"} size={14} /> {a.name}
        {a.processing && <em className="msg-attachment-note">{a.processing}</em>}
        {editable && (
          <button
            className="doc-chip-edit-btn"
            onClick={(e) => { e.stopPropagation(); handleEdit(); }}
            disabled={busy}
            title="Edit this document"
            aria-label="Edit this document"
          >
            {busy ? "…" : <Icon name="pencil" size={13} />}
          </button>
        )}
      </span>
      {result?.download_url && (
        <a
          className="doc-chip-result"
          href={`${api.base}${result.download_url}`}
          target="_blank"
          rel="noopener noreferrer"
          download
        >
          <Icon name="check" size={13} /> {result.filename} — download
        </a>
      )}
      {result?.error && (
        <span className="doc-chip-result doc-chip-error">
          <Icon name="alert-triangle" size={13} /> {result.error}
        </span>
      )}
      {previewOpen && (
        <DocumentPreview attachmentId={a.id} filename={a.name} onClose={() => setPreviewOpen(false)} />
      )}
    </div>
  );
}

// `rejected` / `onToggleHunk` (pending edits with 2+ hunks) let you keep or
// skip each "@@" hunk; hunk i matches the backend's i-th diff group.
const REVERTABLE_TOOLS = new Set(["edit_file", "write_file"]);

/** Markdown joins single newlines into one line. People pressing
 * Shift+Enter mean a line break, so in their own messages make each
 * newline a hard break (outside code fences, which keep theirs). */
function keepLineBreaks(text) {
  let inFence = false;
  return (text || "")
    .split("\n")
    .map((line) => {
      if (/^\s*(```|~~~)/.test(line)) inFence = !inFence;
      return inFence || /^\s*(```|~~~)/.test(line) || line.trim() === "" ? line : `${line}  `;
    })
    .join("\n");
}

const FILE_TOOLS = new Set(["read_file", "write_file", "edit_file"]);

function ToolCallCard({ call, onApprove, onDeny, onRevert, onOpenFile }) {
  const [expanded, setExpanded] = useState(() => Boolean(call.diff));
  const [reverting, setReverting] = useState(false);
  const [rejected, setRejected] = useState(() => new Set());
  const hunkCount = call.diff ? call.diff.split("\n").filter((l) => l.startsWith("@@")).length : 0;
  const choosable = call.status === "pending" && hunkCount > 1;
  const toggleHunk = (h) =>
    setRejected((prev) => {
      const next = new Set(prev);
      if (next.has(h)) next.delete(h);
      else next.add(h);
      return next;
    });
  const argsSummary =
    call.args?.command || call.args?.path || call.args?.query || call.args?.url || call.args?.task ||
    call.args?.selector || (call.tool === "git" ? call.args?.op : "") ||
    (call.args?.session_id ? `session ${call.args.session_id.slice(0, 8)}` : "");

  const canRevert =
    call.status === "done" && REVERTABLE_TOOLS.has(call.tool) && call.diff && onRevert;

  const handleRevert = async () => {
    setReverting(true);
    try {
      await onRevert?.(call.id);
    } finally {
      setReverting(false);
    }
  };

  return (
    <div className={`tool-call-card tool-call-${call.status}`}>
      <div className="tool-call-head">
      <button className="tool-call-header" onClick={() => setExpanded((v) => !v)}>
        <span className="tool-call-icon"><Icon name={TOOL_ICON[call.tool] || "wrench"} size={14} /></span>
        <span className="tool-call-name">{call.tool}</span>
        <span className="tool-call-summary">{argsSummary}</span>
        <span className={`tool-call-status-chip tool-call-status-${call.status}`}>
          {{
            running: "running…",
            pending: "needs approval",
            approving: "approving…",
            done: "done",
            denied: "denied",
            refused: "not allowed here",
            reverted: "reverted",
          }[call.status] || call.status}
        </span>
      </button>
      {onOpenFile && FILE_TOOLS.has(call.tool) && call.args?.path && call.status !== "pending" && (
        <button
          className="tool-call-open-btn"
          onClick={() => onOpenFile(call.args.path)}
          title={`Open ${call.args.path} in the workspace`}
          aria-label={`Open ${call.args.path} in the workspace`}
        >
          <Icon name="panel-left" size={12} />
        </button>
      )}
      </div>

      {expanded && (
        <div className="tool-call-body">
          {call.diff ? (
            <DiffView diff={call.diff} rejected={choosable ? rejected : null} onToggleHunk={choosable ? toggleHunk : null} />
          ) : <pre className="tool-call-args">{JSON.stringify(call.args, null, 2)}</pre>}
          {call.result != null && <pre className="tool-call-result">{call.result}</pre>}
        </div>
      )}

      {call.status === "refused" && <p className="setting-hint">{call.why}</p>}
      {call.status === "pending" && (call.why || call.label) && (
        <p className="setting-hint">{call.label ? `Target: ${call.label}. ` : ""}{call.why}</p>
      )}
      {call.status === "pending" && NO_UNDO_TOOLS.has(call.tool) && (
        <p className="tool-call-no-undo">Commands can&apos;t be undone once they run. Undo only covers file edits.</p>
      )}
      {call.status === "pending" && (
        <div className="tool-call-actions">
          <button className="tool-call-approve-btn" onClick={() => onApprove?.(call.id, choosable ? [...rejected] : null)} aria-keyshortcuts="y">
            <Icon name="check" size={13} /> {choosable && rejected.size > 0 ? `Apply ${hunkCount - rejected.size} of ${hunkCount}` : "Approve"} <kbd className="keycap" aria-hidden="true">y</kbd>
          </button>
          <button className="tool-call-deny-btn" onClick={() => onDeny?.(call.id)} aria-keyshortcuts="n">
            <Icon name="x" size={13} /> Deny <kbd className="keycap" aria-hidden="true">n</kbd>
          </button>
        </div>
      )}

      {canRevert && (
        <div className="tool-call-actions">
          <button className="tool-call-revert-btn" onClick={handleRevert} disabled={reverting}>
            <Icon name="rotate-ccw" size={13} /> {reverting ? "Reverting…" : "Revert this edit"}
          </button>
        </div>
      )}
    </div>
  );
}

function BranchSwitcher({ siblings, activeId, onSwitch }) {
  const [comparing, setComparing] = useState(false);
  if (!siblings || siblings.length < 2) return null;
  const idx = siblings.findIndex((s) => s.id === activeId);
  const pos = idx >= 0 ? idx : 0;
  const go = (delta) => {
    const next = siblings[(pos + delta + siblings.length) % siblings.length];
    onSwitch?.(next.id);
  };
  return (
    <>
      <div className="branch-switcher">
        <button onClick={() => go(-1)} title="Previous version" aria-label="Previous version">
          <Icon name="chevron-left" size={13} />
        </button>
        <span>
          {pos + 1}/{siblings.length}
        </span>
        <button onClick={() => go(1)} title="Next version" aria-label="Next version">
          <Icon name="chevron-right" size={13} />
        </button>
        <button onClick={() => setComparing(true)} title="Compare versions side by side" className="branch-switcher-compare" aria-label="Compare versions side by side">
          <Icon name="layers" size={12} />
        </button>
      </div>
      {comparing && (
        <RegenerationDiff
          siblings={siblings}
          initialLeftId={siblings[Math.max(0, pos - 1)].id}
          initialRightId={activeId}
          onClose={() => setComparing(false)}
        />
      )}
    </>
  );
}

function PlanCard({ plan, onDecision }) {
  return (
    <div className={`plan-card plan-card-${plan.status}`}>
      <div className="plan-card-header">
        <Icon name="layers" size={14} />
        <span>Proposed plan</span>
        {plan.status !== "pending" && (
          <span className={`plan-card-status plan-card-status-${plan.status}`}>
            {plan.status === "approved" ? "approved" : "rejected"}
          </span>
        )}
      </div>
      <pre className="plan-card-body">{plan.text}</pre>
      {plan.status === "pending" && (
        <div className="tool-call-actions">
          <button className="tool-call-approve-btn" onClick={() => onDecision?.(plan.id, true)}>
            <Icon name="check" size={13} /> Approve &amp; run
          </button>
          <button className="tool-call-deny-btn" onClick={() => onDecision?.(plan.id, false)}>
            <Icon name="x" size={13} /> Reject
          </button>
        </div>
      )}
    </div>
  );
}

function ageLabel(iso) {
  if (!iso) return "";
  const days = Math.floor((Date.now() - new Date(iso).getTime()) / 86400000);
  if (Number.isNaN(days)) return "";
  if (days < 1) return "today";
  if (days < 31) return `${days}d old`;
  if (days < 365) return `${Math.round(days / 30)}mo old`;
  return `${(days / 365).toFixed(days < 3650 ? 1 : 0)}y old`;
}
const isOld = (iso) => iso && Date.now() - new Date(iso).getTime() > 2 * 365 * 86400000;
function sourceTooltip(s) {
  const parts = [s.url];
  if (s.published) parts.push(`Published ${s.published}`);
  if (s.updated && s.updated !== s.published) parts.push(`Updated ${s.updated}`);
  if (!s.published && !s.updated) parts.push("No date found on the page");
  if (s.checked_at) parts.push(`Checked ${new Date(s.checked_at * 1000).toLocaleString()}`);
  if (s.snippet_only) parts.push("The page couldn't be read; only the search snippet was used");
  return parts.join("\n");
}

/** Thumbs up/down and "wrong model" for one reply. Shown per model under
 * Settings → Model routing; never changes routing by itself. */
function FeedbackButtons({ message }) {
  const [fb, setFb] = useState(message.feedback || null);
  const send = async (patch) => {
    try { setFb(await api.setFeedback(message.id, patch)); } catch { /* not saved — leave as is */ }
  };
  const rating = fb?.rating || 0;
  return (
    <>
      <button className={rating > 0 ? "is-on" : ""} onClick={() => send({ rating: rating > 0 ? 0 : 1 })} title="Good answer" aria-pressed={rating > 0}>
        <Icon name="thumbs-up" size={13} />
      </button>
      <button className={rating < 0 ? "is-on" : ""} onClick={() => send({ rating: rating < 0 ? 0 : -1 })} title="Bad answer" aria-pressed={rating < 0}>
        <Icon name="thumbs-down" size={13} />
      </button>
      <button className={fb?.wrong_model ? "is-on" : ""} onClick={() => send({ wrong_model: !fb?.wrong_model })}
        title={`Flag ${message.model} as the wrong model for this`} aria-pressed={!!fb?.wrong_model}>
        <Icon name="target" size={13} /> {fb?.wrong_model ? "Wrong model" : "Wrong model?"}
      </button>
    </>
  );
}

export default function MessageBubble({
  message,
  onRetry,
  onRegenerate,
  onEdit,
  onApproveTool,
  onDenyTool,
  onRevertTool,
  onOpenInWorkspace,
  onPlanDecision,
  onDeleteMessage,
  siblings,
  onSwitchBranch,
  onOpenEditor,
  personas,
  onRunReverted,
}) {
  const isUser = message.role === "user";
  const [copied, setCopied] = useState(false);
  const [undoingRun, setUndoingRun] = useState(false);
  const [previewSource, setPreviewSource] = useState(null);
  const [shared, setShared] = useState(false);
  const [editing, setEditing] = useState(false);
  const [editText, setEditText] = useState(message.content || "");

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(message.content || "");
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      /* clipboard may be blocked */
    }
  };

  const share = async () => {
    const text = message.content || "";
    // Prefer the native share sheet (mobile/some desktops); fall back to
    // copying so the button always does something useful.
    try {
      if (navigator.share) {
        await navigator.share({ text });
        return;
      }
    } catch {
      /* user dismissed the share sheet — treat as a no-op */
      return;
    }
    try {
      await navigator.clipboard.writeText(text);
      setShared(true);
      setTimeout(() => setShared(false), 1500);
    } catch {
      /* clipboard blocked */
    }
  };

  const saveEdit = () => {
    setEditing(false);
    if (editText.trim() && editText !== message.content) {
      onEdit?.(message, editText.trim());
    }
  };

  return (
    <div className={`msg-row ${isUser ? "msg-row-user" : "msg-row-assistant"}`} id={message?.id ? `msg-${message.id}` : undefined}>
      <div
        className={`msg-bubble ${isUser ? "msg-bubble-user" : "msg-bubble-assistant"} ${
          !isUser && message.toolCalls?.length > 0 ? "msg-bubble-agent" : ""
        }`}
        data-role={!isUser ? message.route_role : undefined}
      >
        {!isUser && message.speaker_persona_id && (
          <div className="group-speaker-badge">
            {message.speakerIcon || personas?.find((p) => p.id === message.speaker_persona_id)?.icon || ""}{" "}
            {message.speakerName || personas?.find((p) => p.id === message.speaker_persona_id)?.name || "Bot"}
          </div>
        )}
        {!isUser && message.model && !message.speaker_persona_id && (
          <ModelBadge model={message.model} role={message.route_role} reason={message.route_reason} confidence={message.confidence} />
        )}

        {message.attachments?.length > 0 && (
          <div className="msg-attachments">
            {message.attachments.map((a) => (
              <DocumentChip key={a.id} attachment={a} />
            ))}
          </div>
        )}

        {!isUser && message.plan && (
          <PlanCard plan={message.plan} onDecision={onPlanDecision} />
        )}

        {/* Reopened chats don't carry the steps themselves; the review has them. */}
        {!isUser && !message.toolCalls?.length && message.agent_steps > 0 && message.parent_id && (
          <div className="build-log">
            <div className="build-log-header">
              <Icon name="terminal" size={12} />
              <span>{message.agent_steps} step{message.agent_steps === 1 ? "" : "s"}</span>
              <button className="build-log-undo-all-btn" onClick={() => openRunReview(message.parent_id)}>Review</button>
            </div>
          </div>
        )}

        {!isUser && message.toolCalls?.length > 0 && (
          <div className="build-log">
            <div className="build-log-header">
              <Icon name="terminal" size={12} />
              <span>
                {message.toolCalls.length} step{message.toolCalls.length === 1 ? "" : "s"}
              </span>
              {message.parent_id && (
                <button className="build-log-undo-all-btn" onClick={() => openRunReview(message.parent_id)}>
                  Review
                </button>
              )}
              {message.toolCalls.some((c) => ["edit_file", "write_file"].includes(c.tool) && c.status === "done") && (
                <button
                  className="build-log-undo-all-btn"
                  disabled={undoingRun}
                  onClick={async () => {
                    if (!(await confirmDialog({ title: "Undo this whole run?", message: "Every file edit from this run is restored to how it was before. Shell commands that already ran can't be undone.", confirmLabel: "Undo run", danger: true }))) return;
                    setUndoingRun(true);
                    try {
                      await api.revertRun(message.parent_id);
                      onRunReverted?.();
                    } finally {
                      setUndoingRun(false);
                    }
                  }}
                >
                  {undoingRun ? "Undoing…" : "Undo whole run"}
                </button>
              )}
            </div>
            <div className="tool-calls">
              {message.toolCalls.map((call) => (
                <ToolCallCard key={call.id} call={call} onApprove={onApproveTool} onDeny={onDenyTool} onRevert={onRevertTool} onOpenFile={onOpenInWorkspace} />
              ))}
            </div>
          </div>
        )}

        {editing ? (
          <div className="msg-edit">
            <textarea
              className="msg-edit-input"
              value={editText}
              onChange={(e) => setEditText(e.target.value)}
              rows={4}
              autoFocus
            />
            <div className="msg-edit-actions">
              <button onClick={saveEdit}>Save</button>
              <button onClick={() => setEditing(false)}>Cancel</button>
            </div>
          </div>
        ) : (
          <div className="msg-content">
            {message.streaming && message.councilMembers && (
              <div className="council-members" role="group" aria-label="Council members">
                {Object.entries(message.councilMembers).map(([m, st]) => (
                  <span key={m} className={`council-member is-${st}`}>
                    {m}
                    {st === "running" ? (
                      <button className="text-btn" onClick={() => api.stopCouncilMember(message.conversationId, m)} aria-label={`Stop ${m}`}>Stop</button>
                    ) : (
                      <em>{st}</em>
                    )}
                  </span>
                ))}
              </div>
            )}
            {message.streaming && !message.content ? (
              <>
                {(message.toolCalls || []).some((tc) => tc.status === "pending") || message.plan?.status === "pending" ? (
                  <span className="awaiting-you" role="status">
                    <span aria-hidden="true">◆</span> waiting for you — <kbd className="keycap">y</kbd> approve · <kbd className="keycap">n</kbd> deny
                  </span>
                ) : message.thinking ? (
                  <LiveThinking text={message.thinking} active />
                ) : (
                  <StarSpinner role={message.route_role} />
                )}
                {!((message.toolCalls || []).some((tc) => tc.status === "pending") || message.plan?.status === "pending") && <SlowReplyHint />}
              </>
            ) : (
              <>
                {message.thinking && <LiveThinking text={message.thinking} thoughtMs={message.thoughtMs} />}
                {(() => {
                  const { trace, rest, thinking } = splitThinking(message.content);
                  return (
                    <>
                      {trace && <ThinkingTrace trace={trace} thinking={thinking} />}
                      <MarkdownRenderer content={isUser ? keepLineBreaks(rest) : rest} onOpenEditor={onOpenEditor} />
                    </>
                  );
                })()}
                {message.streaming && <span className="cursor-blink" data-role={message.route_role} />}
              </>
            )}
            {message.generatedImages?.length > 0 && (
              <div className="msg-generated-images">
                {message.generatedImages.map((src, i) => (
                  <a key={i} href={src} target="_blank" rel="noopener noreferrer">
                    <img src={src} alt="Generated" />
                  </a>
                ))}
              </div>
            )}
          </div>
        )}

        {!isUser && message.sources?.length > 0 && (
          <div className="msg-sources">
            {(() => {
              const mems = message.sources.filter((s) => s.kind === "memory");
              return mems.length > 1 ? (
                <button className="msg-source-chip msg-source-chip-recall" onClick={() => openMemoryBrowser(mems[0].source_id)}
                  title={"Remembered and used for this reply:\n" + mems.map((m) => `• ${m.text}`).join("\n")}>
                  <Icon name="layers" size={12} /> {mems.length} memories
                </button>
              ) : null;
            })()}
            {message.sources.filter((s) => !(s.kind === "memory" && message.sources.filter((x) => x.kind === "memory").length > 1)).map((s, i) =>
              s.url ? (
                <a
                  key={s.url + i}
                  className="msg-source-chip"
                  href={s.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  title={sourceTooltip(s)}
                >
                  {s.n ? <span className="src-n">{s.n}</span> : <Icon name="link" size={12} />}
                  <span className="src-title">{s.title || s.url}</span>
                  {(s.kind && s.kind !== "page") && <span className="src-kind">{s.kind}</span>}
                  {ageLabel(s.updated || s.published) && (
                    <span className={`src-age ${isOld(s.updated || s.published) ? "is-old" : ""}`}>{ageLabel(s.updated || s.published)}</span>
                  )}
                  {s.snippet_only && <span className="src-kind" title="Only the search snippet was available">snippet</span>}
                </a>
              ) : s.kind === "document" && s.attachment_id ? (
                <button
                  key={s.attachment_id + i}
                  className="msg-source-chip msg-source-chip-recall"
                  title={`Click to preview — used: "${s.text}"`}
                  onClick={() => setPreviewSource(s)}
                >
                  <Icon name="file-text" size={12} /> {s.source_id}{s.page ? ` · p. ${s.page}` : ""}
                </button>
              ) : s.kind === "code" ? (
                <button
                  key={(s.source_id || "") + i}
                  className="msg-source-chip msg-source-chip-recall"
                  title={`${s.path}:${s.start}-${s.end}\n${s.text}`}
                  onClick={() => openInWorkspace(s.path, s.start)}
                >
                  <Icon name="file-text" size={12} /> {s.path}:{s.start}
                </button>
              ) : s.kind === "memory" ? (
                <button
                  key={(s.source_id || "") + i}
                  className="msg-source-chip msg-source-chip-recall"
                  title={`Remembered: "${s.text}" — click to see or edit`}
                  onClick={() => openMemoryBrowser(s.source_id)}
                >
                  <Icon name="layers" size={12} /> memory
                </button>
              ) : (
                <span
                  key={(s.source_id || "") + i}
                  className="msg-source-chip msg-source-chip-recall"
                  title={s.text}
                >
                  <Icon name="layers" size={12} />{" "}
                  {s.kind === "folder" ? "watched folder" : "past conversation"}
                </span>
              )
            )}
          </div>
        )}
        {previewSource && (
          <DocumentPreview
            attachmentId={previewSource.attachment_id}
            filename={previewSource.source_id}
            highlightText={previewSource.text}
            onClose={() => setPreviewSource(null)}
          />
        )}

        {message.interrupted && (
          <div className="msg-interrupted">
            <Icon name="alert-triangle" size={13} /> {message.interrupted_reason || "Interrupted"}
            {onRetry && (
              <button className="msg-retry-btn" onClick={() => onRetry(message)}>
                Retry
              </button>
            )}
          </div>
        )}

        {!message.streaming && !editing && (
          <div className="msg-actions-row">
            <div className="msg-actions">
              <button onClick={copy} title="Copy">
                {copied ? <><Icon name="check" size={13} /> Copied</> : <><Icon name="copy" size={13} /> Copy</>}
              </button>
              {isUser && onEdit && (
                <button onClick={() => setEditing(true)} title="Edit & resend">
                  <Icon name="pencil" size={13} /> Edit
                </button>
              )}
              {!isUser && onRegenerate && (
                <button onClick={() => onRegenerate(message)} title="Regenerate response">
                  <Icon name="rotate-ccw" size={13} /> Regenerate
                </button>
              )}
              {!isUser && message.id && message.model && (
                <FeedbackButtons message={message} />
              )}
              {message.content && (
                <button onClick={share} title="Share (or copy)">
                  {shared ? <><Icon name="check" size={13} /> Copied</> : <><Icon name="share" size={13} /> Share</>}
                </button>
              )}
              {onDeleteMessage && (
                <button onClick={() => onDeleteMessage(message)} title="Delete this message" className="msg-action-danger">
                  <Icon name="trash" size={13} /> Delete
                </button>
              )}
            </div>
            <BranchSwitcher siblings={siblings} activeId={message.id} onSwitch={onSwitchBranch} />
          </div>
        )}
      </div>
    </div>
  );
}