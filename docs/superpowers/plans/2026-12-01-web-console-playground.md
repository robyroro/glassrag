# Web Console Playground Implementation Plan (plan 3 of 3)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the Playground placeholder with the spec's three-pane screen: a query bar for retrieval and answer queries, a streamed answer whose `[n]` markers link to highlighted evidence, the per-stage trace, query history and keyboard shortcuts, with an end-to-end test that follows a citation to its passage.

**Architecture:** Request bodies are built by pure helpers (`lib/playgroundParams.ts`). `api/playground.ts` calls `POST /retrieval` or streams `POST /query` through the existing `readSse`. A pure reducer (`playground/state.ts`) holds the run's state and resolves what the Evidence pane shows; `playground/usePlayground.ts` owns the side effects (fetching, streaming, aborting). Presentational panes render that state. Everything reuses plan 1 and 2 pieces: `apiFetch`, `readSse`, `findExcerpt`, the shared notices, badges and formatting helpers.

**Tech Stack:** React 19, TanStack Query 5 (only for collections, through the shell), Vitest, Testing Library, axe-core, Playwright 1.65.

**Spec:** `docs/superpowers/specs/2026-12-01-web-console-design.md` (Screens 5, Data flow "Streaming answers" and "Citation highlighting", Visual system "Signature move" and "Keyboard", Error handling for 503, streams and Stop, Testing 3).

---

## Conventions for every task

- Work on a feature branch (`web-console-playground`), not on `main`. Commit plans and code on the branch.
- Run npm commands from `web/`. LF line endings. Commits use the configured git identity, a short imperative subject, no co-author or tool trailers.
- A task is done when `npm run lint && npm run typecheck && npm test` pass.
- Copy follows the spec's voice: sentence case, verb-first buttons, errors say what happened and what to do.
- Page tests mock the API with `mockApi`; the shell requests `GET /collections` on every page, so every page test mocks it.

## API facts this plan relies on

- `POST /api/v1/retrieval` body: `query`, `collection`, optional `top_k`, `mode` (`dense` | `sparse` | `hybrid`), `filters`, `rerank`, `candidate_k`. Returns `RetrievalResult` (`hits`, `trace`).
- `POST /api/v1/query` body: `question`, `collection`, optional `top_k`, `mode`, `filters`, `rerank`, `budget_tokens`, `temperature`, `max_tokens`, `stream`. With `stream: true` the response is `text/event-stream` with events `retrieval` (a `RetrievalResult`), `context` (an `AssembledContext`), `delta` (a JSON string), then `answer` (an `Answer`) or `error` (`{"code", "message"}`).
- Without a generation provider, `POST /query` answers 503 with code `configuration_error` before any stream starts.
- `Answer.status` is `answered` (at least one valid citation), `unsupported` (text without a valid citation) or `abstained` (with `abstain_reason`). `Citation.excerpt` is taken from the cited context item's `text` and may end in `…`.
- Filters are a flat object whose values are strings, numbers, booleans, or arrays of strings or numbers.

## File structure

| File | Responsibility |
|---|---|
| `web/src/api/types.ts` (modify) | retrieval, trace, context, citation and answer types |
| `web/src/lib/playgroundParams.ts` (create) | form parameters, defaults, request bodies, filter parsing |
| `web/src/lib/answerText.ts` (create) | split answer text into text and `[n]` markers |
| `web/src/lib/history.ts` (create) | last 20 queries in `localStorage` |
| `web/src/api/playground.ts` (create) | `runRetrieval`, `streamAnswer`, `StreamInterrupted` |
| `web/src/playground/state.ts` (create) | reducer, citation stepping, evidence resolution |
| `web/src/playground/usePlayground.ts` (create) | run, stop, select; abort handling |
| `web/src/playground/useShortcuts.ts` (create) | `/`, `[`, `]` outside text fields |
| `web/src/playground/QueryBar.tsx` (create) | the query form |
| `web/src/playground/AnswerPane.tsx` (create) | streamed answer with citation buttons, or the hit list |
| `web/src/playground/EvidencePane.tsx` (create) | selected chunk with highlight and position gutter |
| `web/src/playground/TracePane.tsx` (create) | stages, warnings, context use and dropped candidates |
| `web/src/playground/QueryHistory.tsx` (create) | recent queries for this collection |
| `web/src/playground/playground.css` (create) | pane layout and playground styles |
| `web/src/pages/PlaygroundPage.tsx` (replace) | wires everything |
| `web/src/test/fetch.ts` (modify) | record the request's `signal` |
| `web/src/test/sse.ts` (create) | SSE responses for tests |
| `web/src/test/fixtures.ts` (modify) | retrieval, context and answer payloads |
| `web/e2e/helpers.ts` (create), `web/e2e/console.spec.ts` (modify), `web/e2e/playground.spec.ts` (create) | end-to-end tests |
| `README.md`, `CHANGELOG.md` (modify) | docs |

---

### Task 1: Types and request parameters

**Files:**
- Modify: `web/src/api/types.ts`
- Create: `web/src/lib/playgroundParams.ts`, `web/src/lib/playgroundParams.test.ts`

- [ ] **Step 1: Extend the types**

Append to `web/src/api/types.ts`:

```ts
export type FilterValue = string | number | boolean | string[] | number[];
export type MetadataFilter = Record<string, FilterValue>;
export type RetrievalModeValue = "hybrid" | "dense" | "sparse";

export interface Candidate {
  chunk_id: string;
  score: number;
  rank: number;
}

export interface StageTrace {
  name: string;
  latency_ms: number;
  score_kind: string | null;
  candidates: Candidate[];
  detail: Record<string, unknown>;
}

export interface RetrievalTrace {
  original_query: string;
  processed_query: string;
  mode: RetrievalModeValue;
  stages: StageTrace[];
  total_latency_ms: number;
  warnings: string[];
}

export interface RetrievedChunk {
  chunk: DocumentChunk;
  rank: number;
  score: number;
  score_kind: string;
  stage_scores: Record<string, number>;
}

export interface RetrievalResult {
  query: string;
  collection: string;
  hits: RetrievedChunk[];
  trace: RetrievalTrace;
}

export interface ContextItem {
  marker: number;
  chunk: DocumentChunk;
  text: string;
  token_count: number;
  truncated: boolean;
  retrieval_rank: number;
  retrieval_score: number;
  score_kind: string;
}

export type DropReason = "below_min_score" | "duplicate" | "document_cap" | "budget";

export interface DroppedCandidate {
  chunk_id: string;
  retrieval_rank: number;
  reason: DropReason;
}

export interface AssembledContext {
  items: ContextItem[];
  token_count: number;
  budget_tokens: number;
  dropped: DroppedCandidate[];
}

export interface Citation {
  marker: number;
  document_id: string;
  document_title: string;
  chunk_id: string;
  source_uri: string | null;
  location: SourceLocation;
  excerpt: string;
  retrieval_rank: number;
  retrieval_score: number;
  score_kind: string;
  lexical_support: number | null;
}

export interface GenerationResult {
  text: string;
  provider: string;
  model: string;
  usage: { prompt_tokens: number | null; completion_tokens: number | null };
  finish_reason: string | null;
  latency_ms: number;
}

export type AnswerStatus = "answered" | "unsupported" | "abstained";

export interface Answer {
  query: string;
  collection: string;
  status: AnswerStatus;
  text: string;
  citations: Citation[];
  invalid_citation_markers: number[];
  abstain_reason: string | null;
  retrieval: RetrievalResult;
  context: AssembledContext;
  generation: GenerationResult | null;
}
```

- [ ] **Step 2: Write the failing tests**

`web/src/lib/playgroundParams.test.ts`:

```ts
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
```

Run: `npm test -- src/lib/playgroundParams.test.ts`
Expected: FAIL, cannot resolve `./playgroundParams`.

- [ ] **Step 3: Implement `web/src/lib/playgroundParams.ts`**

```ts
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
```

- [ ] **Step 4: Run and commit**

Run: `npm run lint && npm run typecheck && npm test`
Expected: all pass (params: 9 tests).

```bash
git add web/src
git commit -m "Add the playground's API types and request parameters"
```

---

### Task 2: Answer markers and query history

**Files:**
- Create: `web/src/lib/answerText.ts`, `web/src/lib/answerText.test.ts`, `web/src/lib/history.ts`, `web/src/lib/history.test.ts`

- [ ] **Step 1: Write the failing tests**

`web/src/lib/answerText.test.ts`:

```ts
// @vitest-environment node
import { expect, test } from "vitest";
import { splitAnswer } from "./answerText";

test("splits text around citation markers", () => {
  expect(splitAnswer("Reset by the peer [1]. Or a timeout [2][3].")).toEqual([
    { kind: "text", text: "Reset by the peer " },
    { kind: "cite", marker: 1 },
    { kind: "text", text: ". Or a timeout " },
    { kind: "cite", marker: 2 },
    { kind: "cite", marker: 3 },
    { kind: "text", text: "." },
  ]);
});

test("text without markers is one segment, and an unfinished marker stays text", () => {
  expect(splitAnswer("No sources")).toEqual([{ kind: "text", text: "No sources" }]);
  expect(splitAnswer("Streaming [1")).toEqual([{ kind: "text", text: "Streaming [1" }]);
  expect(splitAnswer("")).toEqual([]);
});
```

`web/src/lib/history.test.ts`:

```ts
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
```

Run: `npm test -- src/lib/answerText.test.ts src/lib/history.test.ts`
Expected: FAIL, cannot resolve the modules.

- [ ] **Step 2: Implement `web/src/lib/answerText.ts`**

```ts
/** Split an answer into plain text and `[n]` citation markers. */

export type AnswerSegment = { kind: "text"; text: string } | { kind: "cite"; marker: number };

const MARKER = /\[(\d+)\]/g;

export function splitAnswer(text: string): AnswerSegment[] {
  const segments: AnswerSegment[] = [];
  let last = 0;
  for (const match of text.matchAll(MARKER)) {
    const index = match.index ?? 0;
    if (index > last) {
      segments.push({ kind: "text", text: text.slice(last, index) });
    }
    segments.push({ kind: "cite", marker: Number(match[1]) });
    last = index + match[0].length;
  }
  if (last < text.length) {
    segments.push({ kind: "text", text: text.slice(last) });
  }
  return segments;
}
```

- [ ] **Step 3: Implement `web/src/lib/history.ts`**

```ts
import type { PlaygroundParams } from "./playgroundParams";

/** The last queries run in the Playground: parameters only, never answers or the API key. */

export interface HistoryEntry {
  params: PlaygroundParams;
  at: string;
}

const STORAGE_KEY = "rag-engine.query-history";
export const HISTORY_LIMIT = 20;

export function readHistory(): HistoryEntry[] {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? "[]");
    return Array.isArray(value) ? (value as HistoryEntry[]) : [];
  } catch {
    return [];
  }
}

export function addToHistory(params: PlaygroundParams, now: Date = new Date()): HistoryEntry[] {
  const key = JSON.stringify(params);
  const entries = [
    { params, at: now.toISOString() },
    ...readHistory().filter((entry) => JSON.stringify(entry.params) !== key),
  ].slice(0, HISTORY_LIMIT);
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(entries));
  } catch {
    // Storage full or unavailable: history is a convenience, not a requirement.
  }
  return entries;
}

export function clearHistory(): void {
  localStorage.removeItem(STORAGE_KEY);
}
```

- [ ] **Step 4: Run and commit**

Run: `npm run lint && npm run typecheck && npm test`
Expected: all pass (answerText: 2, history: 3).

```bash
git add web/src
git commit -m "Split answers into citation markers and keep a query history"
```

---

### Task 3: Retrieval and streaming calls

**Files:**
- Modify: `web/src/test/fetch.ts`, `web/src/test/fixtures.ts`
- Create: `web/src/test/sse.ts`, `web/src/api/playground.ts`, `web/src/api/playground.test.ts`

- [ ] **Step 1: Record the request signal in the fetch mock**

In `web/src/test/fetch.ts`, add `signal: AbortSignal | null | undefined;` to `RecordedRequest`, and `signal: init.signal,` to the object built in `mockFetch`.

- [ ] **Step 2: Add an SSE test helper `web/src/test/sse.ts`**

```ts
/** A text/event-stream response. With `hold`, the stream stays open until `signal` aborts. */
export function sseResponse(
  events: Array<[event: string, data: unknown]>,
  options: { hold?: boolean; signal?: AbortSignal | null } = {},
): Response {
  const encoder = new TextEncoder();
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const [event, data] of events) {
        controller.enqueue(encoder.encode(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`));
      }
      if (options.hold) {
        options.signal?.addEventListener("abort", () =>
          controller.error(new DOMException("The operation was aborted.", "AbortError")),
        );
      } else {
        controller.close();
      }
    },
  });
  return new Response(body, { status: 200, headers: { "Content-Type": "text/event-stream" } });
}
```

- [ ] **Step 3: Add playground fixtures**

Append to `web/src/test/fixtures.ts` (and add `Answer`, `AssembledContext`, `Citation`, `DocumentChunk`, `RetrievalResult` to its type import):

```ts
const [CHUNK_RESET, CHUNK_TIMEOUT] = ERRORS_CHUNKS as [DocumentChunk, DocumentChunk];
export const QUESTION = "What does ECONNRESET mean?";

export const RETRIEVAL: RetrievalResult = {
  query: QUESTION,
  collection: "handbook",
  hits: [
    { chunk: CHUNK_RESET, rank: 1, score: 0.9123, score_kind: "rrf", stage_scores: { sparse: 4.2, dense: 0.83 } },
    { chunk: CHUNK_TIMEOUT, rank: 2, score: 0.4211, score_kind: "rrf", stage_scores: { sparse: 1.1 } },
  ],
  trace: {
    original_query: QUESTION,
    processed_query: "what does econnreset mean",
    mode: "hybrid",
    stages: [
      { name: "sparse", latency_ms: 4.1, score_kind: "bm25", candidates: [
        { chunk_id: "chunk-0", score: 4.2, rank: 1 },
        { chunk_id: "chunk-1", score: 1.1, rank: 2 },
      ], detail: {} },
      { name: "dense", latency_ms: 18.3, score_kind: "cosine", candidates: [
        { chunk_id: "chunk-0", score: 0.83, rank: 1 },
      ], detail: {} },
      { name: "fusion", latency_ms: 0.4, score_kind: "rrf", candidates: [
        { chunk_id: "chunk-0", score: 0.9123, rank: 1 },
        { chunk_id: "chunk-1", score: 0.4211, rank: 2 },
      ], detail: {} },
    ],
    total_latency_ms: 23.4,
    warnings: ["reranker unavailable; kept the fused order"],
  },
};

export const CONTEXT: AssembledContext = {
  items: [CHUNK_RESET, CHUNK_TIMEOUT].map((chunk, i) => ({
    marker: i + 1,
    chunk,
    text: chunk.text,
    token_count: 12,
    truncated: false,
    retrieval_rank: i + 1,
    retrieval_score: i === 0 ? 0.9123 : 0.4211,
    score_kind: "rrf",
  })),
  token_count: 24,
  budget_tokens: 2000,
  dropped: [{ chunk_id: "chunk-9-duplicate", retrieval_rank: 3, reason: "duplicate" }],
};

function citation(marker: number, chunk: DocumentChunk, excerpt: string, support: number): Citation {
  return {
    marker,
    document_id: chunk.metadata.document_id,
    document_title: chunk.metadata.document_title,
    chunk_id: chunk.id,
    source_uri: chunk.metadata.source_uri,
    location: chunk.metadata.location,
    excerpt,
    retrieval_rank: marker,
    retrieval_score: marker === 1 ? 0.9123 : 0.4211,
    score_kind: "rrf",
    lexical_support: support,
  };
}

export const ANSWER: Answer = {
  query: QUESTION,
  collection: "handbook",
  status: "answered",
  text: "The peer reset the connection [1]. It can also time out [2].",
  citations: [
    citation(1, CHUNK_RESET, "the peer reset the TCP connection.", 0.88),
    citation(2, CHUNK_TIMEOUT, "ETIMEDOUT means the peer did not answer in time.", 0.31),
  ],
  invalid_citation_markers: [],
  abstain_reason: null,
  retrieval: RETRIEVAL,
  context: CONTEXT,
  generation: {
    text: "The peer reset the connection [1]. It can also time out [2].",
    provider: "fake",
    model: "fake-model",
    usage: { prompt_tokens: 10, completion_tokens: 5 },
    finish_reason: "stop",
    latency_ms: 120,
  },
};

/** The event sequence of a successful streamed answer. */
export const STREAM: Array<[string, unknown]> = [
  ["retrieval", RETRIEVAL],
  ["context", CONTEXT],
  ["delta", "The peer reset the connection [1]. "],
  ["delta", "It can also time out [2]."],
  ["answer", ANSWER],
];
```

Format the file with the project's style after pasting (the literal objects above are compressed for the plan); `npm run lint` must pass.

- [ ] **Step 4: Write the failing tests**

`web/src/api/playground.test.ts`:

```ts
// @vitest-environment node
import { describe, expect, test, vi } from "vitest";
import { defaultParams } from "../lib/playgroundParams";
import { jsonResponse, mockFetch } from "../test/fetch";
import { ANSWER, CONTEXT, QUESTION, RETRIEVAL, STREAM } from "../test/fixtures";
import { sseResponse } from "../test/sse";
import { ApiError } from "./errors";
import { runRetrieval, streamAnswer, StreamInterrupted } from "./playground";

const params = { ...defaultParams("handbook"), question: QUESTION };

function handlers() {
  return { onRetrieval: vi.fn(), onContext: vi.fn(), onDelta: vi.fn(), onAnswer: vi.fn() };
}

describe("runRetrieval", () => {
  test("posts the retrieval body and returns the result", async () => {
    const { requests } = mockFetch(() => jsonResponse(RETRIEVAL));
    await expect(runRetrieval({ ...params, kind: "retrieval" })).resolves.toEqual(RETRIEVAL);
    expect(requests[0]?.url).toBe("/api/v1/retrieval");
    expect(requests[0]?.method).toBe("POST");
    expect(JSON.parse(String(requests[0]?.body))).toEqual({
      query: QUESTION,
      collection: "handbook",
      mode: "hybrid",
    });
  });
});

describe("streamAnswer", () => {
  test("delivers retrieval, context, deltas and the answer in order", async () => {
    const { requests } = mockFetch(() => sseResponse(STREAM));
    const h = handlers();
    await streamAnswer(params, h);
    expect(JSON.parse(String(requests[0]?.body))).toMatchObject({ question: QUESTION, stream: true });
    expect(requests[0]?.headers.get("Accept")).toBe("text/event-stream");
    expect(h.onRetrieval).toHaveBeenCalledWith(RETRIEVAL);
    expect(h.onContext).toHaveBeenCalledWith(CONTEXT);
    expect(h.onDelta.mock.calls).toEqual([
      ["The peer reset the connection [1]. "],
      ["It can also time out [2]."],
    ]);
    expect(h.onAnswer).toHaveBeenCalledWith(ANSWER);
  });

  test("an error event interrupts the stream with the server's error", async () => {
    mockFetch(() =>
      sseResponse([
        ["retrieval", RETRIEVAL],
        ["delta", "The peer"],
        ["error", { code: "generation_error", message: "the model stopped responding" }],
      ]),
    );
    const h = handlers();
    const error = await streamAnswer(params, h).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(StreamInterrupted);
    expect((error as StreamInterrupted).apiError).toMatchObject({
      code: "generation_error",
      message: "the model stopped responding",
    });
    expect(h.onDelta).toHaveBeenCalledWith("The peer");
    expect(h.onAnswer).not.toHaveBeenCalled();
  });

  test("a stream that ends without an answer is interrupted", async () => {
    mockFetch(() => sseResponse([["delta", "partial"]]));
    const error = await streamAnswer(params, handlers()).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(StreamInterrupted);
    expect((error as StreamInterrupted).apiError).toBeNull();
  });

  test("a 503 before the stream is an ApiError", async () => {
    mockFetch(() =>
      jsonResponse(
        {
          error: {
            code: "configuration_error",
            message: "no generation provider is configured",
            request_id: "r1",
          },
        },
        503,
      ),
    );
    const error = await streamAnswer(params, handlers()).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).code).toBe("configuration_error");
  });

  test("aborting rejects with an AbortError", async () => {
    const controller = new AbortController();
    mockFetch((request) =>
      sseResponse([["delta", "The peer"]], { hold: true, signal: request.signal }),
    );
    const h = handlers();
    const running = streamAnswer(params, h, controller.signal);
    await vi.waitFor(() => expect(h.onDelta).toHaveBeenCalled());
    controller.abort();
    const error = await running.catch((e: unknown) => e);
    expect((error as DOMException).name).toBe("AbortError");
  });
});
```

Run: `npm test -- src/api/playground.test.ts`
Expected: FAIL, cannot resolve `./playground`.

- [ ] **Step 5: Implement `web/src/api/playground.ts`**

```ts
import { toQueryBody, toRetrievalBody, type PlaygroundParams } from "../lib/playgroundParams";
import { apiFetch, apiJson } from "./client";
import { ApiError } from "./errors";
import { readSse } from "./sse";
import type { Answer, AssembledContext, RetrievalResult } from "./types";

export function runRetrieval(params: PlaygroundParams, signal?: AbortSignal): Promise<RetrievalResult> {
  return apiJson<RetrievalResult>("/retrieval", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(toRetrievalBody(params)),
    signal,
  });
}

export interface StreamHandlers {
  onRetrieval: (result: RetrievalResult) => void;
  onContext: (context: AssembledContext) => void;
  onDelta: (text: string) => void;
  onAnswer: (answer: Answer) => void;
}

/** The stream stopped before an answer: an `error` event (with its error) or an early end (null). */
export class StreamInterrupted extends Error {
  readonly apiError: ApiError | null;

  constructor(apiError: ApiError | null) {
    super(apiError?.message ?? "The answer stream ended before the answer arrived.");
    this.name = "StreamInterrupted";
    this.apiError = apiError;
  }
}

export async function streamAnswer(
  params: PlaygroundParams,
  handlers: StreamHandlers,
  signal?: AbortSignal,
): Promise<void> {
  const response = await apiFetch("/query", {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
    body: JSON.stringify(toQueryBody(params, true)),
    signal,
  });
  const requestId = response.headers.get("X-Request-ID");
  if (!response.body) {
    throw new StreamInterrupted(null);
  }
  let answered = false;
  let failure: ApiError | null = null;
  await readSse(response.body, (event) => {
    const data: unknown = JSON.parse(event.data);
    switch (event.event) {
      case "retrieval":
        handlers.onRetrieval(data as RetrievalResult);
        break;
      case "context":
        handlers.onContext(data as AssembledContext);
        break;
      case "delta":
        handlers.onDelta(data as string);
        break;
      case "answer":
        answered = true;
        handlers.onAnswer(data as Answer);
        break;
      case "error": {
        const { code, message } = data as { code: string; message: string };
        failure = new ApiError({ status: response.status, code, message, requestId });
        break;
      }
    }
  });
  if (failure || !answered) {
    throw new StreamInterrupted(failure);
  }
}
```

- [ ] **Step 6: Run and commit**

Run: `npm run lint && npm run typecheck && npm test`
Expected: all pass (playground API: 6 tests).

```bash
git add web/src
git commit -m "Add the playground's retrieval and streaming calls"
```

---

### Task 4: Playground state

**Files:**
- Create: `web/src/playground/state.ts`, `web/src/playground/state.test.ts`

- [ ] **Step 1: Write the failing tests**

`web/src/playground/state.test.ts`:

```ts
// @vitest-environment node
import { describe, expect, test } from "vitest";
import { ApiError } from "../api/errors";
import { ANSWER, CONTEXT, RETRIEVAL } from "../test/fixtures";
import {
  initialState,
  playgroundReducer as reduce,
  resolveEvidence,
  stepCitation,
  type PlaygroundState,
} from "./state";

const failure = new ApiError({ status: 200, code: "generation_error", message: "stopped", requestId: "r" });

function answered(): PlaygroundState {
  let s = reduce(initialState, { type: "start", kind: "answer" });
  s = reduce(s, { type: "retrieval", result: RETRIEVAL });
  s = reduce(s, { type: "context", context: CONTEXT });
  s = reduce(s, { type: "delta", text: "The peer " });
  return reduce(s, { type: "answer", answer: ANSWER });
}

describe("playgroundReducer", () => {
  test("a retrieval run finishes on its result and selects the first hit", () => {
    let s = reduce(initialState, { type: "start", kind: "retrieval" });
    expect(s.status).toBe("running");
    s = reduce(s, { type: "retrieval", result: RETRIEVAL });
    expect(s.status).toBe("done");
    expect(s.selected).toEqual({ type: "hit", rank: 1 });
  });

  test("an answer run streams text, then takes the final answer and selects its first citation", () => {
    let s = reduce(initialState, { type: "start", kind: "answer" });
    s = reduce(s, { type: "retrieval", result: RETRIEVAL });
    expect(s.status).toBe("running");
    s = reduce(s, { type: "delta", text: "The peer " });
    s = reduce(s, { type: "delta", text: "reset" });
    expect(s.text).toBe("The peer reset");
    s = reduce(s, { type: "answer", answer: ANSWER });
    expect(s.status).toBe("done");
    expect(s.text).toBe(ANSWER.text);
    expect(s.selected).toEqual({ type: "citation", marker: 1 });
  });

  test("an interruption keeps the text received so far", () => {
    let s = reduce(initialState, { type: "start", kind: "answer" });
    s = reduce(s, { type: "delta", text: "The peer" });
    s = reduce(s, { type: "interrupted", error: failure });
    expect(s).toMatchObject({ status: "incomplete", text: "The peer", error: failure });
  });

  test("a failure before any data is an error; stop only affects a running query", () => {
    const failed = reduce(reduce(initialState, { type: "start", kind: "answer" }), {
      type: "failed",
      error: failure,
    });
    expect(failed.status).toBe("error");
    expect(reduce(failed, { type: "stopped" }).status).toBe("error");
    const running = reduce(initialState, { type: "start", kind: "answer" });
    expect(reduce(running, { type: "stopped" }).status).toBe("stopped");
  });

  test("starting again clears the previous run", () => {
    const s = reduce(answered(), { type: "start", kind: "retrieval" });
    expect(s).toEqual({ ...initialState, status: "running", kind: "retrieval" });
  });
});

describe("stepCitation", () => {
  test("moves through citations and wraps around", () => {
    const s = answered();
    expect(stepCitation(s, 1)).toEqual({ type: "citation", marker: 2 });
    expect(stepCitation({ ...s, selected: { type: "citation", marker: 2 } }, 1)).toEqual({
      type: "citation",
      marker: 1,
    });
    expect(stepCitation(s, -1)).toEqual({ type: "citation", marker: 2 });
    expect(stepCitation(initialState, 1)).toBeNull();
  });
});

describe("resolveEvidence", () => {
  test("a citation shows its context text, excerpt and lexical support", () => {
    const evidence = resolveEvidence(answered());
    expect(evidence).toMatchObject({
      marker: 1,
      title: "Errors",
      text: "ECONNRESET means the peer reset the TCP connection.",
      excerpt: "the peer reset the TCP connection.",
      lexicalSupport: 0.88,
      rank: 1,
    });
  });

  test("a hit shows the chunk without an excerpt; a preview marker wins over the selection", () => {
    let s = reduce(initialState, { type: "start", kind: "retrieval" });
    s = reduce(s, { type: "retrieval", result: RETRIEVAL });
    s = reduce(s, { type: "select", selection: { type: "hit", rank: 2 } });
    expect(resolveEvidence(s)).toMatchObject({ rank: 2, excerpt: null, marker: null });
    expect(resolveEvidence(answered(), 2)).toMatchObject({ marker: 2, lexicalSupport: 0.31 });
    expect(resolveEvidence(initialState)).toBeNull();
  });
});
```

Run: `npm test -- src/playground/state.test.ts`
Expected: FAIL, cannot resolve `./state`.

- [ ] **Step 2: Implement `web/src/playground/state.ts`**

```ts
import type { ApiError } from "../api/errors";
import type { Answer, AssembledContext, RetrievalResult, SourceLocation } from "../api/types";
import type { QueryKind } from "../lib/playgroundParams";

export type RunStatus = "idle" | "running" | "done" | "stopped" | "incomplete" | "error";
export type Selection = { type: "hit"; rank: number } | { type: "citation"; marker: number };

export interface PlaygroundState {
  status: RunStatus;
  kind: QueryKind | null;
  retrieval: RetrievalResult | null;
  context: AssembledContext | null;
  text: string;
  answer: Answer | null;
  error: ApiError | null;
  selected: Selection | null;
}

export type PlaygroundAction =
  | { type: "start"; kind: QueryKind }
  | { type: "retrieval"; result: RetrievalResult }
  | { type: "context"; context: AssembledContext }
  | { type: "delta"; text: string }
  | { type: "answer"; answer: Answer }
  | { type: "failed"; error: ApiError }
  | { type: "interrupted"; error: ApiError | null }
  | { type: "stopped" }
  | { type: "select"; selection: Selection };

export const initialState: PlaygroundState = {
  status: "idle",
  kind: null,
  retrieval: null,
  context: null,
  text: "",
  answer: null,
  error: null,
  selected: null,
};

export function playgroundReducer(state: PlaygroundState, action: PlaygroundAction): PlaygroundState {
  switch (action.type) {
    case "start":
      return { ...initialState, status: "running", kind: action.kind };
    case "retrieval": {
      if (state.kind !== "retrieval") {
        return { ...state, retrieval: action.result };
      }
      const first = action.result.hits[0];
      return {
        ...state,
        status: "done",
        retrieval: action.result,
        selected: first ? { type: "hit", rank: first.rank } : null,
      };
    }
    case "context":
      return { ...state, context: action.context };
    case "delta":
      return { ...state, text: state.text + action.text };
    case "answer": {
      const first = action.answer.citations[0];
      return {
        ...state,
        status: "done",
        answer: action.answer,
        text: action.answer.text,
        retrieval: action.answer.retrieval,
        context: action.answer.context,
        selected: first ? { type: "citation", marker: first.marker } : null,
      };
    }
    case "failed":
      return { ...state, status: "error", error: action.error };
    case "interrupted":
      return { ...state, status: "incomplete", error: action.error };
    case "stopped":
      return state.status === "running" ? { ...state, status: "stopped" } : state;
    case "select":
      return { ...state, selected: action.selection };
  }
}

/** The next or previous citation, wrapping around; null when the answer has none. */
export function stepCitation(state: PlaygroundState, direction: 1 | -1): Selection | null {
  const markers = state.answer?.citations.map((c) => c.marker) ?? [];
  if (markers.length === 0) {
    return null;
  }
  const current = state.selected?.type === "citation" ? markers.indexOf(state.selected.marker) : -1;
  const index =
    current === -1
      ? direction === 1
        ? 0
        : markers.length - 1
      : (current + direction + markers.length) % markers.length;
  const marker = markers[index];
  return marker === undefined ? null : { type: "citation", marker };
}

export interface Evidence {
  marker: number | null;
  title: string;
  text: string;
  excerpt: string | null;
  location: SourceLocation;
  rank: number;
  score: number;
  scoreKind: string;
  lexicalSupport: number | null;
}

/** What the Evidence pane shows: the previewed marker, else the selection. */
export function resolveEvidence(state: PlaygroundState, previewMarker: number | null = null): Evidence | null {
  const selection: Selection | null =
    previewMarker !== null ? { type: "citation", marker: previewMarker } : state.selected;
  if (!selection) {
    return null;
  }
  if (selection.type === "citation") {
    const citation = state.answer?.citations.find((c) => c.marker === selection.marker);
    if (!citation) {
      return null;
    }
    const item = state.answer?.context.items.find((i) => i.chunk.id === citation.chunk_id);
    return {
      marker: citation.marker,
      title: citation.document_title,
      text: item?.text ?? citation.excerpt,
      excerpt: citation.excerpt,
      location: citation.location,
      rank: citation.retrieval_rank,
      score: citation.retrieval_score,
      scoreKind: citation.score_kind,
      lexicalSupport: citation.lexical_support,
    };
  }
  const hit = state.retrieval?.hits.find((h) => h.rank === selection.rank);
  if (!hit) {
    return null;
  }
  return {
    marker: null,
    title: hit.chunk.metadata.document_title,
    text: hit.chunk.text,
    excerpt: null,
    location: hit.chunk.metadata.location,
    rank: hit.rank,
    score: hit.score,
    scoreKind: hit.score_kind,
    lexicalSupport: null,
  };
}
```

- [ ] **Step 3: Run and commit**

Run: `npm run lint && npm run typecheck && npm test`
Expected: all pass (state: 8 tests).

```bash
git add web/src
git commit -m "Add the playground's run state and evidence resolution"
```

---

### Task 5: The run hook and keyboard shortcuts

**Files:**
- Create: `web/src/playground/usePlayground.ts`, `web/src/playground/useShortcuts.ts`

Both hooks are exercised through the page tests in Task 8.

- [ ] **Step 1: Create `web/src/playground/usePlayground.ts`**

```ts
import { useCallback, useEffect, useReducer, useRef } from "react";
import { ApiError } from "../api/errors";
import { runRetrieval, streamAnswer, StreamInterrupted } from "../api/playground";
import type { PlaygroundParams } from "../lib/playgroundParams";
import { initialState, playgroundReducer, type PlaygroundAction, type Selection } from "./state";

function asApiError(error: unknown): ApiError {
  return error instanceof ApiError
    ? error
    : new ApiError({ status: 0, code: "network_error", message: "Can't reach the server.", requestId: null });
}

function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}

/** Runs one query at a time. A new run aborts the previous one; Stop aborts the current one. */
export function usePlayground() {
  const [state, dispatch] = useReducer(playgroundReducer, initialState);
  const current = useRef<AbortController | null>(null);

  const run = useCallback(async (params: PlaygroundParams) => {
    current.current?.abort();
    const controller = new AbortController();
    current.current = controller;
    // Only the latest run may change state; an aborted earlier run settles silently.
    const send = (action: PlaygroundAction) => {
      if (current.current === controller) {
        dispatch(action);
      }
    };
    send({ type: "start", kind: params.kind });
    let received = false;
    try {
      if (params.kind === "retrieval") {
        send({ type: "retrieval", result: await runRetrieval(params, controller.signal) });
      } else {
        await streamAnswer(
          params,
          {
            onRetrieval: (result) => {
              received = true;
              send({ type: "retrieval", result });
            },
            onContext: (context) => send({ type: "context", context }),
            onDelta: (text) => send({ type: "delta", text }),
            onAnswer: (answer) => send({ type: "answer", answer }),
          },
          controller.signal,
        );
      }
    } catch (error) {
      if (controller.signal.aborted || isAbort(error)) {
        send({ type: "stopped" });
      } else if (error instanceof StreamInterrupted) {
        send({ type: "interrupted", error: error.apiError });
      } else if (received) {
        send({ type: "interrupted", error: asApiError(error) });
      } else {
        send({ type: "failed", error: asApiError(error) });
      }
    } finally {
      if (current.current === controller) {
        current.current = null;
      }
    }
  }, []);

  const stop = useCallback(() => current.current?.abort(), []);
  const select = useCallback((selection: Selection) => dispatch({ type: "select", selection }), []);

  useEffect(() => () => current.current?.abort(), []);

  return { state, run, stop, select };
}
```

Note: in the `stopped` branch `send` still dispatches, because `current.current` is cleared only in `finally`.

- [ ] **Step 2: Create `web/src/playground/useShortcuts.ts`**

```ts
import { useEffect, useRef } from "react";

export interface Shortcuts {
  focusQuestion: () => void;
  previous: () => void;
  next: () => void;
}

function isTyping(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) {
    return false;
  }
  return target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName);
}

/** `/` focuses the question, `[` and `]` move between citations; ignored while typing. */
export function useShortcuts(handlers: Shortcuts): void {
  const latest = useRef(handlers);
  useEffect(() => {
    latest.current = handlers;
  });
  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (event.defaultPrevented || event.ctrlKey || event.metaKey || event.altKey || isTyping(event.target)) {
        return;
      }
      if (event.key === "/") {
        event.preventDefault();
        latest.current.focusQuestion();
      } else if (event.key === "[") {
        latest.current.previous();
      } else if (event.key === "]") {
        latest.current.next();
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);
}
```

- [ ] **Step 3: Type check and commit**

Run: `npm run lint && npm run typecheck`
Expected: no errors.

```bash
git add web/src
git commit -m "Add the playground's run hook and keyboard shortcuts"
```

---

### Task 6: Answer, Evidence and Trace panes

**Files:**
- Create: `web/src/playground/AnswerPane.tsx`, `web/src/playground/EvidencePane.tsx`, `web/src/playground/TracePane.tsx`, `web/src/playground/playground.css`, `web/src/playground/panes.test.tsx`

- [ ] **Step 1: Write the failing tests**

`web/src/playground/panes.test.tsx`:

```tsx
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, test, vi } from "vitest";
import { ANSWER, CONTEXT, RETRIEVAL } from "../test/fixtures";
import { AnswerPane } from "./AnswerPane";
import { EvidencePane } from "./EvidencePane";
import { initialState, resolveEvidence, type PlaygroundState } from "./state";
import { TracePane } from "./TracePane";

const done: PlaygroundState = {
  ...initialState,
  status: "done",
  kind: "answer",
  retrieval: RETRIEVAL,
  context: CONTEXT,
  text: ANSWER.text,
  answer: ANSWER,
  selected: { type: "citation", marker: 1 },
};

describe("AnswerPane", () => {
  test("renders citation markers as buttons and reports the status", async () => {
    const onSelect = vi.fn();
    render(<AnswerPane state={done} onSelect={onSelect} onPreview={() => {}} />);
    const pane = screen.getByRole("region", { name: "Answer" });
    expect(pane).toHaveTextContent("The peer reset the connection");
    expect(within(pane).getByText("Answered")).toBeInTheDocument();
    expect(within(pane).getByRole("button", { name: "Citation 1" })).toHaveAttribute("aria-pressed", "true");
    await userEvent.click(within(pane).getByRole("button", { name: "Citation 2" }));
    expect(onSelect).toHaveBeenCalledWith({ type: "citation", marker: 2 });
  });

  test("marks unsupported and abstained answers, and incomplete streams", () => {
    const { rerender } = render(
      <AnswerPane
        state={{ ...done, answer: { ...ANSWER, status: "unsupported", citations: [] } }}
        onSelect={() => {}}
        onPreview={() => {}}
      />,
    );
    expect(screen.getByText("Unsupported: no valid citations, treat it as unverified")).toBeInTheDocument();
    rerender(
      <AnswerPane
        state={{ ...done, answer: { ...ANSWER, status: "abstained", text: "", citations: [], abstain_reason: "no evidence above the minimum score" } }}
        onSelect={() => {}}
        onPreview={() => {}}
      />,
    );
    expect(screen.getByText("Abstained")).toBeInTheDocument();
    expect(screen.getByText("no evidence above the minimum score")).toBeInTheDocument();
    rerender(
      <AnswerPane
        state={{ ...initialState, kind: "answer", status: "incomplete", text: "The peer" }}
        onSelect={() => {}}
        onPreview={() => {}}
      />,
    );
    expect(screen.getByText("Incomplete")).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Answer" })).toHaveTextContent("The peer");
  });

  test("in retrieval mode lists the hits", async () => {
    const onSelect = vi.fn();
    render(
      <AnswerPane
        state={{ ...initialState, status: "done", kind: "retrieval", retrieval: RETRIEVAL, selected: { type: "hit", rank: 1 } }}
        onSelect={onSelect}
        onPreview={() => {}}
      />,
    );
    const list = screen.getByRole("list", { name: "Retrieved chunks" });
    const buttons = within(list).getAllByRole("button");
    expect(buttons[0]).toHaveTextContent("#1");
    expect(buttons[0]).toHaveTextContent("0.912 rrf");
    await userEvent.click(buttons[1] as HTMLElement);
    expect(onSelect).toHaveBeenCalledWith({ type: "hit", rank: 2 });
  });
});

describe("EvidencePane", () => {
  test("highlights the excerpt and shows provenance and support", () => {
    render(<EvidencePane evidence={resolveEvidence(done)} />);
    const pane = screen.getByRole("region", { name: "Evidence" });
    expect(pane.querySelector("mark")).toHaveTextContent("the peer reset the TCP connection.");
    expect(pane).toHaveTextContent("Evidence 1 · Errors");
    expect(pane).toHaveTextContent("Errors › Connection");
    expect(pane).toHaveTextContent("Lexical support 0.88");
  });

  test("flags low lexical support and a missing excerpt", () => {
    const evidence = resolveEvidence(done, 2);
    render(<EvidencePane evidence={evidence ? { ...evidence, excerpt: "not in this chunk" } : null} />);
    expect(screen.getByText("Low: the passage may not support the statement.")).toBeInTheDocument();
    expect(screen.getByText(/wasn't found in this chunk's text/)).toBeInTheDocument();
  });

  test("invites a selection when nothing is selected", () => {
    render(<EvidencePane evidence={null} />);
    expect(screen.getByText("Select a citation or a retrieved chunk to see its text here.")).toBeInTheDocument();
  });
});

describe("TracePane", () => {
  test("shows stages, warnings, context use and dropped candidates", () => {
    render(<TracePane state={done} />);
    const pane = screen.getByRole("region", { name: "Trace" });
    const stages = within(pane).getByRole("table", { name: "Retrieval stages" });
    expect(within(stages).getByRole("row", { name: /dense/ })).toHaveTextContent("18 ms");
    expect(within(stages).getByRole("row", { name: /sparse/ })).toHaveTextContent("bm25");
    expect(pane).toHaveTextContent("23 ms");
    expect(pane).toHaveTextContent("reranker unavailable; kept the fused order");
    expect(pane).toHaveTextContent("24 of 2,000 tokens · 2 chunks");
    expect(within(pane).getByRole("table", { name: "Dropped from context" })).toHaveTextContent("Duplicate");
    expect(pane).toHaveTextContent("fake:fake-model");
  });

  test("invites a query before the first run", () => {
    render(<TracePane state={initialState} />);
    expect(screen.getByText("Run a query to see how it was retrieved.")).toBeInTheDocument();
  });
});
```

Run: `npm test -- src/playground/panes.test.tsx`
Expected: FAIL, cannot resolve `./AnswerPane`.

- [ ] **Step 2: Implement `web/src/playground/AnswerPane.tsx`**

```tsx
import { Skeleton } from "../components/Skeleton";
import { StatusBadge } from "../components/StatusBadge";
import { splitAnswer } from "../lib/answerText";
import type { PlaygroundState, Selection } from "./state";

function AnswerStatus({ state }: { state: PlaygroundState }) {
  if (state.status === "running") {
    return <StatusBadge tone="neutral">Generating…</StatusBadge>;
  }
  if (state.status === "incomplete") {
    return <StatusBadge tone="warning">Incomplete</StatusBadge>;
  }
  if (state.status === "stopped") {
    return <StatusBadge tone="neutral">Stopped</StatusBadge>;
  }
  switch (state.answer?.status) {
    case "answered":
      return <StatusBadge tone="success">Answered</StatusBadge>;
    case "unsupported":
      return (
        <StatusBadge tone="warning">Unsupported: no valid citations, treat it as unverified</StatusBadge>
      );
    case "abstained":
      return <StatusBadge tone="neutral">Abstained</StatusBadge>;
    default:
      return null;
  }
}

function AnswerText({
  state,
  onSelect,
  onPreview,
}: {
  state: PlaygroundState;
  onSelect: (selection: Selection) => void;
  onPreview: (marker: number | null) => void;
}) {
  const valid = new Set(state.answer?.citations.map((c) => c.marker) ?? []);
  const selected = state.selected?.type === "citation" ? state.selected.marker : null;
  return (
    <p className="answer-text">
      {splitAnswer(state.text).map((segment, i) =>
        segment.kind === "text" ? (
          <span key={i}>{segment.text}</span>
        ) : valid.has(segment.marker) ? (
          <button
            key={i}
            type="button"
            className="cite"
            aria-label={`Citation ${segment.marker}`}
            aria-pressed={selected === segment.marker}
            onClick={() => onSelect({ type: "citation", marker: segment.marker })}
            onMouseEnter={() => onPreview(segment.marker)}
            onMouseLeave={() => onPreview(null)}
            onFocus={() => onPreview(segment.marker)}
            onBlur={() => onPreview(null)}
          >
            {segment.marker}
          </button>
        ) : (
          <span key={i}>[{segment.marker}]</span>
        ),
      )}
    </p>
  );
}

function HitList({ state, onSelect }: { state: PlaygroundState; onSelect: (s: Selection) => void }) {
  const hits = state.retrieval?.hits ?? [];
  if (hits.length === 0) {
    return <p className="hint">No chunks matched. Try other words, another mode or fewer filters.</p>;
  }
  const selected = state.selected?.type === "hit" ? state.selected.rank : null;
  return (
    <ol className="hit-list" aria-label="Retrieved chunks">
      {hits.map((hit) => (
        <li key={hit.chunk.id}>
          <button
            type="button"
            aria-pressed={selected === hit.rank}
            onClick={() => onSelect({ type: "hit", rank: hit.rank })}
          >
            <span className="mono">
              #{hit.rank} · {hit.score.toFixed(3)} {hit.score_kind}
            </span>
            <span className="hit-title">{hit.chunk.metadata.document_title}</span>
            <span className="hit-snippet">{hit.chunk.text.slice(0, 160)}</span>
          </button>
        </li>
      ))}
    </ol>
  );
}

export function AnswerPane({
  state,
  onSelect,
  onPreview,
}: {
  state: PlaygroundState;
  onSelect: (selection: Selection) => void;
  onPreview: (marker: number | null) => void;
}) {
  const retrievalMode = state.kind === "retrieval";
  const title = retrievalMode ? "Results" : "Answer";
  let body;
  if (state.kind === null) {
    body = <p className="hint">Ask a question to see the answer and its citations here.</p>;
  } else if (retrievalMode) {
    body = state.status === "running" ? <Skeleton rows={4} /> : <HitList state={state} onSelect={onSelect} />;
  } else if (state.status === "running" && !state.text) {
    body = <Skeleton rows={3} />;
  } else {
    body = (
      <>
        <AnswerText state={state} onSelect={onSelect} onPreview={onPreview} />
        {state.answer?.abstain_reason && <p className="hint">{state.answer.abstain_reason}</p>}
        {state.answer && state.answer.invalid_citation_markers.length > 0 && (
          <p className="hint">
            Ignored markers that cite nothing in the context:{" "}
            {state.answer.invalid_citation_markers.map((m) => `[${m}]`).join(" ")}
          </p>
        )}
      </>
    );
  }
  return (
    <section className="pane" aria-labelledby="answer-title">
      <div className="pane-header">
        <h2 id="answer-title">{title}</h2>
        {!retrievalMode && <AnswerStatus state={state} />}
      </div>
      {body}
    </section>
  );
}
```

- [ ] **Step 3: Implement `web/src/playground/EvidencePane.tsx`**

```tsx
import { formatPages } from "../lib/format";
import { findExcerpt } from "../lib/highlight";
import type { Evidence } from "./state";

const LOW_SUPPORT = 0.5;

function EvidenceBody({ evidence }: { evidence: Evidence }) {
  const { text, excerpt, location } = evidence;
  const span = excerpt ? findExcerpt(text, excerpt) : null;
  const pct = (offset: number) => (text.length ? (offset / text.length) * 100 : 0);
  const provenance = [
    formatPages(location.page_start, location.page_end),
    location.heading_path.join(" › "),
    `rank ${evidence.rank}`,
    `${evidence.score.toFixed(3)} ${evidence.scoreKind}`,
  ].filter(Boolean);

  return (
    <>
      <h3>
        {evidence.marker !== null ? `Evidence ${evidence.marker}` : `#${evidence.rank}`} · {evidence.title}
      </h3>
      <p className="chunk-meta mono">{provenance.join(" · ")}</p>
      {evidence.lexicalSupport !== null && (
        <p>
          Lexical support {evidence.lexicalSupport.toFixed(2)}
          {evidence.lexicalSupport < LOW_SUPPORT && (
            <span className="support-low"> Low: the passage may not support the statement.</span>
          )}
        </p>
      )}
      <div className="evidence-body">
        <div className="gutter" aria-hidden="true">
          {span && (
            <div
              className="gutter-mark"
              style={{ top: `${pct(span.start)}%`, height: `${Math.max(2, pct(span.end) - pct(span.start))}%` }}
            />
          )}
        </div>
        <p className="chunk-text">
          {span ? (
            <>
              {text.slice(0, span.start)}
              <mark>{text.slice(span.start, span.end)}</mark>
              {text.slice(span.end)}
            </>
          ) : (
            text
          )}
        </p>
      </div>
      {excerpt && !span && (
        <p className="hint">The cited excerpt wasn't found in this chunk's text, so nothing is highlighted.</p>
      )}
    </>
  );
}

export function EvidencePane({ evidence }: { evidence: Evidence | null }) {
  return (
    <section className="pane" aria-labelledby="evidence-title">
      <div className="pane-header">
        <h2 id="evidence-title">Evidence</h2>
      </div>
      {evidence ? (
        <EvidenceBody evidence={evidence} />
      ) : (
        <p className="hint">Select a citation or a retrieved chunk to see its text here.</p>
      )}
    </section>
  );
}
```

The gutter's inline `style` is set through React's style object (CSSOM), which the `style-src 'self'` policy allows.

- [ ] **Step 4: Implement `web/src/playground/TracePane.tsx`**

```tsx
import type { DropReason } from "../api/types";
import { StatusBadge } from "../components/StatusBadge";
import { formatCount, formatMs } from "../lib/format";
import type { PlaygroundState } from "./state";

const DROP_REASONS: Record<DropReason, string> = {
  below_min_score: "Below the minimum score",
  duplicate: "Duplicate",
  document_cap: "Too many from one document",
  budget: "Over the token budget",
};

export function TracePane({ state }: { state: PlaygroundState }) {
  const trace = state.retrieval?.trace;
  const context = state.context;
  const generation = state.answer?.generation;
  return (
    <section className="pane" aria-labelledby="trace-title">
      <div className="pane-header">
        <h2 id="trace-title">Trace</h2>
      </div>
      {!trace ? (
        <p className="hint">Run a query to see how it was retrieved.</p>
      ) : (
        <>
          <p>
            {formatMs(trace.total_latency_ms)} · <span className="mono">{trace.mode}</span>
          </p>
          {trace.processed_query !== trace.original_query && (
            <p className="hint">
              Searched for <code className="mono">{trace.processed_query}</code>
            </p>
          )}
          {trace.warnings.length > 0 && (
            <ul className="trace-warnings">
              {trace.warnings.map((warning) => (
                <li key={warning}>
                  <StatusBadge tone="warning">Warning</StatusBadge> {warning}
                </li>
              ))}
            </ul>
          )}
          <table className="data-table compact">
            <caption className="visually-hidden">Retrieval stages</caption>
            <thead>
              <tr>
                <th scope="col">Stage</th>
                <th scope="col">Score</th>
                <th scope="col" className="num">
                  Candidates
                </th>
                <th scope="col" className="num">
                  Latency
                </th>
              </tr>
            </thead>
            <tbody>
              {trace.stages.map((stage) => (
                <tr key={stage.name}>
                  <td className="mono">{stage.name}</td>
                  <td className="mono">{stage.score_kind ?? ""}</td>
                  <td className="num">{formatCount(stage.candidates.length)}</td>
                  <td className="num">{formatMs(stage.latency_ms)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
      {context && (
        <>
          <h3>Context</h3>
          <p>
            {formatCount(context.token_count)} of {formatCount(context.budget_tokens)} tokens ·{" "}
            {context.items.length} chunks
          </p>
          {context.dropped.length > 0 && (
            <table className="data-table compact">
              <caption className="visually-hidden">Dropped from context</caption>
              <thead>
                <tr>
                  <th scope="col">Chunk</th>
                  <th scope="col" className="num">
                    Rank
                  </th>
                  <th scope="col">Reason</th>
                </tr>
              </thead>
              <tbody>
                {context.dropped.map((d) => (
                  <tr key={d.chunk_id}>
                    <td className="mono">{d.chunk_id.slice(0, 12)}</td>
                    <td className="num">{d.retrieval_rank}</td>
                    <td>{DROP_REASONS[d.reason]}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </>
      )}
      {generation && (
        <p className="hint">
          Generated by{" "}
          <span className="mono">
            {generation.provider}:{generation.model}
          </span>{" "}
          in {formatMs(generation.latency_ms)}
        </p>
      )}
    </section>
  );
}
```

- [ ] **Step 5: Create `web/src/playground/playground.css`**

```css
.playground-panes {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1.2fr) minmax(0, 0.9fr);
  gap: var(--space-4);
  margin-top: var(--space-4);
}

@media (max-width: 1100px) {
  .playground-panes {
    grid-template-columns: minmax(0, 1fr);
  }
}

.pane {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-panel);
  padding: var(--space-3) var(--space-4);
  min-width: 0;
}

.pane + .pane {
  margin-top: 0;
}

.pane-header {
  display: flex;
  align-items: center;
  gap: var(--space-3);
  margin-bottom: var(--space-2);
}

.pane-header h2 {
  margin: 0;
}

.pane h3 {
  font-size: var(--text-sm);
  font-weight: var(--weight-medium);
  margin: var(--space-3) 0 var(--space-1);
}

.answer-text {
  font-size: var(--text-md);
  line-height: 1.6;
  max-width: 70ch;
  margin: 0;
}

button.cite {
  min-height: 0;
  padding: 0 var(--space-1);
  margin: 0 1px;
  font-family: var(--font-mono);
  font-size: var(--text-xs);
  border-color: var(--accent);
  color: var(--accent);
  background: transparent;
  vertical-align: baseline;
}

button.cite[aria-pressed="true"] {
  background: var(--accent);
  color: var(--on-accent);
}

.hit-list {
  list-style: none;
  margin: 0;
  padding: 0;
}

.hit-list button {
  display: grid;
  gap: var(--space-1);
  width: 100%;
  text-align: left;
  margin-bottom: var(--space-2);
  padding: var(--space-2) var(--space-3);
}

.hit-list button[aria-pressed="true"] {
  border-color: var(--accent);
  background: var(--cite-bg);
}

.hit-title {
  font-weight: var(--weight-medium);
}

.hit-snippet {
  color: var(--text-secondary);
}

.evidence-body {
  display: grid;
  grid-template-columns: 6px minmax(0, 1fr);
  gap: var(--space-3);
}

.gutter {
  position: relative;
  background: var(--border);
  border-radius: 3px;
}

.gutter-mark {
  position: absolute;
  left: 0;
  right: 0;
  background: var(--accent);
  border-radius: 3px;
}

mark {
  background: var(--cite-bg);
  color: var(--text);
}

.support-low {
  color: var(--warning);
}

.trace-warnings {
  list-style: none;
  padding: 0;
  margin: 0 0 var(--space-2);
}

.data-table.compact th,
.data-table.compact td {
  padding: var(--space-1) var(--space-2);
}

.query-bar {
  display: grid;
  gap: var(--space-3);
  padding: var(--space-3) var(--space-4);
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-panel);
}

.query-bar textarea {
  width: 100%;
  min-height: 64px;
  resize: vertical;
}

.query-options {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-2) var(--space-4);
}

.query-options fieldset {
  display: flex;
  gap: var(--space-3);
  border: 0;
  margin: 0;
  padding: 0;
}

.query-options legend {
  float: left;
  margin-right: var(--space-2);
  color: var(--text-secondary);
}

.query-options label,
.field {
  display: inline-flex;
  align-items: center;
  gap: var(--space-1);
}

.query-options input[type="number"] {
  width: 7ch;
}

.query-advanced {
  display: grid;
  gap: var(--space-2);
}

.query-advanced textarea {
  min-height: 48px;
  font-family: var(--font-mono);
}

.query-actions {
  display: flex;
  align-items: center;
  gap: var(--space-3);
}

.history-list {
  list-style: none;
  padding: 0;
  margin: 0;
}

.history-list li {
  display: flex;
  align-items: center;
  gap: var(--space-2);
}
```

- [ ] **Step 6: Run and commit**

Import the stylesheet once from the page in Task 8; the pane tests do not need it (`css: false`).

Run: `npm run lint && npm run typecheck && npm test`
Expected: all pass (panes: 8 tests).

```bash
git add web/src
git commit -m "Add the playground's answer, evidence and trace panes"
```

---

### Task 7: Query bar and history list

**Files:**
- Create: `web/src/playground/QueryBar.tsx`, `web/src/playground/QueryHistory.tsx`, `web/src/playground/QueryBar.test.tsx`

- [ ] **Step 1: Write the failing tests**

`web/src/playground/QueryBar.test.tsx`:

```tsx
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createRef } from "react";
import { describe, expect, test, vi } from "vitest";
import { defaultParams } from "../lib/playgroundParams";
import { QueryBar } from "./QueryBar";
import { QueryHistory } from "./QueryHistory";

function setup(running = false) {
  const onRun = vi.fn();
  const onStop = vi.fn();
  render(
    <QueryBar
      initial={defaultParams("handbook")}
      running={running}
      onRun={onRun}
      onStop={onStop}
      questionRef={createRef<HTMLTextAreaElement>()}
    />,
  );
  return { onRun, onStop };
}

describe("QueryBar", () => {
  test("runs an answer query with server defaults", async () => {
    const { onRun } = setup();
    await userEvent.type(screen.getByLabelText("Question"), "What is ECONNRESET?");
    await userEvent.click(screen.getByRole("button", { name: "Run" }));
    expect(onRun).toHaveBeenCalledWith({ ...defaultParams("handbook"), question: "What is ECONNRESET?" });
  });

  test("Ctrl+Enter runs from the question field", async () => {
    const { onRun } = setup();
    await userEvent.type(screen.getByLabelText("Question"), "timeouts{Control>}{Enter}{/Control}");
    expect(onRun).toHaveBeenCalledOnce();
  });

  test("collects retrieval options and validates input", async () => {
    const { onRun } = setup();
    await userEvent.click(screen.getByRole("button", { name: "Run" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Enter a question.");
    await userEvent.type(screen.getByLabelText("Question"), "timeouts");
    await userEvent.click(screen.getByLabelText("Retrieval"));
    await userEvent.selectOptions(screen.getByLabelText("Retrieval mode"), "sparse");
    await userEvent.type(screen.getByLabelText("Results"), "5");
    await userEvent.selectOptions(screen.getByLabelText("Rerank"), "off");
    await userEvent.click(screen.getByText("Advanced"));
    await userEvent.type(screen.getByLabelText("Candidates per retriever"), "40");
    await userEvent.type(screen.getByLabelText("Metadata filters (JSON)"), "[1");
    await userEvent.click(screen.getByRole("button", { name: "Run" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Filters must be valid JSON.");
    await userEvent.clear(screen.getByLabelText("Metadata filters (JSON)"));
    await userEvent.type(screen.getByLabelText("Metadata filters (JSON)"), '{{"team": "net"}');
    await userEvent.click(screen.getByRole("button", { name: "Run" }));
    expect(onRun).toHaveBeenCalledWith({
      ...defaultParams("handbook"),
      kind: "retrieval",
      question: "timeouts",
      mode: "sparse",
      topK: 5,
      rerank: false,
      candidateK: 40,
      filters: { team: "net" },
    });
  });

  test("shows Stop while a query runs", async () => {
    const { onStop } = setup(true);
    await userEvent.click(screen.getByRole("button", { name: "Stop" }));
    expect(onStop).toHaveBeenCalledOnce();
  });
});

describe("QueryHistory", () => {
  test("lists queries for this collection and runs one again", async () => {
    const onPick = vi.fn();
    const entry = { params: { ...defaultParams("handbook"), question: "What is ECONNRESET?" }, at: "2026-12-01T10:00:00Z" };
    const other = { params: { ...defaultParams("notes"), question: "elsewhere" }, at: "2026-12-01T10:00:00Z" };
    render(<QueryHistory entries={[entry, other]} collection="handbook" onPick={onPick} onClear={() => {}} />);
    expect(screen.queryByText("elsewhere")).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Run again: What is ECONNRESET?" }));
    expect(onPick).toHaveBeenCalledWith(entry.params);
  });

  test("renders nothing without entries for this collection", () => {
    const { container } = render(
      <QueryHistory entries={[]} collection="handbook" onPick={() => {}} onClear={() => {}} />,
    );
    expect(container).toBeEmptyDOMElement();
  });
});
```

Run: `npm test -- src/playground/QueryBar.test.tsx`
Expected: FAIL, cannot resolve `./QueryBar`.

- [ ] **Step 2: Implement `web/src/playground/QueryBar.tsx`**

```tsx
import { useState, type FormEvent, type KeyboardEvent, type RefObject } from "react";
import type { RetrievalModeValue } from "../api/types";
import { parseFilters, type PlaygroundParams, type QueryKind } from "../lib/playgroundParams";

function toNumber(text: string): number | null {
  const value = Number(text);
  return text.trim() === "" || Number.isNaN(value) ? null : value;
}

function fromNumber(value: number | null): string {
  return value === null ? "" : String(value);
}

export function QueryBar({
  initial,
  running,
  onRun,
  onStop,
  questionRef,
}: {
  initial: PlaygroundParams;
  running: boolean;
  onRun: (params: PlaygroundParams) => void;
  onStop: () => void;
  questionRef: RefObject<HTMLTextAreaElement | null>;
}) {
  const [question, setQuestion] = useState(initial.question);
  const [kind, setKind] = useState<QueryKind>(initial.kind);
  const [mode, setMode] = useState<RetrievalModeValue>(initial.mode);
  const [topK, setTopK] = useState(fromNumber(initial.topK));
  const [rerank, setRerank] = useState(initial.rerank === null ? "default" : initial.rerank ? "on" : "off");
  const [candidateK, setCandidateK] = useState(fromNumber(initial.candidateK));
  const [budget, setBudget] = useState(fromNumber(initial.budgetTokens));
  const [temperature, setTemperature] = useState(fromNumber(initial.temperature));
  const [filtersText, setFiltersText] = useState(initial.filters ? JSON.stringify(initial.filters) : "");
  const [error, setError] = useState<string | null>(null);

  function submit(event?: FormEvent) {
    event?.preventDefault();
    if (!question.trim()) {
      setError("Enter a question.");
      return;
    }
    const { filters, error: filterError } = parseFilters(filtersText);
    if (filterError) {
      setError(filterError);
      return;
    }
    setError(null);
    onRun({
      kind,
      question: question.trim(),
      collection: initial.collection,
      mode,
      topK: toNumber(topK),
      rerank: rerank === "default" ? null : rerank === "on",
      candidateK: kind === "retrieval" ? toNumber(candidateK) : null,
      budgetTokens: kind === "answer" ? toNumber(budget) : null,
      temperature: kind === "answer" ? toNumber(temperature) : null,
      filters,
    });
  }

  function onQuestionKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
      event.preventDefault();
      submit();
    }
  }

  return (
    <form className="query-bar" onSubmit={submit}>
      <label htmlFor="question">Question</label>
      <textarea
        id="question"
        ref={questionRef}
        value={question}
        placeholder="How are API keys rotated?"
        aria-invalid={error === "Enter a question." ? true : undefined}
        onChange={(event) => setQuestion(event.target.value)}
        onKeyDown={onQuestionKeyDown}
      />
      <div className="query-options">
        <fieldset>
          <legend>Type</legend>
          <label>
            <input type="radio" name="kind" checked={kind === "answer"} onChange={() => setKind("answer")} />
            Answer
          </label>
          <label>
            <input
              type="radio"
              name="kind"
              checked={kind === "retrieval"}
              onChange={() => setKind("retrieval")}
            />
            Retrieval
          </label>
        </fieldset>
        {/* Explicit htmlFor/id: a label wrapping a <select> would include the option texts in
            its accessible name. */}
        <span className="field">
          <label htmlFor="retrieval-mode">Retrieval mode</label>
          <select
            id="retrieval-mode"
            value={mode}
            onChange={(event) => setMode(event.target.value as RetrievalModeValue)}
          >
            <option value="hybrid">Hybrid</option>
            <option value="dense">Dense</option>
            <option value="sparse">Sparse (BM25)</option>
          </select>
        </span>
        <span className="field">
          <label htmlFor="top-k">Results</label>
          <input
            id="top-k"
            type="number"
            min={1}
            max={200}
            placeholder="auto"
            value={topK}
            onChange={(event) => setTopK(event.target.value)}
          />
        </span>
        <span className="field">
          <label htmlFor="rerank">Rerank</label>
          <select id="rerank" value={rerank} onChange={(event) => setRerank(event.target.value)}>
            <option value="default">Server default</option>
            <option value="on">On</option>
            <option value="off">Off</option>
          </select>
        </span>
      </div>
      <details>
        <summary>Advanced</summary>
        <div className="query-advanced">
          {kind === "retrieval" ? (
            <span className="field">
              <label htmlFor="candidate-k">Candidates per retriever</label>
              <input
                id="candidate-k"
                type="number"
                min={1}
                max={1000}
                placeholder="auto"
                value={candidateK}
                onChange={(event) => setCandidateK(event.target.value)}
              />
            </span>
          ) : (
            <>
              <span className="field">
                <label htmlFor="budget">Context budget (tokens)</label>
                <input
                  id="budget"
                  type="number"
                  min={64}
                  max={200000}
                  placeholder="auto"
                  value={budget}
                  onChange={(event) => setBudget(event.target.value)}
                />
              </span>
              <span className="field">
                <label htmlFor="temperature">Temperature</label>
                <input
                  id="temperature"
                  type="number"
                  min={0}
                  max={2}
                  step={0.1}
                  placeholder="auto"
                  value={temperature}
                  onChange={(event) => setTemperature(event.target.value)}
                />
              </span>
            </>
          )}
          <label htmlFor="filters">Metadata filters (JSON)</label>
          <textarea
            id="filters"
            value={filtersText}
            placeholder='{"team": "net"}'
            spellCheck={false}
            onChange={(event) => setFiltersText(event.target.value)}
          />
        </div>
      </details>
      {error && (
        <p role="alert" className="field-error">
          {error}
        </p>
      )}
      <div className="query-actions">
        <button type="submit" className="primary" aria-keyshortcuts="Control+Enter">
          Run
        </button>
        {running && (
          <button type="button" onClick={onStop}>
            Stop
          </button>
        )}
        <span className="hint">Ctrl+Enter runs · / focuses the question · [ and ] move between citations</span>
      </div>
    </form>
  );
}
```

- [ ] **Step 3: Implement `web/src/playground/QueryHistory.tsx`**

```tsx
import type { HistoryEntry } from "../lib/history";
import type { PlaygroundParams } from "../lib/playgroundParams";
import { formatDateTime } from "../lib/format";

export function QueryHistory({
  entries,
  collection,
  onPick,
  onClear,
}: {
  entries: HistoryEntry[];
  collection: string;
  onPick: (params: PlaygroundParams) => void;
  onClear: () => void;
}) {
  const mine = entries.filter((entry) => entry.params.collection === collection);
  if (mine.length === 0) {
    return null;
  }
  return (
    <section aria-labelledby="history-title">
      <div className="page-header">
        <h2 id="history-title">Recent queries</h2>
        <button type="button" className="ghost" onClick={onClear}>
          Clear history
        </button>
      </div>
      <ul className="history-list">
        {mine.map((entry) => (
          <li key={`${entry.at}-${entry.params.question}`}>
            <button
              type="button"
              className="ghost"
              aria-label={`Run again: ${entry.params.question}`}
              onClick={() => onPick(entry.params)}
            >
              {entry.params.question}
            </button>
            <span className="hint">
              {entry.params.kind} · {formatDateTime(entry.at)}
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}
```

- [ ] **Step 4: Run and commit**

Run: `npm run lint && npm run typecheck && npm test`
Expected: all pass (query bar and history: 6 tests).

```bash
git add web/src
git commit -m "Add the playground's query bar and history list"
```

---

### Task 8: The Playground page

**Files:**
- Replace: `web/src/pages/PlaygroundPage.tsx`
- Create: `web/src/pages/PlaygroundPage.test.tsx`

- [ ] **Step 1: Write the failing tests**

`web/src/pages/PlaygroundPage.test.tsx`:

```tsx
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, test } from "vitest";
import { expectNoAxeViolations } from "../test/axe";
import { jsonResponse, mockApi } from "../test/fetch";
import { HANDBOOK, page, QUESTION, RETRIEVAL, STREAM } from "../test/fixtures";
import { renderApp } from "../test/render";
import { sseResponse } from "../test/sse";

const PATH = "/playground?collection=handbook";

type QueryHandler = Parameters<typeof mockApi>[0][number][2];

function api(query: QueryHandler = () => sseResponse(STREAM)) {
  return mockApi([
    ["GET", /^\/collections\?/, () => jsonResponse(page([HANDBOOK], null, 500))],
    ["POST", /^\/retrieval$/, () => jsonResponse(RETRIEVAL)],
    ["POST", /^\/query$/, query],
  ]);
}

async function ask(question = QUESTION) {
  await userEvent.type(await screen.findByLabelText("Question"), question);
  await userEvent.click(screen.getByRole("button", { name: "Run" }));
}

describe("PlaygroundPage", () => {
  test("asks for a collection first", async () => {
    api();
    renderApp("/playground");
    expect(await screen.findByRole("region", { name: "Choose a collection" })).toBeInTheDocument();
  });

  test("streams an answer and follows a citation to its highlighted passage", async () => {
    api();
    renderApp(PATH);
    await ask();
    const answer = await screen.findByRole("region", { name: "Answer" });
    expect(await within(answer).findByText("Answered")).toBeInTheDocument();
    await userEvent.click(within(answer).getByRole("button", { name: "Citation 2" }));
    const evidence = screen.getByRole("region", { name: "Evidence" });
    expect(evidence.querySelector("mark")).toHaveTextContent(
      "ETIMEDOUT means the peer did not answer in time.",
    );
    expect(screen.getByRole("region", { name: "Trace" })).toHaveTextContent("Duplicate");
  });

  test("runs a retrieval query and shows the selected hit", async () => {
    api();
    renderApp(PATH);
    await userEvent.click(await screen.findByLabelText("Retrieval"));
    await ask();
    const list = await screen.findByRole("list", { name: "Retrieved chunks" });
    await userEvent.click(within(list).getAllByRole("button")[1] as HTMLElement);
    expect(screen.getByRole("region", { name: "Evidence" })).toHaveTextContent(
      "ETIMEDOUT means the peer did not answer in time.",
    );
  });

  test("keeps partial text when the stream reports an error", async () => {
    api(() =>
      sseResponse([
        ["retrieval", RETRIEVAL],
        ["delta", "The peer reset"],
        ["error", { code: "generation_error", message: "the model stopped responding" }],
      ]),
    );
    renderApp(PATH);
    await ask();
    const answer = await screen.findByRole("region", { name: "Answer" });
    expect(await within(answer).findByText("Incomplete")).toBeInTheDocument();
    expect(answer).toHaveTextContent("The peer reset");
    expect(screen.getByRole("alert")).toHaveTextContent("the model stopped responding");
  });

  test("offers retrieval when no generation model is configured", async () => {
    api(() =>
      jsonResponse(
        {
          error: {
            code: "configuration_error",
            message: "no generation provider is configured",
            request_id: "r1",
          },
        },
        503,
      ),
    );
    renderApp(PATH);
    await ask();
    const notice = await screen.findByRole("alert");
    expect(notice).toHaveTextContent("No generation model is configured");
    await userEvent.click(within(notice).getByRole("button", { name: "Run as retrieval" }));
    expect(await screen.findByRole("list", { name: "Retrieved chunks" })).toBeInTheDocument();
  });

  test("Stop ends a running answer and keeps what arrived", async () => {
    api((request) => sseResponse([["delta", "The peer"]], { hold: true, signal: request.signal }));
    renderApp(PATH);
    await ask();
    const answer = await screen.findByRole("region", { name: "Answer" });
    await within(answer).findByText("The peer");
    await userEvent.click(screen.getByRole("button", { name: "Stop" }));
    expect(await within(answer).findByText("Stopped")).toBeInTheDocument();
    expect(answer).toHaveTextContent("The peer");
  });

  test("remembers queries and runs one again", async () => {
    const { requests } = api();
    renderApp(PATH);
    await ask();
    await screen.findByText("Answered");
    const again = await screen.findByRole("button", { name: `Run again: ${QUESTION}` });
    expect(localStorage.getItem("rag-engine.query-history")).not.toContain("The peer reset");
    await userEvent.click(again);
    await waitFor(() => expect(requests.filter((r) => r.url.endsWith("/query"))).toHaveLength(2));
  });

  test("keyboard: / focuses the question and ] moves to the next citation", async () => {
    api();
    renderApp(PATH);
    await ask();
    await screen.findByText("Answered");
    screen.getByRole("button", { name: "Run" }).focus();
    await userEvent.keyboard("]");
    expect(screen.getByRole("button", { name: "Citation 2" })).toHaveAttribute("aria-pressed", "true");
    await userEvent.keyboard("/");
    expect(screen.getByLabelText("Question")).toHaveFocus();
  });

  test("has no accessibility violations after an answer", async () => {
    api();
    const { container } = renderApp(PATH);
    await ask();
    await screen.findByText("Answered");
    await expectNoAxeViolations(container);
  });
});
```

Run: `npm test -- src/pages/PlaygroundPage.test.tsx`
Expected: FAIL, no "Choose a collection" region.

- [ ] **Step 2: Implement `web/src/pages/PlaygroundPage.tsx`**

```tsx
import { useRef, useState } from "react";
import type { ApiError } from "../api/errors";
import { EmptyState } from "../components/EmptyState";
import { ErrorNotice } from "../components/ErrorNotice";
import { useCollectionParam } from "../hooks/useCollectionParam";
import { addToHistory, clearHistory, readHistory } from "../lib/history";
import { defaultParams, type PlaygroundParams } from "../lib/playgroundParams";
import { AnswerPane } from "../playground/AnswerPane";
import { EvidencePane } from "../playground/EvidencePane";
import "../playground/playground.css";
import { QueryBar } from "../playground/QueryBar";
import { QueryHistory } from "../playground/QueryHistory";
import { resolveEvidence, stepCitation } from "../playground/state";
import { usePlayground } from "../playground/usePlayground";
import { useShortcuts } from "../playground/useShortcuts";

function RunError({ error, onRetrieval }: { error: ApiError; onRetrieval: () => void }) {
  if (error.code === "configuration_error") {
    return (
      <div role="alert" className="notice notice-error">
        <p className="notice-title">No generation model is configured, so answers are unavailable.</p>
        <p className="notice-meta">Run the same question as retrieval to see the evidence instead.</p>
        <button type="button" onClick={onRetrieval}>
          Run as retrieval
        </button>
      </div>
    );
  }
  return <ErrorNotice error={error} />;
}

export function PlaygroundPage() {
  const [collection] = useCollectionParam();
  const { state, run, stop, select } = usePlayground();
  const [history, setHistory] = useState(readHistory);
  const [draft, setDraft] = useState<{ params: PlaygroundParams; version: number } | null>(null);
  const [last, setLast] = useState<PlaygroundParams | null>(null);
  const [preview, setPreview] = useState<number | null>(null);
  const questionRef = useRef<HTMLTextAreaElement>(null);

  useShortcuts({
    focusQuestion: () => questionRef.current?.focus(),
    previous: () => {
      const selection = stepCitation(state, -1);
      if (selection) {
        select(selection);
      }
    },
    next: () => {
      const selection = stepCitation(state, 1);
      if (selection) {
        select(selection);
      }
    },
  });

  if (!collection) {
    return (
      <>
        <h1>Playground</h1>
        <EmptyState title="Choose a collection">
          Pick the collection to query from the selector at the top of the page.
        </EmptyState>
      </>
    );
  }

  function start(params: PlaygroundParams) {
    setLast(params);
    setHistory(addToHistory(params));
    void run(params);
  }

  function rerun(params: PlaygroundParams) {
    setDraft((current) => ({ params, version: (current?.version ?? 0) + 1 }));
    start(params);
  }

  const initial = draft && draft.params.collection === collection ? draft.params : defaultParams(collection);
  const showError = state.error && (state.status === "error" || state.status === "incomplete");

  return (
    <>
      <div className="page-header">
        <h1>Playground</h1>
        <span className="page-summary">
          in <span className="mono">{collection}</span>
        </span>
      </div>
      <QueryBar
        key={`${collection}-${draft?.version ?? 0}`}
        initial={initial}
        running={state.status === "running"}
        onRun={start}
        onStop={stop}
        questionRef={questionRef}
      />
      {showError && state.error && (
        <RunError
          error={state.error}
          onRetrieval={() => last && rerun({ ...last, kind: "retrieval" })}
        />
      )}
      <div className="playground-panes">
        <AnswerPane state={state} onSelect={select} onPreview={setPreview} />
        <EvidencePane evidence={resolveEvidence(state, preview)} />
        <TracePane state={state} />
      </div>
      <QueryHistory
        entries={history}
        collection={collection}
        onPick={rerun}
        onClear={() => {
          clearHistory();
          setHistory([]);
        }}
      />
    </>
  );
}
```

Add `import { TracePane } from "../playground/TracePane";` with the other playground imports.

- [ ] **Step 3: Run and commit**

Run: `npm run lint && npm run typecheck && npm test`
Expected: all pass (playground page: 9 tests).

If the "Stop" test hangs, check that `mockFetch` passes `init.signal` through (Task 3 Step 1) and that `sseResponse` received it.

```bash
git add web/src
git commit -m "Build the console's playground with streamed answers, evidence and trace"
```

---

### Task 9: End-to-end test of the playground

**Files:**
- Create: `web/e2e/helpers.ts`, `web/e2e/playground.spec.ts`
- Modify: `web/e2e/console.spec.ts`

- [ ] **Step 1: Share the console error collector**

Create `web/e2e/helpers.ts`:

```ts
import type { Page } from "@playwright/test";

/** Collect console errors and page errors (CSP violations are console errors). */
export function collectErrors(page: Page): string[] {
  const errors: string[] = [];
  page.on("console", (message) => {
    if (message.type() === "error") {
      errors.push(message.text());
    }
  });
  page.on("pageerror", (error) => errors.push(error.message));
  return errors;
}
```

In `web/e2e/console.spec.ts`, delete the local `collectErrors` function, change the first import to `import { expect, test } from "@playwright/test";`, and add `import { collectErrors } from "./helpers";`.

- [ ] **Step 2: Write `web/e2e/playground.spec.ts`**

The end-to-end server's scripted generator answers `The peer reset the connection [1].` (see `tests/e2e/serve_console.py`).

```ts
import { expect, test } from "@playwright/test";
import { collectErrors } from "./helpers";

test("ask a question and follow a citation to its passage", async ({ page, request }) => {
  const errors = collectErrors(page);
  const name = `pg-${Date.now()}`;
  expect((await request.post("/api/v1/collections", { data: { name } })).status()).toBe(201);
  const upload = await request.post("/api/v1/ingestion?wait=true", {
    multipart: {
      collection: name,
      files: {
        name: "errors.md",
        mimeType: "text/markdown",
        buffer: Buffer.from("# Errors\n\nECONNRESET means the peer reset the TCP connection.\n"),
      },
    },
  });
  expect(upload.status()).toBe(200);

  await page.goto(`/ui/playground?collection=${name}`);
  const question = page.getByLabel("Question");
  await question.fill("What does ECONNRESET mean?");
  await question.press("Control+Enter");

  const answer = page.getByRole("region", { name: "Answer" });
  await expect(answer).toContainText("The peer reset the connection");
  await expect(answer.getByText("Answered")).toBeVisible();
  await answer.getByRole("button", { name: "Citation 1" }).click();

  const evidence = page.getByRole("region", { name: "Evidence" });
  await expect(evidence.locator("mark")).toContainText("ECONNRESET means the peer reset the TCP connection.");
  await expect(
    page.getByRole("region", { name: "Trace" }).getByRole("table", { name: "Retrieval stages" }),
  ).toBeVisible();

  await page.getByLabel("Retrieval", { exact: true }).check();
  await page.getByRole("button", { name: "Run", exact: true }).click();
  await expect(page.getByRole("list", { name: "Retrieved chunks" }).getByRole("button").first()).toContainText(
    "Errors",
  );
  await expect(page.getByRole("button", { name: "Run again: What does ECONNRESET mean?" }).first()).toBeVisible();

  await request.delete(`/api/v1/collections/${name}`);
  expect(errors).toEqual([]);
});
```

- [ ] **Step 3: Run the end-to-end tests**

From `web/`: `npm run build && npm run e2e`
Expected: 3 passed. Locally without `uv` or Playwright's Chromium, set `E2E_SERVER_COMMAND` and `E2E_BROWSER_CHANNEL` as described in CONTRIBUTING.

Run: `npm run lint && npm run typecheck && npm test`

- [ ] **Step 4: Commit**

```bash
git add web/e2e
git commit -m "Test the playground end to end: ask, cite and inspect evidence"
```

---

### Task 10: Documentation and final verification

**Files:**
- Modify: `README.md`, `CHANGELOG.md`

- [ ] **Step 1: README**

Find the README section that documents `rag-engine serve` (search for `rag-engine serve`). After its code block, add:

```markdown
`rag-engine serve` also serves a web console at <http://127.0.0.1:8000/ui/> when it is built into
the package (release wheels and the Docker image include it). It manages collections and documents,
uploads files, and has a playground that streams answers, links each citation to the highlighted
passage and shows the retrieval trace. It uses the same API keys as the REST API.
```

- [ ] **Step 2: Changelog**

In `CHANGELOG.md`, under `## [Unreleased]` → `### Added`, add after the management screens entry:

```markdown
- Web console playground: retrieval and answer queries with mode, result count, reranking,
  candidate count, context budget, temperature and metadata filters; streamed answers whose `[n]`
  markers select the cited passage, highlighted inside its chunk with a position gutter; the
  retrieval trace (stages, warnings, context use and dropped candidates); Stop; partial answers kept
  when a stream breaks; a retrieval fallback when no generation model is configured; the last 20
  queries; and keyboard shortcuts (Ctrl+Enter, `/`, `[` and `]`).
```

- [ ] **Step 3: Final verification**

```bash
uv run ruff check src tests scripts && uv run ruff format --check src tests scripts && uv run mypy
uv run pytest -q
npm --prefix web ci && npm --prefix web run lint && npm --prefix web run typecheck && npm --prefix web test
npm --prefix web run build && npm --prefix web run e2e
```

Expected: every command succeeds.

- [ ] **Step 4: Commit**

```bash
git add README.md CHANGELOG.md
git commit -m "Document the console's playground"
```

---

## After this plan

With plan 3 the spec's v1 scope is complete. Candidates for later, outside the spec: filtering the console's own `/ui` routes out of the System screen's metrics, an endpoint that exposes the upload limits to the ingestion screen, and the v0.2.0 roadmap items (Python SDK, evaluation endpoint and dashboard).
