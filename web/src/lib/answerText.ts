/** Split an answer into plain text and `[n]` citation markers. */

export type AnswerSegment = { kind: "text"; text: string } | { kind: "cite"; marker: number };

const MARKER = /\[(\d+)\]/g;

export function splitAnswer(text: string): AnswerSegment[] {
  const segments: AnswerSegment[] = [];
  let last = 0;
  for (const match of text.matchAll(MARKER)) {
    const index = match.index ?? 0;
    if (index > last) {
      segments.push({ kind: "text", text: text.slice(last, index) });
    }
    segments.push({ kind: "cite", marker: Number(match[1]) });
    last = index + match[0].length;
  }
  if (last < text.length) {
    segments.push({ kind: "text", text: text.slice(last) });
  }
  return segments;
}
