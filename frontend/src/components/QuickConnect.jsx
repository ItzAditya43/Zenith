import { useState } from "react";
import { api } from "../lib/api";
import Icon from "./Icon.jsx";

const ROLE = { general: "Chat", code: "Code", reasoning: "Hard questions", small_fast: "Quick replies", vision: "Images", embedding: "Document search" };
const short = (m) => (m || "").split("::").pop();

/** Paste an API key and be ready to chat: Zenith works out whose key it is,
 * checks it with a real reply, saves it, and (if ticked) uses API models
 * first with local ones as the backup. */
export default function QuickConnect({ onConnected, firstByDefault = true }) {
  const [key, setKey] = useState("");
  const [provider, setProvider] = useState("");
  const [choices, setChoices] = useState(null);
  const [useFirst, setUseFirst] = useState(firstByDefault);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState(null);

  const connect = async (e) => {
    e?.preventDefault();
    if (key.trim().length < 8 || busy) return;
    setBusy(true);
    setResult(null);
    try {
      const r = await api.connectProvider({ api_key: key.trim(), provider: provider || null, use_first: useFirst });
      if (r.need_provider) {
        setChoices(r.choices);
      } else {
        setResult(r);
        if (r.ok) {
          setKey("");
          setChoices(null);
          setProvider("");
          onConnected?.(r);
        }
      }
    } catch (err) {
      setResult({ ok: false, steps: [{ id: "x", label: "Connect", ok: false, detail: err.message }] });
    } finally {
      setBusy(false);
    }
  };

  const failed = result && !result.ok ? (result.steps || []).find((s) => s.ok === false) : null;

  return (
    <form className="qc" onSubmit={connect}>
      <div className="qc-row">
        <input className="settings-input" type="password" autoComplete="off" spellCheck={false} value={key}
          placeholder="Paste an API key (Claude, OpenAI, Gemini, OpenRouter, Groq…)" aria-label="API key"
          onChange={(e) => { setKey(e.target.value); setChoices(null); setProvider(""); setResult(null); }} />
        <button className="settings-btn-primary" type="submit" disabled={busy || key.trim().length < 8 || (choices && !provider)}>
          {busy ? "Checking…" : "Connect"}
        </button>
      </div>
      {choices && (
        <div className="qc-choices" role="radiogroup" aria-label="Whose key is this?">
          <span>Whose key is this? Zenith only sends it to the one you pick.</span>
          {choices.map((c) => (
            <button type="button" key={c.id} role="radio" aria-checked={provider === c.id}
              className={`theme-choice-btn ${provider === c.id ? "is-selected" : ""}`} onClick={() => setProvider(c.id)}>{c.name}</button>
          ))}
        </div>
      )}
      <label className="qc-first">
        <input type="checkbox" checked={useFirst} onChange={(e) => setUseFirst(e.target.checked)} />
        <span>Use API models first. Chats and background work (titles, memory, digests) go to this provider and are billed to
          your account; local models take over if it fails.</span>
      </label>
      {failed && (
        <p className="settings-notice settings-notice-error" role="alert">
          {failed.detail || failed.label}{failed.fix ? ` — ${failed.fix}` : ""}
        </p>
      )}
      {result?.ok && (
        <div className="qc-done" role="status">
          <strong><Icon name="check-circle" size={14} /> {result.name} is connected · {result.models} models</strong>
          {result.first && (
            <ul>
              {Object.entries(result.picks || {}).filter(([, m]) => m).map(([role, m]) => (
                <li key={role}><span>{ROLE[role]}</span><code>{short(m)}</code>{!m.includes("::") && <em>on this computer</em>}</li>
              ))}
            </ul>
          )}
        </div>
      )}
    </form>
  );
}
