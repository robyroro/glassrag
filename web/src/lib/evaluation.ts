/** Rules for the evaluation screens that need no DOM: labels, formatting, parsing, links. */
import type {
  EvalResult,
  EvalResultError,
  EvalRun,
  EvalRunParams,
  EvalRunStatus,
  MetadataFilter,
  RetrievalModeValue,
} from "../api/types";
import type { Tone } from "../components/StatusBadge";
import { formatCount, formatMs } from "./format";
import type { PlaygroundParams } from "./playgroundParams";

export function isActive(status: EvalRunStatus): boolean {
  return status === "queued" || status === "running";
}

export const STATUS_LABELS: Record<EvalRunStatus, string> = {
  queued: "Queued",
  running: "Running",
  completed: "Completed",
  failed: "Failed",
  cancelled: "Cancelled",
  interrupted: "Interrupted",
};

export const STATUS_TONES: Record<EvalRunStatus, Tone> = {
  queued: "neutral",
  running: "neutral",
  completed: "success",
  failed: "danger",
  cancelled: "warning",
  interrupted: "warning",
};

export function plural(count: number, word: string): string {
  return `${formatCount(count)} ${count === 1 ? word : `${word}s`}`;
}

export function runStatusText(run: EvalRun): string {
  const progress = `${run.processed} of ${plural(run.total, "question")}`;
  switch (run.status) {
    case "queued":
      return "Queued";
    case "running":
      return `Running: ${progress}`;
    case "completed":
      return `Completed: ${plural(run.processed, "question")}`;
    case "cancelled":
      return `Cancelled after ${progress}`;
    case "interrupted":
      return `Interrupted after ${progress}`;
    case "failed":
      return `Failed after ${progress}`;
  }
}

/** Per-question retrieval metrics, in the order the tables show them. */
export const RETRIEVAL_METRICS = ["ndcg", "recall", "precision", "mrr", "hit_rate"] as const;

export const RETRIEVAL_LABELS: Record<(typeof RETRIEVAL_METRICS)[number], string> = {
  ndcg: "nDCG",
  recall: "Recall",
  precision: "Precision",
  mrr: "MRR",
  hit_rate: "Hit rate",
};

/** Aggregate answer metrics, in the order the run page shows them. */
export const ANSWER_METRICS = [
  "contains_answer",
  "contains_answer_when_answered",
  "exact_match",
  "token_f1",
  "citation_validity",
  "mean_citation_lexical_support",
  "low_support_citation_rate",
  "entailed_citation_rate",
  "unsupported_rate",
  "false_abstention_rate",
  "correct_abstention_rate",
] as const;

const OTHER_LABELS: Record<string, string> = {
  exact_match: "Exact match",
  token_f1: "Token F1",
  contains_answer: "Contains answer",
  contains_answer_when_answered: "Contains answer, when answered",
  citation_validity: "Citation validity",
  mean_citation_lexical_support: "Mean citation support",
  low_support_citation_rate: "Low-support citation rate",
  entailed_citation_rate: "Entailed citation rate",
  unsupported_rate: "Unsupported rate",
  false_abstention_rate: "False abstention rate",
  correct_abstention_rate: "Correct abstention rate",
  retrieval_latency_p50_ms: "Retrieval latency p50",
  retrieval_latency_p95_ms: "Retrieval latency p95",
};

export function metricLabel(name: string): string {
  const match = /^([a-z_]+)@(\d+)$/.exec(name);
  const base = match?.[1] as (typeof RETRIEVAL_METRICS)[number] | undefined;
  if (match && base && base in RETRIEVAL_LABELS) {
    return `${RETRIEVAL_LABELS[base]}@${match[2]}`;
  }
  return OTHER_LABELS[name] ?? name;
}

function metricRank(name: string): [number, number, number] {
  const match = /^([a-z_]+)@(\d+)$/.exec(name);
  const retrieval = RETRIEVAL_METRICS.indexOf(match?.[1] as (typeof RETRIEVAL_METRICS)[number]);
  if (match && retrieval >= 0) {
    return [0, retrieval, Number(match[2])];
  }
  const answer = ANSWER_METRICS.indexOf(name as (typeof ANSWER_METRICS)[number]);
  return answer >= 0 ? [1, answer, 0] : [2, 0, 0];
}

/**
 * Display order for metric names: retrieval metrics as in the tables, each by k, then answer
 * metrics, then latency and anything else. The server sorts names alphabetically, which puts
 * `@10` before `@5`.
 */
export function compareMetricNames(a: string, b: string): number {
  const [x, y] = [metricRank(a), metricRank(b)];
  return x[0] - y[0] || x[1] - y[1] || x[2] - y[2] || a.localeCompare(b);
}

export function isLatencyMetric(name: string): boolean {
  return name.endsWith("_ms");
}

export function formatScore(value: number | null | undefined): string {
  return value === null || value === undefined ? "–" : value.toFixed(3);
}

/** Below this a score change counts as unchanged, as the server classifies questions. */
export const UNCHANGED_BELOW = 0.001;

export type Direction = "better" | "worse" | "unchanged";

export function direction(difference: number, higherIsBetter: boolean, latency = false): Direction {
  if (difference === 0 || (!latency && Math.abs(difference) < UNCHANGED_BELOW)) {
    return "unchanged";
  }
  return (difference > 0) === higherIsBetter ? "better" : "worse";
}

export const DIRECTION_TEXT: Record<Direction, string> = {
  better: "better",
  worse: "worse",
  unchanged: "no change",
};

/** A signed change; the minus is U+2212 so it reads as a sign, not a hyphen. */
export function formatDelta(difference: number, latency = false): string {
  const sign = difference > 0 ? "+" : difference < 0 ? "−" : "";
  const size = Math.abs(difference);
  if (!latency) {
    return `${sign}${size.toFixed(3)}`;
  }
  // formatMs keeps one decimal, which would show a sub-millisecond change as "0.0 ms".
  return `${sign}${size < 1 ? `${size.toFixed(2)} ms` : formatMs(size)}`;
}

export function maxK(params: EvalRunParams): number {
  return Math.max(...params.k_values);
}

export function headlineMetric(params: EvalRunParams): string {
  return `ndcg@${maxK(params)}`;
}

export function headlineValue(run: EvalRun): number | null {
  return run.aggregates?.retrieval[headlineMetric(run.params)] ?? null;
}

/** The per-question metrics both runs can be compared on (the server may still lack some). */
export function sharedQuestionMetrics(a: EvalRunParams, b: EvalRunParams): string[] {
  const shared = a.k_values.filter((k) => b.k_values.includes(k));
  const names = shared.flatMap((k) => RETRIEVAL_METRICS.map((m) => `${m}@${k}`));
  if (a.answers && b.answers) {
    names.push("contains_answer", "token_f1", "exact_match");
  }
  return names;
}

export function parseKValues(text: string): { values: number[] | null; error: string | null } {
  const parts = text.split(/[\s,]+/).filter(Boolean);
  if (parts.length === 0) {
    return { values: null, error: "Enter at least one k, like 1, 5, 10." };
  }
  const values = parts.map(Number);
  if (values.some((k) => !Number.isInteger(k) || k < 1 || k > 100)) {
    return { values: null, error: "Each k must be a whole number from 1 to 100." };
  }
  if (new Set(values).size !== values.length) {
    return { values: null, error: "List each k once." };
  }
  if (values.length > 6) {
    return { values: null, error: "Use at most 6 values of k." };
  }
  return { values: [...values].sort((x, y) => x - y), error: null };
}

export function optionalNumber(text: string): number | null {
  const value = Number(text);
  return text.trim() === "" || Number.isNaN(value) ? null : value;
}

/** What the run form collects. `null` leaves an option to the server's configuration. */
export interface RunFormValues {
  mode: RetrievalModeValue | null;
  rerank: boolean | null;
  candidateK: number | null;
  filters: MetadataFilter | null;
  kValues: number[];
  answers: boolean;
  topK: number | null;
  budgetTokens: number | null;
  temperature: number | null;
  maxTokens: number | null;
}

export function toRunBody(form: RunFormValues): Record<string, unknown> {
  const optional: Record<string, unknown> = {
    mode: form.mode,
    rerank: form.rerank,
    candidate_k: form.candidateK,
    filters: form.filters,
  };
  if (form.answers) {
    Object.assign(optional, {
      top_k: form.topK,
      budget_tokens: form.budgetTokens,
      temperature: form.temperature,
      max_tokens: form.maxTokens,
    });
  }
  const body: Record<string, unknown> = { k_values: form.kValues, answers: form.answers };
  for (const [key, value] of Object.entries(optional)) {
    if (value !== null) {
      body[key] = value;
    }
  }
  return body;
}

export function paramSummary(params: EvalRunParams): string {
  const parts = [
    params.mode ?? "server mode",
    params.rerank === null ? "server rerank" : params.rerank ? "rerank" : "no rerank",
    `k ${params.k_values.join(", ")}`,
  ];
  if (params.candidate_k !== null) {
    parts.push(`${params.candidate_k} candidates`);
  }
  if (params.filters) {
    parts.push("filtered");
  }
  if (params.answers) {
    parts.push("answers");
  }
  return parts.join(" · ");
}

export function formatRelevant(relevant: Record<string, number>): string {
  return Object.entries(relevant)
    .map(([key, grade]) => (grade === 1 ? key : `${key} (grade ${grade})`))
    .join(", ");
}

const FIELD_LABELS: Record<string, string> = {
  collection_revision: "Collection revision",
  documents: "Documents",
  chunks: "Chunks",
  "embedding.provider": "Embedding provider",
  "embedding.model": "Embedding model",
  reranker: "Reranker",
  generation: "Generation model",
  "generation.provider": "Generation provider",
  "generation.model": "Generation model",
  rag_engine: "rag-engine version",
  mode: "Retrieval mode",
  rerank: "Rerank",
  candidate_k: "Candidates per retriever",
  filters: "Metadata filters",
  k_values: "Cut-offs (k)",
  answers: "Evaluate answers",
  top_k: "Chunks for the answer",
  budget_tokens: "Context budget (tokens)",
  temperature: "Temperature",
  max_tokens: "Answer token limit",
};

export function fieldLabel(field: string): string {
  if (field.startsWith("filters.")) {
    return `Filter ${field.slice("filters.".length)}`;
  }
  return FIELD_LABELS[field] ?? field;
}

export function formatField(value: unknown): string {
  if (value === null || value === undefined) {
    return "none";
  }
  return typeof value === "string" ? value : JSON.stringify(value);
}

/** An evaluation path that keeps the active collection (and any extra parameters) in the URL. */
export function evalLink(path: string, collection: string, extra: Record<string, string> = {}): string {
  return `${path}?${new URLSearchParams({ collection, ...extra }).toString()}`;
}

/** Runs are newest first; a run is marked when its collection revision differs from the next. */
export function revisionChanges(runs: EvalRun[]): Set<string> {
  const changed = new Set<string>();
  runs.forEach((run, i) => {
    const now = run.snapshot?.collection_revision;
    const before = runs[i + 1]?.snapshot?.collection_revision;
    if (now !== undefined && before !== undefined && now !== before) {
      changed.add(run.id);
    }
  });
  return changed;
}

/** The earlier run is the base, so a comparison reads as "what changed since". */
export function compareOrder(a: EvalRun, b: EvalRun): { base: EvalRun; candidate: EvalRun } {
  return a.created_at <= b.created_at ? { base: a, candidate: b } : { base: b, candidate: a };
}

export function isErrorResult(result: EvalResult): result is EvalResultError {
  return "error" in result;
}

/**
 * The Playground query matching a run's configuration. A retrieval run shows max(k) chunks;
 * the Playground has no "server default" mode, so a run on the server's mode opens as hybrid.
 */
export function playgroundParamsFor(
  question: string,
  collection: string,
  params: EvalRunParams,
): PlaygroundParams {
  return {
    kind: params.answers ? "answer" : "retrieval",
    question,
    collection,
    mode: params.mode ?? "hybrid",
    topK: params.answers ? params.top_k : maxK(params),
    rerank: params.rerank,
    candidateK: params.answers ? null : params.candidate_k,
    budgetTokens: params.answers ? params.budget_tokens : null,
    temperature: params.answers ? params.temperature : null,
    filters: params.filters,
  };
}

/** Runs that ended without covering the set as asked can be started again with their parameters. */
export function canRunAgain(status: EvalRunStatus): boolean {
  return status === "failed" || status === "cancelled" || status === "interrupted";
}
