import { useEffect, useRef, useState } from "react";
import { api } from "../../lib/api";
import { ROLE_LABEL } from "./constants.js";

const isRemote = (m) => m.includes("::") || /(^|-)cloud$/.test(m.split(":")[1] || "");

/** Test your models with the same short tasks and route by the results. */
export default function BenchmarkPanel({ models, onApplied }) {
  const [data, setData] = useState(null);
  const [picked, setPicked] = useState([]);
  const [query, setQuery] = useState("");
  const [run, setRun] = useState(null); // { model, done, total, errors }
  const [open, setOpen] = useState(null);
  const [msg, setMsg] = useState("");
  const abort = useRef(null);

  const load = () => api.benchmarks().then(setData).catch((e) => setMsg(e.message));
  useEffect(() => {
    load();
    return () => abort.current?.abort();
  }, []);
  if (!data) return null;

  const names = models.map((m) => m.name).filter((n) => !/embed|whisper|tts|image|moderation/i.test(n));
  const shown = names.filter((n) => n.toLowerCase().includes(query.toLowerCase())).slice(0, 40);
  const toggle = (n) => setPicked((p) => (p.includes(n) ? p.filter((x) => x !== n) : p.length < data.max_models ? [...p, n] : p));

  const start = async () => {
    const ctl = new AbortController();
    abort.current = ctl;
    setMsg("");
    setRun({ model: picked[0], done: 0, total: 1, errors: [] });
    await api.runBenchmark(picked, (ev) => {
      if (ev.type === "start") setRun((r) => ({ ...r, total: ev.tasks }));
      else if (ev.type === "model_start") setRun((r) => ({ ...r, model: ev.model, done: 0 }));
      else if (ev.type === "task") setRun((r) => ({ ...r, done: r.done + 1 }));
      else if (ev.type === "model_error") setRun((r) => ({ ...r, errors: [...r.errors, `${ev.model}: ${ev.error}`] }));
      else if (ev.type === "result") load();
      else if (ev.type === "error") setMsg(ev.message);
    }, ctl.signal);
    abort.current = null;
    setRun((r) => {
      if (r?.errors.length) setMsg(r.errors.join(" · "));
      return null;
    });
    load();
  };

  const rec = Object.entries(data.recommend || {});
  const apply = async () => {
    const { applied } = await api.applyBenchmark(rec.map(([role]) => role));
    setMsg(`Pinned ${Object.keys(applied).length} role${Object.keys(applied).length === 1 ? "" : "s"}. Set a role to Auto-detect to undo.`);
    onApplied?.();
  };
  const results = Object.entries(data.results || {}).sort((a, b) => b[1].passed / b[1].total - a[1].passed / a[1].total);
  const remote = picked.filter(isRemote);

  return (
    <div className="bench">
      <h3 className="settings-section-title">Test your models</h3>
      <p className="settings-section-desc">
        Runs the same short tasks on the models you pick: following instructions, code, reasoning and calling tools.
        Use it to choose which model handles what. It's a quick check, not a leaderboard.
      </p>
      {!run && (
        <>
          {names.length > 12 && (
            <input className="settings-input" placeholder="Filter models…" aria-label="Filter models" value={query} onChange={(e) => setQuery(e.target.value)} />
          )}
          <div className="bench-models" role="group" aria-label={`Models to test, up to ${data.max_models}`}>
            {shown.map((n) => (
              <button key={n} className={`theme-choice-btn ${picked.includes(n) ? "is-selected" : ""}`} aria-pressed={picked.includes(n)} onClick={() => toggle(n)}>
                {n}
              </button>
            ))}
          </div>
          <div className="settings-row">
            <button className="settings-btn-primary" disabled={!picked.length} onClick={start}>
              Test {picked.length || ""} model{picked.length === 1 ? "" : "s"}
            </button>
            <span className="setting-hint">
              {remote.length
                ? `About 25 short requests to each API or cloud model, billed to your account.`
                : "Local models run one at a time; allow a few minutes each on a slow machine."}
            </span>
          </div>
        </>
      )}
      {run && (
        <div className="bench-run" role="status">
          <span>Testing <code>{run.model}</code> · {run.done} of {run.total}</span>
          <div className="model-progress-bar"><div className="model-progress-fill" style={{ width: `${Math.min(100, (run.done / run.total) * 100)}%` }} /></div>
          <button className="text-btn" onClick={() => abort.current?.abort()}>Stop</button>
        </div>
      )}
      {msg && <p className="setting-hint" role="status">{msg}</p>}
      {results.length > 0 && (
        <table className="fb-table">
          <thead>
            <tr><th>Model</th>{Object.values(data.areas).map((a) => <th key={a}>{a}</th>)}<th>First word</th><th>Speed</th><th /></tr>
          </thead>
          <tbody>
            {results.map(([name, r]) => (
              <BenchRow key={name} name={name} r={r} areas={data.areas} open={open === name}
                onToggle={() => setOpen(open === name ? null : name)}
                onForget={async () => { await api.forgetBenchmark(name); load(); }} />
            ))}
          </tbody>
        </table>
      )}
      {rec.length > 0 && !run && (
        <div className="bench-rec">
          <strong>Suggested for this computer</strong>
          <ul>
            {rec.map(([role, x]) => <li key={role}><span>{ROLE_LABEL[role] || role}</span><code>{x.model}</code><em>{x.why}</em></li>)}
          </ul>
          <button className="settings-btn-secondary" onClick={apply}>Use these</button>
        </div>
      )}
    </div>
  );
}

function BenchRow({ name, r, areas, open, onToggle, onForget }) {
  const missed = r.details.filter((d) => d.ok === false);
  const skipped = r.details.filter((d) => d.ok === null).length;
  return (
    <>
      <tr>
        <td><code>{name}</code></td>
        {Object.keys(areas).map((a) => <td key={a}>{r.areas[a] ? `${r.areas[a].passed}/${r.areas[a].total}` : "—"}</td>)}
        <td>{r.ttft_ms != null ? `${(r.ttft_ms / 1000).toFixed(1)}s` : "—"}</td>
        <td>{r.tps != null ? `~${Math.round(r.tps)}/s` : "—"}</td>
        <td><button className="text-btn" onClick={onToggle} aria-expanded={open}>{open ? "Hide" : "Details"}</button></td>
      </tr>
      {open && (
        <tr>
          <td colSpan={Object.keys(areas).length + 4}>
            <span className="setting-hint">
              Tested {new Date(r.at * 1000).toLocaleString()}
              {r.protocol ? ` · the agent uses ${r.protocol === "native" ? "its built-in tool calling" : "Zenith's JSON format"} with it` : ""}
              {skipped ? ` · ${skipped} code-writing tasks skipped (needs bubblewrap)` : ""}
            </span>
            {missed.length === 0 ? <p className="setting-hint">Passed everything.</p> : (
              <ul className="bench-missed">
                {missed.map((d) => <li key={d.area + d.name}><b>{d.name}</b> <code>{d.got || "no reply"}</code></li>)}
              </ul>
            )}
            <button className="text-btn" onClick={onForget}>Remove this result</button>
          </td>
        </tr>
      )}
    </>
  );
}
