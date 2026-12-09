import { ApiError, StreamError, TransportError, WaitTimeoutError } from "./errors.js";
import type { ErrorDetail } from "./errors.js";
import { SseParser } from "./sse.js";
import type { ServerEvent } from "./sse.js";
import type {
  Answer,
  AssembledContext,
  BulkDeleteReport,
  ChunkList,
  CollectionInfo,
  CompareOptions,
  DeletedDocument,
  DocumentChunk,
  DocumentInfo,
  DocumentListOptions,
  EvalComparison,
  EvalResult,
  EvalResultPage,
  EvalRun,
  EvalSetCreated,
  EvalSetDetail,
  EvalSetSummary,
  FileInput,
  Health,
  IngestionJob,
  ListOptions,
  MetadataChange,
  MetadataUpdateReport,
  MetricsSnapshot,
  ModelInfo,
  Page,
  QueryEvent,
  QueryOptions,
  Readiness,
  RequestOptions,
  ResultsOptions,
  RetrievalResult,
  RetrieveOptions,
  StartRunOptions,
  UploadOptions,
  Usage,
  WaitOptions,
} from "./types.js";

export const VERSION = "0.9.0";
export const DEFAULT_BASE_URL = "http://127.0.0.1:8000";
export const API_KEY_ENV = "RAG_ENGINE_API_KEY";

const API_PREFIX = "/api/v1";
const RETRY_STATUSES = new Set([429, 502, 503, 504]);
const MAX_RETRY_AFTER_S = 30;
const LIST_LIMIT = 500;
const RESULTS_LIMIT = 200;
const JOB_FINAL = new Set(["completed", "failed"]);
const RUN_FINAL = new Set(["completed", "failed", "cancelled", "interrupted"]);

/** Any fetch-compatible function (the platform's fetch by default). */
export type FetchLike = (input: string, init: RequestInit) => Promise<Response>;

export interface ClientOptions {
  /** The server's address, without /api/v1. Default http://127.0.0.1:8000. */
  baseUrl?: string;
  /** Sent as a bearer token; defaults to RAG_ENGINE_API_KEY where process.env exists. */
  apiKey?: string | null;
  /** How long a request may take (for a streamed answer: until it starts). Default 30 000. */
  timeoutMs?: number;
  /** Retries of reads (GET) on connection failures, 429, 502, 503 and 504. Default 2. */
  maxRetries?: number;
  /** Extra headers sent with every request. */
  headers?: Record<string, string>;
  fetch?: FetchLike;
}

type Method = "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
type QueryValue = string | number | boolean | null | undefined;

interface Call {
  method: Method;
  /** Below /api/v1. */
  path: string;
  query?: Record<string, QueryValue>;
  json?: unknown;
  form?: FormData;
  okStatuses?: readonly number[];
  stream?: boolean;
  /** Default: only GETs, which are idempotent. */
  retry?: boolean;
}

type Reader<T> = (response: Response, requestId: string) => Promise<T>;

/** 32 hex characters, like the server's own request IDs. */
export function newRequestId(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

function seg(value: string): string {
  return encodeURIComponent(value);
}

function envApiKey(): string | undefined {
  const env = (globalThis as { process?: { env?: Record<string, string | undefined> } }).process
    ?.env;
  return env?.[API_KEY_ENV] || undefined;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** Drop options left undefined (so the server's configuration applies) and per-call settings. */
function compact(options: object, keys: readonly string[]): Record<string, unknown> {
  const source = options as Record<string, unknown>;
  const body: Record<string, unknown> = {};
  for (const key of keys) {
    if (source[key] !== undefined) {
      body[key] = source[key];
    }
  }
  return body;
}

/** 0.5 s, 1 s, 2 s, ... capped at 8 s. */
export function backoffMs(attempt: number): number {
  return Math.min(500 * 2 ** attempt, 8000);
}

/** Seconds from a Retry-After header (delta-seconds or an HTTP date); null if absent. */
export function parseRetryAfter(header: string | null, now: number = Date.now()): number | null {
  if (header === null || header.trim() === "") {
    return null;
  }
  const seconds = Number(header);
  if (Number.isFinite(seconds)) {
    return Math.max(seconds, 0);
  }
  const date = Date.parse(header);
  return Number.isNaN(date) ? null : Math.max((date - now) / 1000, 0);
}

/** How long to wait before retry `attempt` (0-based); 429 and 503 honour Retry-After. */
export function retryDelayMs(attempt: number, response: Response): number {
  if (response.status === 429 || response.status === 503) {
    const seconds = parseRetryAfter(response.headers.get("Retry-After"));
    if (seconds !== null) {
      return Math.min(seconds, MAX_RETRY_AFTER_S) * 1000;
    }
  }
  return backoffMs(attempt);
}

function sleep(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(signal.reason);
      return;
    }
    const onAbort = () => {
      clearTimeout(timer);
      reject(signal?.reason);
    };
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", onAbort);
      resolve();
    }, ms);
    signal?.addEventListener("abort", onAbort, { once: true });
  });
}

/** Build an ApiError from the error envelope, or from the status line without one. */
export async function errorFromResponse(response: Response, sentRequestId: string): Promise<ApiError> {
  const requestId = response.headers.get("X-Request-ID") ?? sentRequestId;
  const retryAfter = parseRetryAfter(response.headers.get("Retry-After"));
  let body: unknown = null;
  try {
    body = await response.json();
  } catch {
    body = null;
  }
  const error = isRecord(body) ? body.error : undefined;
  if (isRecord(error) && typeof error.code === "string" && typeof error.message === "string") {
    return new ApiError(response.status, error.code, error.message, {
      requestId: typeof error.request_id === "string" ? error.request_id : requestId,
      details: Array.isArray(error.details) ? (error.details as ErrorDetail[]) : null,
      retryAfter,
    });
  }
  const reason = response.statusText || "Error";
  return new ApiError(response.status, "http_error", `the server answered ${response.status} ${reason}`, {
    requestId,
    retryAfter,
  });
}

function describe(cause: unknown): string {
  if (cause instanceof Error) {
    const inner = cause.cause instanceof Error ? `: ${cause.cause.message}` : "";
    return `${cause.message}${inner}`;
  }
  return String(cause);
}

function isBlob(value: unknown): value is Blob {
  return typeof Blob !== "undefined" && value instanceof Blob;
}

function filePart(file: FileInput): [Blob, string] {
  if (isBlob(file)) {
    const name = (file as Partial<File>).name;
    if (!name) {
      throw new TypeError("a Blob needs a file name: pass a File or { name, data }");
    }
    return [file, name];
  }
  if (!isRecord(file) || typeof file.name !== "string" || file.name === "") {
    throw new TypeError("a file is a Blob, a File or { name, data }");
  }
  const { data, type } = file;
  if (isBlob(data) && type === undefined) {
    return [data, file.name];
  }
  return [new Blob([data as BlobPart], { type: type ?? "" }), file.name];
}

const json = <T>(response: Response): Promise<T> => response.json() as Promise<T>;

async function nothing(response: Response): Promise<void> {
  await response.body?.cancel();
}

async function* pages<T>(fetchPage: (offset: number) => Promise<Page<T>>): AsyncGenerator<T> {
  let offset: number | null = 0;
  while (offset !== null) {
    const page: Page<T> = await fetchPage(offset);
    yield* page.items;
    offset = page.next_offset;
  }
}

const RETRIEVE_KEYS = ["top_k", "mode", "filters", "rerank", "candidate_k", "multi_step", "graph"] as const;
const QUERY_KEYS = [
  "top_k",
  "mode",
  "filters",
  "rerank",
  "budget_tokens",
  "temperature",
  "max_tokens",
  "multi_step",
  "graph",
  "answerability_check",
] as const;
const RUN_KEYS = [
  "mode",
  "rerank",
  "candidate_k",
  "filters",
  "k_values",
  "answers",
  "top_k",
  "budget_tokens",
  "temperature",
  "max_tokens",
] as const;

/** The HTTP side of the client: requests, retries, timeouts, errors. */
class Transport {
  readonly baseUrl: string;
  readonly timeoutMs: number;
  readonly maxRetries: number;
  private readonly headers: Record<string, string>;
  private readonly fetchImpl: FetchLike;
  /** Replaceable in tests. */
  sleep: (ms: number, signal?: AbortSignal) => Promise<void> = sleep;
  now: () => number = () => Date.now();

  constructor(options: ClientOptions) {
    this.baseUrl = (options.baseUrl ?? DEFAULT_BASE_URL).replace(/\/+$/, "");
    this.timeoutMs = options.timeoutMs ?? 30_000;
    this.maxRetries = options.maxRetries ?? 2;
    const apiKey = options.apiKey === undefined ? envApiKey() : options.apiKey;
    this.headers = { Accept: "application/json" };
    if (apiKey) {
      this.headers.Authorization = `Bearer ${apiKey}`;
    }
    Object.assign(this.headers, options.headers ?? {});
    const platformFetch = typeof fetch === "function" ? fetch.bind(globalThis) : undefined;
    const chosen = options.fetch ?? platformFetch;
    if (chosen === undefined) {
      throw new TypeError("no fetch in this runtime: pass the fetch option");
    }
    this.fetchImpl = chosen;
  }

  url(call: Call): string {
    const params = new URLSearchParams();
    for (const [key, value] of Object.entries(call.query ?? {})) {
      if (value !== undefined && value !== null) {
        params.set(key, String(value));
      }
    }
    const query = params.toString();
    return `${this.baseUrl}${API_PREFIX}${call.path}${query ? `?${query}` : ""}`;
  }

  /** Send a call and read its response; only GETs are retried. */
  async run<T>(call: Call, request: RequestOptions, read: Reader<T>): Promise<T> {
    const retry = call.retry ?? call.method === "GET";
    const userSignal = request.signal;
    const timeoutMs = request.timeoutMs ?? this.timeoutMs;
    for (let attempt = 0; ; attempt++) {
      const requestId = newRequestId();
      const timeout = new AbortController();
      let timedOut = false;
      const timer =
        timeoutMs > 0
          ? setTimeout(() => {
              timedOut = true;
              timeout.abort(new DOMException("the request timed out", "TimeoutError"));
            }, timeoutMs)
          : undefined;
      const signal = userSignal ? AbortSignal.any([userSignal, timeout.signal]) : timeout.signal;
      const failure = (cause: unknown, what: string): unknown => {
        if (userSignal?.aborted) {
          return userSignal.reason;
        }
        if (timedOut) {
          return new TransportError(`no answer within ${timeoutMs} ms`, requestId, { cause });
        }
        return new TransportError(`${what}: ${describe(cause)}`, requestId, { cause });
      };
      try {
        let response: Response;
        try {
          response = await this.fetchImpl(this.url(call), {
            method: call.method,
            headers: this.requestHeaders(call, requestId),
            body: call.form ?? (call.json === undefined ? undefined : JSON.stringify(call.json)),
            signal,
          });
        } catch (cause) {
          const error = failure(cause, "could not reach the server");
          if (retry && attempt < this.maxRetries && error instanceof TransportError) {
            clearTimeout(timer);
            await this.sleep(backoffMs(attempt), userSignal);
            continue;
          }
          throw error;
        }
        if (retry && attempt < this.maxRetries && RETRY_STATUSES.has(response.status)) {
          clearTimeout(timer);
          await response.body?.cancel().catch(() => undefined);
          await this.sleep(retryDelayMs(attempt, response), userSignal);
          continue;
        }
        try {
          if (!response.ok && !(call.okStatuses ?? []).includes(response.status)) {
            throw await errorFromResponse(response, requestId);
          }
          return await read(response, response.headers.get("X-Request-ID") ?? requestId);
        } catch (cause) {
          if (cause instanceof ApiError) {
            throw cause;
          }
          throw failure(cause, "the response could not be read");
        }
      } finally {
        clearTimeout(timer);
      }
    }
  }

  private requestHeaders(call: Call, requestId: string): Headers {
    const headers = new Headers(this.headers);
    headers.set("X-Request-ID", requestId);
    if (call.json !== undefined) {
      headers.set("Content-Type", "application/json");
    }
    if (call.stream) {
      headers.set("Accept", "text/event-stream");
    }
    return headers;
  }

  async wait<T>(
    poll: () => Promise<T>,
    done: (current: T) => boolean,
    what: (current: T) => string,
    options: WaitOptions,
    defaultTimeoutMs: number | null,
  ): Promise<T> {
    const limit = options.waitTimeoutMs === undefined ? defaultTimeoutMs : options.waitTimeoutMs;
    const deadline = limit === null ? null : this.now() + limit;
    for (;;) {
      const current = await poll();
      if (done(current)) {
        return current;
      }
      if (deadline !== null && this.now() >= deadline) {
        throw new WaitTimeoutError(`${what(current)} after ${limit} ms`, current);
      }
      await this.sleep(options.intervalMs ?? 1000, options.signal);
    }
  }
}

/**
 * The events of one streamed query. Iterate over it with `for await`; leaving the loop early
 * closes the connection, so the server stops generating. A stream can be read once.
 */
export class QueryStream implements AsyncIterable<QueryEvent> {
  readonly requestId: string;
  retrieval: RetrievalResult | null = null;
  context: AssembledContext | null = null;
  /** Set once the final event has arrived. */
  answer: Answer | null = null;
  private readonly parts: string[] = [];
  private readonly reader: ReadableStreamDefaultReader<Uint8Array>;
  private readonly signal: AbortSignal | undefined;
  private readonly iterator: AsyncGenerator<QueryEvent, void, undefined>;
  private closed = false;

  constructor(body: ReadableStream<Uint8Array>, requestId: string, signal?: AbortSignal) {
    this.requestId = requestId;
    this.reader = body.getReader();
    this.signal = signal;
    this.iterator = this.events();
  }

  /** The answer text received so far. */
  get text(): string {
    return this.parts.join("");
  }

  [Symbol.asyncIterator](): AsyncGenerator<QueryEvent, void, undefined> {
    return this.iterator;
  }

  /** Read the rest of the stream and return the final answer. */
  async finalAnswer(): Promise<Answer> {
    for await (const _event of this.iterator) {
      // Each event updates retrieval, context, text and answer.
    }
    if (this.answer === null) {
      throw this.error("stream_incomplete", "the stream was closed before the final answer");
    }
    return this.answer;
  }

  /** Stop reading; the server stops generating. */
  async close(): Promise<void> {
    if (!this.closed) {
      this.closed = true;
      await this.reader.cancel().catch(() => undefined);
    }
  }

  private async *events(): AsyncGenerator<QueryEvent, void, undefined> {
    const parser = new SseParser();
    const decoder = new TextDecoder();
    try {
      for (;;) {
        let chunk: ReadableStreamReadResult<Uint8Array>;
        try {
          chunk = await this.reader.read();
        } catch (cause) {
          if (this.signal?.aborted) {
            throw this.signal.reason;
          }
          throw this.error("stream_interrupted", `the stream was interrupted: ${describe(cause)}`);
        }
        const text = chunk.done ? decoder.decode() : decoder.decode(chunk.value, { stream: true });
        for (const serverEvent of parser.feed(text)) {
          const event = this.handle(serverEvent);
          if (event !== null) {
            yield event;
          }
        }
        if (chunk.done) {
          break;
        }
      }
      if (this.answer === null) {
        throw this.error("stream_incomplete", "the stream ended before the final answer");
      }
    } finally {
      await this.close();
    }
  }

  private handle(event: ServerEvent): QueryEvent | null {
    switch (event.event) {
      case "error": {
        const body = this.parse(event.data);
        const code = isRecord(body) && typeof body.code === "string" ? body.code : "stream_error";
        const message = isRecord(body) && typeof body.message === "string" ? body.message : event.data;
        throw this.error(code, message);
      }
      case "retrieval":
        this.retrieval = this.parse(event.data) as RetrievalResult;
        return { type: "retrieval", data: this.retrieval };
      case "context":
        this.context = this.parse(event.data) as AssembledContext;
        return { type: "context", data: this.context };
      case "delta": {
        const delta = String(this.parse(event.data));
        this.parts.push(delta);
        return { type: "delta", data: delta };
      }
      case "answer":
        this.answer = this.parse(event.data) as Answer;
        return { type: "answer", data: this.answer };
      default:
        return null;
    }
  }

  private parse(data: string): unknown {
    try {
      return JSON.parse(data);
    } catch {
      throw this.error("invalid_event", `the server sent an event that is not JSON: ${JSON.stringify(data.slice(0, 80))}`);
    }
  }

  private error(code: string, message: string): StreamError {
    return new StreamError(code, message, {
      requestId: this.requestId,
      retrieval: this.retrieval,
      context: this.context,
      text: this.text,
    });
  }
}

class Namespace {
  protected readonly http: Transport;

  constructor(http: Transport) {
    this.http = http;
  }
}

export class Collections extends Namespace {
  list(options: ListOptions = {}): Promise<Page<CollectionInfo>> {
    const query = { limit: options.limit ?? 100, offset: options.offset ?? 0 };
    return this.http.run({ method: "GET", path: `/collections`, query }, options, json<Page<CollectionInfo>>);
  }

  iter(options: RequestOptions = {}): AsyncGenerator<CollectionInfo> {
    return pages((offset) => this.list({ ...options, limit: LIST_LIMIT, offset }));
  }

  get(name: string, options: RequestOptions = {}): Promise<CollectionInfo> {
    return this.http.run({ method: "GET", path: `/collections/${seg(name)}` }, options, json<CollectionInfo>);
  }

  create(name: string, options: RequestOptions = {}): Promise<CollectionInfo> {
    return this.http.run({ method: "POST", path: `/collections`, json: { name } }, options, json<CollectionInfo>);
  }

  delete(name: string, options: RequestOptions = {}): Promise<void> {
    return this.http.run({ method: "DELETE", path: `/collections/${seg(name)}` }, options, nothing);
  }
}

function metadataBody(change: MetadataChange): { set: MetadataChange["set"]; remove: string[] } {
  return { set: change.set ?? {}, remove: change.remove ?? [] };
}

export class Documents extends Namespace {
  /** One page of documents by source key. */
  list(collection: string, options: DocumentListOptions = {}): Promise<Page<DocumentInfo>> {
    const query = { limit: options.limit ?? 100, offset: options.offset ?? 0, q: options.query || undefined };
    return this.http.run(
      { method: "GET", path: `/collections/${seg(collection)}/documents`, query },
      options,
      json<Page<DocumentInfo>>,
    );
  }

  iter(collection: string, options: Omit<DocumentListOptions, "limit" | "offset"> = {}): AsyncGenerator<DocumentInfo> {
    return pages((offset) => this.list(collection, { ...options, limit: LIST_LIMIT, offset }));
  }

  get(collection: string, documentId: string, options: RequestOptions = {}): Promise<DocumentInfo> {
    return this.http.run(
      { method: "GET", path: `/collections/${seg(collection)}/documents/${seg(documentId)}` },
      options,
      json<DocumentInfo>,
    );
  }

  async chunks(collection: string, documentId: string, options: RequestOptions = {}): Promise<DocumentChunk[]> {
    const list = await this.http.run(
      { method: "GET", path: `/collections/${seg(collection)}/documents/${seg(documentId)}/chunks` },
      options,
      json<ChunkList>,
    );
    return list.items;
  }

  delete(collection: string, documentId: string, options: RequestOptions = {}): Promise<DeletedDocument> {
    return this.http.run(
      { method: "DELETE", path: `/collections/${seg(collection)}/documents/${seg(documentId)}` },
      options,
      json<DeletedDocument>,
    );
  }

  /** Delete up to 500 documents; IDs not in the collection come back in `missing`. */
  deleteMany(collection: string, documentIds: string[], options: RequestOptions = {}): Promise<BulkDeleteReport> {
    return this.http.run(
      { method: "POST", path: `/collections/${seg(collection)}/documents/delete`, json: { document_ids: documentIds } },
      options,
      json<BulkDeleteReport>,
    );
  }

  /** Set and remove metadata keys without re-indexing the document. */
  updateMetadata(
    collection: string,
    documentId: string,
    change: MetadataChange,
    options: RequestOptions = {},
  ): Promise<DocumentInfo> {
    return this.http.run(
      {
        method: "PATCH",
        path: `/collections/${seg(collection)}/documents/${seg(documentId)}`,
        json: metadataBody(change),
      },
      options,
      json<DocumentInfo>,
    );
  }

  updateMetadataMany(
    collection: string,
    documentIds: string[],
    change: MetadataChange,
    options: RequestOptions = {},
  ): Promise<MetadataUpdateReport> {
    return this.http.run(
      {
        method: "PATCH",
        path: `/collections/${seg(collection)}/documents`,
        json: { document_ids: documentIds, ...metadataBody(change) },
      },
      options,
      json<MetadataUpdateReport>,
    );
  }

  /** Replace the document's access groups ([]: visible to every key of the collection). */
  setAccessGroups(
    collection: string,
    documentId: string,
    groups: string[],
    options: RequestOptions = {},
  ): Promise<DocumentInfo> {
    if (!Array.isArray(groups)) {
      throw new TypeError("groups must be an array of group names");
    }
    return this.http.run(
      {
        method: "PUT",
        path: `/collections/${seg(collection)}/documents/${seg(documentId)}/access`,
        json: { access_groups: groups },
      },
      options,
      json<DocumentInfo>,
    );
  }
}

export class Ingestion extends Namespace {
  /** Upload files; with `wait` the server ingests them before answering. */
  upload(collection: string, files: FileInput[], options: UploadOptions = {}): Promise<IngestionJob> {
    if (files.length === 0) {
      throw new TypeError("give at least one file to upload");
    }
    if (options.access_groups !== undefined && !Array.isArray(options.access_groups)) {
      throw new TypeError("access_groups must be an array of group names");
    }
    const form = new FormData();
    form.append("collection", collection);
    if (options.metadata !== undefined) {
      form.append("metadata", JSON.stringify(options.metadata));
    }
    if (options.access_groups !== undefined) {
      form.append("access_groups", JSON.stringify(options.access_groups));
    }
    for (const file of files) {
      const [blob, name] = filePart(file);
      form.append("files", blob, name);
    }
    const query = options.wait ? { wait: "true" } : undefined;
    return this.http.run({ method: "POST", path: `/ingestion`, query, form }, options, json<IngestionJob>);
  }

  get(jobId: string, options: RequestOptions = {}): Promise<IngestionJob> {
    return this.http.run({ method: "GET", path: `/ingestion/${seg(jobId)}` }, options, json<IngestionJob>);
  }

  /** Poll until the job is completed or failed; WaitTimeoutError after waitTimeoutMs (300 000). */
  wait(job: IngestionJob | string, options: WaitOptions = {}): Promise<IngestionJob> {
    const jobId = typeof job === "string" ? job : job.id;
    return this.http.wait(
      () => this.get(jobId, options),
      (current) => JOB_FINAL.has(current.status),
      (current) => `ingestion job ${jobId} is still ${current.status}`,
      options,
      300_000,
    );
  }
}

export class Evaluation extends Namespace {
  /** Upload an evaluation set (JSONL, JSON or CSV). */
  uploadSet(
    collection: string,
    name: string,
    file: FileInput,
    options: RequestOptions & { description?: string } = {},
  ): Promise<EvalSetCreated> {
    const form = new FormData();
    form.append("name", name);
    if (options.description !== undefined) {
      form.append("description", options.description);
    }
    const [blob, fileName] = filePart(file);
    form.append("file", blob, fileName);
    return this.http.run(
      { method: "POST", path: `/collections/${seg(collection)}/eval-sets`, form },
      options,
      json<EvalSetCreated>,
    );
  }

  listSets(collection: string, options: ListOptions = {}): Promise<Page<EvalSetSummary>> {
    const query = { limit: options.limit ?? 100, offset: options.offset ?? 0 };
    return this.http.run(
      { method: "GET", path: `/collections/${seg(collection)}/eval-sets`, query },
      options,
      json<Page<EvalSetSummary>>,
    );
  }

  iterSets(collection: string, options: RequestOptions = {}): AsyncGenerator<EvalSetSummary> {
    return pages((offset) => this.listSets(collection, { ...options, limit: LIST_LIMIT, offset }));
  }

  getSet(collection: string, setId: string, options: RequestOptions = {}): Promise<EvalSetDetail> {
    return this.http.run(
      { method: "GET", path: `/collections/${seg(collection)}/eval-sets/${seg(setId)}` },
      options,
      json<EvalSetDetail>,
    );
  }

  deleteSet(collection: string, setId: string, options: RequestOptions = {}): Promise<void> {
    return this.http.run(
      { method: "DELETE", path: `/collections/${seg(collection)}/eval-sets/${seg(setId)}` },
      options,
      nothing,
    );
  }

  startRun(collection: string, setId: string, options: StartRunOptions = {}): Promise<EvalRun> {
    return this.http.run(
      {
        method: "POST",
        path: `/collections/${seg(collection)}/eval-sets/${seg(setId)}/runs`,
        json: compact(options, RUN_KEYS),
      },
      options,
      json<EvalRun>,
    );
  }

  listRuns(collection: string, setId: string, options: ListOptions = {}): Promise<Page<EvalRun>> {
    const query = { limit: options.limit ?? 100, offset: options.offset ?? 0 };
    return this.http.run(
      { method: "GET", path: `/collections/${seg(collection)}/eval-sets/${seg(setId)}/runs`, query },
      options,
      json<Page<EvalRun>>,
    );
  }

  iterRuns(collection: string, setId: string, options: RequestOptions = {}): AsyncGenerator<EvalRun> {
    return pages((offset) => this.listRuns(collection, setId, { ...options, limit: LIST_LIMIT, offset }));
  }

  getRun(collection: string, runId: string, options: RequestOptions = {}): Promise<EvalRun> {
    return this.http.run(
      { method: "GET", path: `/collections/${seg(collection)}/eval-runs/${seg(runId)}` },
      options,
      json<EvalRun>,
    );
  }

  cancelRun(collection: string, runId: string, options: RequestOptions = {}): Promise<EvalRun> {
    return this.http.run(
      { method: "POST", path: `/collections/${seg(collection)}/eval-runs/${seg(runId)}/cancel` },
      options,
      json<EvalRun>,
    );
  }

  deleteRun(collection: string, runId: string, options: RequestOptions = {}): Promise<void> {
    return this.http.run(
      { method: "DELETE", path: `/collections/${seg(collection)}/eval-runs/${seg(runId)}` },
      options,
      nothing,
    );
  }

  /** Poll until the run ends; giving up does not cancel the run. No time limit by default. */
  wait(run: EvalRun | string, options: WaitOptions & { collection?: string } = {}): Promise<EvalRun> {
    const collection = typeof run === "string" ? options.collection : run.collection;
    const runId = typeof run === "string" ? run : run.id;
    if (collection === undefined) {
      throw new TypeError("pass collection when waiting for a run by its ID");
    }
    return this.http.wait(
      () => this.getRun(collection, runId, options),
      (current) => RUN_FINAL.has(current.status),
      (current) => `evaluation run ${runId} is still ${current.status}`,
      options,
      null,
    );
  }

  /** Per-question results; sorting by a metric puts the weakest first and errors last. */
  results(collection: string, runId: string, options: ResultsOptions = {}): Promise<EvalResultPage> {
    const query = {
      limit: options.limit ?? 50,
      offset: options.offset ?? 0,
      sort: options.sort ?? "position",
      filter: options.errorsOnly ? "errors" : undefined,
    };
    return this.http.run(
      { method: "GET", path: `/collections/${seg(collection)}/eval-runs/${seg(runId)}/results`, query },
      options,
      json<EvalResultPage>,
    );
  }

  iterResults(
    collection: string,
    runId: string,
    options: Omit<ResultsOptions, "limit" | "offset"> = {},
  ): AsyncGenerator<EvalResult> {
    return pages((offset) => this.results(collection, runId, { ...options, limit: RESULTS_LIMIT, offset }));
  }

  /** Compare two runs of the same set; `metric` picks the per-question metric. */
  compare(collection: string, base: string, candidate: string, options: CompareOptions = {}): Promise<EvalComparison> {
    return this.http.run(
      {
        method: "GET",
        path: `/collections/${seg(collection)}/eval-runs/compare`,
        query: { base, candidate, metric: options.metric },
      },
      options,
      json<EvalComparison>,
    );
  }
}

/** A client for a rag-engine server. */
export class RagEngineClient {
  readonly collections: Collections;
  readonly documents: Documents;
  readonly ingestion: Ingestion;
  readonly evaluation: Evaluation;
  /** @internal */
  readonly http: Transport;

  constructor(options: ClientOptions = {}) {
    this.http = new Transport(options);
    this.collections = new Collections(this.http);
    this.documents = new Documents(this.http);
    this.ingestion = new Ingestion(this.http);
    this.evaluation = new Evaluation(this.http);
  }

  get baseUrl(): string {
    return this.http.baseUrl;
  }

  health(options: RequestOptions = {}): Promise<Health> {
    return this.http.run({ method: "GET", path: `/health` }, options, json<Health>);
  }

  /** Readiness; an unavailable store (503) is a result, not an error, and is never retried. */
  ready(options: RequestOptions = {}): Promise<Readiness> {
    return this.http.run(
      { method: "GET", path: `/health/ready`, okStatuses: [503], retry: false },
      options,
      json<Readiness>,
    );
  }

  models(options: RequestOptions = {}): Promise<ModelInfo> {
    return this.http.run({ method: "GET", path: `/models` }, options, json<ModelInfo>);
  }

  metrics(options: RequestOptions = {}): Promise<MetricsSnapshot> {
    return this.http.run({ method: "GET", path: `/metrics` }, options, json<MetricsSnapshot>);
  }

  /** This API key's limits and today's usage. */
  usage(options: RequestOptions = {}): Promise<Usage> {
    return this.http.run({ method: "GET", path: `/usage` }, options, json<Usage>);
  }

  retrieve(query: string, collection: string, options: RetrieveOptions = {}): Promise<RetrievalResult> {
    return this.http.run(
      { method: "POST", path: `/retrieval`, json: { query, collection, ...compact(options, RETRIEVE_KEYS) } },
      options,
      json<RetrievalResult>,
    );
  }

  query(question: string, collection: string, options: QueryOptions = {}): Promise<Answer> {
    return this.http.run(
      {
        method: "POST",
        path: `/query`,
        json: { question, collection, ...compact(options, QUERY_KEYS), stream: false },
      },
      options,
      json<Answer>,
    );
  }

  /**
   * Start a streamed answer. Resolves once the response has started (HTTP errors reject as
   * ApiError); iterate the result for its events.
   */
  queryStream(question: string, collection: string, options: QueryOptions = {}): Promise<QueryStream> {
    return this.http.run(
      {
        method: "POST",
        path: `/query`,
        json: { question, collection, ...compact(options, QUERY_KEYS), stream: true },
        stream: true,
      },
      options,
      async (response, requestId) => {
        if (response.body === null) {
          throw new TypeError("the response has no body");
        }
        return new QueryStream(response.body, requestId, options.signal);
      },
    );
  }
}
