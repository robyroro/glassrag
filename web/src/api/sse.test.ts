// @vitest-environment node
import { describe, expect, test } from "vitest";
import { readSse, SseParser, type SseEvent } from "./sse";

describe("SseParser", () => {
  test("parses complete events", () => {
    const parser = new SseParser();
    expect(parser.feed('event: delta\ndata: "Hel"\n\nevent: delta\ndata: "lo"\n\n')).toEqual([
      { event: "delta", data: '"Hel"' },
      { event: "delta", data: '"lo"' },
    ]);
  });

  test("buffers events split across chunks", () => {
    const parser = new SseParser();
    expect(parser.feed("event: retr")).toEqual([]);
    expect(parser.feed('ieval\ndata: {"a"')).toEqual([]);
    expect(parser.feed(": 1}\n")).toEqual([]);
    expect(parser.feed("\n")).toEqual([{ event: "retrieval", data: '{"a": 1}' }]);
  });

  test("handles CRLF, including a CR at the end of a chunk", () => {
    const parser = new SseParser();
    expect(parser.feed("event: answer\r")).toEqual([]);
    expect(parser.feed("\ndata: {}\r\n\r\n")).toEqual([{ event: "answer", data: "{}" }]);
  });

  test("joins multi-line data, ignores comments, defaults the event name", () => {
    const parser = new SseParser();
    expect(parser.feed(": keep-alive\ndata: line 1\ndata: line 2\n\n")).toEqual([
      { event: "message", data: "line 1\nline 2" },
    ]);
  });

  test("strips one leading space only, and skips blocks without data", () => {
    const parser = new SseParser();
    expect(parser.feed("event: x\n\ndata:  two spaces\n\n")).toEqual([
      { event: "message", data: " two spaces" },
    ]);
  });
});

function streamOf(chunks: string[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  return new ReadableStream({
    start(controller) {
      for (const chunk of chunks) {
        controller.enqueue(encoder.encode(chunk));
      }
      controller.close();
    },
  });
}

describe("readSse", () => {
  test("delivers events in order, including an error event mid-stream", async () => {
    const seen: SseEvent[] = [];
    await readSse(
      streamOf(['event: delta\ndata: "a"\n', '\nevent: error\ndata: {"code": "x"}\n\n']),
      (event) => seen.push(event),
    );
    expect(seen).toEqual([
      { event: "delta", data: '"a"' },
      { event: "error", data: '{"code": "x"}' },
    ]);
  });

  test("decodes multi-byte characters split across chunks", async () => {
    const bytes = new TextEncoder().encode('data: "café"\n\n');
    const cut = bytes.indexOf(0xc3) + 1;
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(bytes.slice(0, cut));
        controller.enqueue(bytes.slice(cut));
        controller.close();
      },
    });
    const seen: SseEvent[] = [];
    await readSse(stream, (event) => seen.push(event));
    expect(seen).toEqual([{ event: "message", data: '"café"' }]);
  });

  test("discards an incomplete event at the end of the stream", async () => {
    const seen: SseEvent[] = [];
    await readSse(streamOf(['data: "done"\n\ndata: "cut off"\n']), (event) => seen.push(event));
    expect(seen).toEqual([{ event: "message", data: '"done"' }]);
  });
});
