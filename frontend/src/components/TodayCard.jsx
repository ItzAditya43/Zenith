import { useCallback, useEffect, useState } from "react";
import { api } from "../lib/api";
import { openMail, openMemoryBrowser, openTasks } from "../lib/uiEvents.js";
import Icon from "./Icon.jsx";

const ICON = { task: "bot", mail: "at-sign", todo: "check", schedule: "clock", memory: "layers" };
const LABEL = { task: "Open", mail: "Open mail", todo: "Done", settings: "Fix", memory: "Review" };
const time = (ts) => new Date(ts * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

/** What needs you today, on the home screen. Hidden when there's nothing. */
export default function TodayCard({ onOpenSettings, onOpenTodos }) {
  const [data, setData] = useState(null);
  const [busy, setBusy] = useState("");
  const [note, setNote] = useState("");

  const load = useCallback(() => api.today().then(setData).catch(() => {}), []);
  useEffect(() => {
    load();
    const t = setInterval(load, 60000);
    return () => clearInterval(t);
  }, [load]);

  if (!data || (!data.items.length && !data.events.length)) return null;

  const act = async (it) => {
    if (it.action === "task") openTasks(it.ref);
    else if (it.action === "mail") openMail();
    else if (it.action === "memory") openMemoryBrowser();
    else if (it.action === "settings") onOpenSettings(it.ref);
    else if (it.action === "todo") {
      await api.updateTodo(it.ref, { done: true });
      load();
    }
  };
  const draft = async (it) => {
    setBusy(it.key);
    setNote("");
    try {
      await api.createEmailDraft(it.ref);
      load();
    } catch (err) {
      setNote(err.message);
    } finally {
      setBusy("");
    }
  };

  return (
    <section className="today" aria-label="Today">
      <header>
        <strong>Today</strong>
        <span>{data.headline}</span>
      </header>
      {data.events.length > 0 && (
        <ul className="today-events">
          {data.events.map((e) => (
            <li key={e.id} className={e.now ? "is-now" : ""}><time>{e.all_day ? "All day" : e.now ? "Now" : time(e.start_ts)}</time> {e.title}</li>
          ))}
        </ul>
      )}
      <ul className="today-items">
        {data.items.map((it) => (
          <li key={it.key}>
            <Icon name={ICON[it.kind] || "info"} size={14} />
            <span className="today-text"><b>{it.title}</b><em>{it.sender ? `${it.sender} · ` : ""}{it.why}</em></span>
            {it.kind === "mail" && !it.draft_ready && (
              <button className="wf-btn" disabled={busy === it.key} onClick={() => draft(it)}>{busy === it.key ? "Writing…" : "Draft reply"}</button>
            )}
            <button className="wf-btn" onClick={() => act(it)}>{it.draft_ready ? "Review draft" : LABEL[it.action]}</button>
            {it.kind === "todo" && <button className="wf-btn" onClick={onOpenTodos}>Open</button>}
            <button className="icon-btn" title="Hide until tomorrow" aria-label={`Hide “${it.title}” until tomorrow`}
              onClick={async () => { await api.dismissToday(it.key); load(); }}>
              <Icon name="x" size={12} />
            </button>
          </li>
        ))}
      </ul>
      {note && <p className="settings-error" role="alert">{note}</p>}
      {data.hidden > 0 && <button className="text-btn" onClick={async () => { await api.restoreToday(); load(); }}>Show {data.hidden} hidden</button>}
    </section>
  );
}
