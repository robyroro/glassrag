import type {
  EvalAggregates,
  EvalAnswerSummary,
  EvalComparison,
  EvalItem,
  EvalResult,
  EvalResultError,
  EvalResultOk,
  EvalRun,
  EvalRunParams,
  EvalSetDetail,
  EvalSetSummary,
  EvalSnapshot,
} from "../api/types";

export const ITEMS: EvalItem[] = [
  {
    id: "reset",
    question: "What does ECONNRESET mean?",
    relevant: { "errors.md": 1 },
    answers: ["the peer reset the connection"],
    answerable: true,
  },
  {
    id: "timeout",
    question: "What does ETIMEDOUT mean?",
    relevant: { "timeouts.md": 1, "gone.md": 2 },
    answers: [],
    answerable: true,
  },
  {
    id: "wifi",
    question: "What is the office wifi password?",
    relevant: {},
    answers: [],
    answerable: false,
  },
];

export const PARAMS: EvalRunParams = {
  mode: "hybrid",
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

export const ANSWER_PARAMS: EvalRunParams = { ...PARAMS, answers: true, top_k: 5 };

export const SNAPSHOT: EvalSnapshot = {
  collection_revision: 4,
  documents: 2,
  chunks: 7,
  embedding: { provider: "fastembed", model: "BAAI/bge-small-en-v1.5" },
  reranker: null,
  generation: null,
  rag_engine: "0.1.0",
};

/** A finished run of the three items: two judged questions, one failed question. */
export const AGGREGATES: EvalAggregates = {
  questions: 3,
  judged: 2,
  errors: 1,
  partial: false,
  retrieval: {
    "hit_rate@1": 0.5,
    "mrr@1": 0.5,
    "ndcg@1": 0.5,
    "precision@1": 0.5,
    "recall@1": 0.25,
    "hit_rate@5": 1,
    "mrr@5": 0.75,
    "ndcg@5": 0.6934,
    "precision@5": 0.3,
    "recall@5": 0.75,
    "hit_rate@10": 1,
    "mrr@10": 0.75,
    "ndcg@10": 0.6934,
    "precision@10": 0.15,
    "recall@10": 0.75,
  },
  latency: {
    retrieval_total: { mean_ms: 12.5, p50_ms: 11.2, p95_ms: 20.1, max_ms: 21 },
    dense: { mean_ms: 6.1, p50_ms: 5.9, p95_ms: 9.8, max_ms: 10 },
  },
};

export function evalRun(overrides: Partial<EvalRun> = {}): EvalRun {
  return {
    id: "run-1",
    set_id: "set-1",
    collection: "handbook",
    status: "completed",
    params: PARAMS,
    snapshot: SNAPSHOT,
    total: 3,
    processed: 3,
    errors: 1,
    aggregates: AGGREGATES,
    error: null,
    created_at: "2026-12-01T10:00:00Z",
    started_at: "2026-12-01T10:00:01Z",
    finished_at: "2026-12-01T10:00:05Z",
    ...overrides,
  };
}

export const ANSWER_AGGREGATES: EvalAnswerSummary = {
  answers: 2,
  answerable: 2,
  unanswerable: 0,
  scored_answers: 1,
  exact_match: 0,
  token_f1: 0.8,
  contains_answer: 1,
  contains_answer_when_answered: 1,
  citation_validity: 1,
  mean_citation_lexical_support: 0.9,
  low_support_citation_rate: 0,
  unsupported_rate: 0,
  false_abstention_rate: 0.5,
  correct_abstention_rate: null,
  mean_context_tokens: 40,
  prompt_tokens: 240,
  completion_tokens: 18,
  generation_latency: { mean_ms: 210, p50_ms: 210, p95_ms: 230, max_ms: 231 },
};

export const SET_SUMMARY: EvalSetSummary = {
  id: "set-1",
  collection: "handbook",
  name: "smoke",
  description: "Three handbook questions",
  item_count: 3,
  created_at: "2026-12-01T09:00:00Z",
  latest_run: evalRun(),
};

export const SET_DETAIL: EvalSetDetail = { ...SET_SUMMARY, items: ITEMS };

export const RESULT_RESET: EvalResultOk = {
  position: 0,
  item_id: "reset",
  ranked_documents: [
    { source_key: "errors.md", document_id: "doc-errors", title: "Errors", score: 0.9, score_kind: "rrf" },
  ],
  metrics: { "ndcg@10": 1, "recall@10": 1 },
  first_relevant_rank: 1,
  retrieval_latency_ms: 12,
  stage_latency_ms: { dense: 6 },
  missing_documents: [],
};

export const RESULT_TIMEOUT: EvalResultOk = {
  position: 1,
  item_id: "timeout",
  ranked_documents: [
    { source_key: "errors.md", document_id: "doc-errors", title: "Errors", score: 0.8, score_kind: "rrf" },
    { source_key: "timeouts.md", document_id: "doc-timeouts", title: "Timeouts", score: 0.7, score_kind: "rrf" },
  ],
  metrics: { "ndcg@10": 0.3869, "recall@10": 0.5 },
  first_relevant_rank: 2,
  retrieval_latency_ms: 11.2,
  stage_latency_ms: { dense: 5.9 },
  missing_documents: ["gone.md"],
};

export const RESULT_FAILED: EvalResultError = {
  position: 2,
  item_id: "wifi",
  error: { code: "retrieval_error", message: "the vector store did not answer" },
};

/** As the server returns them sorted by ndcg@10: weakest first, errors last. */
export const RESULTS: EvalResult[] = [RESULT_TIMEOUT, RESULT_RESET, RESULT_FAILED];

export const ANSWER_RESULT: EvalResultOk = {
  ...RESULT_RESET,
  answer: {
    status: "answered",
    text: "The peer reset the connection [1].",
    answerable: true,
    valid_citations: 1,
    invalid_citations: 0,
    context_tokens: 40,
    citation_lexical_support: [0.9],
    prompt_tokens: 120,
    completion_tokens: 9,
    generation_latency_ms: 210,
    exact_match: 0,
    token_f1: 0.8,
    contains_answer: 1,
    citations: [{ marker: 1, source_key: "errors.md", chunk_id: "chunk-0", lexical_support: 0.9 }],
  },
};

export function resultPage(items: EvalResult[], total = items.length, nextOffset: number | null = null) {
  return { items, limit: 50, offset: 0, next_offset: nextOffset, total };
}

export const COMPARISON: EvalComparison = {
  base: "run-1",
  candidate: "run-2",
  set_id: "set-1",
  metric: "ndcg@10",
  metrics: [
    { name: "ndcg@10", base: 0.6934, candidate: 0.5, difference: -0.1934, higher_is_better: true },
    { name: "recall@10", base: 0.75, candidate: 0.75, difference: 0, higher_is_better: true },
    {
      name: "retrieval_latency_p50_ms",
      base: 11.2,
      candidate: 9.1,
      difference: -2.1,
      higher_is_better: false,
    },
  ],
  snapshot_changes: [{ field: "collection_revision", base: 4, candidate: 5 }],
  parameter_changes: [{ field: "mode", base: "hybrid", candidate: "sparse" }],
  questions: {
    regressed: [
      {
        position: 1,
        item_id: "timeout",
        question: "What does ETIMEDOUT mean?",
        base: 0.3869,
        candidate: 0,
        difference: -0.3869,
      },
    ],
    improved: [],
    unchanged: [
      {
        position: 0,
        item_id: "reset",
        question: "What does ECONNRESET mean?",
        base: 1,
        candidate: 1,
        difference: 0,
      },
    ],
    errors: [
      {
        position: 2,
        item_id: "wifi",
        question: "What is the office wifi password?",
        base_error: null,
        candidate_error: { code: "retrieval_error", message: "the vector store did not answer" },
      },
    ],
  },
  unscored: 0,
  skipped: 0,
  partial: { base: false, candidate: false },
};
