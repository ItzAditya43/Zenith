import { describe, expect, it } from "vitest";
import { stepsOf } from "./companion.js";

const ev = (type, id, extra = {}) => ({ type, id, tool: "browser_click", args: {}, ...extra });

describe("stepsOf()", () => {
  it("follows each action from start to outcome", () => {
    const log = [{ type: "route" }, ev("tool_call", "a"), ev("tool_result", "a", { result: "ok" }), ev("tool_call", "b"),
      ev("tool_pending", "b", { why: "It's about to press “Send”." }), ev("tool_call", "c"), ev("tool_result", "c", { result: "Error: no" })];
    const s = stepsOf({ status: "waiting", log });
    expect(s.map((x) => x.status)).toEqual(["done", "pending", "failed"]);
    expect(s[1].why).toContain("Send");
  });
  it("never leaves a question open once the task is over", () => {
    expect(stepsOf({ status: "cancelled", log: [ev("tool_call", "a"), ev("tool_pending", "a")] })[0].status).toBe("denied");
    expect(stepsOf(null)).toEqual([]);
  });
});
