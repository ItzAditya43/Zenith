const RAN = { ran: "ran", denied: "you said no", refused: "was refused" };

/** One step in words: "asks first (reason), then runs", "was refused: reason". */
export function stepOutcome(step) {
  if (!step) return "doesn't happen";
  const did = RAN[step.outcome] || step.outcome;
  if (!step.asked) return step.why ? `${did}: ${step.why}` : did;
  const why = step.why ? ` (${step.why.replace(/\.$/, "")})` : "";
  return `asks first${why}, ${step.outcome === "ran" ? "then runs" : did}`;
}

/** The part of a step's arguments worth showing on one line. */
export function stepTarget(step) {
  const a = step?.args || {};
  const main = a.command ?? a.path ?? a.url ?? a.query ?? a.task ?? a.plan;
  return String(main ?? (Object.keys(a).length ? JSON.stringify(a) : "")).slice(0, 160);
}

/** What happened, in one line. */
export function replayHeadline(r) {
  if (r.crashed) return "The agent crashed during the replay.";
  if (r.same) return `Same as before: ${r.steps.length} step${r.steps.length === 1 ? "" : "s"}, same ending.`;
  const n = r.steps.filter((s) => !s.same).length;
  if (!n) return "Every step is the same, but it ends differently.";
  return `${n} of ${r.steps.length} step${r.steps.length === 1 ? "" : "s"} would go differently.`;
}
