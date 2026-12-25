import { useEffect, useRef, useState } from "react";
import { api } from "../../lib/api";
import { inDesktopApp } from "../../lib/companion.js";
import Avatar from "../companion/Avatar.jsx";
import { CHARACTERS } from "../companion/characters.jsx";
import Select from "../Select.jsx";
import { useSettings } from "./SettingsContext.js";

const MOODS = [["idle", "Resting"], ["working", "Working"], ["waiting", "Needs you"], ["done", "Finished"]];

/** Settings → Companion: the character that floats over your desktop. */
export default function CompanionSection() {
  const { config, setConfig } = useSettings();
  const [info, setInfo] = useState(null);
  const [mood, setMood] = useState("idle");
  const [msg, setMsg] = useState("");
  const file = useRef(null);
  const forMood = useRef("idle");
  const load = () => api.companion().then(setInfo).catch(() => {});
  useEffect(() => { load(); }, []);
  if (!config) return null;

  const patch = async (p) => {
    setMsg("");
    try { setConfig(await api.patchConfig(p)); load(); } catch (e) { setMsg(e.message); }
  };
  const choose = (state) => { forMood.current = state; file.current?.click(); };
  const upload = async (e) => {
    const f = e.target.files?.[0];
    e.target.value = "";
    if (!f) return;
    setMsg("");
    try {
      await api.uploadCompanionPicture(f, forMood.current);
      setConfig(await api.getConfig());
      await load();
    } catch (err) { setMsg(err.message); }
  };
  const pictures = info?.pictures || {};
  const version = Object.values(pictures).join("-");
  const custom = config.companion_avatar === "custom";

  return (
    <section className="settings-section">
      <h3 className="settings-section-title">Companion</h3>
      <p className="settings-section-desc">
        A character that floats over your desktop. Click it from any app, say what you want, and it sees the screen, opens
        apps, clicks and types for you. Drag it wherever you like.
      </p>
      <div className="setting-row">
        <div>
          <strong>Show the companion</strong>
          <span className="setting-hint">
            {inDesktopApp() ? "While it's on, closing the main window keeps Zenith running. Quit from the tray icon."
              : "It appears in the desktop app. You're using Zenith in a browser right now."}
          </span>
        </div>
        <button className={`switch ${config.companion_enabled ? "switch-on" : ""}`} role="switch" aria-checked={!!config.companion_enabled}
          aria-label="Show the companion" onClick={() => patch({ companion_enabled: !config.companion_enabled })}><span className="switch-thumb" /></button>
      </div>

      <div className="cp-chooser">
        <div className="cp-stage">
          <Avatar id={config.companion_avatar} mood={mood} size={120} version={version} />
          <div role="group" aria-label="Preview">
            {MOODS.map(([id, label]) => (
              <button key={id} className={`theme-choice-btn ${mood === id ? "is-selected" : ""}`} aria-pressed={mood === id} onClick={() => setMood(id)}>{label}</button>
            ))}
          </div>
        </div>
        <div className="cp-options" role="radiogroup" aria-label="Character">
          {CHARACTERS.map((c) => (
            <button key={c.id} role="radio" aria-checked={config.companion_avatar === c.id} className={config.companion_avatar === c.id ? "is-on" : ""}
              onClick={() => patch({ companion_avatar: c.id, ...(CHARACTERS.some((x) => x.name === config.companion_name) ? { companion_name: c.name } : {}) })}>
              <Avatar id={c.id} size={56} />{c.name}
            </button>
          ))}
          <button role="radio" aria-checked={custom} className={custom ? "is-on" : ""} onClick={() => (pictures.idle ? patch({ companion_avatar: "custom" }) : choose("idle"))}>
            {pictures.idle ? <Avatar id="custom" size={56} version={version} /> : <span className="cp-plus">+</span>}Your picture
          </button>
        </div>
      </div>
      <input ref={file} type="file" accept="image/png,image/jpeg,image/webp,image/gif" hidden onChange={upload} />
      {custom && (
        <div className="setting-row setting-row-stack">
          <span className="setting-hint">
            Use a PNG or WebP with a transparent background for the best look; GIFs animate. You can add a different picture for each mood.
          </span>
          <div className="settings-row" style={{ flexWrap: "wrap" }}>
            {MOODS.map(([id, label]) => (
              <span key={id} className="cp-slot">
                <button className="settings-btn-secondary" onClick={() => choose(id)}>{pictures[id] ? "Change" : "Add"} “{label}”</button>
                {pictures[id] && <button className="text-btn" onClick={async () => { await api.removeCompanionPicture(id); setConfig(await api.getConfig()); load(); }}>Remove</button>}
              </span>
            ))}
          </div>
        </div>
      )}
      <div className="setting-row">
        <div><strong>Name</strong></div>
        <input className="settings-input" style={{ flex: "0 0 180px" }} maxLength={30} aria-label="Name" key={config.companion_name}
          defaultValue={config.companion_name} onBlur={(e) => e.target.value.trim() && patch({ companion_name: e.target.value.trim() })} />
      </div>
      <div className="setting-row">
        <div>
          <strong>How it works</strong>
          <span className="setting-hint">
            {config.companion_mode === "auto"
              ? "It carries a task through by itself. It still asks before sending, posting, buying, deleting, typing in chats and terminals, or entering passwords. It judges by names on the screen, so keep an eye on it with anything important."
              : "It shows each click and keystroke and waits for you to allow it."}
          </span>
        </div>
        <Select className="settings-input" value={config.companion_mode || "manual"} aria-label="How it works" onChange={(e) => patch({ companion_mode: e.target.value })}>
          <option value="manual">Ask before every action</option>
          <option value="auto">Work on its own</option>
        </Select>
      </div>
      <div className="setting-row">
        <div>
          <strong>Show its browser</strong>
          <span className="setting-hint">
            Web tasks run in a window you can watch. It keeps its own profile, so you sign in to a site there once. It isn&apos;t your
            everyday browser and can&apos;t see its passwords. Off: web tasks run out of sight and start fresh each time.
          </span>
        </div>
        <button className={`switch ${config.agent_browser_visible ? "switch-on" : ""}`} role="switch" aria-checked={!!config.agent_browser_visible}
          aria-label="Show its browser" onClick={() => patch({ agent_browser_visible: !config.agent_browser_visible })}><span className="switch-thumb" /></button>
      </div>
      <p className="setting-hint">
        To read the screen it takes screenshots and gives them to your image model. If that&apos;s an API model, the screenshot goes to
        that company. Clicking and typing need Linux with Hyprland for now. Web tasks work everywhere.
      </p>
      {msg && <p className="settings-error" role="alert">{msg}</p>}
    </section>
  );
}
