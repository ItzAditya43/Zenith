import { api } from "./api";
import { announceRestored } from "./uiEvents.js";

/** What happens to something after it's deleted, for a confirmation. `what`
 * names what goes along with it ("its messages and attachments"). */
export async function afterDelete(what, one = false) {
  const { trash_days: days = 30 } = await api.getConfig().catch(() => ({}));
  const also = what ? ` with ${what}` : "";
  if (days === 0) return what ? `Deleted for good${also}. This can't be undone.` : "This can't be undone.";
  return `You can restore ${one ? "it" : "them"} from Trash${also} for ${days} day${days === 1 ? "" : "s"}.`;
}

/** Put deleted things back, then let open lists reload. The last thing deleted
 * goes back first, since it may need what was deleted before it. */
export async function undoDelete(trashIds) {
  const back = [];
  try {
    for (const id of [...trashIds].reverse()) back.push(await api.restoreTrash(id));
  } finally {
    if (back.length) announceRestored(back.map((b) => b.kind), back.map((b) => b.conversation_id));
  }
  return back;
}
