import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../../lib/api";
import { ACTIVE, desktop, inDesktopApp, stepsOf } from "../../lib/companion.js";
import { TOOL_LABEL, toolDetail } from "../../lib/toolLabels.js";
import Icon from "../Icon.jsx";
import Avatar from "./Avatar.jsx";

const SPOT = "zenith-companion-spot"; // {right, bottom} of the window, in screen pixels
const SMALL = [128, 136];
const LARGE = [380, 540];

const saved = () => {
  try { return JSON.parse(localStorage.getItem(SPOT) || "null") || {}; } catch { return {}; }
};

/** The floating companion: click it anywhere to ask for something, watch it
 * work, answer when it needs you, stop it at any time. */
export default function Companion() {
  const [data, setData] = useState(null);
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  const [error, setError] = useState("");
  const [answered, setAnswered] = useState(() => new Set());
  const input = useRef(null);
  const press = useRef(null);

  const load = useCallback(() => api.companion().then(setData).catch(() => setData((d) => d && { ...d, offline: true })), []);
  const run = data?.run;
  const busy = run && ACTIVE.includes(run.status);

  useEffect(() => {
    document.documentElement.classList.add("companion-root");
    try { document.documentElement.setAttribute("data-theme", localStorage.getItem("zenith-theme") || "oled-ember"); } catch { /* default look */ }
  }, []);

  useEffect(() => {
    const first = setTimeout(load, 0);
    const t = setInterval(load, busy ? 1200 : open ? 3000 : 6000);
    return () => { clearTimeout(first); clearInterval(t); };
  }, [load, busy, open]);

  useEffect(() => {
    const [width, height] = open ? LARGE : SMALL;
    const fit = async () => {
      // The app always sets the size; Hyprland places the window itself.
      const spot = saved();
      await desktop("companion_frame", { width, height, ...spot }).catch(() => {});
      await api.frameCompanion(width, height).catch(() => {});
    };
    fit();
    const again = open ? null : setTimeout(fit, 1500); // once the new window is really on screen
    if (open) setTimeout(() => input.current?.focus(), 80);
    return () => clearTimeout(again);
  }, [open]);

  // Dragging moves the window; a press that doesn't move is a click.
  const onDown = (e) => { if (e.button === 0) press.current = [e.clientX, e.clientY]; };
  const onMove = async (e) => {
    if (!press.current || Math.hypot(e.clientX - press.current[0], e.clientY - press.current[1]) < 5) return;
    press.current = null;
    if (!inDesktopApp()) return;
    const { getCurrentWindow } = await import("@tauri-apps/api/window");
    const w = getCurrentWindow();
    await w.startDragging().catch(() => {});
    setTimeout(async () => {
      const [p, s] = [await w.outerPosition(), await w.outerSize()];
      try { localStorage.setItem(SPOT, JSON.stringify({ right: p.x + s.width, bottom: p.y + s.height })); } catch { /* not remembered */ }
      api.companionMoved().catch(() => {});
    }, 400);
  };
  const onUp = () => { if (press.current) setOpen((o) => !o); press.current = null; };

  const guard = async (fn) => {
    setError("");
    try { await fn(); await load(); } catch (err) { setError(err.message); }
  };
  const send = () => guard(async () => {
    const prompt = text.trim();
    if (!prompt) return;
    await api.askCompanion(prompt);
    setText("");
  });
  const decide = (step, ok) => {
    setAnswered((a) => new Set(a).add(step.id));
    return guard(() => (ok ? api.approveToolCall(step.id) : api.denyToolCall(step.id)));
  };

  const body = useRef(null);
  const count = run?.log?.length || 0;
  useEffect(() => { body.current?.scrollTo({ top: body.current.scrollHeight }); }, [open, count, run?.status]);

  if (!data) return <div className="cp"><button className="cp-face" aria-label="Zenith is starting"><Avatar mood="idle" /></button></div>;
  const steps = stepsOf(run);
  const pending = steps.find((s) => s.status === "pending" && !answered.has(s.id));
  const ready = data.agent_on && data.desktop_on;
  const auto = data.mode === "auto";

  return (
    <div className={`cp ${open ? "is-open" : ""}`} onKeyDown={(e) => e.key === "Escape" && setOpen(false)}>
      {open && (
        <section className="cp-panel" aria-label={data.name}>
          <header>
            <strong>{data.name}</strong>
            <button className="text-btn" onClick={() => desktop("open_main").catch(() => {})}>Open Zenith</button>
            <button className="icon-btn" onClick={() => setOpen(false)} aria-label="Close panel"><Icon name="x" size={13} /></button>
          </header>
          <div className="cp-body" ref={body}>
            {!ready && (
              <div className="cp-note">
                <p>To do things for you, {data.name} needs the agent and desktop control turned on. It can then see your screen, open apps,
                  click and type as you.</p>
                <button className="settings-btn-primary" onClick={() => guard(() => api.patchConfig({ agent_enabled: true, desktop_control_enabled: true }))}>Turn on</button>
              </div>
            )}
            {ready && !run && <p className="cp-hint">Try “open my calendar and tell me what's on today” or “find a train to Leeds on Friday”.</p>}
            {run && <p className="cp-asked">{run.prompt}</p>}
            <ol className="cp-steps">
              {steps.slice(-30).map((s) => (
                <li key={s.id} className={`is-${s.status}`}>
                  <span className="cp-mark" aria-hidden="true">{{ done: "✓", failed: "!", denied: "✕", pending: "?" }[s.status] || <span className="attach-spinner" />}</span>
                  <span>{TOOL_LABEL[s.tool] || s.tool} <em>{toolDetail(s.args, s.label).slice(0, 90)}</em></span>
                </li>
              ))}
            </ol>
            {run?.summary && !busy && <p className="cp-answer">{run.summary}</p>}
            {run?.error && !busy && <p className="cp-error">{run.error}</p>}
            {data.others_waiting > 0 && <p className="cp-hint">{data.others_waiting} other task{data.others_waiting === 1 ? " is" : "s are"} waiting for you in Zenith.</p>}
          </div>
          {pending && (
            <div className="cp-ask" role="alertdialog" aria-label="Needs your OK">
              <strong>{TOOL_LABEL[pending.tool] || pending.tool}</strong>
              <code>{toolDetail(pending.args, pending.label).slice(0, 300) || "—"}</code>
              {pending.why && <p>{pending.why}</p>}
              <div>
                <button className="settings-btn-primary" onClick={() => decide(pending, true)}>Allow</button>
                <button className="settings-btn-secondary" onClick={() => decide(pending, false)}>Don&apos;t</button>
              </div>
            </div>
          )}
          {error && <p className="cp-error" role="alert">{error}</p>}
          <footer>
            {busy ? (
              <button className="cp-stop" onClick={() => guard(() => api.cancelBackgroundRun(run.id))}>Stop</button>
            ) : (
              <form onSubmit={(e) => { e.preventDefault(); send(); }}>
                <input ref={input} value={text} onChange={(e) => setText(e.target.value)} disabled={!ready} placeholder="What should I do?" aria-label="What should it do?" />
                <button className="settings-btn-primary" disabled={!ready || !text.trim()}>Go</button>
              </form>
            )}
            <label className="cp-mode">
              <input type="checkbox" checked={auto} disabled={busy} onChange={(e) => guard(() => api.patchConfig({ companion_mode: e.target.checked ? "auto" : "manual" }))} />
              {auto ? "Works on its own, asks before risky steps" : "Asks before every action"}
            </label>
          </footer>
        </section>
      )}
      <button className="cp-face" onPointerDown={onDown} onPointerMove={onMove} onPointerUp={onUp}
        onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && setOpen((o) => !o)} aria-expanded={open}
        aria-label={pending ? `${data.name} needs your OK` : `${data.name}: ${open ? "close" : "ask for something"}`}
        title={busy && steps.length ? TOOL_LABEL[steps[steps.length - 1].tool] || "" : ""}>
        <Avatar id={data.avatar} mood={data.offline ? "failed" : data.mood} version={Object.values(data.pictures || {}).join("-")} />
      </button>
      {!open && busy && <button className="cp-quickstop" onClick={() => guard(() => api.cancelBackgroundRun(run.id))} aria-label="Stop" title="Stop"><span /></button>}
    </div>
  );
}
