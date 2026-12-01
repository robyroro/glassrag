// @vitest-environment node
import { readFileSync } from "node:fs";
import { describe, expect, test } from "vitest";
import { contrastRatio, parseTokens } from "../lib/contrast";

const tokens = parseTokens(readFileSync(new URL("./tokens.css", import.meta.url), "utf8"));

// [foreground, background]: body text, captions, links and state text must reach 4.5:1.
const TEXT_PAIRS: Array<[string, string]> = [
  ["text", "page"],
  ["text", "surface"],
  ["text", "panel"],
  ["text", "cite-bg"],
  ["text-secondary", "page"],
  ["text-secondary", "surface"],
  ["text-secondary", "panel"],
  ["text-muted", "page"],
  ["text-muted", "surface"],
  ["text-muted", "panel"],
  ["accent", "page"],
  ["accent", "surface"],
  ["accent", "panel"],
  ["on-accent", "accent"],
  ["success", "page"],
  ["success", "surface"],
  ["success", "panel"],
  ["warning", "page"],
  ["warning", "surface"],
  ["warning", "panel"],
  ["danger", "page"],
  ["danger", "surface"],
  ["danger", "panel"],
];

// Boundaries that identify a control (input borders, focus ring) must reach 3:1.
const UI_PAIRS: Array<[string, string]> = [
  ["control-border", "surface"],
  ["control-border", "page"],
  ["accent", "surface"],
];

function ratio(mode: "light" | "dark", fg: string, bg: string): number {
  const f = tokens[fg];
  const b = tokens[bg];
  if (!f || !b) {
    throw new Error(`missing token --${f ? bg : fg}`);
  }
  return contrastRatio(f[mode], b[mode]);
}

describe.each(["light", "dark"] as const)("%s theme", (mode) => {
  test.each(TEXT_PAIRS)("text --%s on --%s reaches 4.5:1", (fg, bg) => {
    expect(ratio(mode, fg, bg)).toBeGreaterThanOrEqual(4.5);
  });

  test.each(UI_PAIRS)("control --%s on --%s reaches 3:1", (fg, bg) => {
    expect(ratio(mode, fg, bg)).toBeGreaterThanOrEqual(3);
  });
});
