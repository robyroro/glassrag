import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, test } from "vitest";
import type { EvalSetSummary } from "../api/types";
import { expectNoAxeViolations } from "../test/axe";
import { evalRun, SET_SUMMARY } from "../test/evalFixtures";
import { jsonResponse, mockApi, type RecordedRequest } from "../test/fetch";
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

const CREATED = {
  ...SET_SUMMARY,
  latest_run: null,
  missing_documents: [{ source_key: "gone.md", item_ids: ["timeout"] }],
};

function uploadApi(answer: (request: RecordedRequest) => Response) {
  const uploads: FormData[] = [];
  const handle = mockApi([
    ["GET", /^\/collections\?/, () => jsonResponse(page([HANDBOOK], null, 500))],
    ["GET", /^\/collections\/handbook\/eval-sets\?/, () => jsonResponse(page([], null, 500))],
    [
      "POST",
      /^\/collections\/handbook\/eval-sets$/,
      (request) => {
        uploads.push(request.body as FormData);
        return answer(request);
      },
    ],
  ]);
  return { ...handle, uploads };
}

async function fillUpload(name = "smoke") {
  await userEvent.type(await screen.findByLabelText("Name"), name);
  await userEvent.type(screen.getByLabelText("Description (optional)"), "Three questions");
  await userEvent.upload(
    screen.getByLabelText("File"),
    new File(['{"question": "x"}\n'], "smoke.jsonl", { type: "application/jsonl" }),
  );
  await userEvent.click(screen.getByRole("button", { name: "Upload set" }));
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

  test("uploads a set and lists documents missing from the collection", async () => {
    const { uploads } = uploadApi(() => jsonResponse(CREATED, 201));
    renderApp(PATH);
    await fillUpload();
    const status = await screen.findByRole("status", { name: "" });
    expect(status).toHaveTextContent("Uploaded smoke with 3 questions.");
    expect(status).toHaveTextContent("1 judged document is not in the collection.");
    expect(within(status).getByRole("list", { name: "Documents missing from the collection" })).toHaveTextContent(
      "gone.md, cited by timeout",
    );
    expect(within(status).getByRole("link", { name: "smoke" })).toHaveAttribute(
      "href",
      "/evaluation/sets/set-1?collection=handbook",
    );
    expect(uploads[0]?.get("name")).toBe("smoke");
    expect(uploads[0]?.get("description")).toBe("Three questions");
    expect((uploads[0]?.get("file") as File).name).toBe("smoke.jsonl");
    expect(screen.getByLabelText("Name")).toHaveValue("");
  });

  test("lists every problem in a rejected file with its line", async () => {
    uploadApi(() =>
      jsonResponse(
        {
          error: {
            code: "eval_set_rejected",
            message: "the evaluation set has 2 problems",
            request_id: "r1",
            details: [
              { line: 3, message: "question must not be blank" },
              { line: null, message: "the set has no answerable questions" },
            ],
          },
        },
        422,
      ),
    );
    renderApp(PATH);
    await fillUpload();
    const list = await screen.findByRole("list", { name: "Problems in the file" });
    const items = within(list).getAllByRole("listitem");
    expect(items[0]).toHaveTextContent("Line 3: question must not be blank");
    expect(items[1]).toHaveTextContent("File: the set has no answerable questions");
  });

  test("a name already in use shows the server's message", async () => {
    uploadApi(() =>
      jsonResponse(
        {
          error: {
            code: "conflict",
            message: "An evaluation set named 'smoke' already exists.",
            request_id: "r2",
          },
        },
        409,
      ),
    );
    renderApp(PATH);
    await fillUpload();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "An evaluation set named 'smoke' already exists.",
    );
  });

  test("asks for a name and a file before uploading", async () => {
    const { uploads } = uploadApi(() => jsonResponse(CREATED, 201));
    renderApp(PATH);
    await userEvent.click(await screen.findByRole("button", { name: "Upload set" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Enter a name for the set.");
    await userEvent.type(screen.getByLabelText("Name"), "smoke");
    await userEvent.click(screen.getByRole("button", { name: "Upload set" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Choose a JSONL or CSV file.");
    expect(uploads).toEqual([]);
  });
});
