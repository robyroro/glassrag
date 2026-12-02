import { screen, within } from "@testing-library/react";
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
});
