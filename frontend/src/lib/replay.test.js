import { describe, expect, it } from "vitest";
import { replayHeadline, stepOutcome, stepTarget } from "./replay.js";

const step = (over = {}) => ({ tool: "bash", args: { command: "ls" }, asked: false, outcome: "ran", why: null, ...over });

describe("replay wording", () => {
  it("says what a step did", () => {
    expect(stepOutcome(step())).toBe("ran");
    expect(stepOutcome(step({ asked: true, why: "Not in this project." }))).toBe("asks first (Not in this project), then runs");
    expect(stepOutcome(step({ asked: true, outcome: "denied" }))).toBe("asks first, you said no");
    expect(stepOutcome(step({ outcome: "refused", why: "Never allowed." }))).toBe("was refused: Never allowed.");
    expect(stepOutcome(null)).toBe("doesn't happen");
  });

  it("shows the argument that matters", () => {
    expect(stepTarget(step())).toBe("ls");
    expect(stepTarget(step({ args: { op: "commit" } }))).toBe('{"op":"commit"}');
    expect(stepTarget(step({ args: {} }))).toBe("");
    expect(stepTarget(null)).toBe("");
  });

  it("sums a replay up", () => {
    expect(replayHeadline({ same: true, steps: [{ same: true }] })).toBe("Same as before: 1 step, same ending.");
    expect(replayHeadline({ same: false, steps: [{ same: true }, { same: false }] })).toBe("1 of 2 steps would go differently.");
    expect(replayHeadline({ same: false, steps: [{ same: true }] })).toContain("ends differently");
    expect(replayHeadline({ same: false, steps: [], crashed: "KeyError: x" })).toContain("crashed");
  });
});
