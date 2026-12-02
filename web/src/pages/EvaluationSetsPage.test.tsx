import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, test } from "vitest";
import type { EvalSetSummary } from "../api/types";
import { expectNoAxeViolations } from "../test/axe";
import { evalRun, SET_SUMMARY } from "../test/evalFixtures";
import { jsonResponse, mockApi } from "../test/fetch";
import { HANDBOOK, page } from "../test/fixtures";
import { renderApp } from "../test/render";

const PATH = "/evaluation?collection=handbook";

function api(lists: EvalSetSummary[][] = [[SET_SUMMARY]], remove = () => new Response(null, { status: 204 })) {
  let call = 0;
  return mockApi([
    ["GET", /^\/collections\?/, () => jsonResponse(page([HANDBOOK], null, 500))],
    [
      "GET",
      /^\/collections\/handbook\/eval-sets\?/,
      () => jsonResponse(page(lists[Math.min(call++, lists.length - 1)] ?? [], null, 500)),
    ],
    ["DELETE", /^\/collections\/handbook\/eval-sets\/set-1$/, remove],
  ]);
}

describe("EvaluationSetsPage", () => {
  test("asks for a collection first", async () => {
    api();
    renderApp("/evaluation");
    expect(await screen.findByRole("region", { name: "Choose a collection" })).toBeInTheDocument();
  });

  test("lists sets with their question count and latest run", async () => {
    api();
    renderApp(PATH);
    const table = await screen.findByRole("table", { name: "Evaluation sets" });
    const row = within(table).getByRole("row", { name: /smoke/ });
    expect(row).toHaveTextContent("3");
    expect(row).toHaveTextContent("Completed");
    expect(row).toHaveTextContent("nDCG@10 0.693");
    expect(within(row).getByRole("link", { name: "smoke" })).toHaveAttribute(
      "href",
      "/evaluation/sets/set-1?collection=handbook",
    );
  });

  test("a set without runs says so", async () => {
    api([[{ ...SET_SUMMARY, latest_run: null }]]);
    renderApp(PATH);
    const table = await screen.findByRole("table", { name: "Evaluation sets" });
    expect(within(table).getByRole("row", { name: /smoke/ })).toHaveTextContent("No runs yet");
  });

  test("the empty state shows JSONL and CSV examples", async () => {
    api([[]]);
    renderApp(PATH);
    const empty = await screen.findByRole("region", { name: "Upload your first evaluation set" });
    expect(within(empty).getByRole("heading", { name: "JSON Lines" })).toBeInTheDocument();
    expect(empty).toHaveTextContent('"answerable": false');
    expect(empty).toHaveTextContent("id,question,relevant,answers,answerable");
  });

  test("deletes a set after its name is typed", async () => {
    const { requests } = api([[SET_SUMMARY], []]);
    renderApp(PATH);
    await userEvent.click(await screen.findByRole("button", { name: "Delete smoke" }));
    await userEvent.type(screen.getByLabelText("Type smoke to confirm"), "smoke");
    await userEvent.click(screen.getByRole("button", { name: "Delete set" }));
    expect(
      await screen.findByRole("region", { name: "Upload your first evaluation set" }),
    ).toBeInTheDocument();
    expect(requests.some((r) => r.method === "DELETE")).toBe(true);
  });

  test("a set with a run in progress is not deleted", async () => {
    api([[{ ...SET_SUMMARY, latest_run: evalRun({ status: "running" }) }]], () =>
      jsonResponse(
        {
          error: {
            code: "conflict",
            message: "this set has a run in progress; cancel it first",
            request_id: "r1",
          },
        },
        409,
      ),
    );
    renderApp(PATH);
    await userEvent.click(await screen.findByRole("button", { name: "Delete smoke" }));
    await userEvent.type(screen.getByLabelText("Type smoke to confirm"), "smoke");
    await userEvent.click(screen.getByRole("button", { name: "Delete set" }));
    await waitFor(() =>
      expect(screen.getByRole("alert")).toHaveTextContent(
        "this set has a run in progress; cancel it first",
      ),
    );
  });

  test("has no accessibility violations", async () => {
    api();
    const { container } = renderApp(PATH);
    await screen.findByRole("table", { name: "Evaluation sets" });
    await expectNoAxeViolations(container);
  });
});
