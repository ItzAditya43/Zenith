import { useState } from "react";
import { api } from "../lib/api";
import { useEscapeToClose } from "../hooks/useEscapeToClose";
import { pickNativeDirectory } from "../lib/directoryPicker";
import { fromPolicy, toPolicy } from "../lib/projectLimits.js";
import Icon from "./Icon.jsx";
import Select from "./Select.jsx";
import ProjectLimits from "./ProjectLimits.jsx";

const MODES = ["", "manual", "semi", "auto", "full", "plan"];

/** Project as a workspace: its folder, default persona for new chats,
 * standing instructions, and agent autonomy. Memories tagged to the
 * project already stay inside it. */
export default function ProjectDialog({ project, personas, onClose, onSaved }) {
  useEscapeToClose(onClose);
  const [form, setForm] = useState({
    name: project.name || "",
    workdir: project.workdir || "",
    persona_id: project.persona_id || "",
    instructions: project.instructions || "",
    agent_mode: project.agent_mode || "",
  });
  const [limits, setLimits] = useState(() => fromPolicy(project.tool_policy));
  const [error, setError] = useState(null);
  const set = (k) => (e) => setForm((f) => ({ ...f, [k]: e.target.value }));

  const save = async () => {
    setError(null);
    try {
      const { agent_mode, ...fields } = form;
      const updated = await api.updateProject(project.id, { ...fields, tool_policy: toPolicy(limits) });
      if ((agent_mode || null) !== (project.agent_mode || null)) await api.setProjectAgentMode(project.id, agent_mode || null);
      onSaved({ ...updated, agent_mode: agent_mode || null });
      onClose();
    } catch (err) {
      setError(err.message);
    }
  };

  return (
    <div className="notes-overlay" onClick={onClose}>
      <div className="notes-modal project-dialog" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true" aria-label="Project settings">
        <div className="notes-header">
          <h2><Icon name="folder" size={14} /> {project.name}</h2>
          <button className="icon-btn" onClick={onClose} title="Close" aria-label="Close"><Icon name="x" size={14} /></button>
        </div>
        <div className="project-form">
          <label>Name<input className="settings-input" value={form.name} onChange={set("name")} /></label>
          <label>
            Folder <span className="setting-hint">agent mode works here</span>
            <div className="workdir-input-row">
              <input className="settings-input" value={form.workdir} onChange={set("workdir")} placeholder="/path/to/project" />
              <button
                type="button"
                className="settings-btn workdir-browse-btn"
                onClick={async () => {
                  const selected = await pickNativeDirectory({
                    defaultPath: form.workdir || undefined,
                    title: "Select Project Working Directory",
                  });
                  if (selected) setForm((f) => ({ ...f, workdir: selected }));
                }}
                title="Browse folder"
              >
                <Icon name="folder-open" size={14} /> Browse…
              </button>
            </div>
          </label>
          <label>
            Default persona <span className="setting-hint">for new chats in this project</span>
            <Select className="settings-input" value={form.persona_id} onChange={set("persona_id")}>
              <option value="">None</option>
              {personas.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
            </Select>
          </label>
          <label>
            Instructions <span className="setting-hint">added to every reply in this project</span>
            <textarea className="settings-input" rows={4} value={form.instructions} onChange={set("instructions")} placeholder="e.g. This is a Rust codebase; prefer small diffs." />
          </label>
          <label>
            Agent autonomy
            <Select className="settings-input" value={form.agent_mode} onChange={set("agent_mode")}>
              {MODES.map((m) => <option key={m} value={m}>{m || "Global default"}</option>)}
            </Select>
          </label>
          <ProjectLimits value={limits} onChange={setLimits} folder={form.workdir} />
          {error && <p className="setting-hint project-error" role="alert">{error}</p>}
          <div className="project-actions">
            <button className="settings-btn" onClick={onClose}>Cancel</button>
            <button className="settings-btn settings-btn-primary" onClick={save}>Save</button>
          </div>
        </div>
      </div>
    </div>
  );
}
