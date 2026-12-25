import { useEffect, useState } from "react";
import { api } from "../../lib/api";
import { confirmDialog } from "../../lib/dialogs.js";

function CodeBox({ code }) {
  const [copied, setCopied] = useState(false);
  const save = () => {
    const url = URL.createObjectURL(new Blob([`Zenith encryption recovery code\n\n${code}\n\nIt opens your Zenith data and encrypted backups. Keep it somewhere other than this computer.\n`], { type: "text/plain" }));
    Object.assign(document.createElement("a"), { href: url, download: "zenith-recovery-code.txt" }).click();
    URL.revokeObjectURL(url);
  };
  return (
    <>
      <code className="lock-recovery-code enc-code">{code}</code>
      <div className="enc-actions">
        <button className="text-btn" onClick={() => navigator.clipboard?.writeText(code).then(() => setCopied(true), () => {})}>{copied ? "Copied" : "Copy"}</button>
        <button className="text-btn" onClick={save}>Save as a file</button>
      </div>
    </>
  );
}

/** Settings → Data → Encryption: on (after proving the recovery code was
 * saved), off, and the code again. */
export default function EncryptionSettings() {
  const [state, setState] = useState(null);
  const [offer, setOffer] = useState("");
  const [typed, setTyped] = useState("");
  const [shown, setShown] = useState("");
  const [busy, setBusy] = useState("");
  const [msg, setMsg] = useState("");
  const [error, setError] = useState("");

  useEffect(() => { api.encryptionStatus().then(setState).catch((e) => setError(e.message)); }, []);

  const run = async (what, fn) => {
    setBusy(what); setError(""); setMsg("");
    try { await fn(); } catch (e) { setError(e.message); } finally { setBusy(""); }
  };
  const enable = () => run("on", async () => {
    setState(await api.encryptionEnable(typed));
    setOffer(""); setTyped("");
    setMsg("Done. Your chats, notes, memories, attachments and search index are now encrypted.");
  });
  const disable = async () => {
    if (!(await confirmDialog({ title: "Turn encryption off?", message: "Everything is decrypted, and anyone who can open this computer's files can read it again. Keep the recovery code for as long as you have encrypted backups.", confirmLabel: "Turn off", danger: true }))) return;
    run("off", async () => { setState(await api.encryptionDisable()); setShown(""); setMsg("Encryption is off."); });
  };

  if (!state) return error ? <p className="setting-hint" role="alert">{error}</p> : null;
  return (
    <div className="enc">
      <div className="setting-row">
        <div className="setting-meta">
          <span className="setting-label">{state.on ? "Encryption is on" : "Encrypt my data"}</span>
          <span className="setting-hint">
            {state.on
              ? "The key is in this computer's keyring, so Zenith opens on its own once you've logged in."
              : state.unavailable || "Zenith keeps the key in this computer's keyring, so there's nothing extra to type when it starts. Takes a moment, longer with many attachments."}
          </span>
        </div>
        {state.on ? (
          <div className="enc-actions">
            <button className="settings-btn" disabled={!!busy} onClick={() => (shown ? setShown("") : run("code", async () => setShown((await api.encryptionCode()).code)))}>
              {shown ? "Hide code" : "Show recovery code"}
            </button>
            <button className="settings-btn" disabled={!!busy} onClick={disable}>{busy === "off" ? "Decrypting…" : "Turn off"}</button>
          </div>
        ) : !offer && (
          <button className="settings-btn-primary" disabled={!!busy || !!state.unavailable} onClick={() => run("offer", async () => setOffer((await api.encryptionOffer()).code))}>Turn on</button>
        )}
      </div>
      {offer && (
        <div className="backup-preview" role="group" aria-label="Save the recovery code">
          <strong>Save this recovery code first</strong>
          <span className="setting-hint">
            You need it if you move to another computer or the keyring is reset. Without the keyring and this code, nobody can
            open your data. Keep it somewhere other than this computer.
          </span>
          <CodeBox code={offer} />
          <label className="setting-hint" htmlFor="enc-typed">To check that you have it, type its last two groups:</label>
          <div className="settings-row">
            <input id="enc-typed" className="settings-input" value={typed} onChange={(e) => setTyped(e.target.value)} placeholder="XXXX-XXXX"
              autoComplete="off" spellCheck={false} onKeyDown={(e) => e.key === "Enter" && typed.trim() && !busy && enable()} />
            <button className="settings-btn" disabled={!!busy} onClick={() => { setOffer(""); setTyped(""); setError(""); }}>Cancel</button>
            <button className="settings-btn-primary" disabled={!!busy || !typed.trim()} onClick={enable}>{busy === "on" ? "Encrypting…" : "Encrypt my data"}</button>
          </div>
        </div>
      )}
      {shown && <div className="backup-preview"><strong>Recovery code</strong><CodeBox code={shown} /></div>}
      {state.on && state.plain_copies?.length > 0 && (
        <div className="backup-preview">
          <strong>Unencrypted copies are still in Zenith's data folder</strong>
          <span className="setting-hint">Older safety copies and loose files that Zenith didn't touch. Delete them yourself if you don't need them.</span>
          <ul>{state.plain_copies.slice(0, 8).map((f) => <li key={f}><code>{f}</code></li>)}{state.plain_copies.length > 8 && <li>and {state.plain_copies.length - 8} more</li>}</ul>
        </div>
      )}
      {msg && <p className="setting-hint" role="status">{msg}</p>}
      {error && <p className="setting-hint project-error" role="alert">{error}</p>}
    </div>
  );
}
