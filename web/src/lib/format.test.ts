// @vitest-environment node
import { describe, expect, test } from "vitest";
import { formatBytes, formatCount, formatDateTime, formatMs, formatPages } from "./format";

describe("formatBytes", () => {
  test.each([
    [0, "0 B"],
    [1023, "1023 B"],
    [1536, "1.5 KB"],
    [52_428_800, "50 MB"],
    [3 * 1024 ** 3, "3.0 GB"],
  ])("%d bytes is %s", (bytes, text) => {
    expect(formatBytes(bytes)).toBe(text);
  });
});

test("formatCount groups thousands", () => {
  expect(formatCount(99000)).toBe("99,000");
});

test("formatDateTime shows day, month, year and time, and passes bad input through", () => {
  const text = formatDateTime("2026-11-30T10:00:00Z", "UTC");
  expect(text).toContain("30 Nov 2026");
  expect(text).toContain("10:00");
  expect(formatDateTime("not a date")).toBe("not a date");
});

test("formatMs keeps one decimal below 10 ms", () => {
  expect(formatMs(4.049)).toBe("4.0 ms");
  expect(formatMs(41.3)).toBe("41 ms");
});

describe("formatPages", () => {
  test.each([
    [null, null, ""],
    [4, 4, "p. 4"],
    [4, 6, "pp. 4–6"],
    [4, null, "p. 4"],
  ])("%s–%s is '%s'", (start, end, text) => {
    expect(formatPages(start, end)).toBe(text);
  });
});
