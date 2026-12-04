import { RagEngineClient } from "../src/index.js";
import type { ClientOptions } from "../src/index.js";

export interface Sent {
  url: string;
  method: string;
  headers: Headers;
  body: RequestInit["body"];
  signal: AbortSignal | null | undefined;
}

type Reply = Response | Error | ((sent: Sent) => Response | Promise<Response>);

export function jsonResponse(body: unknown, status = 200, headers: Record<string, string> = {}): Response {
  return new Response(status === 204 ? null : JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });
}

export function errorResponse(status: number, code: string, message: string, headers: Record<string, string> = {}): Response {
  return jsonResponse({ error: { code, message, request_id: "srv-1", details: [] } }, status, headers);
}

/** A client whose fetch answers from a queue and records what was sent; sleeps are recorded, not slept. */
export function fakeClient(replies: Reply[], options: ClientOptions = {}) {
  const sent: Sent[] = [];
  const slept: number[] = [];
  const fetch = async (url: string, init: RequestInit): Promise<Response> => {
    const request: Sent = {
      url,
      method: init.method ?? "GET",
      headers: new Headers(init.headers),
      body: init.body,
      signal: init.signal,
    };
    sent.push(request);
    const reply = replies.shift();
    if (reply === undefined) {
      throw new Error(`unexpected request ${request.method} ${url}`);
    }
    if (reply instanceof Error) {
      throw reply;
    }
    return typeof reply === "function" ? reply(request) : reply;
  };
  const client = new RagEngineClient({ baseUrl: "http://rag.test/", apiKey: "k-1", fetch, ...options });
  client.http.sleep = async (ms: number) => {
    slept.push(ms);
  };
  return { client, sent, slept };
}

export function sseResponse(chunks: string[], status = 200): Response {
  const encoder = new TextEncoder();
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) {
        controller.enqueue(encoder.encode(chunk));
      }
      controller.close();
    },
  });
  return new Response(body, { status, headers: { "Content-Type": "text/event-stream", "X-Request-ID": "srv-stream" } });
}
