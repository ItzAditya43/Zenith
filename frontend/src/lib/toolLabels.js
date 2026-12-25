/** Plain names for the agent's desktop and browser actions. */
export const TOOL_LABEL = {
  desktop_windows: "Look at open windows", desktop_focus: "Switch to", desktop_open: "Open",
  desktop_workspace: "Go to workspace", desktop_move_window: "Move window", desktop_type: "Type",
  desktop_keys: "Press", desktop_screen: "Look at the screen", desktop_find: "Find on screen",
  desktop_click: "Click", desktop_scroll: "Scroll", desktop_wait: "Wait",
  browser_navigate: "Open page", browser_click: "Click", browser_type: "Fill in", browser_press: "Press",
  browser_scroll: "Scroll", browser_back: "Go back", browser_snapshot: "Read page", browser_get_text: "Read page",
  browser_close: "Close browser", bash: "Run command", write_file: "Write file", edit_file: "Edit file",
  read_file: "Read file", list_dir: "List folder", grep: "Search files", glob: "Find files", web_search: "Search the web",
  fetch_url: "Read page", todo_add: "Add to-do", note_add: "Save note", spawn_subagent: "Start a helper",
};

/** `label` is the name of a numbered target, when the backend knows it. */
export function toolDetail(args, label = null) {
  const a = args || {};
  if (label) return a.text != null ? `“${a.text}” into ${label}` : label;
  const v = a.text ?? a.keys ?? a.key ?? a.url ?? a.target ?? a.window ?? a.query ?? a.question ?? a.workspace ?? a.command ?? a.path ?? a.pattern ?? a.task ?? "";
  return typeof v === "string" ? v : JSON.stringify(v);
}
