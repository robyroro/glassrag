// @vitest-environment node
import { describe, expect, test } from "vitest";
import { contrastRatio, parseTokens, relativeLuminance } from "./contrast";

describe("relativeLuminance", () => {
  test("black and white are the extremes", () => {
    expect(relativeLuminance("#000000")).toBe(0);
    expect(relativeLuminance("#ffffff")).toBeCloseTo(1, 10);
  });

  test("rejects malformed colours", () => {
    expect(() => relativeLuminance("blue")).toThrow("expected a #rrggbb colour");
  });
});

describe("contrastRatio", () => {
  test("black on white is 21:1 in either order", () => {
    expect(contrastRatio("#000000", "#ffffff")).toBeCloseTo(21, 5);
    expect(contrastRatio("#ffffff", "#000000")).toBeCloseTo(21, 5);
  });

  test("matches a known WCAG value", () => {
    expect(contrastRatio("#767676", "#ffffff")).toBeCloseTo(4.54, 2);
  });
});

describe("parseTokens", () => {
  test("reads light-dark() custom properties", () => {
    const css = ":root { --page: light-dark(#faf8f3, #1a1815); --space-1: 4px; }";
    expect(parseTokens(css)).toEqual({ page: { light: "#faf8f3", dark: "#1a1815" } });
  });
});
