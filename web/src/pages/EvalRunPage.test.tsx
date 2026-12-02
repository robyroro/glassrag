import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, test } from "vitest";
import type { EvalResultPage, EvalRun } from "../api/types";
import { expectNoAxeViolations } from "../test/axe";
import {
  AGGREGATES,
  ANSWER_AGGREGATES,
  ANSWER_PARAMS,
  ANSWER_RESULT,
  evalRun,
  RESULTS,
  resultPage,
  SET_DETAIL,
} from "../test/evalFixtures";
import { jsonResponse, mockApi } from "../test/fetch";
import { HANDBOOK, page } from "../test/fixtures";
import { renderApp } from "../test/render";

const PATH = "/evaluation/runs/run-1?collection=handbook";

function api(runs: EvalRun[] = [evalRun()], results: EvalResultPage = resultPage(RESULTS)) {
  let poll = 0;
  return mockApi([
    ["GET", /^\/collections\?/, () => jsonResponse(page([HANDBOOK], null, 500))],
    [
      "GET",
      /^\/collections\/handbook\/eval-runs\/run-1$/,
      () => jsonResponse(runs[Math.min(poll++, runs.length - 1)]),
    ],
    ["GET", /^\/collections\/handbook\/eval-sets\/set-1$/, () => jsonResponse(SET_DETAIL)],
    [
      "GET",
      /^\/collections\/handbook\/eval-sets\/set-1\/runs\?/,
      () => jsonResponse(page(runs.slice(-1), null, 500)),
    ],
    ["GET", /^\/collections\/handbook\/eval-runs\/run-1\/results\?/, () => jsonResponse(results)],
    [
      "POST",
      /^\/collections\/handbook\/eval-sets\/set-1\/runs$/,
      () => jsonResponse(evalRun({ id: "run-2", status: "queued", processed: 0, aggregates: null }), 202),
    ],
    [
      "GET",
      /^\/collections\/handbook\/eval-runs\/run-2$/,
      () => jsonResponse(evalRun({ id: "run-2", status: "running", processed: 0, aggregates: null })),
    ],
  ]);
}

describe("EvalRunPage", () => {
  test("shows retrieval metrics by cut-off, latency, the snapshot and parameters", async () => {
    api();
    renderApp(PATH);
    expect(await screen.findByRole("heading", { level: 1, name: "Run of smoke" })).toBeInTheDocument();
    const metrics = screen.getByRole("table", { name: "Retrieval metrics by cut-off" });
    expect(within(metrics).getByRole("row", { name: /nDCG/ })).toHaveTextContent("nDCG0.5000.6930.693");
    expect(within(metrics).getByRole("row", { name: /Recall/ })).toHaveTextContent("0.250");
    expect(screen.getByText("Means over 2 judged questions, from documents ranked by their best chunk.")).toBeInTheDocument();
    const latency = screen.getByRole("table", { name: "Latency by stage" });
    expect(within(latency).getByRole("row", { name: /Retrieval, total/ })).toHaveTextContent("13 ms");
    expect(screen.getByText("fastembed:BAAI/bge-small-en-v1.5")).toBeInTheDocument();
    expect(screen.getByText("hybrid · server rerank · k 1, 5, 10")).toBeInTheDocument();
    expect(screen.getByText("1 question failed and is left out of the aggregates.")).toBeInTheDocument();
  });

  test("explains a cancelled run and runs it again", async () => {
    api([evalRun({ status: "cancelled", processed: 1, errors: 0, aggregates: { ...AGGREGATES, partial: true, errors: 0 } })]);
    const { router } = renderApp(PATH);
    expect(await screen.findByText("Cancelled after 1 of 3 questions")).toBeInTheDocument();
    expect(screen.getByText("Aggregates cover the 1 question processed.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Run again with the same parameters" }));
    await screen.findByText("Running: 0 of 3 questions");
    expect(router.state.location.pathname).toBe("/evaluation/runs/run-2");
  });

  test("a failed run says why", async () => {
    api([
      evalRun({
        status: "failed",
        errors: 3,
        error: { code: "generation_error", message: "the model timed out" },
        aggregates: { ...AGGREGATES, partial: true, judged: 0, errors: 3, retrieval: {} },
      }),
    ]);
    renderApp(PATH);
    expect(await screen.findByText("The run failed: the model timed out")).toBeInTheDocument();
    expect(screen.getByText(/so retrieval metrics were not computed/)).toBeInTheDocument();
  });

  test("answer runs show answer metrics", async () => {
    api([evalRun({ params: ANSWER_PARAMS, aggregates: { ...AGGREGATES, answers: ANSWER_AGGREGATES } })]);
    renderApp(PATH);
    const table = await screen.findByRole("table", { name: "Answer metrics" });
    // "Contains answer" comes first; "Contains answer, when answered" also matches the pattern.
    expect(within(table).getAllByRole("row", { name: /^Contains answer/ })[0]).toHaveTextContent("1.000");
    expect(within(table).getByRole("row", { name: /False abstention rate/ })).toHaveTextContent("0.500");
    expect(within(table).getByRole("row", { name: /Correct abstention rate/ })).toHaveTextContent("–");
    expect(screen.getByText(/1 of 2 answerable questions have reference answers/)).toBeInTheDocument();
    expect(screen.getByText("chunks 5")).toBeInTheDocument();
  });

  test("an unknown run shows the server's error", async () => {
    mockApi([
      ["GET", /^\/collections\?/, () => jsonResponse(page([HANDBOOK], null, 500))],
      [
        "GET",
        /^\/collections\/handbook\/eval-runs\/run-1$/,
        () =>
          jsonResponse(
            { error: { code: "not_found", message: "evaluation run not found", request_id: "r" } },
            404,
          ),
      ],
    ]);
    renderApp(PATH);
    expect(await screen.findByRole("alert")).toHaveTextContent("evaluation run not found");
  });

  test("has no accessibility violations", async () => {
    api();
    const { container } = renderApp(PATH);
    await screen.findByRole("table", { name: "Retrieval metrics by cut-off" });
    await expectNoAxeViolations(container);
  });

  test("lists questions weakest first, with failed questions last", async () => {
    const { requests } = api();
    renderApp(PATH);
    const table = await screen.findByRole("table", { name: "Per-question results" });
    const rows = within(table).getAllByRole("row");
    expect(rows[1]).toHaveTextContent("What does ETIMEDOUT mean?");
    expect(rows[1]).toHaveTextContent("0.387");
    expect(rows[1]).toHaveTextContent("0.500");
    expect(rows[2]).toHaveTextContent("What does ECONNRESET mean?");
    expect(rows[3]).toHaveTextContent("Failed");
    expect(rows[3]).toHaveTextContent("retrieval_error");
    expect(screen.getByText("Weakest first by nDCG@10; failed questions last.")).toBeInTheDocument();
    const url = requests.find((r) => r.url.includes("/results?"))?.url ?? "";
    expect(url).toContain("sort=ndcg%4010");
    expect(url).toContain("limit=50");
  });

  test("a question's details show its documents and open the Playground", async () => {
    api();
    renderApp(PATH);
    await userEvent.click(
      await screen.findByRole("button", { name: "Details for What does ETIMEDOUT mean?" }),
    );
    const ranked = within(screen.getByRole("list", { name: "Ranked documents" })).getAllByRole("listitem");
    expect(ranked[0]).toHaveTextContent("Errors");
    expect(ranked[0]).not.toHaveTextContent("Relevant");
    expect(ranked[1]).toHaveTextContent("Timeouts");
    expect(ranked[1]).toHaveTextContent("Relevant");
    expect(screen.getByText(/Missing from the collection, still counted as relevant: gone\.md/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open in Playground" })).toHaveAttribute(
      "href",
      "/playground?collection=handbook&question=What+does+ETIMEDOUT+mean%3F&kind=retrieval&mode=hybrid&top_k=10",
    );
  });

  test("filters to failed questions", async () => {
    const { requests } = api();
    renderApp(PATH);
    await userEvent.click(await screen.findByLabelText("Only failed questions (1)"));
    await screen.findByRole("table", { name: "Per-question results" });
    expect(requests.some((r) => r.url.includes("filter=errors"))).toBe(true);
  });

  test("answer runs show each answer with its citations", async () => {
    api(
      [evalRun({ params: ANSWER_PARAMS, errors: 0, aggregates: { ...AGGREGATES, errors: 0, answers: ANSWER_AGGREGATES } })],
      resultPage([ANSWER_RESULT]),
    );
    renderApp(PATH);
    const table = await screen.findByRole("table", { name: "Per-question results" });
    expect(within(table).getAllByRole("row")[1]).toHaveTextContent("Answered");
    await userEvent.click(within(table).getByRole("button", { name: "Details for What does ECONNRESET mean?" }));
    expect(screen.getByText("The peer reset the connection [1].")).toBeInTheDocument();
    expect(within(screen.getByRole("list", { name: "Citations" })).getByRole("listitem")).toHaveTextContent(
      "[1] errors.md · support 0.90",
    );
    expect(screen.getByText("Reference answers: the peer reset the connection")).toBeInTheDocument();
  });

  test("results wait for the run to end", async () => {
    const { requests } = api([evalRun({ status: "running", processed: 1, aggregates: null }), evalRun()]);
    renderApp(PATH);
    expect(await screen.findByText("Per-question results appear when the run ends.")).toBeInTheDocument();
    expect(requests.some((r) => r.url.includes("/results?"))).toBe(false);
    expect(
      await screen.findByRole("table", { name: "Per-question results" }, { timeout: 4000 }),
    ).toBeInTheDocument();
  });

  test("pages through many results", async () => {
    const { requests } = api([evalRun()], resultPage(RESULTS, 120, 50));
    renderApp(PATH);
    expect(await screen.findByText("Showing 1–3 of 120")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Next page" }));
    await screen.findByText("Showing 51–53 of 120");
    expect(requests.some((r) => r.url.includes("offset=50"))).toBe(true);
  });

  test("has no accessibility violations with a question expanded", async () => {
    api();
    const { container } = renderApp(PATH);
    await userEvent.click(
      await screen.findByRole("button", { name: "Details for What does ETIMEDOUT mean?" }),
    );
    await expectNoAxeViolations(container);
  });
});
