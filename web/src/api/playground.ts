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
