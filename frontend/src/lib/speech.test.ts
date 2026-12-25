import { describe, expect, it, vi } from "vitest";
import { SpeechQueue, speakable, takeSentences } from "./speech";

describe("speakable()", () => {
  it("drops code, markup, links and citations", () => {
    expect(speakable("## Plan\n**Use** `ls` [here](http://x.y) [1].\n```sh\nrm x\n```")).toBe("Plan Use ls here .");
    expect(speakable("See https://a.b/c now")).toBe("See a link now");
  });
});

describe("takeSentences()", () => {
  it("keeps unfinished text and joins tiny sentences", () => {
    expect(takeSentences("Sure! The answer is forty two. And th")).toEqual({
      sentences: ["Sure! The answer is forty two."], rest: " And th",
    });
  });
  it("doesn't stop at abbreviations, decimals or inside code", () => {
    expect(takeSentences("Ask Dr. Lee about 3.5 units today. ").sentences).toEqual(["Ask Dr. Lee about 3.5 units today."]);
    expect(takeSentences("Run this:\n```\na. b. c. \n").sentences).toEqual([]);
  });
  it("flushes the tail at the end", () => {
    expect(takeSentences("no full stop", true)).toEqual({ sentences: ["no full stop"], rest: "" });
  });
});

function fakeAudio() {
  const played: string[] = [];
  const a = { src: "", onended: null as null | (() => void), onerror: null, pause: vi.fn(), play: async () => { played.push(a.src); } };
  return { a: a as unknown as HTMLAudioElement, played, end: () => a.onended?.() };
}
const tick = () => new Promise((r) => setTimeout(r, 0));

describe("SpeechQueue", () => {
  it("starts on the first sentence, before the reply is finished, and keeps order", async () => {
    vi.stubGlobal("URL", { revokeObjectURL: () => {} });
    const { a, played, end } = fakeAudio();
    const start = vi.fn(), done = vi.fn();
    const q = new SpeechQueue(a, async (s) => s, { start, done });
    q.push("The first sentence is here. The second ");
    await tick();
    expect(played).toEqual(["The first sentence is here."]);
    expect(start).toHaveBeenCalledTimes(1);
    q.push("one follows it. ");
    q.finish();
    end();
    await tick();
    expect(played[1]).toBe("The second one follows it.");
    expect(done).not.toHaveBeenCalled();
    end();
    await tick();
    expect(done).toHaveBeenCalledTimes(1);
  });

  it("skips a sentence that fails and goes silent on stop", async () => {
    vi.stubGlobal("URL", { revokeObjectURL: () => {} });
    const { a, played } = fakeAudio();
    const done = vi.fn();
    const q = new SpeechQueue(a, async (s) => { if (s.includes("bad")) throw new Error("x"); return s; }, { done });
    q.push("This one is bad for speech. This one is just fine. More text to come. ");
    await tick();
    await tick();
    expect(played).toEqual(["This one is just fine."]);
    q.stop();
    q.finish();
    await tick();
    expect(done).not.toHaveBeenCalled();
    expect(a.pause).toHaveBeenCalled();
  });
});
