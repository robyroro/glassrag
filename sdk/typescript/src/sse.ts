/** Incremental parser for text/event-stream (the WHATWG server-sent events format). */

export interface ServerEvent {
  event: string;
  data: string;
}

const LINE_END = /\r\n|\r|\n/;

/**
 * Feed decoded text as it arrives; complete events come back in order. `id` and `retry`
 * fields and comment lines are ignored. An event left incomplete when the stream ends is
 * dropped, as the format specifies.
 */
export class SseParser {
  private buffer = "";
  private event = "";
  private data: string[] = [];

  feed(text: string): ServerEvent[] {
    let input = this.buffer + text;
    // A trailing "\r" may be the first half of "\r\n"; keep it for the next chunk.
    const hold = input.endsWith("\r");
    if (hold) {
      input = input.slice(0, -1);
    }
    const lines = input.split(LINE_END);
    this.buffer = (lines.pop() ?? "") + (hold ? "\r" : "");
    const events: ServerEvent[] = [];
    for (const line of lines) {
      const event = this.line(line);
      if (event !== null) {
        events.push(event);
      }
    }
    return events;
  }

  private line(line: string): ServerEvent | null {
    if (line === "") {
      if (this.data.length === 0) {
        this.event = "";
        return null;
      }
      const event = { event: this.event || "message", data: this.data.join("\n") };
      this.event = "";
      this.data = [];
      return event;
    }
    if (line.startsWith(":")) {
      return null;
    }
    const colon = line.indexOf(":");
    const name = colon === -1 ? line : line.slice(0, colon);
    let value = colon === -1 ? "" : line.slice(colon + 1);
    if (value.startsWith(" ")) {
      value = value.slice(1);
    }
    if (name === "event") {
      this.event = value;
    } else if (name === "data") {
      this.data.push(value);
    }
    return null;
  }
}
