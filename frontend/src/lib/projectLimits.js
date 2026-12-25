const LISTS = ["folders", "commands", "domains"];

/** The saved policy as this form holds it: one entry per line. */
export function fromPolicy(policy) {
  const p = policy && typeof policy === "object" ? policy : {};
  return { ...Object.fromEntries(LISTS.map((k) => [k, (p[k] || []).join("\n")])), rules: p.rules || {} };
}
export function toPolicy(form) {
  const out = Object.fromEntries(LISTS.map((k) => [k, form[k].split("\n").map((l) => l.trim()).filter(Boolean)]));
  return { ...out, rules: form.rules };
}
/** How many limits are set. */
export const countLimits = (form) => LISTS.filter((k) => form[k].trim()).length + Object.keys(form.rules).length;
