// @vitest-environment node
import { describe, expect, test } from "vitest";
import { defaultParams, parseFilters, toQueryBody, toRetrievalBody } from "./playgroundParams";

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
