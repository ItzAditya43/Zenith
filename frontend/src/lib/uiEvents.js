// Tiny app-wide events for opening panels from anywhere (a chip in a
// message, a Settings button, the command palette) without threading
// callbacks through every component in between.
export const openMemoryBrowser = (focusId = null) =>
  window.dispatchEvent(new CustomEvent("zenith:open-memory", { detail: { focusId } }));
export const openTasks = (focusId = null) =>
  window.dispatchEvent(new CustomEvent("zenith:open-tasks", { detail: { focusId } }));
export const openRunReview = (runId) =>
  window.dispatchEvent(new CustomEvent("zenith:open-run-review", { detail: { runId } }));
export const openChatManager = (show = "active") =>
  window.dispatchEvent(new CustomEvent("zenith:open-chats", { detail: { show } }));
export const openModelCompare = () => window.dispatchEvent(new CustomEvent("zenith:open-compare"));
export const openNotifications = () => window.dispatchEvent(new CustomEvent("zenith:open-notifications"));
export const openCleanup = () => window.dispatchEvent(new CustomEvent("zenith:open-cleanup"));
export const openInWorkspace = (path, line = null) =>
  window.dispatchEvent(new CustomEvent("zenith:open-in-workspace", { detail: { path, line } }));
export const openMail = () => window.dispatchEvent(new CustomEvent("zenith:open-mail"));
export const openConversation = (id) => window.dispatchEvent(new CustomEvent("zenith:open-conversation", { detail: { id } }));
export const openTrash = () => window.dispatchEvent(new CustomEvent("zenith:open-trash"));
/** Tell the user something was deleted, with an Undo. Pass the trash ids the
 * delete returned; nothing is offered when there are none. */
export const announceDeleted = (message, trashIds) =>
  window.dispatchEvent(new CustomEvent("zenith:deleted", { detail: { message, trashIds: [trashIds].flat().filter(Boolean) } }));
/** Fired after a restore, so open lists can reload. detail.kinds says what came back. */
export const announceRestored = (kinds, conversationIds = []) =>
  window.dispatchEvent(new CustomEvent("zenith:restored", { detail: { kinds, conversationIds } }));
/** Reload when something of these kinds comes back from the trash. Returns the cleanup. */
export const onRestored = (kinds, fn) => {
  const h = (e) => { if (e.detail.kinds.some((k) => kinds.includes(k))) fn(e.detail); };
  window.addEventListener("zenith:restored", h);
  return () => window.removeEventListener("zenith:restored", h);
};
