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
