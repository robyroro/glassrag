import { fireEvent, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, test } from "vitest";
import type { EvalRun, ModelInfo } from "../api/types";
import { expectNoAxeViolations } from "../test/axe";
import { evalRun, PARAMS, SET_DETAIL, SNAPSHOT } from "../test/evalFixtures";
import { jsonResponse, mockApi, type RecordedRequest } from "../test/fetch";
import { HANDBOOK, MODELS, page } from "../test/fixtures";
import { renderApp } from "../test/render";

const PATH = "/evaluation/sets/set-1?collection=handbook";

const NEWER = evalRun({
  id: "run-2",
  created_at: "2026-12-01T11:00:00Z",
  snapshot: { ...SNAPSHOT, collection_revision: 5 },
});

function api(
  options: { runs?: EvalRun[][]; models?: ModelInfo; start?: (request: RecordedRequest) => Response } = {},
) {
  const runs = options.runs ?? [[evalRun()]];
  let poll = 0;
  const started: unknown[] = [];
  const handle = mockApi([
    ["GET", /^\/collections\?/, () => jsonResponse(page([HANDBOOK], null, 500))],
    ["GET", /^\/models$/, () => jsonResponse(options.models ?? MODELS)],
    ["GET", /^\/collections\/handbook\/eval-sets\/set-1$/, () => jsonResponse(SET_DETAIL)],
    [
      "GET",
      /^\/collections\/handbook\/eval-sets\/set-1\/runs\?/,
      () => jsonResponse(page(runs[Math.min(poll++, runs.length - 1)] ?? [], null, 500)),
    ],
    [
      "POST",
      /^\/collections\/handbook\/eval-sets\/set-1\/runs$/,
      (request) => {
        started.push(JSON.parse(request.body as string));
        return options.start
          ? options.start(request)
          : jsonResponse(evalRun({ id: "run-9", status: "queued", processed: 0, aggregates: null }), 202);
      },
    ],
    [
      "POST",
      /^\/collections\/handbook\/eval-runs\/[^/]+\/cancel$/,
      () => jsonResponse(evalRun({ status: "running" }), 202),
    ],
  ]);
  return { ...handle, started };
}

describe("EvalSetPage", () => {
  test("shows the set and its questions", async () => {
    api();
    renderApp(PATH);
    expect(await screen.findByRole("heading", { level: 1, name: "smoke" })).toBeInTheDocument();
    expect(screen.getByText("Three handbook questions")).toBeInTheDocument();
    await userEvent.click(screen.getByText("Questions (3)"));
    const table = screen.getByRole("table", { name: "Questions in the set" });
    expect(within(table).getByRole("row", { name: /ETIMEDOUT/ })).toHaveTextContent(
      "timeouts.md, gone.md (grade 2)",
    );
    expect(within(table).getByRole("row", { name: /wifi/ })).toHaveTextContent("Unanswerable");
  });

  test("lists runs with their parameters and headline metrics", async () => {
    api();
    renderApp(PATH);
    const table = await screen.findByRole("table", { name: "Runs" });
    const row = within(table).getAllByRole("row")[1];
    expect(row).toHaveTextContent("Completed");
    expect(row).toHaveTextContent("1 failed question");
    expect(row).toHaveTextContent("hybrid · server rerank · k 1, 5, 10");
    expect(row).toHaveTextContent("0.693");
    expect(row).toHaveTextContent("0.750");
  });

  test("shows progress while a run is in progress and cancels it", async () => {
    const { requests } = api({
      runs: [
        [evalRun({ status: "running", processed: 1, aggregates: null })],
        [evalRun({ status: "cancelled", processed: 1 })],
      ],
    });
    renderApp(PATH);
    const table = await screen.findByRole("table", { name: "Runs" });
    expect(within(table).getByText("1 of 3")).toBeInTheDocument();
    await userEvent.click(within(table).getByRole("button", { name: /^Cancel the run/ }));
    expect(await within(table).findByText("Cancelled", {}, { timeout: 4000 })).toBeInTheDocument();
    expect(requests.some((r) => r.url.endsWith("/eval-runs/run-1/cancel"))).toBe(true);
  });

  test("marks a run whose collection changed since the previous run", async () => {
    api({ runs: [[NEWER, evalRun()]] });
    renderApp(PATH);
    const table = await screen.findByRole("table", { name: "Runs" });
    const [, newer, older] = within(table).getAllByRole("row");
    expect(newer).toHaveTextContent("Collection changed");
    expect(older).not.toHaveTextContent("Collection changed");
  });

  test("compares two selected runs, older as the base", async () => {
    api({ runs: [[NEWER, evalRun()]] });
    const { router } = renderApp(PATH);
    const table = await screen.findByRole("table", { name: "Runs" });
    const compare = screen.getByRole("button", { name: "Compare" });
    expect(compare).toBeDisabled();
    for (const box of within(table).getAllByRole("checkbox")) {
      await userEvent.click(box);
    }
    await userEvent.click(compare);
    expect(router.state.location.pathname).toBe("/evaluation/compare");
    expect(router.state.location.search).toBe("?collection=handbook&base=run-1&candidate=run-2");
  });

  test("runs an interrupted run again with the same parameters", async () => {
    const { started } = api({ runs: [[evalRun({ status: "interrupted", processed: 1 })]] });
    renderApp(PATH);
    const table = await screen.findByRole("table", { name: "Runs" });
    await userEvent.click(within(table).getByRole("button", { name: /^Run again/ }));
    expect(started).toEqual([PARAMS]);
  });

  test("a set without runs says how to start one", async () => {
    api({ runs: [[]] });
    renderApp(PATH);
    expect(await screen.findByText(/No runs yet/)).toBeInTheDocument();
  });

  test("has no accessibility violations", async () => {
    api({ runs: [[NEWER, evalRun({ status: "running", processed: 1, aggregates: null })]] });
    const { container } = renderApp(PATH);
    await screen.findByRole("table", { name: "Runs" });
    await expectNoAxeViolations(container);
  });

  test("starts a run with the chosen parameters", async () => {
    const { started } = api();
    renderApp(PATH);
    await userEvent.selectOptions(await screen.findByLabelText("Retrieval mode"), "sparse");
    await userEvent.selectOptions(screen.getByLabelText("Rerank"), "off");
    await userEvent.type(screen.getByLabelText("Candidates per retriever"), "50");
    await userEvent.clear(screen.getByLabelText("Cut-offs (k)"));
    await userEvent.type(screen.getByLabelText("Cut-offs (k)"), "3, 1");
    fireEvent.change(screen.getByLabelText("Metadata filters (JSON)"), {
      target: { value: '{"team": "net"}' },
    });
    await userEvent.click(screen.getByRole("button", { name: "Run evaluation" }));
    expect(started).toEqual([
      { k_values: [1, 3], answers: false, mode: "sparse", rerank: false, candidate_k: 50, filters: { team: "net" } },
    ]);
  });

  test("evaluates answers with their options", async () => {
    const { started } = api();
    renderApp(PATH);
    // The checkbox stays disabled until /models answers.
    expect(await screen.findByText(/ollama:qwen2\.5:3b/)).toBeInTheDocument();
    await userEvent.click(screen.getByLabelText("Evaluate answers"));
    await userEvent.type(screen.getByLabelText("Chunks for the answer"), "4");
    await userEvent.type(screen.getByLabelText("Temperature"), "0.2");
    await userEvent.click(screen.getByRole("button", { name: "Run evaluation" }));
    expect(started).toEqual([{ k_values: [1, 5, 10], answers: true, top_k: 4, temperature: 0.2 }]);
  });

  test("answers are unavailable without a generation model", async () => {
    api({ models: { ...MODELS, generation: null } });
    renderApp(PATH);
    const box = await screen.findByLabelText("Evaluate answers");
    await screen.findByText("Unavailable: the server has no generation model configured.");
    expect(box).toBeDisabled();
  });

  test("a remote generation model is said to cost money", async () => {
    api({ models: { ...MODELS, generation: { provider: "openai", model: "gpt-x", remote: true } } });
    renderApp(PATH);
    expect(await screen.findByText(/a remote API, so a run costs money/)).toBeInTheDocument();
  });

  test("checks the cut-offs before starting", async () => {
    const { started } = api();
    renderApp(PATH);
    await userEvent.clear(await screen.findByLabelText("Cut-offs (k)"));
    await userEvent.type(screen.getByLabelText("Cut-offs (k)"), "0, 5");
    await userEvent.click(screen.getByRole("button", { name: "Run evaluation" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Each k must be a whole number from 1 to 100.");
    expect(started).toEqual([]);
  });

  test("says when another run is in progress", async () => {
    api({
      start: () =>
        jsonResponse(
          {
            error: {
              code: "evaluation_busy",
              message: "an evaluation run is already in progress",
              request_id: "r3",
            },
          },
          409,
        ),
    });
    renderApp(PATH);
    await userEvent.click(await screen.findByRole("button", { name: "Run evaluation" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Another evaluation is running on this server.",
    );
  });
});
