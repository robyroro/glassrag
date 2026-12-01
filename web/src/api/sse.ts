/**
 * Incremental parser for text/event-stream. The console reads streams with fetch rather than
 * EventSource because EventSource can neither POST nor send the API key header.
 */

export interface SseEvent {
  event: string;
  data: string;
}

function parseBlock(block: string): SseEvent | null {
  let event = "message";
  const data: string[] = [];
  for (const line of block.split("\n")) {
    if (line === "" || line.startsWith(":")) {
      continue;
    }
    const colon = line.indexOf(":");
    const field = colon === -1 ? line : line.slice(0, colon);
    let value = colon === -1 ? "" : line.slice(colon + 1);
    if (value.startsWith(" ")) {
      value = value.slice(1);
    }
    if (field === "event") {
      event = value;
    } else if (field === "data") {
      data.push(value);
    }
  }
  return data.length > 0 ? { event, data: data.join("\n") } : null;
}

export class SseParser {
  private buffer = "";
  private pendingCr = false;

  /** Add decoded text; return the events it completed. */
  feed(chunk: string): SseEvent[] {
    let text = (this.pendingCr ? "\r" : "") + chunk;
    this.pendingCr = text.endsWith("\r");
    if (this.pendingCr) {
      text = text.slice(0, -1);
    }
    this.buffer += text.replace(/\r\n?/g, "\n");
    const events: SseEvent[] = [];
    let boundary = this.buffer.indexOf("\n\n");
    while (boundary !== -1) {
      const event = parseBlock(this.buffer.slice(0, boundary));
      if (event) {
        events.push(event);
      }
      this.buffer = this.buffer.slice(boundary + 2);
      boundary = this.buffer.indexOf("\n\n");
    }
    return events;
  }
}

/** Read a response body to the end, calling `onEvent` for each complete event. */
export async function readSse(
  body: ReadableStream<Uint8Array>,
  onEvent: (event: SseEvent) => void,
): Promise<void> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  const parser = new SseParser();
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) {
        break;
      }
      for (const event of parser.feed(decoder.decode(value, { stream: true }))) {
        onEvent(event);
      }
    }
    for (const event of parser.feed(decoder.decode())) {
      onEvent(event);
    }
  } finally {
    reader.releaseLock();
  }
}
