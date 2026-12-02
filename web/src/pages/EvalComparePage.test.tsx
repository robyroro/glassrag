import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, test } from "vitest";
import { expectNoAxeViolations } from "../test/axe";
import { COMPARISON, evalRun, PARAMS, SET_DETAIL } from "../test/evalFixtures";
import { jsonResponse, mockApi } from "../test/fetch";
import { HANDBOOK, page } from "../test/fixtures";
import { renderApp } from "../test/render";

const PATH = "/evaluation/compare?collection=handbook&base=run-1&candidate=run-2";

function api(comparison: unknown = COMPARISON, status = 200) {
  return mockApi([
    ["GET", /^\/collections\?/, () => jsonResponse(page([HANDBOOK], null, 500))],
    ["GET", /^\/collections\/handbook\/eval-runs\/compare\?/, () => jsonResponse(comparison, status)],
    ["GET", /^\/collections\/handbook\/eval-runs\/run-1$/, () => jsonResponse(evalRun())],
    [
      "GET",
      /^\/collections\/handbook\/eval-runs\/run-2$/,
      () =>
        jsonResponse(
          evalRun({ id: "run-2", created_at: "2026-12-01T11:00:00Z", params: { ...PARAMS, mode: "sparse" } }),
        ),
    ],
    ["GET", /^\/collections\/handbook\/eval-sets\/set-1$/, () => jsonResponse(SET_DETAIL)],
    ["GET", /^\/collections\/handbook\/eval-sets\/set-1\/runs\?/, () => jsonResponse(page([], null, 500))],
  ]);
}

describe("EvalComparePage", () => {
  test("states each metric's change with a sign and a word", async () => {
    api();
    renderApp(PATH);
    const table = await screen.findByRole("table", { name: "Metric changes" });
    const ndcg = within(table).getByRole("row", { name: /nDCG@10/ });
    expect(ndcg).toHaveTextContent("0.693");
    expect(ndcg).toHaveTextContent("0.500");
    expect(ndcg).toHaveTextContent("−0.193 worse");
    expect(within(table).getByRole("row", { name: /Recall@10/ })).toHaveTextContent("0.000 no change");
    expect(within(table).getByRole("row", { name: /Retrieval latency p50/ })).toHaveTextContent(
      "−2.1 ms better",
    );
  });

  test("lists what changed between the runs", async () => {
    api();
    renderApp(PATH);
    const table = await screen.findByRole("table", { name: "Snapshot and parameter changes" });
    expect(within(table).getByRole("row", { name: /Collection revision/ })).toHaveTextContent("Snapshot");
    expect(within(table).getByRole("row", { name: /Collection revision/ })).toHaveTextContent("45");
    expect(within(table).getByRole("row", { name: /Retrieval mode/ })).toHaveTextContent("hybridsparse");
  });

  test("groups the questions", async () => {
    api();
    renderApp(PATH);
    expect(await screen.findByRole("heading", { name: "Questions by nDCG@10" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Regressed (1)" })).toBeInTheDocument();
    const regressed = screen.getByRole("table", { name: "Regressed questions" });
    expect(within(regressed).getByRole("row", { name: /ETIMEDOUT/ })).toHaveTextContent("−0.387");
    expect(screen.getByRole("heading", { name: "Improved (0)" })).toBeInTheDocument();
    expect(screen.getByText("Unchanged (1)")).toBeInTheDocument();
    const failed = screen.getByRole("table", { name: "Questions that failed" });
    const row = within(failed).getByRole("row", { name: /wifi/ });
    expect(row).toHaveTextContent("ok");
    expect(row).toHaveTextContent("retrieval_error: the vector store did not answer");
  });

  test("classifies questions by another metric", async () => {
    const { requests } = api();
    const { router } = renderApp(PATH);
    const select = await screen.findByLabelText("Classify questions by");
    await waitFor(() => expect(within(select).getAllByRole("option").length).toBeGreaterThan(1));
    await userEvent.selectOptions(select, "recall@10");
    expect(router.state.location.search).toContain("metric=recall%4010");
    await waitFor(() => expect(requests.some((r) => r.url.includes("metric=recall%4010"))).toBe(true));
  });

  test("says when runs stopped early or questions were not scored", async () => {
    api({ ...COMPARISON, partial: { base: true, candidate: false }, skipped: 1, unscored: 2 });
    renderApp(PATH);
    expect(
      await screen.findByText("The base run stopped early; its aggregates cover only part of the set."),
    ).toBeInTheDocument();
    expect(screen.getByText("1 question was not compared because a run stopped before reaching it.")).toBeInTheDocument();
    expect(screen.getByText("2 questions have no nDCG@10 in one of the runs.")).toBeInTheDocument();
  });

  test("asks for two runs when they are missing from the link", async () => {
    api();
    renderApp("/evaluation/compare?collection=handbook&base=run-1");
    expect(await screen.findByRole("region", { name: "Choose two runs" })).toBeInTheDocument();
  });

  test("shows why the server refused the comparison", async () => {
    api(
      { error: { code: "invalid_input", message: "run run-2 has not finished", request_id: "r" } },
      400,
    );
    renderApp(PATH);
    expect(await screen.findByRole("alert")).toHaveTextContent("run run-2 has not finished");
  });

  test("has no accessibility violations", async () => {
    api();
    const { container } = renderApp(PATH);
    await screen.findByRole("table", { name: "Metric changes" });
    await expectNoAxeViolations(container);
  });
});
