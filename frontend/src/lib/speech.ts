/** Speaking a reply while it's still being written.
 *
 * Waiting for the whole answer, then turning all of it into audio, meant
 * many seconds of silence. Here each sentence is synthesised as soon as it's
 * complete and played in order, with the next one prepared during playback. */

/** What should be read aloud: no code, markup, links or citation numbers. */
export function speakable(text: string): string {
  return text
    .replace(/```[\s\S]*?(```|$)/g, " ")
    .replace(/`([^`]*)`/g, "$1")
    .replace(/!\[[^\]]*\]\([^)]*\)/g, " ")
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/\[\d+(?:,\s*\d+)*\]/g, "")
    .replace(/https?:\/\/\S+/g, "a link")
    .replace(/^\s{0,3}(#{1,6}|>|[-*+]|\d+\.)\s+/gm, "")
    .replace(/^\s*\|?[\s:|-]+\|?\s*$/gm, " ")
    .replace(/\*\*|__|~~|[*|]/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

/** Splits off complete sentences; `rest` is kept until more text arrives.
 * Nothing is cut inside an open code block, and very short sentences are
 * joined to the next one so speech doesn't sound chopped. */
export function takeSentences(buffer: string, final = false): { sentences: string[]; rest: string } {
  const sentences: string[] = [];
  let start = 0;
  const re = /[.!?…]+["')\]]*(?=\s)|\n{2,}|\n(?=\s*(?:[-*+]|\d+\.)\s)/g;
  for (let m = re.exec(buffer); m; m = re.exec(buffer)) {
    const end = m.index + m[0].length;
    const piece = buffer.slice(start, end);
    if ((piece.match(/```/g) || []).length % 2) continue; // inside a code block
    if (/(^|\s)(?:\d+|[A-Z]|e\.g|i\.e|Mr|Mrs|Ms|Dr|vs|etc)\.$/.test(piece)) continue; // "1." / "Dr."
    const words = speakable(piece);
    if (words && words.length < 12) continue;
    if (words) sentences.push(words);
    start = end;
  }
  let rest = buffer.slice(start);
  if (final) {
    const words = speakable(rest);
    if (words) sentences.push(words);
    rest = "";
  }
  return { sentences, rest };
}

type Clip = Promise<string | null>;

export class SpeechQueue {
  private buffer = "";
  private waiting: string[] = [];
  private next: Clip | null = null;
  private playing = false;
  private ended = false;
  private stopped = false;

  constructor(
    private audio: HTMLAudioElement,
    private synthesize: (sentence: string) => Clip,
    private on: { start?: () => void; done?: () => void } = {},
  ) {}

  /** More of the reply arrived. */
  push(text: string): void {
    if (this.stopped) return;
    this.buffer += text;
    const { sentences, rest } = takeSentences(this.buffer);
    this.buffer = rest;
    this.waiting.push(...sentences);
    void this.pump();
  }

  /** The reply is complete: say what's left, then call `done`. */
  finish(): void {
    if (this.stopped) return;
    const { sentences } = takeSentences(this.buffer, true);
    this.buffer = "";
    this.waiting.push(...sentences);
    this.ended = true;
    void this.pump();
  }

  /** Silence now, and forget the rest. */
  stop(): void {
    this.stopped = true;
    this.waiting = [];
    this.audio.onended = null;
    this.audio.onerror = null;
    this.audio.pause();
  }

  private prepare(): Clip | null {
    const sentence = this.waiting.shift();
    return sentence === undefined ? null : this.synthesize(sentence).catch(() => null);
  }

  private async pump(): Promise<void> {
    if (this.stopped) return;
    if (this.playing) {
      this.next ??= this.prepare();
      return;
    }
    const clip = this.next ?? this.prepare();
    this.next = null;
    if (!clip) {
      if (this.ended) {
        this.stopped = true;
        this.on.done?.();
      }
      return;
    }
    this.playing = true;
    const url = await clip;
    if (this.stopped) {
      if (url) URL.revokeObjectURL(url);
      return;
    }
    const advance = () => {
      if (url) URL.revokeObjectURL(url);
      this.playing = false;
      void this.pump();
    };
    if (!url) return advance(); // that sentence couldn't be spoken; go on
    this.audio.src = url;
    this.audio.onended = advance;
    this.audio.onerror = advance;
    this.on.start?.();
    this.on.start = undefined;
    this.next = this.prepare();
    try {
      await this.audio.play();
    } catch {
      advance();
    }
  }
}
