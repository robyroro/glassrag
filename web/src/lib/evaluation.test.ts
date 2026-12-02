// @vitest-environment node
import { describe, expect, test } from "vitest";
import type { EvalRun, EvalRunParams } from "../api/types";
import {
  canRunAgain,
  compareMetricNames,
  compareOrder,
  direction,
  evalLink,
  fieldLabel,
  formatDelta,
  formatField,
  formatRelevant,
  formatScore,
  headlineMetric,
  headlineValue,
  isActive,
  isErrorResult,
  metricLabel,
  optionalNumber,
  paramSummary,
  parseKValues,
  playgroundParamsFor,
  plural,
  revisionChanges,
  runStatusText,
  sharedQuestionMetrics,
  toRunBody,
} from "./evaluation";

const PARAMS: EvalRunParams = {
  mode: null,
  rerank: null,
  candidate_k: null,
  filters: null,
  k_values: [1, 5, 10],
  answers: false,
  top_k: null,
  budget_tokens: null,
  temperature: null,
  max_tokens: null,
};

function run(overrides: Partial<EvalRun> = {}): EvalRun {
  return {
    id: "r1",
    set_id: "s1",
    collection: "handbook",
    status: "completed",
    params: PARAMS,
    snapshot: null,
    total: 3,
    processed: 3,
    errors: 0,
    aggregates: null,
    error: null,
    created_at: "2026-12-01T10:00:00Z",
    started_at: null,
    finished_at: null,
    ...overrides,
  };
}

function snapshot(revision: number) {
  return {
    collection_revision: revision,
    documents: 1,
    chunks: 1,
    embedding: { provider: "hash", model: "h" },
    reranker: null,
    generation: null,
    rag_engine: "0.1.0",
  };
}

describe("statuses", () => {
  test("queued and running are active", () => {
    expect(isActive("queued")).toBe(true);
    expect(isActive("running")).toBe(true);
    expect(isActive("interrupted")).toBe(false);
  });

  test("describe progress", () => {
    expect(runStatusText(run({ status: "running", processed: 1 }))).toBe(
      "Running: 1 of 3 questions",
    );
    expect(runStatusText(run())).toBe("Completed: 3 questions");
    expect(runStatusText(run({ status: "cancelled", processed: 2 }))).toBe(
      "Cancelled after 2 of 3 questions",
    );
    expect(runStatusText(run({ status: "interrupted", processed: 0 }))).toBe(
      "Interrupted after 0 of 3 questions",
    );
    expect(runStatusText(run({ status: "queued", processed: 0 }))).toBe("Queued");
  });

  test("runs that ended early can run again", () => {
    expect(canRunAgain("interrupted")).toBe(true);
    expect(canRunAgain("failed")).toBe(true);
    expect(canRunAgain("completed")).toBe(false);
    expect(canRunAgain("running")).toBe(false);
  });

  test("plural", () => {
    expect(plural(1, "question")).toBe("1 question");
    expect(plural(2, "question")).toBe("2 questions");
    expect(plural(1200, "question")).toBe("1,200 questions");
  });
});

describe("metrics", () => {
  test("labels", () => {
    expect(metricLabel("ndcg@10")).toBe("nDCG@10");
    expect(metricLabel("hit_rate@1")).toBe("Hit rate@1");
    expect(metricLabel("contains_answer")).toBe("Contains answer");
    expect(metricLabel("retrieval_latency_p95_ms")).toBe("Retrieval latency p95");
    expect(metricLabel("something_new")).toBe("something_new");
  });

  test("scores keep three decimals and show a dash when missing", () => {
    expect(formatScore(0.69344)).toBe("0.693");
    expect(formatScore(1)).toBe("1.000");
    expect(formatScore(null)).toBe("–");
    expect(formatScore(undefined)).toBe("–");
  });

  test("the headline is nDCG at the largest k", () => {
    expect(headlineMetric(PARAMS)).toBe("ndcg@10");
    const finished = run({
      aggregates: {
        questions: 3,
        judged: 2,
        errors: 0,
        partial: false,
        retrieval: { "ndcg@10": 0.5 },
        latency: {},
      },
    });
    expect(headlineValue(finished)).toBe(0.5);
    expect(headlineValue(run())).toBeNull();
  });

  test("a change's direction depends on which way is better", () => {
    expect(direction(0.05, true)).toBe("better");
    expect(direction(-0.05, true)).toBe("worse");
    expect(direction(-2, false)).toBe("better");
    expect(direction(0.0004, true)).toBe("unchanged");
    expect(direction(0, false)).toBe("unchanged");
    expect(direction(0.0004, false, true)).toBe("worse"); // latency has no threshold
  });

  test("changes carry a sign", () => {
    expect(formatDelta(0.05)).toBe("+0.050");
    expect(formatDelta(-0.1934)).toBe("−0.193");
    expect(formatDelta(0)).toBe("0.000");
    expect(formatDelta(-2.1, true)).toBe("−2.1 ms");
    expect(formatDelta(-0.04, true)).toBe("−0.04 ms"); // sub-millisecond changes keep a digit
  });

  test("metrics sort by name in display order, then by k, answers and latency last", () => {
    const names = [
      "retrieval_latency_p50_ms",
      "hit_rate@5",
      "contains_answer",
      "ndcg@10",
      "hit_rate@10",
      "ndcg@5",
      "token_f1",
      "recall@1",
    ];
    expect([...names].sort(compareMetricNames)).toEqual([
      "ndcg@5",
      "ndcg@10",
      "recall@1",
      "hit_rate@5",
      "hit_rate@10",
      "contains_answer",
      "token_f1",
      "retrieval_latency_p50_ms",
    ]);
  });

  test("shared question metrics", () => {
    const other = { ...PARAMS, k_values: [5, 20] };
    expect(sharedQuestionMetrics(PARAMS, other)).toEqual([
      "ndcg@5",
      "recall@5",
      "precision@5",
      "mrr@5",
      "hit_rate@5",
    ]);
    const answers = { ...PARAMS, answers: true, k_values: [10] };
    expect(sharedQuestionMetrics(answers, answers)).toContain("contains_answer");
  });
});

describe("forms", () => {
  test("k values", () => {
    expect(parseKValues("10, 1 5")).toEqual({ values: [1, 5, 10], error: null });
    expect(parseKValues(" ").error).toBe("Enter at least one k, like 1, 5, 10.");
    expect(parseKValues("0, 5").error).toBe("Each k must be a whole number from 1 to 100.");
    expect(parseKValues("2.5").error).toBe("Each k must be a whole number from 1 to 100.");
    expect(parseKValues("5, 5").error).toBe("List each k once.");
    expect(parseKValues("1,2,3,4,5,6,7").error).toBe("Use at most 6 values of k.");
  });

  test("optional numbers", () => {
    expect(optionalNumber("")).toBeNull();
    expect(optionalNumber(" 12 ")).toBe(12);
    expect(optionalNumber("abc")).toBeNull();
  });

  test("the run body leaves defaults to the server and drops answer options without answers", () => {
    const form = {
      mode: null,
      rerank: false,
      candidateK: 50,
      filters: null,
      kValues: [1, 3],
      answers: false,
      topK: 4,
      budgetTokens: null,
      temperature: null,
      maxTokens: null,
    };
    expect(toRunBody(form)).toEqual({ k_values: [1, 3], answers: false, rerank: false, candidate_k: 50 });
    expect(toRunBody({ ...form, answers: true, mode: "dense" })).toEqual({
      k_values: [1, 3],
      answers: true,
      mode: "dense",
      rerank: false,
      candidate_k: 50,
      top_k: 4,
    });
  });
});

describe("display", () => {
  test("parameter summary", () => {
    expect(paramSummary(PARAMS)).toBe("server mode · server rerank · k 1, 5, 10");
    expect(
      paramSummary({ ...PARAMS, mode: "sparse", rerank: false, candidate_k: 40, filters: { team: "net" }, answers: true }),
    ).toBe("sparse · no rerank · k 1, 5, 10 · 40 candidates · filtered · answers");
  });

  test("relevant documents", () => {
    expect(formatRelevant({ "a.md": 1, "b.md": 3 })).toBe("a.md, b.md (grade 3)");
    expect(formatRelevant({})).toBe("");
  });

  test("fields", () => {
    expect(fieldLabel("collection_revision")).toBe("Collection revision");
    expect(fieldLabel("embedding.model")).toBe("Embedding model");
    expect(fieldLabel("filters.team")).toBe("Filter team");
    expect(fieldLabel("unknown")).toBe("unknown");
    expect(formatField(null)).toBe("none");
    expect(formatField("sparse")).toBe("sparse");
    expect(formatField([1, 5])).toBe("[1,5]");
    expect(formatField(false)).toBe("false");
  });

  test("links keep the collection", () => {
    expect(evalLink("/evaluation/sets/s 1", "handbook")).toBe("/evaluation/sets/s 1?collection=handbook");
    expect(evalLink("/evaluation/compare", "handbook", { base: "a", candidate: "b" })).toBe(
      "/evaluation/compare?collection=handbook&base=a&candidate=b",
    );
  });
});

describe("runs", () => {
  test("marks runs whose collection revision differs from the previous run", () => {
    const runs = [
      run({ id: "r3", snapshot: snapshot(5) }),
      run({ id: "r2", snapshot: snapshot(4) }),
      run({ id: "r1", snapshot: snapshot(4) }),
      run({ id: "r0", snapshot: null }),
    ];
    expect([...revisionChanges(runs)]).toEqual(["r3"]);
  });

  test("the older run is the base", () => {
    const older = run({ id: "old", created_at: "2026-12-01T09:00:00Z" });
    const newer = run({ id: "new", created_at: "2026-12-01T10:00:00Z" });
    expect(compareOrder(newer, older)).toEqual({ base: older, candidate: newer });
  });

  test("error results", () => {
    expect(isErrorResult({ position: 0, item_id: "q", error: { code: "x", message: "y" } })).toBe(true);
  });

  test("playground parameters follow the run", () => {
    expect(playgroundParamsFor("Why?", "handbook", { ...PARAMS, candidate_k: 30 })).toEqual({
      kind: "retrieval",
      question: "Why?",
      collection: "handbook",
      mode: "hybrid",
      topK: 10,
      rerank: null,
      candidateK: 30,
      budgetTokens: null,
      temperature: null,
      filters: null,
    });
    const answers = { ...PARAMS, mode: "dense" as const, answers: true, top_k: 4, temperature: 0.2, candidate_k: 30 };
    expect(playgroundParamsFor("Why?", "handbook", answers)).toMatchObject({
      kind: "answer",
      mode: "dense",
      topK: 4,
      candidateK: null,
      temperature: 0.2,
    });
  });
});
