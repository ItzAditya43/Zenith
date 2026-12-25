import { useCallback, useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { api } from "../lib/api";
import { confirmDialog } from "../lib/dialogs.js";
import { undoDelete } from "../lib/trash.js";
import { onRestored, openConversation } from "../lib/uiEvents.js";
import Icon from "./Icon.jsx";
import Select from "./Select.jsx";

const KINDS = {
  chat: ["Chats", "Chat", "message-circle"],
  messages: ["Messages", "Messages", "message-circle"],
  note: ["Notes", "Note", "file-text"],
  todo: ["To-dos", "To-do", "check"],
  event: ["Events", "Event", "calendar"],
  memory: ["Memories", "Memory", "layers"],
  report: ["Reports", "Report", "search"],
};
const kindOf = (k) => KINDS[k === "memories" ? "memory" : k] || ["", k, "trash"];
const KEEP = [[7, "7 days"], [30, "30 days"], [90, "90 days"], [365, "A year"], [0, "Don't keep"]];

function ago(ts) {
  const s = Date.now() / 1000 - ts;
  if (s < 90) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return new Date(ts * 1000).toLocaleDateString();
}
function left(ts) {
  const d = Math.ceil((ts - Date.now() / 1000) / 86400);
  return d <= 1 ? "gone within a day" : `${d} days left`;
}

/** Everything deleted lately, ready to be put back. */
export default function TrashPanel({ onClose }) {
  const [items, setItems] = useState(null);
  const [days, setDays] = useState(30);
  const [kind, setKind] = useState("");
  const [q, setQ] = useState("");
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState("");

  const load = useCallback(
    () => api.listTrash(kind, q).then((d) => { setItems(d.items); setDays(d.days); }).catch((e) => setMsg(e.message)),
    [kind, q],
  );
  useEffect(() => { const t = setTimeout(load, q ? 200 : 0); return () => clearTimeout(t); }, [load, q]);
  useEffect(() => onRestored([...Object.keys(KINDS), "memories"], load), [load]);
  useEffect(() => {
    const onKey = (e) => e.key === "Escape" && !document.querySelector(".app-dialog-overlay") && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const restore = async (it) => {
    setBusy(it.id);
    setMsg("");
    try {
      const [back] = await undoDelete([it.id]);
      if (back.conversation_id) { onClose(); openConversation(back.conversation_id); }
    } catch (e) { setMsg(e.message); } finally { setBusy(""); }
  };
  const purge = async (it) => {
    if (!(await confirmDialog({ title: "Delete this for good?", message: `“${it.title}” can't be restored after this.`, confirmLabel: "Delete for good", danger: true }))) return;
    try { await api.purgeTrash(it.id); } catch (e) { setMsg(e.message); }
    load();
  };
  const empty = async () => {
    if (!(await confirmDialog({ title: "Empty the trash?", message: "Everything in it is deleted for good, including attached files.", confirmLabel: "Empty trash", danger: true }))) return;
    try { await api.emptyTrash(); } catch (e) { setMsg(e.message); }
    load();
  };
  const keep = async (v) => {
    const n = Number(v);
    if (n < days) {
      const message = n === 0 ? "Everything in the trash now goes too, and from now on deleting is final."
        : `Anything deleted more than ${n} days ago goes too.`;
      if (!(await confirmDialog({ title: "Keep deleted things for less time?", message, confirmLabel: "Change", danger: true }))) return;
    }
    try { await api.patchConfig({ trash_days: n }); setDays(n); if (n === 0) await api.emptyTrash(); } catch (e) { setMsg(e.message); }
    load();
  };
  const filtered = Boolean(kind || q);
  const keepOptions = KEEP.some(([v]) => v === days) ? KEEP : [[days, `${days} days`], ...KEEP];

  return createPortal(
    <div className="notes-overlay" onClick={onClose}>
      <div className="notes-modal membrowser trash-modal" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true" aria-labelledby="trash-title">
        <div className="notes-header">
          <span id="trash-title"><Icon name="trash" size={16} /> Trash</span>
          <div className="membrowser-head-actions">
            <button className="wf-btn danger" onClick={empty} disabled={!items?.length && !filtered}>Empty trash</button>
            <button className="icon-btn" onClick={onClose} aria-label="Close"><Icon name="x" size={14} /></button>
          </div>
        </div>
        <div className="membrowser-tools">
          <input className="membrowser-search" placeholder="Search deleted things, including what was in them…" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search the trash" />
          <div className="membrowser-filters" role="tablist">
            {[["", "All"], ...Object.entries(KINDS).map(([k, v]) => [k, v[0]])].map(([k, label]) => (
              <button key={k} role="tab" aria-selected={kind === k} className={`membrowser-filter ${kind === k ? "is-on" : ""}`} onClick={() => setKind(k)}>{label}</button>
            ))}
          </div>
        </div>
        {msg && <div className="cstate-error" style={{ margin: "0 26px 10px" }}>{msg}</div>}
        <div className="membrowser-list">
          {!items ? <p className="conversation-empty">Loading…</p> : items.length === 0 ? (
            <p className="conversation-empty">{filtered ? "Nothing deleted matches that." : days === 0 ? "Deleted things aren't kept." : "The trash is empty."}</p>
          ) : items.map((it) => (
            <div key={it.id} className="membrowser-row">
              <Icon name={kindOf(it.kind)[2]} size={15} />
              <div className="membrowser-main">
                <div className="membrowser-text trash-text">{it.title}</div>
                <div className="membrowser-meta">
                  <span className="mb-badge">{kindOf(it.kind)[1]}</span>
                  {it.detail && <span>{it.detail}</span>}
                  <span>deleted {ago(it.deleted_at)}</span>
                  <span>{left(it.expires_at)}</span>
                </div>
              </div>
              <div className="membrowser-actions">
                <button className="wf-btn" onClick={() => restore(it)} disabled={busy === it.id}>Restore</button>
                <button className="icon-btn" onClick={() => purge(it)} aria-label={`Delete “${it.title}” for good`} title="Delete for good"><Icon name="trash" size={14} /></button>
              </div>
            </div>
          ))}
        </div>
        <div className="membrowser-foot">
          <div className="membrowser-opt">
            <span>Keep deleted things for</span>
            <Select value={String(days)} onChange={(e) => keep(e.target.value)} aria-label="Keep deleted things for">
              {keepOptions.map(([v, label]) => <option key={v} value={String(v)}>{label}</option>)}
            </Select>
          </div>
        </div>
      </div>
    </div>,
    document.body,
  );
}
