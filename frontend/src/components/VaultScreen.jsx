import { useEffect, useState } from "react";
import { api } from "../lib/api";
import Icon from "./Icon.jsx";

/** Shown when the data is encrypted and its key isn't in the computer's
 * keyring: a new computer, a reset keyring, or one that's still locked. */
export default function VaultScreen() {
  const [reason, setReason] = useState("");
  const [code, setCode] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const [warning, setWarning] = useState("");

  useEffect(() => {
    api.encryptionStatus().then((s) => (s.locked ? setReason(s.locked) : window.location.reload())).catch(() => {});
  }, []);

  const run = async (what, fn) => {
    setBusy(what);
    setError("");
    try {
      const r = await fn();
      if (r.locked) setReason(r.locked);
      else if (r.warning) setWarning(r.warning);
      else window.location.reload();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy("");
    }
  };

  if (warning) {
    return (
      <div className="lock-screen">
        <div className="lock-card" role="dialog" aria-modal="true" aria-labelledby="vault-title">
          <div className="lock-mark" aria-hidden="true" />
          <h1 id="vault-title">Your data is open</h1>
          <p>{warning}</p>
          <button className="lock-submit" onClick={() => window.location.reload()} autoFocus>Continue</button>
        </div>
      </div>
    );
  }
  return (
    <div className="lock-screen">
      <form className="lock-card" role="dialog" aria-modal="true" aria-labelledby="vault-title"
        onSubmit={(e) => { e.preventDefault(); if (code.trim()) run("code", () => api.encryptionUnlock(code)); }}>
        <div className="lock-mark" aria-hidden="true" />
        <h1 id="vault-title">Your data is encrypted</h1>
        <p>{reason || "Its key isn't available."} Enter the recovery code you saved when you turned encryption on.</p>
        <input className="lock-input" value={code} onChange={(e) => setCode(e.target.value)} aria-label="Encryption recovery code"
          placeholder="XXXX-XXXX-XXXX-XXXX-…" autoFocus autoComplete="off" spellCheck={false} />
        {error && <span className="lock-error" role="alert"><Icon name="alert-triangle" size={13} /> {error}</span>}
        <button className="lock-submit" type="submit" disabled={!!busy || !code.trim()}>{busy === "code" ? "Opening…" : "Open my data"}</button>
        <button type="button" className="lock-link" disabled={!!busy} onClick={() => run("retry", api.encryptionRetry)}>
          {busy === "retry" ? "Asking the keyring…" : "Unlocked the keyring? Try it again"}
        </button>
        <p className="lock-fineprint">Nothing has been lost or changed. This isn't your passcode, and not the passcode's recovery code either.</p>
      </form>
    </div>
  );
}
