import { useState } from "react";
import { api } from "../lib/api";
import { replayHeadline, stepOutcome, stepTarget } from "../lib/replay.js";
import Select from "./Select.jsx";

const MODES = [["", "Same autonomy as then"], ["manual", "Manual"], ["semi", "Semi-auto"], ["auto", "On its own"], ["full", "Full-auto"], ["plan", "Plan first"]];
const text = (v) => (v == null || v === "" ? "Nothing" : String(v));

/** Plays a recorded run back through the agent as it is now and shows what
 * would go differently. No model is called and nothing is run. */
export default function RunReplay({ runId }) {
  const [rules, setRules] = useState("now");
  const [mode, setMode] = useState("");
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const play = async () => {
    setBusy(true); setError(""); setResult(null);
    try { setResult(await api.replayRun(runId, rules, mode || null)); } catch (e) { setError(e.message); } finally { setBusy(false); }
  };

  return (
    <div className="rp">
      <p className="wf-muted rp-intro">
        Runs the agent again on the model replies and results saved from this run, to see whether your current settings and
        project limits would change it. No model is called, and nothing is executed or edited.
      </p>
      <div className="rp-controls">
        <Select value={rules} onChange={(e) => setRules(e.target.value)} aria-label="Rules to use">
          <option value="now">Current settings and limits</option>
          <option value="then">Settings and limits from then</option>
        </Select>
        <Select value={mode} onChange={(e) => setMode(e.target.value)} aria-label="Autonomy to use">
          {MODES.map(([v, label]) => <option key={v} value={v}>{label}</option>)}
        </Select>
        <button className="wf-btn primary" onClick={play} disabled={busy}>{busy ? "Replaying…" : "Replay"}</button>
      </div>
      {error && <div className="cstate-error" role="alert">{error}</div>}
      {result && (
        <div aria-live="polite">
          <p className={`rp-head ${result.same ? "ok" : "warn"}`}>{replayHeadline(result)}</p>
          {result.crashed && <pre className="wf-out">{result.crashed}</pre>}
          {result.truncated && <p className="wf-muted">This run was too long to record whole, so only its beginning is compared.</p>}
          {!result.truncated && result.ended_early && !result.same && (
            <p className="wf-muted">After the first difference the agent asked for more than was recorded, so later steps may not mean much.</p>
          )}
          <ol className="rp-steps">
            {result.steps.map((s, i) => {
              const step = s.now || s.then;
              const moved = s.changed.some((k) => k === "tool" || k === "args");
              return (
                <li key={i} className={s.same ? "" : "is-different"}>
                  <div className="rp-step"><strong>{step.tool}</strong><code>{stepTarget(step)}</code>{step.helper && <span className="mb-badge">helper</span>}
                    {s.same && <em>{stepOutcome(step)}</em>}</div>
                  {!s.same && (
                    <dl>
                      <dt>Then</dt><dd>{moved && s.then && <code>{s.then.tool} {stepTarget(s.then)}</code>}{stepOutcome(s.then)}</dd>
                      <dt>Now</dt><dd>{moved && s.now && <code>{s.now.tool} {stepTarget(s.now)}</code>}{stepOutcome(s.now)}</dd>
                      {s.changed.includes("result") && !s.changed.includes("outcome") && <><dt>Result then</dt><dd><pre>{text(s.then.result)}</pre></dd><dt>Result now</dt><dd><pre>{text(s.now.result)}</pre></dd></>}
                    </dl>
                  )}
                </li>
              );
            })}
          </ol>
          {result.end && !result.end.same && (
            <div className="rp-end"><h4>Ending then</h4><pre className="wf-out">{text(result.end.then)}</pre><h4>Ending now</h4><pre className="wf-out">{text(result.end.now)}</pre></div>
          )}
        </div>
      )}
      <p className="wf-muted rp-file">
        <a href={api.recordingUrl(runId)} download>Download recording</a> to attach to a bug report or keep as a test. It contains
        what the agent read and wrote, so check it before sharing.
      </p>
    </div>
  );
}
