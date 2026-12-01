import type { FilterValue, MetadataFilter, RetrievalModeValue } from "../api/types";

export type QueryKind = "retrieval" | "answer";

/** What the query bar collects. `null` leaves an option to the server's configuration. */
export interface PlaygroundParams {
  kind: QueryKind;
  question: string;
  collection: string;
  mode: RetrievalModeValue;
  topK: number | null;
  rerank: boolean | null;
  candidateK: number | null;
  budgetTokens: number | null;
  temperature: number | null;
  filters: MetadataFilter | null;
}

export function defaultParams(collection: string): PlaygroundParams {
  return {
    kind: "answer",
    question: "",
    collection,
    mode: "hybrid",
    topK: null,
    rerank: null,
    candidateK: null,
    budgetTokens: null,
    temperature: null,
    filters: null,
  };
}

function compact(body: Record<string, unknown>): Record<string, unknown> {
  return Object.fromEntries(Object.entries(body).filter(([, value]) => value !== null));
}

export function toRetrievalBody(p: PlaygroundParams): Record<string, unknown> {
  return compact({
    query: p.question,
    collection: p.collection,
    mode: p.mode,
    top_k: p.topK,
    rerank: p.rerank,
    candidate_k: p.candidateK,
    filters: p.filters,
  });
}

export function toQueryBody(p: PlaygroundParams, stream: boolean): Record<string, unknown> {
  return compact({
    question: p.question,
    collection: p.collection,
    mode: p.mode,
    top_k: p.topK,
    rerank: p.rerank,
    budget_tokens: p.budgetTokens,
    temperature: p.temperature,
    filters: p.filters,
    stream,
  });
}

function isFilterValue(key: string, value: unknown): string | null {
  if (["string", "number", "boolean"].includes(typeof value)) {
    return null;
  }
  if (Array.isArray(value)) {
    const strings = value.every((v) => typeof v === "string");
    const numbers = value.every((v) => typeof v === "number");
    return strings || numbers ? null : `Filter '${key}' must be a list of strings or a list of numbers.`;
  }
  return `Filter '${key}' must be a string, number, boolean or a list of one of those.`;
}

export function parseFilters(text: string): { filters: MetadataFilter | null; error: string | null } {
  if (!text.trim()) {
    return { filters: null, error: null };
  }
  let value: unknown;
  try {
    value = JSON.parse(text);
  } catch {
    return { filters: null, error: "Filters must be valid JSON." };
  }
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    return { filters: null, error: 'Filters must be a JSON object, like {"team": "net"}.' };
  }
  for (const [key, item] of Object.entries(value)) {
    const error = isFilterValue(key, item);
    if (error) {
      return { filters: null, error };
    }
  }
  return { filters: value as Record<string, FilterValue>, error: null };
}
