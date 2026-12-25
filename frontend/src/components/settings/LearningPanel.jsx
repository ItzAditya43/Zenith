import { useEffect, useState } from "react";
import { api } from "../../lib/api";

/** Suggestions from your corrections: each shows its evidence, applies with
 * one click and can be undone. */
export default function LearningPanel({ onChanged }) {
  const [data, setData] = useState(null);
  const [msg, setMsg] = useState("");
  const load = () => api.learning().then(setData).catch(() => {});
  useEffect(() => { load(); }, []);
  if (!data) return null;
  const act = async (key, action) => {
    setMsg("");
    try {
      await api.decideLearning(key, action);
      await load();
      onChanged?.();
    } catch (err) {
      setMsg(err.message);
    }
  };
  return (
    <div style={{ marginTop: "1.5rem" }}>
      <h3 className="settings-section-title">Learned from your corrections</h3>
      <p className="settings-section-desc">
        When you switch models, rate replies, or undo agent runs the same way several times, Zenith suggests a change here.
        It doesn't pin a model or save a preference until you accept.
      </p>
      {data.suggestions.length === 0 && <p className="setting-hint">Nothing to suggest yet.</p>}
      <ul className="learn">
        {data.suggestions.map((s) => (
          <li key={s.key}>
            <span><b>{s.title}</b><em>{s.evidence}</em></span>
            {s.kind !== "benchmark" && <button className="settings-btn-secondary" onClick={() => act(s.key, "apply")}>{s.kind === "memory" ? "Remember" : "Use it"}</button>}
            <button className="text-btn" onClick={() => act(s.key, "dismiss")}>Dismiss</button>
          </li>
        ))}
      </ul>
      {msg && <p className="settings-error" role="alert">{msg}</p>}
      {data.history.length > 0 && (
        <details className="conflict-history">
          <summary>Your decisions ({data.history.length})</summary>
          <ul>
            {data.history.map((h) => (
              <li key={h.key}>{h.status === "applied" ? "Accepted" : "Dismissed"}: {h.title} <button className="text-btn" onClick={() => act(h.key, "undo")}>Undo</button></li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}
