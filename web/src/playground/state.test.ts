// @vitest-environment node
import { describe, expect, test } from "vitest";
import { ApiError } from "../api/errors";
import { ANSWER, CONTEXT, RETRIEVAL } from "../test/fixtures";
import {
  initialState,
  playgroundReducer as reduce,
  resolveEvidence,
  stepCitation,
  type PlaygroundState,
} from "./state";

const failure = new ApiError({ status: 200, code: "generation_error", message: "stopped", requestId: "r" });

function answered(): PlaygroundState {
  let s = reduce(initialState, { type: "start", kind: "answer" });
  s = reduce(s, { type: "retrieval", result: RETRIEVAL });
  s = reduce(s, { type: "context", context: CONTEXT });
  s = reduce(s, { type: "delta", text: "The peer " });
  return reduce(s, { type: "answer", answer: ANSWER });
}

describe("playgroundReducer", () => {
  test("a retrieval run finishes on its result and selects the first hit", () => {
    let s = reduce(initialState, { type: "start", kind: "retrieval" });
    expect(s.status).toBe("running");
    s = reduce(s, { type: "retrieval", result: RETRIEVAL });
    expect(s.status).toBe("done");
    expect(s.selected).toEqual({ type: "hit", rank: 1 });
  });

  test("an answer run streams text, then takes the final answer and selects its first citation", () => {
    let s = reduce(initialState, { type: "start", kind: "answer" });
    s = reduce(s, { type: "retrieval", result: RETRIEVAL });
    expect(s.status).toBe("running");
    s = reduce(s, { type: "delta", text: "The peer " });
    s = reduce(s, { type: "delta", text: "reset" });
    expect(s.text).toBe("The peer reset");
    s = reduce(s, { type: "answer", answer: ANSWER });
    expect(s.status).toBe("done");
    expect(s.text).toBe(ANSWER.text);
    expect(s.selected).toEqual({ type: "citation", marker: 1 });
  });

  test("an interruption keeps the text received so far", () => {
    let s = reduce(initialState, { type: "start", kind: "answer" });
    s = reduce(s, { type: "delta", text: "The peer" });
    s = reduce(s, { type: "interrupted", error: failure });
    expect(s).toMatchObject({ status: "incomplete", text: "The peer", error: failure });
  });

  test("a failure before any data is an error; stop only affects a running query", () => {
    const failed = reduce(reduce(initialState, { type: "start", kind: "answer" }), {
      type: "failed",
      error: failure,
    });
    expect(failed.status).toBe("error");
    expect(reduce(failed, { type: "stopped" }).status).toBe("error");
    const running = reduce(initialState, { type: "start", kind: "answer" });
    expect(reduce(running, { type: "stopped" }).status).toBe("stopped");
  });

  test("starting again clears the previous run", () => {
    const s = reduce(answered(), { type: "start", kind: "retrieval" });
    expect(s).toEqual({ ...initialState, status: "running", kind: "retrieval" });
  });
});

describe("stepCitation", () => {
  test("moves through citations and wraps around", () => {
    const s = answered();
    expect(stepCitation(s, 1)).toEqual({ type: "citation", marker: 2 });
    expect(stepCitation({ ...s, selected: { type: "citation", marker: 2 } }, 1)).toEqual({
      type: "citation",
      marker: 1,
    });
    expect(stepCitation(s, -1)).toEqual({ type: "citation", marker: 2 });
    expect(stepCitation(initialState, 1)).toBeNull();
  });
});

describe("resolveEvidence", () => {
  test("a citation shows its context text, excerpt and lexical support", () => {
    const evidence = resolveEvidence(answered());
    expect(evidence).toMatchObject({
      marker: 1,
      title: "Errors",
      text: "ECONNRESET means the peer reset the TCP connection.",
      excerpt: "the peer reset the TCP connection.",
      lexicalSupport: 0.88,
      rank: 1,
    });
  });

  test("a hit shows the chunk without an excerpt; a preview marker wins over the selection", () => {
    let s = reduce(initialState, { type: "start", kind: "retrieval" });
    s = reduce(s, { type: "retrieval", result: RETRIEVAL });
    s = reduce(s, { type: "select", selection: { type: "hit", rank: 2 } });
    expect(resolveEvidence(s)).toMatchObject({ rank: 2, excerpt: null, marker: null });
    expect(resolveEvidence(answered(), 2)).toMatchObject({ marker: 2, lexicalSupport: 0.31 });
    expect(resolveEvidence(initialState)).toBeNull();
  });
});
