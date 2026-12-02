// @vitest-environment node
import { describe, expect, test } from "vitest";
import {
  defaultParams,
  paramsFromSearch,
  parseFilters,
  playgroundSearch,
  toQueryBody,
  toRetrievalBody,
} from "./playgroundParams";

describe("request bodies", () => {
  test("leave unset options to the server", () => {
    const params = { ...defaultParams("handbook"), question: "What is ECONNRESET?" };
    expect(toRetrievalBody(params)).toEqual({
      query: "What is ECONNRESET?",
      collection: "handbook",
      mode: "hybrid",
    });
    expect(toQueryBody(params, true)).toEqual({
      question: "What is ECONNRESET?",
      collection: "handbook",
      mode: "hybrid",
      stream: true,
    });
  });

  test("send each set option under its API name", () => {
    const params = {
      ...defaultParams("handbook"),
      question: "q",
      mode: "sparse" as const,
      topK: 5,
      rerank: false,
      candidateK: 50,
      budgetTokens: 1500,
      temperature: 0.2,
      filters: { team: "net" },
    };
    expect(toRetrievalBody(params)).toEqual({
      query: "q",
      collection: "handbook",
      mode: "sparse",
      top_k: 5,
      rerank: false,
      candidate_k: 50,
      filters: { team: "net" },
    });
    expect(toQueryBody(params, false)).toEqual({
      question: "q",
      collection: "handbook",
      mode: "sparse",
      top_k: 5,
      rerank: false,
      budget_tokens: 1500,
      temperature: 0.2,
      filters: { team: "net" },
      stream: false,
    });
  });
});

describe("parseFilters", () => {
  test("empty text means no filters", () => {
    expect(parseFilters("  ")).toEqual({ filters: null, error: null });
  });

  test("accepts scalars and homogeneous arrays", () => {
    expect(parseFilters('{"team": "net", "year": 2026, "draft": false, "tags": ["a", "b"]}')).toEqual(
      { filters: { team: "net", year: 2026, draft: false, tags: ["a", "b"] }, error: null },
    );
  });

  test.each([
    ["not json", "Filters must be valid JSON."],
    ["[1, 2]", "Filters must be a JSON object, like {\"team\": \"net\"}."],
    ['{"a": null}', "Filter 'a' must be a string, number, boolean or a list of one of those."],
    ['{"a": {"b": 1}}', "Filter 'a' must be a string, number, boolean or a list of one of those."],
    ['{"a": [1, "x"]}', "Filter 'a' must be a list of strings or a list of numbers."],
  ])("rejects %s", (text, error) => {
    expect(parseFilters(text)).toEqual({ filters: null, error });
  });
});

describe("URL parameters", () => {
  test("read a linked query", () => {
    const search = new URLSearchParams(
      "question=Why%3F&kind=retrieval&mode=sparse&top_k=10&rerank=false&candidate_k=30&budget_tokens=500&filters=%7B%22team%22%3A%22net%22%7D",
    );
    expect(paramsFromSearch(search, "handbook")).toEqual({
      kind: "retrieval",
      question: "Why?",
      collection: "handbook",
      mode: "sparse",
      topK: 10,
      rerank: false,
      candidateK: 30,
      budgetTokens: null,
      temperature: null,
      filters: { team: "net" },
    });
  });

  test("ignore values out of range and fall back to defaults", () => {
    const search = new URLSearchParams(
      "question=Why&kind=bogus&mode=fuzzy&top_k=0&rerank=maybe&temperature=3&budget_tokens=64&filters=nope",
    );
    expect(paramsFromSearch(search, "handbook")).toEqual({
      kind: "answer",
      question: "Why",
      collection: "handbook",
      mode: "hybrid",
      topK: null,
      rerank: null,
      candidateK: null,
      budgetTokens: 64,
      temperature: null,
      filters: null,
    });
  });

  test("no question means no linked query", () => {
    expect(paramsFromSearch(new URLSearchParams("question=%20&kind=answer"), "handbook")).toBeNull();
  });

  test("write and read back", () => {
    const params = {
      kind: "answer" as const,
      question: "What does ECONNRESET mean?",
      collection: "handbook",
      mode: "dense" as const,
      topK: 4,
      rerank: true,
      candidateK: null,
      budgetTokens: 800,
      temperature: 0.2,
      filters: { team: "net" },
    };
    const search = playgroundSearch(params);
    expect(search.startsWith("?collection=handbook&question=What+does+ECONNRESET+mean%3F&kind=answer&mode=dense")).toBe(true);
    expect(paramsFromSearch(new URLSearchParams(search), "handbook")).toEqual(params);
  });
});
