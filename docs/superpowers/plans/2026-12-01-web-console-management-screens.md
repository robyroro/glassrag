# Web Console Management Screens Implementation Plan (plan 2 of 3)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the placeholder Collections, Ingestion and System pages with working screens, add the Documents and Document screens, show a network banner, and run the first Playwright end-to-end flow in CI.

**Architecture:** Every screen reads and writes through TanStack Query hooks in `web/src/api/queries.ts`, which call the existing REST API through `apiJson`. Shared presentational pieces (error notice, empty state, skeleton, badges, confirmations) live in `web/src/components/`. End-to-end tests run the real server, started by a small Python script with offline test settings, against the built console. Plan 3 adds the Playground on top of these pieces.

**Tech Stack:** React 19, React Router 8, TanStack Query 5, Vitest, Testing Library, axe-core, Playwright 1.65; Python for the end-to-end server.

**Spec:** `docs/superpowers/specs/2026-12-01-web-console-design.md` (Screens 1–4 and 6, Shared states, Data flow, Error handling, Testing 3 and 5).

---

## Conventions for every task

- Prerequisites: `uv` (CI) or the project `.venv`, Node.js 22.22+. Run npm commands from `web/`, Python commands from the repository root.
- LF line endings. Commits use the configured git identity, a short imperative subject, no co-author or tool trailers.
- A task is done when `npm run lint && npm run typecheck && npm test` pass (and, for Python changes, `ruff check`, `ruff format --check`, `mypy`, `pytest`).
- Copy follows the spec's voice: sentence case, verb-first buttons, errors say what happened and what to do, no "please", no "successfully".
- Page tests mock the API with `mockApi` (Task 3). The shell's collection selector requests `GET /collections` on every page, so every page test mocks it.

## Decisions taken while planning

- **Upload limits are not exposed by the API.** The ingestion screen states the defaults ("by default 32 files and 50 MB per file") and shows the server's `invalid_input` or `payload_too_large` error when a configured limit is lower. Adding a limits endpoint is out of scope (spec: no other API change in v1).
- **Readiness returns 503 with a normal body when a store is down.** `apiJson` gains an `okStatuses` argument so the System screen can read that body instead of throwing.
- **Unmocked requests in tests answer 418**, not 500, so TanStack Query's retry policy (which retries 5xx) does not slow tests down.

## File structure

| File | Responsibility |
|---|---|
| `web/src/api/client.ts` (modify) | `okStatuses` for `apiFetch`/`apiJson` |
| `web/src/api/types.ts` (modify) | document, chunk, job, model, readiness and metrics types |
| `web/src/api/queries.ts` (create) | query keys, query and mutation hooks |
| `web/src/lib/format.ts` (create) | bytes, counts, dates, milliseconds, page ranges |
| `web/src/lib/ingestion.ts` (create) | job status helpers, stalled rule |
| `web/src/components/ErrorNotice.tsx`, `CopyButton.tsx`, `EmptyState.tsx`, `Skeleton.tsx`, `StatusBadge.tsx`, `ConfirmByName.tsx`, `NetworkBanner.tsx` (create) | shared UI |
| `web/src/styles/components.css` (create) | styles for the shared UI, tables and pages |
| `web/src/components/AppShell.tsx` (modify) | mounts `NetworkBanner` |
| `web/src/components/CollectionSelect.tsx` (modify) | uses `useCollections` |
| `web/src/pages/CollectionsPage.tsx` (replace) | list, create, delete |
| `web/src/pages/CollectionPage.tsx` (create) | documents of a collection |
| `web/src/pages/DocumentPage.tsx` (create) | one document and its chunks |
| `web/src/pages/IngestionPage.tsx` (replace) | upload and job progress |
| `web/src/pages/SystemPage.tsx` (replace) | models, readiness, request metrics |
| `web/src/routes.tsx` (modify) | new routes |
| `web/src/test/fetch.ts` (modify) | `mockApi` |
| `web/src/test/fixtures.ts` (create) | API payloads shared by page tests |
| `tests/e2e/serve_console.py` (create) | server for end-to-end tests |
| `web/playwright.config.ts`, `web/e2e/console.spec.ts` (create) | end-to-end tests |
| `web/vite.config.ts`, `web/tsconfig.json`, `web/package.json` (modify) | keep Vitest out of `e2e/`, scripts |
| `.github/workflows/ci.yml` (modify) | `End-to-end` job |
| `CONTRIBUTING.md`, `CHANGELOG.md` (modify) | docs |

---

### Task 1: Types, client status handling and query hooks

**Files:**
- Modify: `web/src/api/client.ts`, `web/src/api/client.test.ts`, `web/src/api/types.ts`
- Create: `web/src/api/queries.ts`

- [ ] **Step 1: Write the failing client test**

Append to `web/src/api/client.test.ts`, inside the `describe("apiJson", ...)` block:

```ts
  test("okStatuses lets a caller read a non-2xx body", async () => {
    mockFetch(() => jsonResponse({ status: "unavailable", checks: { vector_store: false } }, 503));
    await expect(apiJson("/health/ready", {}, [503])).resolves.toEqual({
      status: "unavailable",
      checks: { vector_store: false },
    });
    await expect(apiJson("/health/ready")).rejects.toMatchObject({ status: 503 });
  });
```

Run: `npm test -- src/api/client.test.ts`
Expected: FAIL; the first assertion rejects with an `ApiError` (status 503).

- [ ] **Step 2: Add `okStatuses` to the client**

In `web/src/api/client.ts`, change the two exported functions:

```ts
export async function apiFetch(
  path: string,
  init: RequestInit = {},
  okStatuses: readonly number[] = [],
): Promise<Response> {
  const headers = buildHeaders(init.headers);
  const requestId = headers.get("X-Request-ID");
  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, { ...init, headers });
  } catch (cause) {
    if (cause instanceof DOMException && cause.name === "AbortError") {
      throw cause;
    }
    throw new ApiError({
      status: 0,
      code: "network_error",
      message: "Can't reach the server.",
      requestId,
    });
  }
  if (!response.ok && !okStatuses.includes(response.status)) {
    throw await ApiError.fromResponse(response, requestId);
  }
  return response;
}

export async function apiJson<T>(
  path: string,
  init: RequestInit = {},
  okStatuses: readonly number[] = [],
): Promise<T> {
  const response = await apiFetch(path, init, okStatuses);
  if (response.status === 204) {
    return undefined as T;
  }
  return (await response.json()) as T;
}
```

Run: `npm test -- src/api/client.test.ts`
Expected: 10 passed.

- [ ] **Step 3: Extend the types**

Append to `web/src/api/types.ts` (fields mirror `src/rag_engine/core/models.py` and `src/rag_engine/api/schemas.py`; tuples arrive as arrays, datetimes as ISO strings):

```ts
export type MetadataValue = string | number | boolean | null;

export interface SourceLocation {
  char_start: number;
  char_end: number;
  page_start: number | null;
  page_end: number | null;
  heading_path: string[];
  label: string | null;
}

/** A stored document (named to avoid the DOM's Document type). */
export interface DocumentInfo {
  id: string;
  collection: string;
  source_key: string;
  title: string;
  source_uri: string | null;
  mime_type: string;
  fingerprint: string;
  version: number;
  size_bytes: number;
  chunk_count: number;
  metadata: Record<string, MetadataValue>;
  created_at: string;
  updated_at: string;
}

export type DocumentPage = Page<DocumentInfo>;

export interface ChunkMetadata {
  document_id: string;
  document_title: string;
  document_version: number;
  source_uri: string | null;
  mime_type: string;
  ordinal: number;
  strategy: string;
  token_count: number;
  location: SourceLocation;
  parent_id: string | null;
  user: Record<string, MetadataValue>;
}

export interface DocumentChunk {
  id: string;
  collection: string;
  text: string;
  metadata: ChunkMetadata;
}

export interface ChunkList {
  items: DocumentChunk[];
}

export interface DeletedDocument {
  document_id: string;
  chunks_removed: number;
}

export type IngestionItemStatus = "indexed" | "updated" | "unchanged" | "duplicate" | "failed";

export interface IngestionItemResult {
  source: string;
  status: IngestionItemStatus;
  document_id: string | null;
  version: number | null;
  chunk_count: number;
  duplicate_of: string | null;
  error_code: string | null;
  error: string | null;
  elapsed_ms: number;
}

export type IngestionJobStatus = "queued" | "running" | "completed" | "failed";

export interface IngestionJob {
  id: string;
  collection: string;
  status: IngestionJobStatus;
  total: number;
  processed: number;
  items: IngestionItemResult[];
  created_at: string;
  updated_at: string;
}

export interface ModelInfo {
  embedding: { provider: string; model: string; dimension: number };
  reranker: { model: string; score_kind: string } | null;
  generation: { provider: string; model: string; remote: boolean } | null;
}

export interface Readiness {
  status: "ready" | "unavailable";
  checks: Record<string, boolean>;
}

export interface RouteMetrics {
  responses: Record<string, number>;
  latency_ms: { window?: number; p50?: number; p95?: number };
}

export interface MetricsSnapshot {
  routes: Record<string, RouteMetrics>;
}
```

- [ ] **Step 4: Create `web/src/api/queries.ts`**

```ts
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { isFinal } from "../lib/ingestion";
import { apiJson } from "./client";
import type {
  ChunkList,
  CollectionInfo,
  CollectionPage,
  DeletedDocument,
  DocumentInfo,
  DocumentPage,
  IngestionJob,
  MetricsSnapshot,
  ModelInfo,
  Readiness,
} from "./types";

const enc = encodeURIComponent;
export const DOCUMENTS_PAGE_SIZE = 50;

export const keys = {
  collections: ["collections"] as const,
  collection: (name: string) => ["collections", name] as const,
  documents: (name: string, offset: number) => ["collections", name, "documents", offset] as const,
  document: (name: string, id: string) => ["collections", name, "document", id] as const,
  chunks: (name: string, id: string) => ["collections", name, "document", id, "chunks"] as const,
  job: (id: string) => ["ingestion", id] as const,
  models: ["models"] as const,
  readiness: ["readiness"] as const,
  metrics: ["metrics"] as const,
};

export function useCollections() {
  return useQuery({
    queryKey: keys.collections,
    queryFn: () => apiJson<CollectionPage>("/collections?limit=500"),
  });
}

export function useCollection(name: string) {
  return useQuery({
    queryKey: keys.collection(name),
    queryFn: () => apiJson<CollectionInfo>(`/collections/${enc(name)}`),
  });
}

export function useDocuments(name: string, offset: number) {
  return useQuery({
    queryKey: keys.documents(name, offset),
    queryFn: () =>
      apiJson<DocumentPage>(
        `/collections/${enc(name)}/documents?limit=${DOCUMENTS_PAGE_SIZE}&offset=${offset}`,
      ),
    placeholderData: keepPreviousData,
  });
}

export function useDocument(name: string, id: string) {
  return useQuery({
    queryKey: keys.document(name, id),
    queryFn: () => apiJson<DocumentInfo>(`/collections/${enc(name)}/documents/${enc(id)}`),
  });
}

export function useChunks(name: string, id: string) {
  return useQuery({
    queryKey: keys.chunks(name, id),
    queryFn: () => apiJson<ChunkList>(`/collections/${enc(name)}/documents/${enc(id)}/chunks`),
  });
}

export function useCreateCollection() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (name: string) =>
      apiJson<CollectionInfo>("/collections", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name }),
      }),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.collections }),
  });
}

export function useDeleteCollection() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (name: string) => apiJson<void>(`/collections/${enc(name)}`, { method: "DELETE" }),
    onSuccess: (_result, name) => {
      client.removeQueries({ queryKey: keys.collection(name) });
      return client.invalidateQueries({ queryKey: keys.collections });
    },
  });
}

export function useDeleteDocument(name: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (id: string) =>
      apiJson<DeletedDocument>(`/collections/${enc(name)}/documents/${enc(id)}`, {
        method: "DELETE",
      }),
    onSuccess: (_result, id) => {
      client.removeQueries({ queryKey: keys.document(name, id) });
      return client.invalidateQueries({ queryKey: keys.collection(name) });
    },
  });
}

export function useUpload() {
  return useMutation({
    mutationFn: ({ collection, files }: { collection: string; files: File[] }) => {
      const form = new FormData();
      form.append("collection", collection);
      for (const file of files) {
        form.append("files", file, file.name);
      }
      return apiJson<IngestionJob>("/ingestion", { method: "POST", body: form });
    },
  });
}

/** Polls every second until the job is completed or failed, then refreshes collection data. */
export function useIngestionJob(id: string | null) {
  const client = useQueryClient();
  return useQuery({
    queryKey: keys.job(id ?? ""),
    enabled: id !== null,
    queryFn: async () => {
      const job = await apiJson<IngestionJob>(`/ingestion/${enc(id ?? "")}`);
      if (isFinal(job.status)) {
        void client.invalidateQueries({ queryKey: keys.collections });
      }
      return job;
    },
    refetchInterval: (query) => {
      const job = query.state.data;
      return job && isFinal(job.status) ? false : 1000;
    },
  });
}

export function useModels() {
  return useQuery({ queryKey: keys.models, queryFn: () => apiJson<ModelInfo>("/models") });
}

export function useReadiness() {
  return useQuery({
    queryKey: keys.readiness,
    queryFn: () => apiJson<Readiness>("/health/ready", {}, [503]),
  });
}

export function useMetrics() {
  return useQuery({ queryKey: keys.metrics, queryFn: () => apiJson<MetricsSnapshot>("/metrics") });
}
```

`isFinal` comes from Task 2; this file type-checks after Task 2 Step 3. Do not commit until then.

---

### Task 2: Formatting and ingestion helpers

**Files:**
- Create: `web/src/lib/format.ts`, `web/src/lib/format.test.ts`, `web/src/lib/ingestion.ts`, `web/src/lib/ingestion.test.ts`

- [ ] **Step 1: Write the failing tests**

`web/src/lib/format.test.ts`:

```ts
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
```

`web/src/lib/ingestion.test.ts`:

```ts
// @vitest-environment node
import { expect, test } from "vitest";
import type { IngestionJob } from "../api/types";
import { isFinal, isStalled, STALLED_AFTER_MS } from "./ingestion";

function job(status: IngestionJob["status"], updatedAt: string): IngestionJob {
  return {
    id: "j1",
    collection: "docs",
    status,
    total: 2,
    processed: 1,
    items: [],
    created_at: updatedAt,
    updated_at: updatedAt,
  };
}

test("completed and failed are final", () => {
  expect(isFinal("completed")).toBe(true);
  expect(isFinal("failed")).toBe(true);
  expect(isFinal("running")).toBe(false);
  expect(isFinal("queued")).toBe(false);
});

test("a running job with no update for 60 seconds is stalled", () => {
  const now = Date.parse("2026-12-01T10:01:01Z");
  expect(STALLED_AFTER_MS).toBe(60_000);
  expect(isStalled(job("running", "2026-12-01T10:00:00Z"), now)).toBe(true);
  expect(isStalled(job("running", "2026-12-01T10:00:30Z"), now)).toBe(false);
  expect(isStalled(job("queued", "2026-12-01T09:00:00Z"), now)).toBe(true);
  expect(isStalled(job("completed", "2026-12-01T09:00:00Z"), now)).toBe(false);
});
```

Run: `npm test -- src/lib/format.test.ts src/lib/ingestion.test.ts`
Expected: FAIL, cannot resolve `./format` and `./ingestion`.

- [ ] **Step 2: Implement `web/src/lib/format.ts`**

```ts
/** Display formatting for numbers, sizes, dates and page ranges. */

export function formatBytes(bytes: number): string {
  if (bytes < 1024) {
    return `${bytes} B`;
  }
  const units = ["KB", "MB", "GB"];
  let value = bytes / 1024;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value < 10 ? value.toFixed(1) : Math.round(value)} ${units[unit]}`;
}

const COUNT = new Intl.NumberFormat("en-US");

export function formatCount(value: number): string {
  return COUNT.format(value);
}

export function formatDateTime(iso: string, timeZone?: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return iso;
  }
  return new Intl.DateTimeFormat("en-GB", {
    dateStyle: "medium",
    timeStyle: "short",
    timeZone,
  }).format(date);
}

export function formatMs(ms: number): string {
  return `${ms < 10 ? ms.toFixed(1) : Math.round(ms)} ms`;
}

export function formatPages(start: number | null, end: number | null): string {
  if (start === null) {
    return "";
  }
  return end === null || end === start ? `p. ${start}` : `pp. ${start}–${end}`;
}
```

- [ ] **Step 3: Implement `web/src/lib/ingestion.ts`**

```ts
import type { IngestionJob, IngestionJobStatus } from "../api/types";

export const STALLED_AFTER_MS = 60_000;

export function isFinal(status: IngestionJobStatus): boolean {
  return status === "completed" || status === "failed";
}

/**
 * Jobs are stored in SQLite, but a job interrupted by a server restart stays queued or running.
 * One that has not changed for a minute is shown as stalled.
 */
export function isStalled(job: IngestionJob, now: number = Date.now()): boolean {
  if (isFinal(job.status)) {
    return false;
  }
  const updated = Date.parse(job.updated_at);
  return Number.isFinite(updated) && now - updated > STALLED_AFTER_MS;
}
```

- [ ] **Step 4: Run all checks and commit Tasks 1 and 2**

Run: `npm run lint && npm run typecheck && npm test`
Expected: all pass (new: 1 client test, 12 format tests, 2 ingestion tests).

```bash
git add web/src
git commit -m "Add the console's query hooks, API types and formatting helpers"
```

---

### Task 3: Shared components and the API mock

**Files:**
- Create: `web/src/components/ErrorNotice.tsx`, `CopyButton.tsx`, `EmptyState.tsx`, `Skeleton.tsx`, `StatusBadge.tsx`, `ConfirmByName.tsx`, `web/src/components/shared.test.tsx`, `web/src/styles/components.css`, `web/src/test/fixtures.ts`
- Modify: `web/src/test/fetch.ts`, `web/src/main.tsx`, `web/src/components/CollectionSelect.tsx`

- [ ] **Step 1: Add `mockApi` to `web/src/test/fetch.ts`**

Append:

```ts
type Handler = (
  request: RecordedRequest,
  match: RegExpMatchArray,
) => Response | Promise<Response>;

/**
 * Route API requests by method and path (without the /api/v1 prefix). Unmatched requests answer
 * 418 so the query client does not retry them as it would a 5xx.
 */
export function mockApi(routes: Array<[method: string, path: RegExp, handler: Handler]>) {
  return mockFetch((request) => {
    const path = request.url.replace(/^\/api\/v1/, "");
    for (const [method, pattern, handler] of routes) {
      const match = path.match(pattern);
      if (match && method === request.method) {
        return handler(request, match);
      }
    }
    return jsonResponse(
      {
        error: {
          code: "not_mocked",
          message: `${request.method} ${path} is not mocked`,
          request_id: null,
        },
      },
      418,
    );
  });
}
```

- [ ] **Step 2: Create shared fixtures `web/src/test/fixtures.ts`**

```ts
import type {
  CollectionInfo,
  DocumentChunk,
  DocumentInfo,
  IngestionJob,
  ModelInfo,
  Page,
} from "../api/types";

export function page<T>(items: T[], nextOffset: number | null = null, limit = 50): Page<T> {
  return { items, limit, offset: 0, next_offset: nextOffset };
}

export const HANDBOOK: CollectionInfo = {
  name: "handbook",
  embedding_provider: "fastembed",
  embedding_model: "BAAI/bge-small-en-v1.5",
  dimension: 384,
  metric: "cosine",
  created_at: "2026-11-30T10:00:00Z",
  document_count: 2,
  chunk_count: 7,
};

export const ERRORS_DOC: DocumentInfo = {
  id: "doc-errors",
  collection: "handbook",
  source_key: "errors.md",
  title: "Errors",
  source_uri: "errors.md",
  mime_type: "text/markdown",
  fingerprint: "f1e2d3",
  version: 2,
  size_bytes: 1536,
  chunk_count: 2,
  metadata: { team: "net" },
  created_at: "2026-11-30T10:00:00Z",
  updated_at: "2026-11-30T11:00:00Z",
};

export const ERRORS_CHUNKS: DocumentChunk[] = [0, 1].map((ordinal) => ({
  id: `chunk-${ordinal}`,
  collection: "handbook",
  text:
    ordinal === 0
      ? "ECONNRESET means the peer reset the TCP connection."
      : "ETIMEDOUT means the peer did not answer in time.",
  metadata: {
    document_id: "doc-errors",
    document_title: "Errors",
    document_version: 2,
    source_uri: "errors.md",
    mime_type: "text/markdown",
    ordinal,
    strategy: "structure",
    token_count: 12,
    location: {
      char_start: ordinal * 60,
      char_end: ordinal * 60 + 52,
      page_start: null,
      page_end: null,
      heading_path: ["Errors", ordinal === 0 ? "Connection" : "Timeouts"],
      label: null,
    },
    parent_id: null,
    user: {},
  },
}));

export function job(overrides: Partial<IngestionJob> = {}): IngestionJob {
  const now = new Date().toISOString();
  return {
    id: "job-1",
    collection: "handbook",
    status: "running",
    total: 2,
    processed: 0,
    items: [],
    created_at: now,
    updated_at: now,
    ...overrides,
  };
}

export const MODELS: ModelInfo = {
  embedding: { provider: "fastembed", model: "BAAI/bge-small-en-v1.5", dimension: 384 },
  reranker: null,
  generation: { provider: "ollama", model: "qwen2.5:3b", remote: false },
};
```

- [ ] **Step 3: Write the failing component tests**

`web/src/components/shared.test.tsx`:

```tsx
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, test, vi } from "vitest";
import { ApiError } from "../api/errors";
import { ConfirmByName } from "./ConfirmByName";
import { EmptyState } from "./EmptyState";
import { ErrorNotice } from "./ErrorNotice";
import { StatusBadge } from "./StatusBadge";

describe("ErrorNotice", () => {
  test("shows the server message, its code and the request ID", () => {
    const error = new ApiError({
      status: 404,
      code: "collection_not_found",
      message: "Collection 'x' does not exist.",
      requestId: "req-42",
    });
    render(<ErrorNotice error={error} />);
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("Collection 'x' does not exist.");
    expect(alert).toHaveTextContent("collection_not_found");
    expect(alert).toHaveTextContent("req-42");
  });

  test("uses plain titles for network and rate-limit errors", () => {
    const offline = new ApiError({
      status: 0,
      code: "network_error",
      message: "Can't reach the server.",
      requestId: null,
    });
    const { unmount } = render(<ErrorNotice error={offline} />);
    expect(screen.getByRole("alert")).toHaveTextContent("Can't reach the server");
    unmount();
    const limited = new ApiError({
      status: 429,
      code: "rate_limited",
      message: "rate limit exceeded; retry later",
      requestId: "r",
    });
    render(<ErrorNotice error={limited} />);
    expect(screen.getByRole("alert")).toHaveTextContent("Rate limited, retry in a moment");
  });

  test("offers a retry button when given one", async () => {
    const retry = vi.fn();
    render(<ErrorNotice error={new Error("boom")} onRetry={retry} />);
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(retry).toHaveBeenCalledOnce();
  });
});

test("EmptyState renders a titled region with an action", () => {
  render(
    <EmptyState title="Create your first collection" action={<button>Go</button>}>
      Collections hold documents.
    </EmptyState>,
  );
  expect(screen.getByRole("region", { name: "Create your first collection" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Go" })).toBeInTheDocument();
});

test("StatusBadge exposes its tone as a class", () => {
  render(<StatusBadge tone="danger">Rejected</StatusBadge>);
  expect(screen.getByText("Rejected")).toHaveClass("badge", "badge-danger");
});

describe("ConfirmByName", () => {
  test("confirms only after the exact name is typed", async () => {
    const confirm = vi.fn();
    render(
      <ConfirmByName
        name="handbook"
        action="Delete collection"
        consequence="This removes all of its documents, chunks and vectors."
        onConfirm={confirm}
        onCancel={() => {}}
      />,
    );
    const button = screen.getByRole("button", { name: "Delete collection" });
    expect(button).toBeDisabled();
    await userEvent.type(screen.getByLabelText("Type handbook to confirm"), "handboo");
    expect(button).toBeDisabled();
    await userEvent.type(screen.getByLabelText("Type handbook to confirm"), "k");
    await userEvent.click(button);
    expect(confirm).toHaveBeenCalledOnce();
  });

  test("cancel calls onCancel", async () => {
    const cancel = vi.fn();
    render(
      <ConfirmByName
        name="handbook"
        action="Delete collection"
        consequence="x"
        onConfirm={() => {}}
        onCancel={cancel}
      />,
    );
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(cancel).toHaveBeenCalledOnce();
  });
});
```

Run: `npm test -- src/components/shared.test.tsx`
Expected: FAIL, cannot resolve `./ConfirmByName`.

- [ ] **Step 4: Implement the components**

`web/src/components/CopyButton.tsx`:

```tsx
import { useState } from "react";

/** Copies `text`; renders nothing where the Clipboard API is unavailable (non-secure origins). */
export function CopyButton({ text, label }: { text: string; label: string }) {
  const [copied, setCopied] = useState(false);
  if (typeof navigator === "undefined" || !navigator.clipboard) {
    return null;
  }
  return (
    <button
      type="button"
      className="ghost"
      aria-label={label}
      onClick={() => {
        void navigator.clipboard.writeText(text).then(() => {
          setCopied(true);
          window.setTimeout(() => setCopied(false), 1500);
        });
      }}
    >
      {copied ? "Copied" : "Copy"}
    </button>
  );
}
```

`web/src/components/ErrorNotice.tsx`:

```tsx
import { ApiError } from "../api/errors";
import { CopyButton } from "./CopyButton";

const TITLES: Record<string, string> = {
  network_error: "Can't reach the server",
  rate_limited: "Rate limited, retry in a moment",
};

export function ErrorNotice({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const api = error instanceof ApiError ? error : null;
  const message = error instanceof Error ? error.message : String(error);
  const title = (api && TITLES[api.code]) ?? message;
  return (
    <div role="alert" className="notice notice-error">
      <p className="notice-title">{title}</p>
      {api && (
        <p className="notice-meta">
          <code className="mono">{api.code}</code>
          {api.requestId && (
            <>
              {" · Request ID "}
              <code className="mono">{api.requestId}</code>
              <CopyButton text={api.requestId} label="Copy request ID" />
            </>
          )}
        </p>
      )}
      {onRetry && (
        <button type="button" onClick={onRetry}>
          Try again
        </button>
      )}
    </div>
  );
}
```

`web/src/components/EmptyState.tsx`:

```tsx
import { useId, type ReactNode } from "react";

export function EmptyState({
  title,
  children,
  action,
}: {
  title: string;
  children?: ReactNode;
  action?: ReactNode;
}) {
  const id = useId();
  return (
    <section className="empty-state" aria-labelledby={id}>
      <h2 id={id}>{title}</h2>
      {children && <p>{children}</p>}
      {action}
    </section>
  );
}
```

`web/src/components/Skeleton.tsx`:

```tsx
export function Skeleton({ rows = 3 }: { rows?: number }) {
  return (
    <div className="skeleton" role="status" aria-label="Loading">
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className="skeleton-row" />
      ))}
    </div>
  );
}
```

`web/src/components/StatusBadge.tsx`:

```tsx
import type { ReactNode } from "react";

export type Tone = "success" | "warning" | "danger" | "neutral";

export function StatusBadge({ tone, children }: { tone: Tone; children: ReactNode }) {
  return <span className={`badge badge-${tone}`}>{children}</span>;
}
```

`web/src/components/ConfirmByName.tsx`:

```tsx
import { useId, useState, type FormEvent } from "react";

/** Destructive confirmation: the user types `name` before `action` runs. */
export function ConfirmByName({
  name,
  action,
  consequence,
  pending = false,
  onConfirm,
  onCancel,
}: {
  name: string;
  action: string;
  consequence: string;
  pending?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const id = useId();
  const [typed, setTyped] = useState("");
  const matches = typed === name;

  function submit(event: FormEvent) {
    event.preventDefault();
    if (matches && !pending) {
      onConfirm();
    }
  }

  return (
    <form className="confirm" onSubmit={submit}>
      <p>
        {consequence} This can't be undone.
      </p>
      <label htmlFor={id}>Type {name} to confirm</label>
      <input
        id={id}
        value={typed}
        autoComplete="off"
        spellCheck={false}
        onChange={(event) => setTyped(event.target.value)}
      />
      <button type="submit" className="danger" disabled={!matches || pending}>
        {action}
      </button>
      <button type="button" onClick={onCancel}>
        Cancel
      </button>
    </form>
  );
}
```

`web/src/styles/components.css`:

```css
.page-header {
  display: flex;
  align-items: baseline;
  gap: var(--space-4);
  margin-bottom: var(--space-4);
}

.page-header h1 {
  margin: 0;
}

.page-summary {
  color: var(--text-secondary);
}

.breadcrumb {
  color: var(--text-secondary);
  margin-bottom: var(--space-2);
}

section + section {
  margin-top: var(--space-8);
}

button.ghost {
  background: transparent;
  border-color: transparent;
  color: var(--accent);
}

button.ghost:hover {
  background: var(--panel);
}

button.danger {
  background: var(--danger);
  border-color: var(--danger);
  color: var(--on-accent);
}

button:disabled {
  cursor: not-allowed;
  opacity: 0.6;
}

.data-table {
  width: 100%;
  border-collapse: collapse;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-panel);
}

.data-table th,
.data-table td {
  text-align: left;
  padding: var(--space-2) var(--space-3);
  border-bottom: 1px solid var(--border);
  vertical-align: top;
}

.data-table th {
  color: var(--text-secondary);
  font-weight: var(--weight-medium);
}

.data-table .num {
  text-align: right;
  font-variant-numeric: tabular-nums;
}

.pager {
  display: flex;
  align-items: center;
  gap: var(--space-3);
  margin-top: var(--space-3);
  color: var(--text-secondary);
}

.inline-form {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-2) var(--space-3);
  margin-bottom: var(--space-6);
}

.hint {
  color: var(--text-muted);
  flex-basis: 100%;
}

.field-error {
  color: var(--danger);
  flex-basis: 100%;
}

.notice {
  padding: var(--space-3) var(--space-4);
  border-radius: var(--radius-panel);
  border: 1px solid var(--border-strong);
  background: var(--surface);
  margin: var(--space-3) 0;
}

.notice-error {
  border-color: var(--danger);
}

.notice-title {
  margin: 0;
  font-weight: var(--weight-medium);
}

.notice-meta {
  margin: var(--space-1) 0 0;
  color: var(--text-secondary);
}

.network-banner {
  padding: var(--space-2) var(--space-4);
  background: var(--surface);
  border-bottom: 1px solid var(--warning);
  color: var(--warning);
}

.empty-state {
  padding: var(--space-6);
  border: 1px dashed var(--border-strong);
  border-radius: var(--radius-panel);
  background: var(--surface);
}

.empty-state p {
  color: var(--text-secondary);
}

.skeleton-row {
  height: 32px;
  margin-bottom: var(--space-2);
  border-radius: var(--radius-control);
  background: var(--panel);
}

.badge {
  display: inline-block;
  padding: 0 var(--space-2);
  border: 1px solid currentColor;
  border-radius: var(--radius-control);
  font-size: var(--text-xs);
  line-height: 1.6;
  white-space: nowrap;
}

.badge-success {
  color: var(--success);
}

.badge-warning {
  color: var(--warning);
}

.badge-danger {
  color: var(--danger);
}

.badge-neutral {
  color: var(--text-secondary);
}

.confirm {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-2) var(--space-3);
  padding: var(--space-3);
  border: 1px solid var(--danger);
  border-radius: var(--radius-panel);
  background: var(--surface);
}

.confirm p {
  margin: 0;
  flex-basis: 100%;
}

.meta-list {
  display: grid;
  grid-template-columns: max-content 1fr;
  gap: var(--space-1) var(--space-6);
  margin: 0 0 var(--space-6);
}

.meta-list dt {
  color: var(--text-secondary);
}

.meta-list dd {
  margin: 0;
}

.chunk-list {
  list-style: none;
  padding: 0;
  margin: 0;
}

.chunk-list li {
  padding: var(--space-3) var(--space-4);
  margin-bottom: var(--space-2);
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-panel);
}

.chunk-meta {
  color: var(--text-muted);
  margin: 0 0 var(--space-2);
}

.chunk-text {
  margin: 0;
  white-space: pre-wrap;
  max-width: 70ch;
  font-size: var(--text-md);
  line-height: 1.6;
}

.drop-zone {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-2) var(--space-3);
  padding: var(--space-6);
  border: 2px dashed var(--control-border);
  border-radius: var(--radius-panel);
  background: var(--surface);
}

.drop-zone.dragging {
  border-color: var(--accent);
  background: var(--cite-bg);
}

.file-list {
  list-style: none;
  padding: 0;
  margin: var(--space-3) 0;
}

.file-list li {
  display: flex;
  gap: var(--space-3);
  align-items: center;
}

progress {
  width: 100%;
  max-width: 480px;
  accent-color: var(--accent);
}
```

- [ ] **Step 5: Load the styles and use the hook in the selector**

In `web/src/main.tsx`, add `import "./styles/components.css";` after `import "./styles/base.css";`.

Replace `web/src/components/CollectionSelect.tsx`:

```tsx
import { useCollections } from "../api/queries";
import { useCollectionParam } from "../hooks/useCollectionParam";

export function CollectionSelect() {
  const [collection, setCollection] = useCollectionParam();
  const { data, isPending } = useCollections();
  const names = data?.items.map((c) => c.name) ?? [];
  return (
    <label className="shell-field">
      <span>Collection</span>
      <select
        value={collection ?? ""}
        onChange={(event) => setCollection(event.target.value || null)}
        aria-busy={isPending}
      >
        <option value="">{isPending ? "Loading…" : "Choose a collection"}</option>
        {names.map((name) => (
          <option key={name} value={name}>
            {name}
          </option>
        ))}
      </select>
    </label>
  );
}
```

- [ ] **Step 6: Run the checks and commit**

Run: `npm run lint && npm run typecheck && npm test`
Expected: all pass (shared: 7 tests).

```bash
git add web/src
git commit -m "Add the console's shared notices, badges, confirmations and API mock"
```

---

### Task 4: Network banner

**Files:**
- Create: `web/src/components/NetworkBanner.tsx`, `web/src/components/NetworkBanner.test.tsx`
- Modify: `web/src/components/AppShell.tsx`

- [ ] **Step 1: Write the failing test**

`web/src/components/NetworkBanner.test.tsx`:

```tsx
import { screen, waitFor } from "@testing-library/react";
import { expect, test } from "vitest";
import { page } from "../test/fixtures";
import { jsonResponse, mockFetch } from "../test/fetch";
import { renderApp } from "../test/render";

test("shows a banner while the server is unreachable and hides it once a request succeeds", async () => {
  let online = false;
  mockFetch(() => {
    if (!online) {
      throw new TypeError("Failed to fetch");
    }
    return jsonResponse(page([]));
  });
  const { client } = renderApp("/collections");
  expect(await screen.findByText("Can't reach the server. Retrying…")).toBeInTheDocument();
  online = true;
  await client.refetchQueries();
  await waitFor(() =>
    expect(screen.queryByText("Can't reach the server. Retrying…")).not.toBeInTheDocument(),
  );
});
```

Run: `npm test -- src/components/NetworkBanner.test.tsx`
Expected: FAIL, the banner text is never found.

- [ ] **Step 2: Implement `web/src/components/NetworkBanner.tsx`**

```tsx
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { ApiError } from "../api/errors";

/** Shown while reads fail with network errors; reads keep retrying with backoff meanwhile. */
export function NetworkBanner() {
  const client = useQueryClient();
  const [offline, setOffline] = useState(false);

  useEffect(
    () =>
      client.getQueryCache().subscribe((event) => {
        if (event.type !== "updated") {
          return;
        }
        const state = event.query.state;
        const reason = state.fetchFailureReason ?? state.error;
        if (reason instanceof ApiError && reason.status === 0) {
          setOffline(true);
        } else if (state.status === "success" && state.fetchFailureCount === 0) {
          setOffline(false);
        }
      }),
    [client],
  );

  if (!offline) {
    return null;
  }
  return (
    <div role="status" className="network-banner">
      Can't reach the server. Retrying…
    </div>
  );
}
```

- [ ] **Step 3: Mount it in the shell**

In `web/src/components/AppShell.tsx`, import it (`import { NetworkBanner } from "./NetworkBanner";`) and render `<NetworkBanner />` directly after the closing `</header>`.

- [ ] **Step 4: Run and commit**

Run: `npm run lint && npm run typecheck && npm test`
Expected: all pass.

```bash
git add web/src
git commit -m "Show a banner while the console cannot reach the server"
```

---

### Task 5: Collections screen

**Files:**
- Replace: `web/src/pages/CollectionsPage.tsx`
- Create: `web/src/pages/CollectionsPage.test.tsx`

- [ ] **Step 1: Write the failing tests**

`web/src/pages/CollectionsPage.test.tsx`:

```tsx
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, test } from "vitest";
import type { CollectionInfo } from "../api/types";
import { expectNoAxeViolations } from "../test/axe";
import { jsonResponse, mockApi } from "../test/fetch";
import { HANDBOOK, page } from "../test/fixtures";
import { renderApp } from "../test/render";

function api(initial: CollectionInfo[]) {
  let collections = [...initial];
  return mockApi([
    ["GET", /^\/collections\?/, () => jsonResponse(page(collections, null, 500))],
    [
      "POST",
      /^\/collections$/,
      (request) => {
        const { name } = JSON.parse(String(request.body)) as { name: string };
        if (collections.some((c) => c.name === name)) {
          return jsonResponse(
            {
              error: {
                code: "conflict",
                message: `Collection '${name}' already exists.`,
                request_id: "r1",
              },
            },
            409,
          );
        }
        const created = { ...HANDBOOK, name, document_count: 0, chunk_count: 0 };
        collections = [...collections, created];
        return jsonResponse(created, 201);
      },
    ],
    [
      "DELETE",
      /^\/collections\/([^/?]+)$/,
      (_request, match) => {
        collections = collections.filter((c) => c.name !== decodeURIComponent(match[1] ?? ""));
        return new Response(null, { status: 204 });
      },
    ],
  ]);
}

describe("CollectionsPage", () => {
  test("lists collections with counts and links", async () => {
    api([HANDBOOK]);
    renderApp("/collections");
    const table = await screen.findByRole("table", { name: "Collections" });
    const row = within(table).getByRole("row", { name: /handbook/ });
    expect(within(row).getByRole("link", { name: "handbook" })).toHaveAttribute(
      "href",
      "/collections/handbook?collection=handbook",
    );
    expect(row).toHaveTextContent("fastembed:BAAI/bge-small-en-v1.5");
    expect(row).toHaveTextContent("384");
  });

  test("shows an empty state when there are no collections", async () => {
    api([]);
    renderApp("/collections");
    expect(
      await screen.findByRole("region", { name: "Create your first collection" }),
    ).toBeInTheDocument();
  });

  test("creates a collection and makes it the active one", async () => {
    api([]);
    const { router } = renderApp("/collections");
    await userEvent.type(await screen.findByLabelText("New collection"), "notes");
    await userEvent.click(screen.getByRole("button", { name: "Create collection" }));
    expect(await screen.findByRole("link", { name: "notes" })).toBeInTheDocument();
    expect(router.state.location.search).toBe("?collection=notes");
    expect(screen.getByLabelText("New collection")).toHaveValue("");
  });

  test("validates the name before sending and shows server errors next to the field", async () => {
    api([HANDBOOK]);
    renderApp("/collections");
    const field = await screen.findByLabelText("New collection");
    await userEvent.type(field, "Bad Name");
    await userEvent.click(screen.getByRole("button", { name: "Create collection" }));
    expect(screen.getByRole("alert")).toHaveTextContent("lowercase letters");
    await userEvent.clear(field);
    await userEvent.type(field, "handbook");
    await userEvent.click(screen.getByRole("button", { name: "Create collection" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Collection 'handbook' already exists.",
    );
  });

  test("deletes a collection after typing its name", async () => {
    api([HANDBOOK]);
    renderApp("/collections?collection=handbook");
    await userEvent.click(await screen.findByRole("button", { name: "Delete handbook" }));
    await userEvent.type(screen.getByLabelText("Type handbook to confirm"), "handbook");
    await userEvent.click(screen.getByRole("button", { name: "Delete collection" }));
    await waitFor(() => expect(screen.queryByRole("link", { name: "handbook" })).toBeNull());
    expect(
      await screen.findByRole("region", { name: "Create your first collection" }),
    ).toBeInTheDocument();
  });

  test("has no accessibility violations", async () => {
    api([HANDBOOK]);
    const { container } = renderApp("/collections");
    await screen.findByRole("table", { name: "Collections" });
    await expectNoAxeViolations(container);
  });
});
```

Run: `npm test -- src/pages/CollectionsPage.test.tsx`
Expected: FAIL, no table named "Collections".

- [ ] **Step 2: Implement `web/src/pages/CollectionsPage.tsx`**

```tsx
import { Fragment, useState, type FormEvent } from "react";
import { Link } from "react-router";
import { ApiError } from "../api/errors";
import { useCollections, useCreateCollection, useDeleteCollection } from "../api/queries";
import { ConfirmByName } from "../components/ConfirmByName";
import { EmptyState } from "../components/EmptyState";
import { ErrorNotice } from "../components/ErrorNotice";
import { Skeleton } from "../components/Skeleton";
import { useCollectionParam } from "../hooks/useCollectionParam";
import { formatCount, formatDateTime } from "../lib/format";

const NAME = /^[a-z0-9][a-z0-9_-]{0,62}$/;
const NAME_RULE =
  "Use 1–63 lowercase letters, digits, '_' or '-', starting with a letter or digit.";

function collectionLink(name: string): string {
  const enc = encodeURIComponent(name);
  return `/collections/${enc}?collection=${enc}`;
}

function CreateCollectionForm() {
  const create = useCreateCollection();
  const [, setCollection] = useCollectionParam();
  const [name, setName] = useState("");
  const [localError, setLocalError] = useState<string | null>(null);
  const serverError = create.error instanceof ApiError ? create.error.message : null;
  const error = localError ?? serverError;

  function submit(event: FormEvent) {
    event.preventDefault();
    const value = name.trim();
    if (!value) {
      setLocalError("Enter a collection name.");
      return;
    }
    if (!NAME.test(value)) {
      setLocalError(NAME_RULE);
      return;
    }
    create.mutate(value, {
      onSuccess: (info) => {
        setName("");
        setCollection(info.name);
      },
    });
  }

  return (
    <form className="inline-form" onSubmit={submit}>
      <label htmlFor="new-collection">New collection</label>
      <input
        id="new-collection"
        value={name}
        placeholder="handbook"
        autoComplete="off"
        spellCheck={false}
        aria-invalid={error ? true : undefined}
        aria-describedby={error ? "new-collection-error" : "new-collection-hint"}
        onChange={(event) => {
          setName(event.target.value);
          setLocalError(null);
          create.reset();
        }}
      />
      <button type="submit" className="primary" disabled={create.isPending}>
        Create collection
      </button>
      {error ? (
        <span id="new-collection-error" role="alert" className="field-error">
          {error}
        </span>
      ) : (
        <span id="new-collection-hint" className="hint">
          Uses the server's current embedding model. {NAME_RULE}
        </span>
      )}
    </form>
  );
}

export function CollectionsPage() {
  const collections = useCollections();
  const remove = useDeleteCollection();
  const [active, setActive] = useCollectionParam();
  const [deleting, setDeleting] = useState<string | null>(null);

  function confirmDelete(name: string) {
    remove.mutate(name, {
      onSuccess: () => {
        setDeleting(null);
        if (active === name) {
          setActive(null);
        }
      },
    });
  }

  let body;
  if (collections.isPending) {
    body = <Skeleton rows={4} />;
  } else if (collections.isError) {
    body = (
      <ErrorNotice error={collections.error} onRetry={() => void collections.refetch()} />
    );
  } else if (collections.data.items.length === 0) {
    body = (
      <EmptyState title="Create your first collection">
        A collection holds documents indexed with one embedding model. Name it above, then upload
        documents on the Ingestion page.
      </EmptyState>
    );
  } else {
    body = (
      <table className="data-table">
        <caption className="visually-hidden">Collections</caption>
        <thead>
          <tr>
            <th scope="col">Name</th>
            <th scope="col">Embedding model</th>
            <th scope="col" className="num">
              Dimension
            </th>
            <th scope="col" className="num">
              Documents
            </th>
            <th scope="col" className="num">
              Chunks
            </th>
            <th scope="col">Created</th>
            <th scope="col">
              <span className="visually-hidden">Actions</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {collections.data.items.map((c) => (
            <Fragment key={c.name}>
              <tr>
                <td>
                  <Link to={collectionLink(c.name)}>{c.name}</Link>
                </td>
                <td className="mono">
                  {c.embedding_provider}:{c.embedding_model}
                </td>
                <td className="num">{c.dimension}</td>
                <td className="num">{formatCount(c.document_count)}</td>
                <td className="num">{formatCount(c.chunk_count)}</td>
                <td>{formatDateTime(c.created_at)}</td>
                <td>
                  <button
                    type="button"
                    className="ghost"
                    aria-label={`Delete ${c.name}`}
                    onClick={() => setDeleting(c.name)}
                  >
                    Delete
                  </button>
                </td>
              </tr>
              {deleting === c.name && (
                <tr>
                  <td colSpan={7}>
                    <ConfirmByName
                      name={c.name}
                      action="Delete collection"
                      consequence={`Deleting ${c.name} removes all of its documents, chunks and vectors.`}
                      pending={remove.isPending}
                      onConfirm={() => confirmDelete(c.name)}
                      onCancel={() => setDeleting(null)}
                    />
                  </td>
                </tr>
              )}
            </Fragment>
          ))}
        </tbody>
      </table>
    );
  }

  return (
    <>
      <div className="page-header">
        <h1>Collections</h1>
      </div>
      <CreateCollectionForm />
      {remove.isError && <ErrorNotice error={remove.error} />}
      {body}
    </>
  );
}
```

- [ ] **Step 3: Run and commit**

Run: `npm run lint && npm run typecheck && npm test`
Expected: all pass (collections: 6 tests).

```bash
git add web/src
git commit -m "Build the console's collections screen"
```

---

### Task 6: Collection (documents) screen

**Files:**
- Create: `web/src/pages/CollectionPage.tsx`, `web/src/pages/CollectionPage.test.tsx`
- Modify: `web/src/routes.tsx`

- [ ] **Step 1: Add the route**

In `web/src/routes.tsx`, import `CollectionPage` and `DocumentPage` (the latter is created in Task 7; add its import and route now and create a temporary `export function DocumentPage() { return <h1>Document</h1>; }` in `web/src/pages/DocumentPage.tsx` so the build passes). Add the children after `collections`:

```tsx
      { path: "collections/:name", element: <CollectionPage /> },
      { path: "collections/:name/documents/:id", element: <DocumentPage /> },
```

- [ ] **Step 2: Write the failing tests**

`web/src/pages/CollectionPage.test.tsx`:

```tsx
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, test } from "vitest";
import type { DocumentInfo } from "../api/types";
import { expectNoAxeViolations } from "../test/axe";
import { jsonResponse, mockApi } from "../test/fetch";
import { ERRORS_DOC, HANDBOOK, page } from "../test/fixtures";
import { renderApp } from "../test/render";

function docs(count: number): DocumentInfo[] {
  return Array.from({ length: count }, (_, i) => ({
    ...ERRORS_DOC,
    id: `doc-${i}`,
    title: `Document ${i}`,
  }));
}

function api(documents: DocumentInfo[]) {
  return mockApi([
    ["GET", /^\/collections\?/, () => jsonResponse(page([HANDBOOK], null, 500))],
    [
      "GET",
      /^\/collections\/handbook$/,
      () => jsonResponse({ ...HANDBOOK, document_count: documents.length }),
    ],
    [
      "GET",
      /^\/collections\/handbook\/documents\?limit=50&offset=(\d+)$/,
      (_request, match) => {
        const offset = Number(match[1]);
        const slice = documents.slice(offset, offset + 50);
        return jsonResponse({
          items: slice,
          limit: 50,
          offset,
          next_offset: slice.length === 50 ? offset + 50 : null,
        });
      },
    ],
    [
      "GET",
      /^\/collections\/missing$/,
      () =>
        jsonResponse(
          {
            error: {
              code: "collection_not_found",
              message: "Collection 'missing' does not exist.",
              request_id: "r9",
            },
          },
          404,
        ),
    ],
  ]);
}

describe("CollectionPage", () => {
  test("shows the collection summary and its documents", async () => {
    api([ERRORS_DOC]);
    renderApp("/collections/handbook?collection=handbook");
    expect(await screen.findByRole("heading", { name: "handbook" })).toBeInTheDocument();
    const table = await screen.findByRole("table", { name: "Documents in handbook" });
    const row = within(table).getByRole("row", { name: /Errors/ });
    expect(within(row).getByRole("link", { name: "Errors" })).toHaveAttribute(
      "href",
      "/collections/handbook/documents/doc-errors?collection=handbook",
    );
    expect(row).toHaveTextContent("text/markdown");
    expect(row).toHaveTextContent("1.5 KB");
  });

  test("pages through documents and keeps the offset in the URL", async () => {
    api(docs(60));
    const { router } = renderApp("/collections/handbook?collection=handbook");
    await screen.findByRole("link", { name: "Document 0" });
    expect(screen.getByText("Showing 1–50")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Next page" }));
    expect(await screen.findByRole("link", { name: "Document 50" })).toBeInTheDocument();
    expect(screen.getByText("Showing 51–60")).toBeInTheDocument();
    expect(router.state.location.search).toBe("?collection=handbook&offset=50");
    await userEvent.click(screen.getByRole("button", { name: "Previous page" }));
    expect(await screen.findByRole("link", { name: "Document 0" })).toBeInTheDocument();
  });

  test("an empty collection points to ingestion", async () => {
    api([]);
    renderApp("/collections/handbook?collection=handbook");
    const empty = await screen.findByRole("region", { name: "Upload documents to handbook" });
    expect(within(empty).getByRole("link", { name: "Go to ingestion" })).toHaveAttribute(
      "href",
      "/ingestion?collection=handbook",
    );
  });

  test("a missing collection shows the server's error", async () => {
    api([]);
    renderApp("/collections/missing");
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Collection 'missing' does not exist.",
    );
  });

  test("has no accessibility violations", async () => {
    api([ERRORS_DOC]);
    const { container } = renderApp("/collections/handbook?collection=handbook");
    await screen.findByRole("table", { name: "Documents in handbook" });
    await expectNoAxeViolations(container);
  });
});
```

Run: `npm test -- src/pages/CollectionPage.test.tsx`
Expected: FAIL, cannot resolve `./CollectionPage` from `routes.tsx` (or no heading).

- [ ] **Step 3: Implement `web/src/pages/CollectionPage.tsx`**

```tsx
import { Link, useParams, useSearchParams } from "react-router";
import { DOCUMENTS_PAGE_SIZE, useCollection, useDocuments } from "../api/queries";
import { EmptyState } from "../components/EmptyState";
import { ErrorNotice } from "../components/ErrorNotice";
import { Skeleton } from "../components/Skeleton";
import { formatBytes, formatCount, formatDateTime } from "../lib/format";

export function CollectionPage() {
  const { name = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const offset = Math.max(0, Number(params.get("offset") ?? "0") || 0);
  const collection = useCollection(name);
  const documents = useDocuments(name, offset);
  const enc = encodeURIComponent(name);
  const query = `?collection=${enc}`;

  function goTo(nextOffset: number) {
    setParams((current) => {
      const next = new URLSearchParams(current);
      if (nextOffset > 0) {
        next.set("offset", String(nextOffset));
      } else {
        next.delete("offset");
      }
      return next;
    });
  }

  if (collection.isError) {
    return (
      <>
        <nav aria-label="Breadcrumb" className="breadcrumb">
          <Link to="/collections">Collections</Link>
        </nav>
        <ErrorNotice error={collection.error} onRetry={() => void collection.refetch()} />
      </>
    );
  }

  let body;
  if (documents.isPending) {
    body = <Skeleton rows={6} />;
  } else if (documents.isError) {
    body = <ErrorNotice error={documents.error} onRetry={() => void documents.refetch()} />;
  } else if (documents.data.items.length === 0 && offset === 0) {
    body = (
      <EmptyState
        title={`Upload documents to ${name}`}
        action={<Link to={`/ingestion${query}`}>Go to ingestion</Link>}
      >
        Documents you upload are parsed, chunked and indexed into this collection.
      </EmptyState>
    );
  } else {
    const items = documents.data.items;
    body = (
      <>
        <table className="data-table">
          <caption className="visually-hidden">Documents in {name}</caption>
          <thead>
            <tr>
              <th scope="col">Title</th>
              <th scope="col">Type</th>
              <th scope="col" className="num">
                Version
              </th>
              <th scope="col" className="num">
                Chunks
              </th>
              <th scope="col" className="num">
                Size
              </th>
              <th scope="col">Updated</th>
            </tr>
          </thead>
          <tbody>
            {items.map((d) => (
              <tr key={d.id}>
                <td>
                  <Link to={`/collections/${enc}/documents/${encodeURIComponent(d.id)}${query}`}>
                    {d.title}
                  </Link>
                </td>
                <td className="mono">{d.mime_type}</td>
                <td className="num">{d.version}</td>
                <td className="num">{formatCount(d.chunk_count)}</td>
                <td className="num">{formatBytes(d.size_bytes)}</td>
                <td>{formatDateTime(d.updated_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <div className="pager">
          <span>
            Showing {offset + 1}–{offset + items.length}
          </span>
          <button
            type="button"
            aria-label="Previous page"
            disabled={offset === 0}
            onClick={() => goTo(Math.max(0, offset - DOCUMENTS_PAGE_SIZE))}
          >
            Previous
          </button>
          <button
            type="button"
            aria-label="Next page"
            disabled={documents.data.next_offset === null}
            onClick={() => goTo(documents.data.next_offset ?? offset)}
          >
            Next
          </button>
        </div>
      </>
    );
  }

  const info = collection.data;
  return (
    <>
      <nav aria-label="Breadcrumb" className="breadcrumb">
        <Link to={`/collections${query}`}>Collections</Link> / {name}
      </nav>
      <div className="page-header">
        <h1>{name}</h1>
        {info && (
          <span className="page-summary">
            {formatCount(info.document_count)} documents · {formatCount(info.chunk_count)} chunks
            · <span className="mono">{info.embedding_model}</span>
          </span>
        )}
      </div>
      {body}
    </>
  );
}
```

- [ ] **Step 4: Run and commit**

Run: `npm run lint && npm run typecheck && npm test`
Expected: all pass (collection: 5 tests).

```bash
git add web/src
git commit -m "Build the console's documents screen"
```

---

### Task 7: Document screen

**Files:**
- Replace: `web/src/pages/DocumentPage.tsx`
- Create: `web/src/pages/DocumentPage.test.tsx`

- [ ] **Step 1: Write the failing tests**

`web/src/pages/DocumentPage.test.tsx`:

```tsx
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, test } from "vitest";
import { expectNoAxeViolations } from "../test/axe";
import { jsonResponse, mockApi } from "../test/fetch";
import { ERRORS_CHUNKS, ERRORS_DOC, HANDBOOK, page } from "../test/fixtures";
import { renderApp } from "../test/render";

const PATH = "/collections/handbook/documents/doc-errors?collection=handbook";

function api() {
  const deleted: string[] = [];
  mockApi([
    ["GET", /^\/collections\?/, () => jsonResponse(page([HANDBOOK], null, 500))],
    ["GET", /^\/collections\/handbook$/, () => jsonResponse(HANDBOOK)],
    ["GET", /^\/collections\/handbook\/documents\?/, () => jsonResponse(page([]))],
    ["GET", /^\/collections\/handbook\/documents\/doc-errors$/, () => jsonResponse(ERRORS_DOC)],
    [
      "GET",
      /^\/collections\/handbook\/documents\/doc-errors\/chunks$/,
      () => jsonResponse({ items: ERRORS_CHUNKS }),
    ],
    [
      "DELETE",
      /^\/collections\/handbook\/documents\/doc-errors$/,
      () => {
        deleted.push("doc-errors");
        return jsonResponse({ document_id: "doc-errors", chunks_removed: 2 });
      },
    ],
  ]);
  return deleted;
}

describe("DocumentPage", () => {
  test("shows document metadata", async () => {
    api();
    renderApp(PATH);
    expect(await screen.findByRole("heading", { name: "Errors" })).toBeInTheDocument();
    const meta = screen.getByRole("list", { name: "Document details" });
    expect(meta).toHaveTextContent("errors.md");
    expect(meta).toHaveTextContent("text/markdown");
    expect(meta).toHaveTextContent("1.5 KB");
    expect(meta).toHaveTextContent("team");
    expect(meta).toHaveTextContent("net");
  });

  test("lists chunks with their provenance as plain text", async () => {
    api();
    renderApp(PATH);
    const list = await screen.findByRole("list", { name: "Chunks" });
    const items = within(list).getAllByRole("listitem");
    expect(items).toHaveLength(2);
    expect(items[0]).toHaveTextContent("#0");
    expect(items[0]).toHaveTextContent("Errors › Connection");
    expect(items[0]).toHaveTextContent("chars 0–52");
    expect(items[0]).toHaveTextContent("12 tokens");
    expect(items[0]).toHaveTextContent("ECONNRESET means the peer reset the TCP connection.");
  });

  test("deletes the document after confirmation and returns to the collection", async () => {
    const deleted = api();
    const { router } = renderApp(PATH);
    await userEvent.click(await screen.findByRole("button", { name: "Delete document" }));
    await userEvent.click(screen.getByRole("button", { name: "Yes, delete document" }));
    expect(await screen.findByRole("heading", { name: "handbook" })).toBeInTheDocument();
    expect(deleted).toEqual(["doc-errors"]);
    expect(router.state.location.pathname).toBe("/collections/handbook");
  });

  test("has no accessibility violations", async () => {
    api();
    const { container } = renderApp(PATH);
    await screen.findByRole("list", { name: "Chunks" });
    await expectNoAxeViolations(container);
  });
});
```

Run: `npm test -- src/pages/DocumentPage.test.tsx`
Expected: FAIL, no heading "Errors".

- [ ] **Step 2: Implement `web/src/pages/DocumentPage.tsx`**

```tsx
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { useChunks, useDeleteDocument, useDocument } from "../api/queries";
import type { DocumentChunk } from "../api/types";
import { ErrorNotice } from "../components/ErrorNotice";
import { Skeleton } from "../components/Skeleton";
import { formatBytes, formatCount, formatDateTime, formatPages } from "../lib/format";

function ChunkItem({ chunk }: { chunk: DocumentChunk }) {
  const { ordinal, token_count, location } = chunk.metadata;
  const parts = [
    `#${ordinal}`,
    formatPages(location.page_start, location.page_end),
    location.heading_path.join(" › "),
    `chars ${location.char_start}–${location.char_end}`,
    `${token_count} tokens`,
  ].filter(Boolean);
  return (
    <li>
      <p className="chunk-meta mono">{parts.join(" · ")}</p>
      <p className="chunk-text">{chunk.text}</p>
    </li>
  );
}

export function DocumentPage() {
  const { name = "", id = "" } = useParams();
  const navigate = useNavigate();
  const document = useDocument(name, id);
  const chunks = useChunks(name, id);
  const remove = useDeleteDocument(name);
  const [confirming, setConfirming] = useState(false);
  const enc = encodeURIComponent(name);
  const back = `/collections/${enc}?collection=${enc}`;

  if (document.isPending) {
    return <Skeleton rows={6} />;
  }
  if (document.isError) {
    return <ErrorNotice error={document.error} onRetry={() => void document.refetch()} />;
  }
  const doc = document.data;
  const details: Array<[string, string]> = [
    ["Source", doc.source_uri ?? doc.source_key],
    ["Type", doc.mime_type],
    ["Version", String(doc.version)],
    ["Size", formatBytes(doc.size_bytes)],
    ["Chunks", formatCount(doc.chunk_count)],
    ["Created", formatDateTime(doc.created_at)],
    ["Updated", formatDateTime(doc.updated_at)],
    ["Fingerprint", doc.fingerprint],
    ...Object.entries(doc.metadata).map(([key, value]): [string, string] => [key, String(value)]),
  ];

  return (
    <>
      <nav aria-label="Breadcrumb" className="breadcrumb">
        <Link to={`/collections?collection=${enc}`}>Collections</Link> /{" "}
        <Link to={back}>{name}</Link> / {doc.title}
      </nav>
      <div className="page-header">
        <h1>{doc.title}</h1>
        {!confirming && (
          <button type="button" onClick={() => setConfirming(true)}>
            Delete document
          </button>
        )}
      </div>
      {confirming && (
        <div className="confirm">
          <p>
            Delete this document and its {formatCount(doc.chunk_count)} chunks? This can't be
            undone.
          </p>
          <button
            type="button"
            className="danger"
            disabled={remove.isPending}
            onClick={() => remove.mutate(id, { onSuccess: () => void navigate(back) })}
          >
            Yes, delete document
          </button>
          <button type="button" onClick={() => setConfirming(false)}>
            Cancel
          </button>
        </div>
      )}
      {remove.isError && <ErrorNotice error={remove.error} />}
      <dl className="meta-list" aria-label="Document details" role="list">
        {details.map(([label, value]) => (
          <div key={label} role="listitem" style={{ display: "contents" }}>
            <dt>{label}</dt>
            <dd className={label === "Fingerprint" ? "mono" : undefined}>{value}</dd>
          </div>
        ))}
      </dl>
      <section aria-labelledby="chunks-title">
        <h2 id="chunks-title">Chunks</h2>
        {chunks.isPending ? (
          <Skeleton rows={4} />
        ) : chunks.isError ? (
          <ErrorNotice error={chunks.error} onRetry={() => void chunks.refetch()} />
        ) : (
          <ol className="chunk-list" aria-label="Chunks">
            {chunks.data.items.map((chunk) => (
              <ChunkItem key={chunk.id} chunk={chunk} />
            ))}
          </ol>
        )}
      </section>
    </>
  );
}
```

The details list uses `role="list"` on the `<dl>` with `display: contents` item wrappers so tests and assistive technology can address it by name; if axe reports `definition-list` or `dlitem` violations, replace the `<dl>` with a two-column `<table>` captioned "Document details" and update the test's role from `list` to `table`.

- [ ] **Step 3: Run and commit**

Run: `npm run lint && npm run typecheck && npm test`
Expected: all pass (document: 4 tests).

```bash
git add web/src
git commit -m "Build the console's document screen with chunk provenance"
```

---

### Task 8: Ingestion screen

**Files:**
- Replace: `web/src/pages/IngestionPage.tsx`
- Create: `web/src/pages/IngestionPage.test.tsx`

- [ ] **Step 1: Write the failing tests**

`web/src/pages/IngestionPage.test.tsx`:

```tsx
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, test } from "vitest";
import type { IngestionJob } from "../api/types";
import { expectNoAxeViolations } from "../test/axe";
import { jsonResponse, mockApi } from "../test/fetch";
import { HANDBOOK, job, page } from "../test/fixtures";
import { renderApp } from "../test/render";

const DONE = job({
  status: "completed",
  processed: 3,
  total: 3,
  items: [
    {
      source: "errors.md",
      status: "indexed",
      document_id: "d1",
      version: 1,
      chunk_count: 2,
      duplicate_of: null,
      error_code: null,
      error: null,
      elapsed_ms: 12.4,
    },
    {
      source: "copy.md",
      status: "duplicate",
      document_id: null,
      version: null,
      chunk_count: 0,
      duplicate_of: "d1",
      error_code: null,
      error: null,
      elapsed_ms: 1.2,
    },
    {
      source: "huge.pdf",
      status: "failed",
      document_id: null,
      version: null,
      chunk_count: 0,
      duplicate_of: null,
      error_code: "document_rejected",
      error: "PDF has 812 pages; the limit is 500",
      elapsed_ms: 30,
    },
  ],
});

function api(jobs: IngestionJob[]) {
  const uploads: FormData[] = [];
  let poll = 0;
  mockApi([
    ["GET", /^\/collections\?/, () => jsonResponse(page([HANDBOOK], null, 500))],
    [
      "POST",
      /^\/ingestion$/,
      (request) => {
        uploads.push(request.body as FormData);
        return jsonResponse(job({ status: "queued" }), 202);
      },
    ],
    [
      "GET",
      /^\/ingestion\/job-1$/,
      () => jsonResponse(jobs[Math.min(poll++, jobs.length - 1)] ?? DONE),
    ],
    [
      "GET",
      /^\/ingestion\/gone$/,
      () =>
        jsonResponse(
          { error: { code: "not_found", message: "ingestion job not found", request_id: "r" } },
          404,
        ),
    ],
  ]);
  return uploads;
}

describe("IngestionPage", () => {
  test("asks for a collection first", async () => {
    api([]);
    renderApp("/ingestion");
    expect(await screen.findByRole("region", { name: "Choose a collection" })).toBeInTheDocument();
  });

  test("uploads files, keeps the job in the URL and shows per-file results", async () => {
    const uploads = api([job({ processed: 1, total: 3 }), DONE]);
    const { router } = renderApp("/ingestion?collection=handbook");
    const files = [
      new File(["# Errors"], "errors.md", { type: "text/markdown" }),
      new File(["# Errors"], "copy.md", { type: "text/markdown" }),
      new File(["%PDF"], "huge.pdf", { type: "application/pdf" }),
    ];
    await userEvent.upload(await screen.findByLabelText("Choose files"), files);
    const selected = screen.getByRole("list", { name: "Selected files" });
    expect(within(selected).getAllByRole("listitem")).toHaveLength(3);
    await userEvent.click(screen.getByRole("button", { name: "Upload 3 files" }));
    expect(await screen.findByText("Finished: 3 of 3 files", {}, { timeout: 4000 })).toBeVisible();
    expect(router.state.location.search).toBe("?collection=handbook&job=job-1");
    expect(uploads[0]?.get("collection")).toBe("handbook");
    expect(uploads[0]?.getAll("files")).toHaveLength(3);
    const results = screen.getByRole("table", { name: "Upload results" });
    expect(within(results).getByRole("row", { name: /errors\.md/ })).toHaveTextContent(
      "Indexed (v1)",
    );
    expect(within(results).getByRole("row", { name: /copy\.md/ })).toHaveTextContent(
      "Duplicate of d1",
    );
    const rejected = within(results).getByRole("row", { name: /huge\.pdf/ });
    expect(rejected).toHaveTextContent("Rejected");
    expect(rejected).toHaveTextContent("document_rejected");
    expect(rejected).toHaveTextContent("PDF has 812 pages; the limit is 500");
    expect(screen.getByRole("link", { name: "View documents" })).toHaveAttribute(
      "href",
      "/collections/handbook?collection=handbook",
    );
  });

  test("flags a job that stopped updating as stalled", async () => {
    const old = new Date(Date.now() - 5 * 60_000).toISOString();
    api([job({ status: "running", processed: 1, updated_at: old })]);
    renderApp("/ingestion?collection=handbook&job=job-1");
    expect(
      await screen.findByText("Stalled (the server may have restarted)"),
    ).toBeInTheDocument();
  });

  test("a job the server does not know shows its error", async () => {
    api([]);
    renderApp("/ingestion?collection=handbook&job=gone");
    expect(await screen.findByRole("alert")).toHaveTextContent("ingestion job not found");
  });

  test("removing a selected file updates the upload button", async () => {
    api([]);
    renderApp("/ingestion?collection=handbook");
    await userEvent.upload(await screen.findByLabelText("Choose files"), [
      new File(["a"], "a.md"),
      new File(["b"], "b.md"),
    ]);
    await userEvent.click(screen.getByRole("button", { name: "Remove a.md" }));
    expect(screen.getByRole("button", { name: "Upload 1 file" })).toBeInTheDocument();
  });

  test("has no accessibility violations", async () => {
    api([DONE]);
    const { container } = renderApp("/ingestion?collection=handbook&job=job-1");
    await screen.findByRole("table", { name: "Upload results" });
    await expectNoAxeViolations(container);
  });
});
```

Run: `npm test -- src/pages/IngestionPage.test.tsx`
Expected: FAIL, no "Choose a collection" region.

- [ ] **Step 2: Implement `web/src/pages/IngestionPage.tsx`**

```tsx
import { useState, type DragEvent, type FormEvent } from "react";
import { Link, useSearchParams } from "react-router";
import { useIngestionJob, useUpload } from "../api/queries";
import type { IngestionItemResult, IngestionJob } from "../api/types";
import { EmptyState } from "../components/EmptyState";
import { ErrorNotice } from "../components/ErrorNotice";
import { Skeleton } from "../components/Skeleton";
import { StatusBadge } from "../components/StatusBadge";
import { useCollectionParam } from "../hooks/useCollectionParam";
import { formatBytes, formatMs } from "../lib/format";
import { isFinal, isStalled } from "../lib/ingestion";

function ItemResult({ item }: { item: IngestionItemResult }) {
  switch (item.status) {
    case "indexed":
      return <StatusBadge tone="success">Indexed (v{item.version})</StatusBadge>;
    case "updated":
      return <StatusBadge tone="success">Updated to v{item.version}</StatusBadge>;
    case "unchanged":
      return <StatusBadge tone="neutral">Unchanged</StatusBadge>;
    case "duplicate":
      return (
        <StatusBadge tone="neutral">
          Duplicate of <span className="mono">{item.duplicate_of}</span>
        </StatusBadge>
      );
    case "failed":
      return (
        <>
          <StatusBadge tone="danger">Rejected</StatusBadge>{" "}
          <code className="mono">{item.error_code}</code> {item.error}
        </>
      );
  }
}

function statusText(job: IngestionJob): string {
  switch (job.status) {
    case "queued":
      return "Queued";
    case "running":
      return `Processing ${job.processed} of ${job.total} files`;
    case "completed":
      return `Finished: ${job.processed} of ${job.total} files`;
    case "failed":
      return `Failed after ${job.processed} of ${job.total} files`;
  }
}

function JobProgress({ id }: { id: string }) {
  const query = useIngestionJob(id);
  if (query.isPending) {
    return <Skeleton rows={3} />;
  }
  if (query.isError) {
    return <ErrorNotice error={query.error} onRetry={() => void query.refetch()} />;
  }
  const job = query.data;
  const enc = encodeURIComponent(job.collection);
  return (
    <section aria-labelledby="job-title">
      <h2 id="job-title">Upload to {job.collection}</h2>
      <p aria-live="polite">
        {statusText(job)}
        {isStalled(job) && (
          <>
            {" "}
            <StatusBadge tone="warning">Stalled (the server may have restarted)</StatusBadge>
          </>
        )}
      </p>
      <progress max={job.total || 1} value={job.processed} aria-label="Ingestion progress" />
      {job.items.length > 0 && (
        <table className="data-table">
          <caption className="visually-hidden">Upload results</caption>
          <thead>
            <tr>
              <th scope="col">File</th>
              <th scope="col">Result</th>
              <th scope="col" className="num">
                Chunks
              </th>
              <th scope="col" className="num">
                Time
              </th>
            </tr>
          </thead>
          <tbody>
            {job.items.map((item, i) => (
              <tr key={`${item.source}-${i}`}>
                <td>{item.source}</td>
                <td>
                  <ItemResult item={item} />
                </td>
                <td className="num">{item.chunk_count}</td>
                <td className="num">{formatMs(item.elapsed_ms)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {!isFinal(job.status) && job.total > job.processed && (
        <p className="hint">{job.total - job.processed} waiting</p>
      )}
      {isFinal(job.status) && (
        <p>
          <Link to={`/collections/${enc}?collection=${enc}`}>View documents</Link>
        </p>
      )}
    </section>
  );
}

export function IngestionPage() {
  const [collection] = useCollectionParam();
  const [params, setParams] = useSearchParams();
  const jobId = params.get("job");
  const upload = useUpload();
  const [files, setFiles] = useState<File[]>([]);
  const [dragging, setDragging] = useState(false);

  if (!collection) {
    return (
      <>
        <h1>Ingestion</h1>
        <EmptyState title="Choose a collection">
          Pick the collection to upload into from the selector at the top of the page.
        </EmptyState>
      </>
    );
  }

  function addFiles(list: FileList | null) {
    // Copy now: the browser empties dataTransfer.files after the drop event, and the input's
    // FileList is replaced when its value is reset below.
    const added = list ? Array.from(list) : [];
    if (added.length > 0) {
      setFiles((current) => [...current, ...added]);
    }
  }

  function onDrop(event: DragEvent) {
    event.preventDefault();
    setDragging(false);
    addFiles(event.dataTransfer.files);
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    if (files.length === 0 || !collection) {
      return;
    }
    upload.mutate(
      { collection, files },
      {
        onSuccess: (job) => {
          setFiles([]);
          setParams((current) => {
            const next = new URLSearchParams(current);
            next.set("job", job.id);
            return next;
          });
        },
      },
    );
  }

  return (
    <>
      <div className="page-header">
        <h1>Ingestion</h1>
        <span className="page-summary">
          into <span className="mono">{collection}</span>
        </span>
      </div>
      <form onSubmit={submit}>
        <div
          className={`drop-zone${dragging ? " dragging" : ""}`}
          onDragOver={(event) => {
            event.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={onDrop}
        >
          <label htmlFor="files">Choose files</label>
          <input
            id="files"
            type="file"
            multiple
            onChange={(event) => {
              addFiles(event.target.files);
              event.target.value = "";
            }}
          />
          <span>or drop them here.</span>
          <p className="hint">
            PDF, DOCX, Markdown, HTML, plain text, CSV, JSON and JSON Lines. The server limits
            each upload, by default to 32 files and 50 MB per file. Uploading a file with the same
            name again creates a new version.
          </p>
        </div>
        {files.length > 0 && (
          <>
            <ul className="file-list" aria-label="Selected files">
              {files.map((file, i) => (
                <li key={`${file.name}-${i}`}>
                  <span>{file.name}</span>
                  <span className="mono">{formatBytes(file.size)}</span>
                  <button
                    type="button"
                    className="ghost"
                    aria-label={`Remove ${file.name}`}
                    onClick={() => setFiles((current) => current.filter((_, j) => j !== i))}
                  >
                    Remove
                  </button>
                </li>
              ))}
            </ul>
            <button type="submit" className="primary" disabled={upload.isPending}>
              Upload {files.length} {files.length === 1 ? "file" : "files"}
            </button>
          </>
        )}
      </form>
      {upload.isError && <ErrorNotice error={upload.error} />}
      {jobId && <JobProgress id={jobId} />}
    </>
  );
}
```

- [ ] **Step 3: Run and commit**

Run: `npm run lint && npm run typecheck && npm test`
Expected: all pass (ingestion: 6 tests).

```bash
git add web/src
git commit -m "Build the console's ingestion screen with job progress"
```

---

### Task 9: System screen

**Files:**
- Replace: `web/src/pages/SystemPage.tsx`
- Create: `web/src/pages/SystemPage.test.tsx`

- [ ] **Step 1: Write the failing tests**

`web/src/pages/SystemPage.test.tsx`:

```tsx
import { screen, within } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import type { ModelInfo } from "../api/types";
import { expectNoAxeViolations } from "../test/axe";
import { jsonResponse, mockApi } from "../test/fetch";
import { MODELS, page } from "../test/fixtures";
import { renderApp } from "../test/render";

const METRICS = {
  routes: {
    "GET /api/v1/collections": {
      responses: { "200": 40, "401": 2 },
      latency_ms: { window: 42, p50: 3.2, p95: 9.9 },
    },
    "POST /api/v1/query": {
      responses: { "200": 5, "502": 1 },
      latency_ms: { window: 6, p50: 812, p95: 1904 },
    },
  },
};

function api(models: ModelInfo, ready: boolean) {
  mockApi([
    ["GET", /^\/collections\?/, () => jsonResponse(page([], null, 500))],
    ["GET", /^\/models$/, () => jsonResponse(models)],
    [
      "GET",
      /^\/health\/ready$/,
      () =>
        jsonResponse(
          {
            status: ready ? "ready" : "unavailable",
            checks: { metadata_store: true, vector_store: ready },
          },
          ready ? 200 : 503,
        ),
    ],
    ["GET", /^\/metrics$/, () => jsonResponse(METRICS)],
  ]);
}

describe("SystemPage", () => {
  test("shows configured models", async () => {
    api(MODELS, true);
    renderApp("/system");
    const models = await screen.findByRole("region", { name: "Models" });
    expect(await within(models).findByText("fastembed:BAAI/bge-small-en-v1.5")).toBeVisible();
    expect(models).toHaveTextContent("384 dimensions");
    expect(models).toHaveTextContent("None configured");
    expect(models).toHaveTextContent("ollama:qwen2.5:3b");
  });

  test("says when no generation model is configured", async () => {
    api({ ...MODELS, generation: null }, true);
    renderApp("/system");
    expect(
      await screen.findByText("None configured. Answer queries are unavailable."),
    ).toBeVisible();
  });

  test("shows readiness, including a failing store", async () => {
    api(MODELS, false);
    renderApp("/system");
    const readiness = await screen.findByRole("region", { name: "Readiness" });
    expect(await within(readiness).findByText("Unavailable")).toBeVisible();
    expect(within(readiness).getByRole("listitem", { name: /Vector store/ })).toHaveTextContent(
      "Failing",
    );
    expect(
      within(readiness).getByRole("listitem", { name: /Metadata store/ }),
    ).toHaveTextContent("OK");
  });

  test("summarizes request metrics per route", async () => {
    api(MODELS, true);
    renderApp("/system");
    const table = await screen.findByRole("table", { name: "Requests per route" });
    const query = within(table).getByRole("row", { name: /POST \/api\/v1\/query/ });
    expect(query).toHaveTextContent("6");
    expect(query).toHaveTextContent("812 ms");
    expect(query).toHaveTextContent("1904 ms");
    const rows = within(table).getAllByRole("row");
    expect(rows[1]).toHaveTextContent("GET /api/v1/collections");
  });

  test("has no accessibility violations", async () => {
    api(MODELS, true);
    const { container } = renderApp("/system");
    await screen.findByRole("table", { name: "Requests per route" });
    await expectNoAxeViolations(container);
  });
});
```

Run: `npm test -- src/pages/SystemPage.test.tsx`
Expected: FAIL, no region named "Models".

- [ ] **Step 2: Implement `web/src/pages/SystemPage.tsx`**

```tsx
import { useMetrics, useModels, useReadiness } from "../api/queries";
import type { MetricsSnapshot } from "../api/types";
import { ErrorNotice } from "../components/ErrorNotice";
import { Skeleton } from "../components/Skeleton";
import { StatusBadge } from "../components/StatusBadge";
import { formatCount, formatMs } from "../lib/format";

const CHECK_LABELS: Record<string, string> = {
  metadata_store: "Metadata store",
  vector_store: "Vector store",
};

function sum(responses: Record<string, number>, test: (status: number) => boolean): number {
  return Object.entries(responses).reduce(
    (total, [status, count]) => (test(Number(status)) ? total + count : total),
    0,
  );
}

function routeRows(snapshot: MetricsSnapshot) {
  return Object.entries(snapshot.routes)
    .map(([route, m]) => ({
      route,
      requests: sum(m.responses, () => true),
      clientErrors: sum(m.responses, (s) => s >= 400 && s < 500),
      serverErrors: sum(m.responses, (s) => s >= 500),
      p50: m.latency_ms.p50,
      p95: m.latency_ms.p95,
    }))
    .sort((a, b) => b.requests - a.requests || a.route.localeCompare(b.route));
}

export function SystemPage() {
  const models = useModels();
  const readiness = useReadiness();
  const metrics = useMetrics();

  return (
    <>
      <div className="page-header">
        <h1>System</h1>
        <button
          type="button"
          onClick={() => {
            void models.refetch();
            void readiness.refetch();
            void metrics.refetch();
          }}
        >
          Refresh
        </button>
      </div>

      <section aria-labelledby="models-title">
        <h2 id="models-title">Models</h2>
        {models.isPending ? (
          <Skeleton rows={3} />
        ) : models.isError ? (
          <ErrorNotice error={models.error} onRetry={() => void models.refetch()} />
        ) : (
          <dl className="meta-list">
            <dt>Embedding</dt>
            <dd>
              <span className="mono">
                {models.data.embedding.provider}:{models.data.embedding.model}
              </span>{" "}
              · {models.data.embedding.dimension} dimensions
            </dd>
            <dt>Reranker</dt>
            <dd>
              {models.data.reranker ? (
                <span className="mono">{models.data.reranker.model}</span>
              ) : (
                "None configured"
              )}
            </dd>
            <dt>Generation</dt>
            <dd>
              {models.data.generation ? (
                <>
                  <span className="mono">
                    {models.data.generation.provider}:{models.data.generation.model}
                  </span>
                  {models.data.generation.remote && (
                    <>
                      {" "}
                      <StatusBadge tone="warning">Remote</StatusBadge>
                    </>
                  )}
                </>
              ) : (
                "None configured. Answer queries are unavailable."
              )}
            </dd>
          </dl>
        )}
      </section>

      <section aria-labelledby="readiness-title">
        <h2 id="readiness-title">Readiness</h2>
        {readiness.isPending ? (
          <Skeleton rows={2} />
        ) : readiness.isError ? (
          <ErrorNotice error={readiness.error} onRetry={() => void readiness.refetch()} />
        ) : (
          <>
            <p>
              {readiness.data.status === "ready" ? (
                <StatusBadge tone="success">Ready</StatusBadge>
              ) : (
                <StatusBadge tone="danger">Unavailable</StatusBadge>
              )}
            </p>
            <ul className="file-list">
              {Object.entries(readiness.data.checks).map(([check, ok]) => {
                const label = CHECK_LABELS[check] ?? check;
                return (
                  <li key={check} aria-label={`${label}: ${ok ? "OK" : "Failing"}`}>
                    <span>{label}</span>
                    <StatusBadge tone={ok ? "success" : "danger"}>
                      {ok ? "OK" : "Failing"}
                    </StatusBadge>
                  </li>
                );
              })}
            </ul>
          </>
        )}
      </section>

      <section aria-labelledby="requests-title">
        <h2 id="requests-title">Requests</h2>
        {metrics.isPending ? (
          <Skeleton rows={4} />
        ) : metrics.isError ? (
          <ErrorNotice error={metrics.error} onRetry={() => void metrics.refetch()} />
        ) : Object.keys(metrics.data.routes).length === 0 ? (
          <p className="hint">No requests recorded since the server started.</p>
        ) : (
          <>
            <p className="hint">
              Counts since the server started; latency over each route's most recent requests.
            </p>
            <table className="data-table">
              <caption className="visually-hidden">Requests per route</caption>
              <thead>
                <tr>
                  <th scope="col">Route</th>
                  <th scope="col" className="num">
                    Requests
                  </th>
                  <th scope="col" className="num">
                    4xx
                  </th>
                  <th scope="col" className="num">
                    5xx
                  </th>
                  <th scope="col" className="num">
                    p50
                  </th>
                  <th scope="col" className="num">
                    p95
                  </th>
                </tr>
              </thead>
              <tbody>
                {routeRows(metrics.data).map((row) => (
                  <tr key={row.route}>
                    <td className="mono">{row.route}</td>
                    <td className="num">{formatCount(row.requests)}</td>
                    <td className="num">{formatCount(row.clientErrors)}</td>
                    <td className="num">{formatCount(row.serverErrors)}</td>
                    <td className="num">{row.p50 === undefined ? "" : formatMs(row.p50)}</td>
                    <td className="num">{row.p95 === undefined ? "" : formatMs(row.p95)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </>
        )}
      </section>
    </>
  );
}
```

- [ ] **Step 3: Update the tests that rendered System with a generic mock**

Two plan 1 tests answer every request with the same collections payload. The real System screen needs `/models`, so point them at screens that only read collections.

In `web/src/App.test.tsx`, change `"/ui/system"` to `"/ui/collections"` and the expected heading from `"System"` to `"Collections"` (the `href` assertion stays).

In `web/src/components/AppShell.test.tsx`, in "the collection selector lists collections and keeps the choice in the URL", click `"Ingestion"` instead of `"System"` and expect the pathname `"/ingestion"`.

- [ ] **Step 4: Run and commit**

Run: `npm run lint && npm run typecheck && npm test`
Expected: all pass (system: 5 tests).

```bash
git add web/src
git commit -m "Build the console's system screen"
```

---

### Task 10: End-to-end tests with Playwright

**Files:**
- Create: `tests/e2e/serve_console.py`, `web/playwright.config.ts`, `web/e2e/console.spec.ts`
- Modify: `web/package.json` (devDependency and script), `web/vite.config.ts`, `web/tsconfig.json`

- [ ] **Step 1: Create the end-to-end server**

`tests/e2e/serve_console.py`:

```python
"""Run the API and the built web console for end-to-end tests.

    uv run python tests/e2e/serve_console.py --port 8765

Offline and deterministic: the hashing embedder, the in-memory vector store and a scripted
generator replace real models, and all data lives in a temporary directory that is removed on
exit. Build the console first (npm --prefix web run build).
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

TESTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TESTS))

import uvicorn  # noqa: E402

from helpers import FakeGenerator, make_engine  # noqa: E402
from rag_engine.api.app import create_app  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="rag-e2e-") as tmp:
        rag = make_engine(Path(tmp), generator=FakeGenerator("The peer reset the connection [1]."))
        try:
            app = create_app(rag.settings, engine=rag)
            uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
        finally:
            rag.close()


if __name__ == "__main__":
    main()
```

Check it starts (from the repository root, after `npm --prefix web run build`):

Run: `uv run python tests/e2e/serve_console.py --port 8765` in one terminal, then `curl -s http://127.0.0.1:8765/api/v1/models` in another.
Expected: JSON with `"provider": "hashing"`. Stop the server.

Run: `uv run ruff check tests && uv run ruff format --check tests`

- [ ] **Step 2: Install Playwright**

From `web/`:

```bash
npm install --save-dev @playwright/test@^1.65.1
npx playwright install chromium
```

`playwright install` downloads a Chromium build (about 150 MB) into the user cache; ask before running it on a machine where downloads need approval.

Add scripts to `web/package.json`:

```json
    "e2e": "playwright test",
    "e2e:report": "playwright show-report"
```

- [ ] **Step 3: Keep Vitest away from `e2e/` and type-check it**

In `web/vite.config.ts`, add to the `test` block:

```ts
    include: ["src/**/*.test.{ts,tsx}"],
```

In `web/tsconfig.json`, change `include` to `["src", "e2e", "vite.config.ts", "playwright.config.ts"]`.

- [ ] **Step 4: Create `web/playwright.config.ts`**

```ts
import { defineConfig, devices } from "@playwright/test";

const PORT = 8765;
const BASE_URL = `http://127.0.0.1:${PORT}`;

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["github"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL: BASE_URL,
    trace: "retain-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: {
    // Serves the built console (run `npm run build` first) with offline test models.
    command:
      process.env.E2E_SERVER_COMMAND ??
      `uv run --project .. python ../tests/e2e/serve_console.py --port ${PORT}`,
    url: `${BASE_URL}/api/v1/health`,
    reuseExistingServer: !process.env.CI,
    timeout: 120_000,
  },
});
```

- [ ] **Step 5: Write `web/e2e/console.spec.ts`**

```ts
import { expect, test, type Page } from "@playwright/test";

/** Fail the test on any console error, including CSP violations. */
function collectErrors(page: Page): string[] {
  const errors: string[] = [];
  page.on("console", (message) => {
    if (message.type() === "error") {
      errors.push(message.text());
    }
  });
  page.on("pageerror", (error) => errors.push(error.message));
  return errors;
}

test("create a collection, ingest documents, inspect and delete them", async ({ page }) => {
  const errors = collectErrors(page);
  const name = `e2e-${Date.now()}`;

  await page.goto("/ui/collections");
  await page.getByLabel("New collection").fill(name);
  await page.getByRole("button", { name: "Create collection" }).click();
  await expect(page.getByRole("link", { name })).toBeVisible();
  await expect(page).toHaveURL(new RegExp(`collection=${name}`));

  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Ingestion" }).click();
  await page.getByLabel("Choose files").setInputFiles([
    {
      name: "errors.md",
      mimeType: "text/markdown",
      buffer: Buffer.from("# Errors\n\nECONNRESET means the peer reset the TCP connection.\n"),
    },
    {
      name: "timeouts.md",
      mimeType: "text/markdown",
      buffer: Buffer.from("# Timeouts\n\nETIMEDOUT means the peer did not answer in time.\n"),
    },
  ]);
  await page.getByRole("button", { name: "Upload 2 files" }).click();
  await expect(page.getByText("Finished: 2 of 2 files")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText("Indexed (v1)")).toHaveCount(2);

  await page.getByRole("link", { name: "View documents" }).click();
  await expect(page.getByRole("heading", { name })).toBeVisible();
  await page.getByRole("link", { name: "Errors" }).click();
  await expect(page.getByText("ECONNRESET means the peer reset the TCP connection.")).toBeVisible();

  await page.getByRole("button", { name: "Delete document" }).click();
  await page.getByRole("button", { name: "Yes, delete document" }).click();
  await expect(page.getByRole("heading", { name })).toBeVisible();
  await expect(page.getByRole("link", { name: "Errors" })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Timeouts" })).toBeVisible();

  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Collections" }).click();
  await page.getByRole("button", { name: `Delete ${name}` }).click();
  await page.getByLabel(`Type ${name} to confirm`).fill(name);
  await page.getByRole("button", { name: "Delete collection" }).click();
  await expect(page.getByRole("link", { name })).toHaveCount(0);

  expect(errors).toEqual([]);
});

test("the system page shows models and readiness", async ({ page }) => {
  const errors = collectErrors(page);
  await page.goto("/ui/system");
  await expect(page.getByText("hashing:", { exact: false })).toBeVisible();
  await expect(page.getByText("Ready", { exact: true })).toBeVisible();
  await expect(page.getByText("fake:fake-model")).toBeVisible();
  expect(errors).toEqual([]);
});
```

- [ ] **Step 6: Run the end-to-end tests**

From `web/`: `npm run build && npm run e2e`
Expected: 2 passed. If `uv` is not on `PATH` locally, run with `E2E_SERVER_COMMAND="../.venv/Scripts/python ../tests/e2e/serve_console.py --port 8765"` on Windows (or `../.venv/bin/python` elsewhere).

Run: `npm run lint && npm run typecheck && npm test` (Vitest must not pick up `e2e/`).

- [ ] **Step 7: Commit**

```bash
git add tests/e2e/serve_console.py web/package.json web/package-lock.json web/playwright.config.ts web/e2e web/vite.config.ts web/tsconfig.json
git commit -m "Add Playwright end-to-end tests for the console's management flow"
```

---

### Task 11: Run the end-to-end tests in CI

**Files:**
- Modify: `.github/workflows/ci.yml`

- [ ] **Step 1: Add the job**

Add after the `web` job:

```yaml
  e2e:
    name: End-to-end (Chromium)
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
      - uses: astral-sh/setup-uv@1db35dd8eee11c5894872e0b383ae6c406cf738d # v10.4.0
        with:
          python-version: "3.12"
          enable-cache: true
      - uses: actions/setup-node@949feb2413d6458794dcd2491c4babbbce0c15c1 # v7.1.0
        with:
          node-version: "22"
          cache: npm
          cache-dependency-path: web/package-lock.json
      - run: uv sync --locked
      - run: npm ci
        working-directory: web
      - run: npm run build
        working-directory: web
      - run: npx playwright install --with-deps chromium
        working-directory: web
      - run: npm run e2e
        working-directory: web
        env:
          CI: "true"
      - name: Upload the Playwright report
        if: failure()
        uses: actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9 # v7.0.2
        with:
          name: playwright-report
          path: web/playwright-report
          retention-days: 7
```

- [ ] **Step 2: Validate and commit**

Run: `uv run --with pyyaml python -c "import yaml; yaml.safe_load(open('.github/workflows/ci.yml')); print('ok')"`
Expected: `ok`.

```bash
git add .github/workflows/ci.yml
git commit -m "Run the console's end-to-end tests in CI"
```

---

### Task 12: Documentation and final verification

**Files:**
- Modify: `CONTRIBUTING.md`, `CHANGELOG.md`

- [ ] **Step 1: Contributing guide**

In `CONTRIBUTING.md`, in the "Web console" block, add after the `npm run build` line:

```bash
npx playwright install chromium   # once: the browser for end-to-end tests (~150 MB)
npm run e2e            # builds nothing: run `npm run build` first; starts tests/e2e/serve_console.py
```

and after the code block:

```markdown
`npm run e2e` starts a server with offline test models through `uv run`. Without `uv`, set
`E2E_SERVER_COMMAND` to another way of running `tests/e2e/serve_console.py`.
```

- [ ] **Step 2: Changelog**

In `CHANGELOG.md`, under `## [Unreleased]` → `### Added`, add after the web console foundation entry:

```markdown
- Web console screens for collections (list, create, delete), a collection's documents
  (paginated), one document with its chunks and their provenance, ingestion (upload, live job
  progress, per-file results, stalled-job warning) and the system (models, readiness, request
  metrics), plus a banner while the server is unreachable. Playwright end-to-end tests run in CI.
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
git add CONTRIBUTING.md CHANGELOG.md
git commit -m "Document the console's management screens and end-to-end tests"
```

---

## Plan 3 (written after this plan lands)

The Playground: query bar with retrieval and answer modes and the advanced options; the three panes (Answer with streamed text and `[n]` buttons, Evidence with the highlighted excerpt and the position gutter, Trace with stages, warnings and dropped context); `Stop`; the "Incomplete" state for broken streams; the 503 `configuration_error` fallback to retrieval; query history in `localStorage`; the keyboard shortcuts (Ctrl+Enter, `/`, `[` and `]`); and an end-to-end test that asks a question and follows a citation to its passage. It reuses `readSse`, `findExcerpt`, the query hooks and the shared components from plans 1 and 2.
