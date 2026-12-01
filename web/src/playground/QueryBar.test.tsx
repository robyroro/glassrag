import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createRef } from "react";
import { describe, expect, test, vi } from "vitest";
import { defaultParams } from "../lib/playgroundParams";
import { QueryBar } from "./QueryBar";
import { QueryHistory } from "./QueryHistory";

function setup(running = false) {
  const onRun = vi.fn();
  const onStop = vi.fn();
  render(
    <QueryBar
      initial={defaultParams("handbook")}
      running={running}
      onRun={onRun}
      onStop={onStop}
      questionRef={createRef<HTMLTextAreaElement>()}
    />,
  );
  return { onRun, onStop };
}

describe("QueryBar", () => {
  test("runs an answer query with server defaults", async () => {
    const { onRun } = setup();
    await userEvent.type(screen.getByLabelText("Question"), "What is ECONNRESET?");
    await userEvent.click(screen.getByRole("button", { name: "Run" }));
    expect(onRun).toHaveBeenCalledWith({ ...defaultParams("handbook"), question: "What is ECONNRESET?" });
  });

  test("Ctrl+Enter runs from the question field", async () => {
    const { onRun } = setup();
    await userEvent.type(screen.getByLabelText("Question"), "timeouts{Control>}{Enter}{/Control}");
    expect(onRun).toHaveBeenCalledOnce();
  });

  test("collects retrieval options and validates input", async () => {
    const { onRun } = setup();
    await userEvent.click(screen.getByRole("button", { name: "Run" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Enter a question.");
    await userEvent.type(screen.getByLabelText("Question"), "timeouts");
    await userEvent.click(screen.getByLabelText("Retrieval"));
    await userEvent.selectOptions(screen.getByLabelText("Retrieval mode"), "sparse");
    await userEvent.type(screen.getByLabelText("Results"), "5");
    await userEvent.selectOptions(screen.getByLabelText("Rerank"), "off");
    await userEvent.click(screen.getByText("Advanced"));
    await userEvent.type(screen.getByLabelText("Candidates per retriever"), "40");
    await userEvent.type(screen.getByLabelText("Metadata filters (JSON)"), "[[1");
    await userEvent.click(screen.getByRole("button", { name: "Run" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Filters must be valid JSON.");
    await userEvent.clear(screen.getByLabelText("Metadata filters (JSON)"));
    await userEvent.type(screen.getByLabelText("Metadata filters (JSON)"), '{{"team": "net"}');
    await userEvent.click(screen.getByRole("button", { name: "Run" }));
    expect(onRun).toHaveBeenCalledWith({
      ...defaultParams("handbook"),
      kind: "retrieval",
      question: "timeouts",
      mode: "sparse",
      topK: 5,
      rerank: false,
      candidateK: 40,
      filters: { team: "net" },
    });
  });

  test("shows Stop while a query runs", async () => {
    const { onStop } = setup(true);
    await userEvent.click(screen.getByRole("button", { name: "Stop" }));
    expect(onStop).toHaveBeenCalledOnce();
  });
});

describe("QueryHistory", () => {
  test("lists queries for this collection and runs one again", async () => {
    const onPick = vi.fn();
    const at = "2026-12-01T10:00:00Z";
    const entry = { params: { ...defaultParams("handbook"), question: "What is ECONNRESET?" }, at };
    const other = { params: { ...defaultParams("notes"), question: "elsewhere" }, at };
    render(
      <QueryHistory
        entries={[entry, other]}
        collection="handbook"
        onPick={onPick}
        onClear={() => {}}
      />,
    );
    expect(screen.queryByText("elsewhere")).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Run again: What is ECONNRESET?" }));
    expect(onPick).toHaveBeenCalledWith(entry.params);
  });

  test("renders nothing without entries for this collection", () => {
    const { container } = render(
      <QueryHistory entries={[]} collection="handbook" onPick={() => {}} onClear={() => {}} />,
    );
    expect(container).toBeEmptyDOMElement();
  });
});
