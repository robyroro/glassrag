import { expect, test } from "vitest";
import { defaultParams } from "./playgroundParams";
import { addToHistory, clearHistory, HISTORY_LIMIT, readHistory } from "./history";

function params(question: string) {
  return { ...defaultParams("handbook"), question };
}

test("keeps the newest queries first, without duplicates, up to the limit", () => {
  expect(readHistory()).toEqual([]);
  addToHistory(params("first"), new Date("2026-12-01T10:00:00Z"));
  addToHistory(params("second"), new Date("2026-12-01T10:01:00Z"));
  const entries = addToHistory(params("first"), new Date("2026-12-01T10:02:00Z"));
  expect(entries.map((e) => e.params.question)).toEqual(["first", "second"]);
  expect(entries[0]?.at).toBe("2026-12-01T10:02:00.000Z");
  for (let i = 0; i < 30; i++) {
    addToHistory(params(`q${i}`));
  }
  expect(readHistory()).toHaveLength(HISTORY_LIMIT);
  expect(readHistory()[0]?.params.question).toBe("q29");
});

test("stores only query parameters, never answers or the API key", () => {
  sessionStorage.setItem("rag-engine.api-key", "secret-key");
  addToHistory(params("What is ECONNRESET?"));
  const raw = localStorage.getItem("rag-engine.query-history") ?? "";
  expect(raw).toContain("What is ECONNRESET?");
  expect(raw).not.toContain("secret-key");
  expect(Object.keys(JSON.parse(raw)[0])).toEqual(["params", "at"]);
});

test("survives corrupt storage and can be cleared", () => {
  localStorage.setItem("rag-engine.query-history", "{not json");
  expect(readHistory()).toEqual([]);
  addToHistory(params("x"));
  clearHistory();
  expect(readHistory()).toEqual([]);
});
