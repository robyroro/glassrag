// @vitest-environment node
import { expect, test } from "vitest";
import { splitAnswer } from "./answerText";

test("splits text around citation markers", () => {
  expect(splitAnswer("Reset by the peer [1]. Or a timeout [2][3].")).toEqual([
    { kind: "text", text: "Reset by the peer " },
    { kind: "cite", marker: 1 },
    { kind: "text", text: ". Or a timeout " },
    { kind: "cite", marker: 2 },
    { kind: "cite", marker: 3 },
    { kind: "text", text: "." },
  ]);
});

test("text without markers is one segment, and an unfinished marker stays text", () => {
  expect(splitAnswer("No sources")).toEqual([{ kind: "text", text: "No sources" }]);
  expect(splitAnswer("Streaming [1")).toEqual([{ kind: "text", text: "Streaming [1" }]);
  expect(splitAnswer("")).toEqual([]);
});
