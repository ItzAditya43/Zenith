import { useState } from "react";
import { pickNativeDirectory } from "../lib/directoryPicker";
import { countLimits } from "../lib/projectLimits.js";
import Icon from "./Icon.jsx";
import Select from "./Select.jsx";

const KINDS = [
  ["write", "Change files"],
  ["shell", "Run commands"],
  ["git", "Commit and branch"],
  ["web", "Search and read the web"],
  ["browser", "Use the browser"],
  ["desktop", "Control the desktop"],
  ["mcp", "Use connected tools"],
  ["lists", "Change notes and to-dos"],
  ["subagent", "Hand work to a helper agent"],
];
/** What the agent may use in this project. These only ever restrict: they
 * can't let it skip a question the autonomy setting would ask. */
export default function ProjectLimits({ value, onChange, folder }) {
  const [open, setOpen] = useState(() => countLimits(value) > 0);
  const set = (k) => (e) => onChange({ ...value, [k]: e.target.value });
  const setRule = (k) => (e) => {
    const rules = { ...value.rules };
    if (e.target.value) rules[k] = e.target.value;
    else delete rules[k];
    onChange({ ...value, rules });
  };
  const addFolder = async () => {
    const picked = await pickNativeDirectory({ defaultPath: folder || undefined, title: "Allow another folder" });
    if (picked) onChange({ ...value, folders: [value.folders.trim(), picked].filter(Boolean).join("\n") });
  };
  const n = countLimits(value);

  return (
    <section className="project-limits">
      <button type="button" className="project-limits-head" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
        <Icon name={open ? "chevron-down" : "chevron-right"} size={14} />
        <span>Agent limits</span>
        <em>{n ? `${n} set` : "none"}</em>
      </button>
      {open && (
        <div className="project-limits-body">
          <p className="setting-hint">
            These hold in every autonomy mode, for helper agents and for tasks that run on their own. They can stop a step or make it
            ask, never skip a question. Leave a box empty for no limit.
          </p>
          <label>
            Other folders it may use
            <textarea className="settings-input" rows={2} value={value.folders} onChange={set("folders")} placeholder={"/home/you/shared\nOne per line. The project's own folder is always allowed."} />
            <button type="button" className="settings-btn project-limits-add" onClick={addFolder}><Icon name="folder-open" size={13} /> Add a folder…</button>
          </label>
          <label>
            Commands it may run
            <textarea className="settings-input" rows={3} value={value.commands} onChange={set("commands")} placeholder={"npm test\ngit status\nOne per line. “npm test” also allows “npm test --watch”."} />
          </label>
          <label>
            Websites it may open
            <textarea className="settings-input" rows={2} value={value.domains} onChange={set("domains")} placeholder={"python.org\nOne per line. Includes docs.python.org and other subdomains."} />
          </label>
          <div className="project-limits-rules">
            {KINDS.map(([k, label]) => (
              <div key={k}>
                <span>{label}</span>
                <Select value={value.rules[k] || ""} onChange={setRule(k)} aria-label={label}>
                  <option value="">As autonomy says</option>
                  <option value="ask">Always ask</option>
                  <option value="block">Never</option>
                </Select>
              </div>
            ))}
          </div>
          {(value.commands.trim() || value.folders.trim()) && (
            <p className="setting-hint">
              An allowed command can still do whatever that program can do. For a hard wall around the folder, turn on the agent
              sandbox in Settings → Agent tools.
            </p>
          )}
        </div>
      )}
    </section>
  );
}
