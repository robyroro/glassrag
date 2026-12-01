/** Find where a citation excerpt sits inside a chunk's text. */

export interface Span {
  start: number;
  end: number;
}

interface Normalized {
  text: string;
  /** map[i] is the index in the original text of normalized character i. */
  map: number[];
}

function collapseWhitespace(text: string): Normalized {
  let out = "";
  const map: number[] = [];
  let inSpace = false;
  for (let i = 0; i < text.length; i++) {
    const ch = text.charAt(i);
    if (/\s/.test(ch)) {
      if (!inSpace && out.length > 0) {
        out += " ";
        map.push(i);
      }
      inSpace = true;
    } else {
      out += ch;
      map.push(i);
      inSpace = false;
    }
  }
  if (out.endsWith(" ")) {
    out = out.slice(0, -1);
    map.pop();
  }
  return { text: out, map };
}

export function findExcerpt(text: string, excerpt: string): Span | null {
  const needle = excerpt.replace(/…\s*$/u, "").trim();
  if (!needle) {
    return null;
  }
  const exact = text.indexOf(needle);
  if (exact !== -1) {
    return { start: exact, end: exact + needle.length };
  }
  const haystack = collapseWhitespace(text);
  const pin = collapseWhitespace(needle).text;
  const at = haystack.text.indexOf(pin);
  if (at === -1) {
    return null;
  }
  const start = haystack.map[at];
  const last = haystack.map[at + pin.length - 1];
  return start === undefined || last === undefined ? null : { start, end: last + 1 };
}
