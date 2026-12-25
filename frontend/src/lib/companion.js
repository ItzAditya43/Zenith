/** The companion's window, when running in the desktop app. */
export const inDesktopApp = () => typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;

export async function desktop(command, args = {}) {
  if (!inDesktopApp()) return false;
  const { invoke } = await import("@tauri-apps/api/core");
  await invoke(command, args);
  return true;
}

export const showCompanion = (on) => desktop("companion_show", { on });

export const ACTIVE = ["queued", "running", "waiting"];

/** Turns a task's event log into steps with their outcome. */
export function stepsOf(run) {
  const steps = [];
  for (const ev of run?.log || []) {
    const at = steps.find((s) => s.id === ev.id);
    if (ev.type === "tool_call") steps.push({ id: ev.id, tool: ev.tool, args: ev.args, label: ev.label, status: "running" });
    else if (!at) continue;
    else if (ev.type === "tool_pending") Object.assign(at, { status: "pending", why: ev.why });
    else if (ev.type === "tool_denied") at.status = "denied";
    else if (ev.type === "tool_result") at.status = String(ev.result || "").startsWith("Error") ? "failed" : "done";
  }
  const over = run && !ACTIVE.includes(run.status);
  return over ? steps.map((s) => (["running", "pending"].includes(s.status) ? { ...s, status: "denied" } : s)) : steps;
}
