import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError, RagEngineClient, StreamError, TransportError, WaitTimeoutError } from "../src/index.js";
import type { IngestionJob, QueryEvent } from "../src/index.js";
import { errorResponse, fakeClient, jsonResponse, sseResponse } from "./fake.js";

const COLLECTION = {
  name: "docs",
  embedding_provider: "hashing",
  embedding_model: "h",
  dimension: 8,
  metric: "cosine",
  created_at: "2026-12-04T00:00:00Z",
  document_count: 0,
  chunk_count: 0,
};

function job(status: IngestionJob["status"]): IngestionJob {
  return {
    id: "j/1",
    collection: "docs",
    status,
    total: 1,
    processed: status === "completed" ? 1 : 0,
    items: [],
    created_at: "",
    updated_at: "",
  };
}

afterEach(() => {
  vi.unstubAllEnvs();
});

describe("requests", () => {
  it("builds the URL, headers and JSON body", async () => {
    const { client, sent } = fakeClient([jsonResponse(COLLECTION, 201)]);
    await expect(client.collections.create("docs")).resolves.toEqual(COLLECTION);
    const [request] = sent;
    expect(request?.url).toBe("http://rag.test/api/v1/collections");
    expect(request?.method).toBe("POST");
    expect(request?.headers.get("authorization")).toBe("Bearer k-1");
    expect(request?.headers.get("content-type")).toBe("application/json");
    expect(request?.headers.get("x-request-id")).toMatch(/^[0-9a-f]{32}$/);
    expect(JSON.parse(String(request?.body))).toEqual({ name: "docs" });
  });

  it("encodes path segments and drops unset query parameters", async () => {
    const page = { items: [], limit: 100, offset: 0, next_offset: null };
    const { client, sent } = fakeClient([jsonResponse(page), jsonResponse(page)]);
    await client.documents.list("a b/c", { query: "net" });
    await client.documents.list("docs");
    expect(sent[0]?.url).toBe("http://rag.test/api/v1/collections/a%20b%2Fc/documents?limit=100&offset=0&q=net");
    expect(sent[1]?.url).toBe("http://rag.test/api/v1/collections/docs/documents?limit=100&offset=0");
  });

  it("leaves unset options to the server", async () => {
    const { client, sent } = fakeClient([jsonResponse({}), jsonResponse({})]);
    await client.retrieve("q", "docs", { top_k: 3, mode: "dense", signal: new AbortController().signal });
    await client.query("why?", "docs", { temperature: 0 });
    expect(JSON.parse(String(sent[0]?.body))).toEqual({ query: "q", collection: "docs", top_k: 3, mode: "dense" });
    expect(JSON.parse(String(sent[1]?.body))).toEqual({
      question: "why?",
      collection: "docs",
      temperature: 0,
      stream: false,
    });
  });

  it("sends graph when it is set", async () => {
    const { client, sent } = fakeClient([jsonResponse({}), jsonResponse({})]);
    await client.retrieve("q", "docs", { graph: true });
    await client.query("why?", "docs", { graph: false });
    expect(JSON.parse(String(sent[0]?.body))).toEqual({ query: "q", collection: "docs", graph: true });
    expect(JSON.parse(String(sent[1]?.body))).toMatchObject({ question: "why?", graph: false });
  });

  it("sends multi_step when it is set", async () => {
    const { client, sent } = fakeClient([jsonResponse({}), jsonResponse({})]);
    await client.retrieve("q", "docs", { multi_step: true });
    await client.query("why?", "docs", { multi_step: false });
    expect(JSON.parse(String(sent[0]?.body))).toEqual({ query: "q", collection: "docs", multi_step: true });
    expect(JSON.parse(String(sent[1]?.body))).toMatchObject({ question: "why?", multi_step: false });
  });

  it("sends answerability_check when it is set", async () => {
    const { client, sent } = fakeClient([jsonResponse({})]);
    await client.query("why?", "docs", { answerability_check: true });
    expect(JSON.parse(String(sent[0]?.body))).toMatchObject({ question: "why?", answerability_check: true });
  });

  it("reads the API key from RAG_ENGINE_API_KEY unless one is given", async () => {
    vi.stubEnv("RAG_ENGINE_API_KEY", "from-env");
    const env = fakeClient([jsonResponse({ status: "ok", version: "1" })], { apiKey: undefined });
    await env.client.health();
    expect(env.sent[0]?.headers.get("authorization")).toBe("Bearer from-env");
    const none = fakeClient([jsonResponse({ status: "ok", version: "1" })], { apiKey: null });
    await none.client.health();
    expect(none.sent[0]?.headers.has("authorization")).toBe(false);
  });

  it("sends metadata changes, access groups and bulk deletions", async () => {
    const { client, sent } = fakeClient([jsonResponse({}), jsonResponse({}), jsonResponse({}), jsonResponse({})]);
    await client.documents.updateMetadata("docs", "d1", { set: { team: "net" } });
    await client.documents.updateMetadataMany("docs", ["d1", "d2"], { remove: ["old"] });
    await client.documents.setAccessGroups("docs", "d1", ["ops"]);
    await client.documents.deleteMany("docs", ["d1"]);
    expect(sent.map((r) => `${r.method} ${r.url.replace("http://rag.test/api/v1", "")}`)).toEqual([
      "PATCH /collections/docs/documents/d1",
      "PATCH /collections/docs/documents",
      "PUT /collections/docs/documents/d1/access",
      "POST /collections/docs/documents/delete",
    ]);
    expect(sent.map((r) => JSON.parse(String(r.body)))).toEqual([
      { set: { team: "net" }, remove: [] },
      { document_ids: ["d1", "d2"], set: {}, remove: ["old"] },
      { access_groups: ["ops"] },
      { document_ids: ["d1"] },
    ]);
    expect(() => client.documents.setAccessGroups("docs", "d1", "ops" as unknown as string[])).toThrow(TypeError);
  });

  it("returns nothing for deletions", async () => {
    const { client } = fakeClient([new Response(null, { status: 204 })]);
    await expect(client.collections.delete("docs")).resolves.toBeUndefined();
  });

  it("asks for results, errors only, and comparisons", async () => {
    const { client, sent } = fakeClient([jsonResponse({}), jsonResponse({})]);
    await client.evaluation.results("docs", "r1", { sort: "ndcg@10", errorsOnly: true });
    await client.evaluation.compare("docs", "r1", "r2", { metric: "mrr" });
    expect(sent[0]?.url).toBe(
      "http://rag.test/api/v1/collections/docs/eval-runs/r1/results?limit=50&offset=0&sort=ndcg%4010&filter=errors",
    );
    expect(sent[1]?.url).toBe(
      "http://rag.test/api/v1/collections/docs/eval-runs/compare?base=r1&candidate=r2&metric=mrr",
    );
  });
});

describe("errors", () => {
  it("maps the error envelope", async () => {
    const { client } = fakeClient([errorResponse(404, "collection_not_found", "no collection named docs")]);
    const error = await client.collections.get("docs").catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({
      status: 404,
      code: "collection_not_found",
      message: "no collection named docs",
      requestId: "srv-1",
      details: [],
    });
  });

  it("falls back to the status line without an envelope", async () => {
    const { client } = fakeClient([new Response("<html>", { status: 418, statusText: "I'm a teapot" })]);
    await expect(client.collections.create("x")).rejects.toMatchObject({
      status: 418,
      code: "http_error",
      message: "the server answered 418 I'm a teapot",
    });
  });

  it("exposes Retry-After on refusals", async () => {
    const { client } = fakeClient([errorResponse(429, "quota_exceeded", "over", { "Retry-After": "120" })]);
    await expect(client.query("q", "docs")).rejects.toMatchObject({ code: "quota_exceeded", retryAfter: 120 });
  });

  it("treats a 503 from the readiness check as a result", async () => {
    const body = { status: "unavailable", checks: { metadata: false } };
    const { client, sent } = fakeClient([jsonResponse(body, 503)]);
    await expect(client.ready()).resolves.toEqual(body);
    expect(sent).toHaveLength(1);
  });
});

describe("retries", () => {
  it("retries reads and honours Retry-After, capped at 30 s", async () => {
    const { client, sent, slept } = fakeClient([
      errorResponse(503, "ingestion_queue_full", "busy", { "Retry-After": "3" }),
      errorResponse(429, "rate_limited", "slow down", { "Retry-After": "90" }),
      jsonResponse(COLLECTION),
    ]);
    await expect(client.collections.get("docs")).resolves.toEqual(COLLECTION);
    expect(sent).toHaveLength(3);
    expect(slept).toEqual([3000, 30_000]);
    expect(new Set(sent.map((r) => r.headers.get("x-request-id"))).size).toBe(3);
  });

  it("backs off on 502 and 504 and gives up after maxRetries", async () => {
    const { client, slept } = fakeClient([
      errorResponse(502, "bad_gateway", "a"),
      errorResponse(504, "request_timeout", "b"),
      errorResponse(504, "request_timeout", "c"),
    ]);
    await expect(client.models()).rejects.toMatchObject({ status: 504, message: "c" });
    expect(slept).toEqual([500, 1000]);
  });

  it("retries reads after connection failures", async () => {
    const { client, slept } = fakeClient([new TypeError("fetch failed"), jsonResponse({ status: "ok", version: "1" })]);
    await expect(client.health()).resolves.toEqual({ status: "ok", version: "1" });
    expect(slept).toEqual([500]);
  });

  it("never repeats writes", async () => {
    const busy = fakeClient([errorResponse(503, "ingestion_queue_full", "busy", { "Retry-After": "1" })]);
    await expect(busy.client.ingestion.upload("docs", [new File(["x"], "a.md")])).rejects.toMatchObject({
      status: 503,
      retryAfter: 1,
    });
    expect(busy.sent).toHaveLength(1);
    const down = fakeClient([new TypeError("fetch failed")]);
    const error = await down.client.query("q", "docs").catch((e: unknown) => e);
    expect(error).toBeInstanceOf(TransportError);
    expect((error as TransportError).message).toBe("could not reach the server: fetch failed");
    expect(down.sent).toHaveLength(1);
  });
});

describe("timeouts and aborts", () => {
  const hang = (sent: { signal: AbortSignal | null | undefined }) =>
    new Promise<Response>((_, reject) => {
      sent.signal?.addEventListener("abort", () => reject(sent.signal?.reason));
    });

  it("turns a timeout into a TransportError", async () => {
    const { client } = fakeClient([hang], { timeoutMs: 20, maxRetries: 0 });
    const error = await client.models().catch((e: unknown) => e);
    expect(error).toBeInstanceOf(TransportError);
    expect((error as TransportError).message).toBe("no answer within 20 ms");
  });

  it("rejects with the caller's reason when aborted", async () => {
    const { client } = fakeClient([hang]);
    const controller = new AbortController();
    const pending = client.models({ signal: controller.signal });
    controller.abort(new Error("user left"));
    await expect(pending).rejects.toThrow("user left");
  });

  it("applies a per-call timeout", async () => {
    const { client } = fakeClient([hang], { maxRetries: 0 });
    await expect(client.query("q", "docs", { timeoutMs: 10 })).rejects.toThrow("no answer within 10 ms");
  });
});

describe("uploads", () => {
  it("sends files, metadata and access groups as a form", async () => {
    const { client, sent } = fakeClient([jsonResponse(job("completed"))]);
    await client.ingestion.upload(
      "docs",
      [new File(["# A"], "a.md"), { name: "b.txt", data: "B", type: "text/plain" }, { name: "c.md", data: new Uint8Array([67]) }],
      { metadata: { team: "net" }, access_groups: [], wait: true },
    );
    const request = sent[0];
    expect(request?.url).toBe("http://rag.test/api/v1/ingestion?wait=true");
    const form = request?.body as FormData;
    expect(form.get("collection")).toBe("docs");
    expect(form.get("metadata")).toBe('{"team":"net"}');
    expect(form.get("access_groups")).toBe("[]");
    const files = form.getAll("files") as File[];
    expect(files.map((f) => f.name)).toEqual(["a.md", "b.txt", "c.md"]);
    expect(await Promise.all(files.map((f) => f.text()))).toEqual(["# A", "B", "C"]);
    expect(request?.headers.has("content-type")).toBe(false); // fetch adds the boundary
  });

  it("refuses files without names and empty uploads", () => {
    const { client } = fakeClient([]);
    expect(() => client.ingestion.upload("docs", [new Blob(["x"])])).toThrow("needs a file name");
    expect(() => client.ingestion.upload("docs", [])).toThrow("at least one file");
  });

  it("uploads evaluation sets", async () => {
    const { client, sent } = fakeClient([jsonResponse({})]);
    await client.evaluation.uploadSet("docs", "smoke", { name: "set.jsonl", data: "{}\n" }, { description: "d" });
    const form = sent[0]?.body as FormData;
    expect(sent[0]?.url).toBe("http://rag.test/api/v1/collections/docs/eval-sets");
    expect([form.get("name"), form.get("description"), (form.get("file") as File).name]).toEqual([
      "smoke",
      "d",
      "set.jsonl",
    ]);
  });
});

describe("pages and waiting", () => {
  it("iterates over every page", async () => {
    const { client, sent } = fakeClient([
      jsonResponse({ items: [{ name: "a" }, { name: "b" }], limit: 500, offset: 0, next_offset: 2 }),
      jsonResponse({ items: [{ name: "c" }], limit: 500, offset: 2, next_offset: null }),
    ]);
    const names: string[] = [];
    for await (const collection of client.collections.iter()) {
      names.push(collection.name);
    }
    expect(names).toEqual(["a", "b", "c"]);
    expect(sent.map((r) => new URL(r.url).search)).toEqual(["?limit=500&offset=0", "?limit=500&offset=2"]);
  });

  it("polls a job until it ends", async () => {
    const { client, sent, slept } = fakeClient([
      jsonResponse(job("queued")),
      jsonResponse(job("running")),
      jsonResponse(job("completed")),
    ]);
    const done = await client.ingestion.wait("j/1", { intervalMs: 250 });
    expect(done.status).toBe("completed");
    expect(sent[0]?.url).toBe("http://rag.test/api/v1/ingestion/j%2F1");
    expect(slept).toEqual([250, 250]);
  });

  it("gives up with the last state", async () => {
    const { client } = fakeClient([jsonResponse(job("running")), jsonResponse(job("running"))]);
    let now = 0;
    client.http.now = () => now;
    client.http.sleep = async (ms: number) => {
      now += ms;
    };
    const error = await client.ingestion.wait(job("queued"), { waitTimeoutMs: 1000, intervalMs: 1000 }).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(WaitTimeoutError);
    expect((error as WaitTimeoutError<IngestionJob>).last.status).toBe("running");
    expect((error as Error).message).toBe("ingestion job j/1 is still running after 1000 ms");
  });

  it("needs the collection to wait for a run by ID", () => {
    const { client } = fakeClient([]);
    expect(() => client.evaluation.wait("r1")).toThrow("pass collection");
  });
});

const RETRIEVAL = { query: "q", collection: "docs", hits: [], trace: {} };
const CONTEXT = { items: [], token_count: 0, budget_tokens: 100, dropped: [] };
const ANSWER = { query: "q", collection: "docs", status: "answered", text: "Hello" };

function event(name: string, data: unknown): string {
  return `event: ${name}\ndata: ${JSON.stringify(data)}\n\n`;
}

describe("streamed queries", () => {
  it("yields typed events and keeps the answer", async () => {
    const body = event("retrieval", RETRIEVAL) + event("context", CONTEXT) + event("delta", "Hel") + event("delta", "lo") + event("answer", ANSWER);
    const { client, sent } = fakeClient([sseResponse([body.slice(0, 7), body.slice(7, 60), body.slice(60)])]);
    const stream = await client.queryStream("q", "docs", { top_k: 2 });
    const seen: QueryEvent["type"][] = [];
    for await (const item of stream) {
      seen.push(item.type);
    }
    expect(seen).toEqual(["retrieval", "context", "delta", "delta", "answer"]);
    expect(stream.text).toBe("Hello");
    expect(stream.answer).toEqual(ANSWER);
    expect(stream.requestId).toBe("srv-stream");
    expect(sent[0]?.headers.get("accept")).toBe("text/event-stream");
    expect(JSON.parse(String(sent[0]?.body))).toMatchObject({ top_k: 2, stream: true });
  });

  it("reads to the end with finalAnswer", async () => {
    const { client } = fakeClient([sseResponse([event("delta", "Hi"), event("answer", ANSWER)])]);
    const stream = await client.queryStream("q", "docs");
    await expect(stream.finalAnswer()).resolves.toEqual(ANSWER);
  });

  it("cancels the response when the loop stops early", async () => {
    let cancelled = false;
    const body = new ReadableStream<Uint8Array>({
      pull(controller) {
        controller.enqueue(new TextEncoder().encode(event("delta", "x")));
      },
      cancel() {
        cancelled = true;
      },
    });
    const { client } = fakeClient([new Response(body, { status: 200 })]);
    const stream = await client.queryStream("q", "docs");
    for await (const item of stream) {
      expect(item).toEqual({ type: "delta", data: "x" });
      break;
    }
    expect(cancelled).toBe(true);
    await expect(stream.finalAnswer()).rejects.toMatchObject({ code: "stream_incomplete" });
  });

  it("raises a StreamError with what arrived", async () => {
    const { client } = fakeClient([
      sseResponse([event("retrieval", RETRIEVAL), event("delta", "Par"), event("error", { code: "generation_failed", message: "boom" })]),
    ]);
    const stream = await client.queryStream("q", "docs");
    const error = await stream.finalAnswer().catch((e: unknown) => e);
    expect(error).toBeInstanceOf(StreamError);
    expect(error).toMatchObject({ status: 200, code: "generation_failed", message: "boom", text: "Par", retrieval: RETRIEVAL });
  });

  it("reports a stream that ends early or sends bad events", async () => {
    const short = fakeClient([sseResponse([event("delta", "a")])]);
    await expect((await short.client.queryStream("q", "docs")).finalAnswer()).rejects.toMatchObject({
      code: "stream_incomplete",
    });
    const bad = fakeClient([sseResponse(["event: answer\ndata: {nope\n\n"])]);
    await expect((await bad.client.queryStream("q", "docs")).finalAnswer()).rejects.toMatchObject({
      code: "invalid_event",
    });
  });

  it("reports an interrupted connection", async () => {
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(new TextEncoder().encode(event("delta", "a")));
        controller.error(new Error("socket hang up"));
      },
    });
    const { client } = fakeClient([new Response(body)]);
    const stream = await client.queryStream("q", "docs");
    await expect(stream.finalAnswer()).rejects.toMatchObject({
      code: "stream_interrupted",
      message: "the stream was interrupted: socket hang up",
    });
  });

  it("rejects HTTP errors before the stream starts and never retries", async () => {
    const { client, sent } = fakeClient([errorResponse(503, "ingestion_queue_full", "busy")]);
    await expect(client.queryStream("q", "docs")).rejects.toBeInstanceOf(ApiError);
    expect(sent).toHaveLength(1);
  });

  it("does not time out once the stream has started", async () => {
    const encoder = new TextEncoder();
    const body = new ReadableStream<Uint8Array>({
      async start(controller) {
        controller.enqueue(encoder.encode(event("delta", "a")));
        await new Promise((resolve) => setTimeout(resolve, 60));
        controller.enqueue(encoder.encode(event("answer", ANSWER)));
        controller.close();
      },
    });
    const { client } = fakeClient([new Response(body)], { timeoutMs: 20 });
    await expect((await client.queryStream("q", "docs")).finalAnswer()).resolves.toEqual(ANSWER);
  });
});

describe("construction", () => {
  it("strips trailing slashes from the base URL", () => {
    expect(new RagEngineClient({ baseUrl: "http://h:1///", fetch: async () => new Response() }).baseUrl).toBe("http://h:1");
  });
});
