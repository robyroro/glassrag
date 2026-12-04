import { describe, expect, it } from "vitest";

import { SseParser } from "../src/index.js";

describe("SseParser", () => {
  it("parses events split at any point", () => {
    const stream = 'event: delta\ndata: "Hel"\n\n: comment\r\nevent: delta\r\ndata: "lo"\r\n\r\ndata: a\ndata: b\n\n';
    for (let cut = 0; cut <= stream.length; cut++) {
      const parser = new SseParser();
      const events = [...parser.feed(stream.slice(0, cut)), ...parser.feed(stream.slice(cut))];
      expect(events).toEqual([
        { event: "delta", data: '"Hel"' },
        { event: "delta", data: '"lo"' },
        { event: "message", data: "a\nb" },
      ]);
    }
  });

  it("drops an unfinished event and ignores id and retry", () => {
    const parser = new SseParser();
    expect(parser.feed("id: 4\nretry: 10\nevent: x\ndata\n\nevent: y\ndata: 1")).toEqual([
      { event: "x", data: "" },
    ]);
  });

  it("treats a lone carriage return as a line end", () => {
    const parser = new SseParser();
    expect(parser.feed("data: 1\r")).toEqual([]);
    expect(parser.feed("\rdata: 2\r\r")).toEqual([{ event: "message", data: "1" }]);
    // The last "\r" may start a "\r\n": the event completes with the next chunk.
    expect(parser.feed("\n")).toEqual([{ event: "message", data: "2" }]);
  });
});
