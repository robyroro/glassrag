import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, test, vi } from "vitest";
import { ANSWER, CONTEXT, RETRIEVAL } from "../test/fixtures";
import { AnswerPane } from "./AnswerPane";
import { EvidencePane } from "./EvidencePane";
import { initialState, resolveEvidence, type PlaygroundState } from "./state";
import { TracePane } from "./TracePane";

const done: PlaygroundState = {
  ...initialState,
  status: "done",
  kind: "answer",
  retrieval: RETRIEVAL,
  context: CONTEXT,
  text: ANSWER.text,
  answer: ANSWER,
  selected: { type: "citation", marker: 1 },
};

describe("AnswerPane", () => {
  test("renders citation markers as buttons and reports the status", async () => {
    const onSelect = vi.fn();
    render(<AnswerPane state={done} onSelect={onSelect} onPreview={() => {}} />);
    const pane = screen.getByRole("region", { name: "Answer" });
    expect(pane).toHaveTextContent("The peer reset the connection");
    expect(within(pane).getByText("Answered")).toBeInTheDocument();
    expect(within(pane).getByRole("button", { name: "Citation 1" })).toHaveAttribute("aria-pressed", "true");
    await userEvent.click(within(pane).getByRole("button", { name: "Citation 2" }));
    expect(onSelect).toHaveBeenCalledWith({ type: "citation", marker: 2 });
  });

  test("marks unsupported and abstained answers, and incomplete streams", () => {
    const { rerender } = render(
      <AnswerPane
        state={{ ...done, answer: { ...ANSWER, status: "unsupported", citations: [] } }}
        onSelect={() => {}}
        onPreview={() => {}}
      />,
    );
    expect(screen.getByText("Unsupported: no valid citations, treat it as unverified")).toBeInTheDocument();
    rerender(
      <AnswerPane
        state={{
          ...done,
          answer: {
            ...ANSWER,
            status: "abstained",
            text: "",
            citations: [],
            abstain_reason: "no evidence above the minimum score",
          },
        }}
        onSelect={() => {}}
        onPreview={() => {}}
      />,
    );
    expect(screen.getByText("Abstained")).toBeInTheDocument();
    expect(screen.getByText("no evidence above the minimum score")).toBeInTheDocument();
    rerender(
      <AnswerPane
        state={{ ...initialState, kind: "answer", status: "incomplete", text: "The peer" }}
        onSelect={() => {}}
        onPreview={() => {}}
      />,
    );
    expect(screen.getByText("Incomplete")).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Answer" })).toHaveTextContent("The peer");
  });

  test("in retrieval mode lists the hits", async () => {
    const onSelect = vi.fn();
    render(
      <AnswerPane
        state={{
          ...initialState,
          status: "done",
          kind: "retrieval",
          retrieval: RETRIEVAL,
          selected: { type: "hit", rank: 1 },
        }}
        onSelect={onSelect}
        onPreview={() => {}}
      />,
    );
    const list = screen.getByRole("list", { name: "Retrieved chunks" });
    const buttons = within(list).getAllByRole("button");
    expect(buttons[0]).toHaveTextContent("#1");
    expect(buttons[0]).toHaveTextContent("0.912 rrf");
    await userEvent.click(buttons[1] as HTMLElement);
    expect(onSelect).toHaveBeenCalledWith({ type: "hit", rank: 2 });
  });
});

describe("EvidencePane", () => {
  test("highlights the excerpt and shows provenance and support", () => {
    render(<EvidencePane evidence={resolveEvidence(done)} />);
    const pane = screen.getByRole("region", { name: "Evidence" });
    expect(pane.querySelector("mark")).toHaveTextContent("the peer reset the TCP connection.");
    expect(pane).toHaveTextContent("Evidence 1 · Errors");
    expect(pane).toHaveTextContent("Errors › Connection");
    expect(pane).toHaveTextContent("Lexical support 0.88");
  });

  test("flags low lexical support and a missing excerpt", () => {
    const evidence = resolveEvidence(done, 2);
    render(<EvidencePane evidence={evidence ? { ...evidence, excerpt: "not in this chunk" } : null} />);
    expect(screen.getByText("Low: the passage may not support the statement.")).toBeInTheDocument();
    expect(screen.getByText(/wasn't found in this chunk's text/)).toBeInTheDocument();
  });

  test("shows entailment and flags unentailed or contradicted citations", () => {
    const evidence = resolveEvidence(done);
    if (!evidence) throw new Error("no evidence");
    const { rerender } = render(<EvidencePane evidence={{ ...evidence, entailment: 0.93, contradiction: 0.01, entailed: true }} />);
    const pane = screen.getByRole("region", { name: "Evidence" });
    expect(pane).toHaveTextContent("Entailment 0.93");
    expect(pane).not.toHaveTextContent("Not entailed");
    rerender(<EvidencePane evidence={{ ...evidence, entailment: 0.04, contradiction: 0.9, entailed: false }} />);
    expect(pane).toHaveTextContent("Not entailed: the passage may not state this.");
    expect(pane).toHaveTextContent("The passage may contradict the statement.");
    rerender(<EvidencePane evidence={evidence} />);
    expect(pane).not.toHaveTextContent("Entailment");
  });

  test("invites a selection when nothing is selected", () => {
    render(<EvidencePane evidence={null} />);
    expect(screen.getByText("Select a citation or a retrieved chunk to see its text here.")).toBeInTheDocument();
  });
});

describe("TracePane", () => {
  test("shows stages, warnings, context use and dropped candidates", () => {
    render(<TracePane state={done} />);
    const pane = screen.getByRole("region", { name: "Trace" });
    const stages = within(pane).getByRole("table", { name: "Retrieval stages" });
    expect(within(stages).getByRole("row", { name: /dense/ })).toHaveTextContent("18 ms");
    expect(within(stages).getByRole("row", { name: /sparse/ })).toHaveTextContent("bm25");
    expect(pane).toHaveTextContent("23 ms");
    expect(pane).toHaveTextContent("reranker unavailable; kept the fused order");
    expect(pane).toHaveTextContent("24 of 2,000 tokens · 2 chunks");
    expect(within(pane).getByRole("table", { name: "Dropped from context" })).toHaveTextContent("Duplicate");
    expect(pane).toHaveTextContent("fake:fake-model");
  });

  test("counts a single context chunk in the singular", () => {
    const first = CONTEXT.items.slice(0, 1);
    render(<TracePane state={{ ...done, context: { ...CONTEXT, items: first } }} />);
    expect(screen.getByRole("region", { name: "Trace" })).toHaveTextContent("· 1 chunk");
    expect(screen.getByRole("region", { name: "Trace" })).not.toHaveTextContent("1 chunks");
  });

  test("explains a routed query and an adaptive cut", () => {
    const trace = RETRIEVAL.trace;
    const stage = (name: string, detail: Record<string, unknown>) => ({
      name,
      score_kind: null,
      candidates: [],
      latency_ms: 0,
      detail,
    });
    const routed = {
      ...RETRIEVAL,
      trace: {
        ...trace,
        stages: [
          stage("routing", { requested: "auto", chosen: "sparse", reason: "short query with identifiers or quoted text" }),
          ...trace.stages,
          stage("adaptive_depth", { signal: "dense", kept: 3, top_k: 8, ratio: 0.5, min_k: 1 }),
        ],
      },
    };
    render(<TracePane state={{ ...done, retrieval: routed }} />);
    const pane = screen.getByRole("region", { name: "Trace" });
    expect(pane).toHaveTextContent("Routed to sparse: short query with identifiers or quoted text");
    expect(pane).toHaveTextContent("Adaptive depth kept 3 of 8 hits (signal: dense)");
  });

  test("lists the follow-up queries of a multi-step retrieval", () => {
    const multi = (rounds: { query: string; new_hits: number }[], stop: string) => ({
      ...RETRIEVAL,
      trace: {
        ...RETRIEVAL.trace,
        stages: [
          ...RETRIEVAL.trace.stages,
          {
            name: "multi_step",
            score_kind: "merged_rounds",
            candidates: [],
            latency_ms: 900,
            detail: { rounds, stop_reason: stop },
          },
        ],
      },
    });
    const { unmount } = render(
      <TracePane
        state={{
          ...done,
          retrieval: multi(
            [
              { query: "Who directed Midnight Harbor?", new_hits: 8 },
              { query: "Ana Petrescu nationality", new_hits: 2 },
            ],
            "max_steps",
          ),
        }}
      />,
    );
    const pane = screen.getByRole("region", { name: "Trace" });
    expect(pane).toHaveTextContent("Multi-step retrieval: 2 rounds (stopped: max_steps)");
    expect(within(pane).getByRole("list", { name: "Follow-up queries" })).toHaveTextContent("Ana Petrescu nationality · 2 new");
    expect(pane).not.toHaveTextContent("Who directed Midnight Harbor? ·");
    unmount();
    render(<TracePane state={{ ...done, retrieval: multi([{ query: "q", new_hits: 5 }], "none") }} />);
    expect(screen.getByRole("region", { name: "Trace" })).toHaveTextContent(
      "Multi-step retrieval stopped after one round (none)",
    );
  });

  test("invites a query before the first run", () => {
    render(<TracePane state={initialState} />);
    expect(screen.getByText("Run a query to see how it was retrieved.")).toBeInTheDocument();
  });
});
