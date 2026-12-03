// @vitest-environment node
import { describe, expect, test } from "vitest";
import {
  diffPatch,
  isEmptyPatch,
  keyError,
  newRow,
  parseKeyList,
  parseRow,
  readRows,
  rowsFromMetadata,
} from "./metadataValues";

describe("metadata rows", () => {
  test("rows keep each value's type", () => {
    const rows = rowsFromMetadata({ a: "007", b: 7, c: true, d: null });
    expect(rows.map(({ key, type, value }) => [key, type, value])).toEqual([
      ["a", "text", "007"],
      ["b", "number", "7"],
      ["c", "boolean", "true"],
      ["d", "null", ""],
    ]);
    expect(new Set(rows.map((r) => r.id)).size).toBe(4);
  });

  test("parses values by type", () => {
    expect(parseRow(newRow("a", "text", "007"))).toEqual({ value: "007" });
    expect(parseRow(newRow("a", "number", "1.5"))).toEqual({ value: 1.5 });
    expect(parseRow(newRow("a", "number", " "))).toEqual({ error: "Enter a number." });
    expect(parseRow(newRow("a", "number", "x"))).toEqual({ error: "Enter a number." });
    expect(parseRow(newRow("a", "boolean", "false"))).toEqual({ value: false });
    expect(parseRow(newRow("a", "boolean", ""))).toEqual({ error: "Choose true or false." });
    expect(parseRow(newRow("a", "null", "ignored"))).toEqual({ value: null });
  });

  test("checks keys", () => {
    expect(keyError("team_1")).toBeNull();
    expect(keyError("1team")).toMatch(/starting with a letter/);
    expect(keyError("has space")).toMatch(/letters, digits/);
    expect(keyError("document_id")).toBe('"document_id" is reserved.');
  });

  test("reads rows and reports every problem", () => {
    const good = newRow(" team ", "text", "sec");
    const twice = newRow("team", "text", "x");
    const bad = newRow("n", "number", "x");
    const { values, errors } = readRows([good, twice, bad]);
    expect(values).toEqual({ team: "sec" });
    expect(errors).toEqual({ [twice.id]: '"team" appears twice.', [bad.id]: "Enter a number." });
  });
});

describe("patches", () => {
  test("sets changed keys and removes dropped ones", () => {
    const patch = diffPatch({ a: 1, b: "x", c: true }, { a: 1, b: "y", d: null });
    expect(patch).toEqual({ set: { b: "y", d: null }, remove: ["c"] });
    expect(isEmptyPatch(patch)).toBe(false);
  });

  test("a type change is a change", () => {
    expect(diffPatch({ a: 7 }, { a: "7" })).toEqual({ set: { a: "7" }, remove: [] });
  });

  test("no differences is an empty patch", () => {
    expect(isEmptyPatch(diffPatch({ a: 1 }, { a: 1 }))).toBe(true);
  });

  test("parses key lists", () => {
    expect(parseKeyList(" draft, team  team\nold ")).toEqual(["draft", "team", "old"]);
    expect(parseKeyList("")).toEqual([]);
  });
});
