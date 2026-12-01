// @vitest-environment node
import { describe, expect, test } from "vitest";
import { findExcerpt } from "./highlight";

const TEXT = "Intro.  In a trial of 1,040 patients,\nezetimibe reduced LDL-C by 20.4%. Outro.";

function slice(text: string, span: { start: number; end: number } | null): string | null {
  return span ? text.slice(span.start, span.end) : null;
}

describe("findExcerpt", () => {
  test("finds an exact match", () => {
    expect(slice(TEXT, findExcerpt(TEXT, "Outro."))).toBe("Outro.");
  });

  test("ignores a trailing ellipsis added by truncation", () => {
    expect(slice(TEXT, findExcerpt(TEXT, "ezetimibe reduced…"))).toBe("ezetimibe reduced");
  });

  test("matches across different whitespace and maps back to the original text", () => {
    const span = findExcerpt(TEXT, "In a trial of 1,040 patients, ezetimibe reduced LDL-C");
    expect(slice(TEXT, span)).toBe("In a trial of 1,040 patients,\nezetimibe reduced LDL-C");
  });

  test("returns the first occurrence of repeated text", () => {
    expect(findExcerpt("abc abc", "abc")).toEqual({ start: 0, end: 3 });
  });

  test("returns null when the excerpt is absent or empty", () => {
    expect(findExcerpt(TEXT, "not in the text")).toBeNull();
    expect(findExcerpt(TEXT, " … ")).toBeNull();
  });
});
