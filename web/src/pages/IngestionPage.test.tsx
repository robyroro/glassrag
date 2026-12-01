import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, test } from "vitest";
import type { IngestionJob } from "../api/types";
import { expectNoAxeViolations } from "../test/axe";
import { jsonResponse, mockApi } from "../test/fetch";
import { HANDBOOK, job, page } from "../test/fixtures";
import { renderApp } from "../test/render";

const DONE = job({
  status: "completed",
  processed: 3,
  total: 3,
  items: [
    {
      source: "errors.md",
      status: "indexed",
      document_id: "d1",
      version: 1,
      chunk_count: 2,
      duplicate_of: null,
      error_code: null,
      error: null,
      elapsed_ms: 12.4,
    },
    {
      source: "copy.md",
      status: "duplicate",
      document_id: null,
      version: null,
      chunk_count: 0,
      duplicate_of: "d1",
      error_code: null,
      error: null,
      elapsed_ms: 1.2,
    },
    {
      source: "huge.pdf",
      status: "failed",
      document_id: null,
      version: null,
      chunk_count: 0,
      duplicate_of: null,
      error_code: "document_rejected",
      error: "PDF has 812 pages; the limit is 500",
      elapsed_ms: 30,
    },
  ],
});

function api(jobs: IngestionJob[]) {
  const uploads: FormData[] = [];
  let poll = 0;
  mockApi([
    ["GET", /^\/collections\?/, () => jsonResponse(page([HANDBOOK], null, 500))],
    [
      "POST",
      /^\/ingestion$/,
      (request) => {
        uploads.push(request.body as FormData);
        return jsonResponse(job({ status: "queued" }), 202);
      },
    ],
    [
      "GET",
      /^\/ingestion\/job-1$/,
      () => jsonResponse(jobs[Math.min(poll++, jobs.length - 1)] ?? DONE),
    ],
    [
      "GET",
      /^\/ingestion\/gone$/,
      () =>
        jsonResponse(
          { error: { code: "not_found", message: "ingestion job not found", request_id: "r" } },
          404,
        ),
    ],
  ]);
  return uploads;
}

describe("IngestionPage", () => {
  test("asks for a collection first", async () => {
    api([]);
    renderApp("/ingestion");
    expect(await screen.findByRole("region", { name: "Choose a collection" })).toBeInTheDocument();
  });

  test("uploads files, keeps the job in the URL and shows per-file results", async () => {
    const uploads = api([job({ processed: 1, total: 3 }), DONE]);
    const { router } = renderApp("/ingestion?collection=handbook");
    const files = [
      new File(["# Errors"], "errors.md", { type: "text/markdown" }),
      new File(["# Errors"], "copy.md", { type: "text/markdown" }),
      new File(["%PDF"], "huge.pdf", { type: "application/pdf" }),
    ];
    await userEvent.upload(await screen.findByLabelText("Choose files"), files);
    const selected = screen.getByRole("list", { name: "Selected files" });
    expect(within(selected).getAllByRole("listitem")).toHaveLength(3);
    await userEvent.click(screen.getByRole("button", { name: "Upload 3 files" }));
    expect(await screen.findByText("Finished: 3 of 3 files", {}, { timeout: 4000 })).toBeVisible();
    expect(router.state.location.search).toBe("?collection=handbook&job=job-1");
    expect(uploads[0]?.get("collection")).toBe("handbook");
    expect(uploads[0]?.getAll("files")).toHaveLength(3);
    const results = screen.getByRole("table", { name: "Upload results" });
    expect(within(results).getByRole("row", { name: /errors\.md/ })).toHaveTextContent(
      "Indexed (v1)",
    );
    expect(within(results).getByRole("row", { name: /copy\.md/ })).toHaveTextContent(
      "Duplicate of d1",
    );
    const rejected = within(results).getByRole("row", { name: /huge\.pdf/ });
    expect(rejected).toHaveTextContent("Rejected");
    expect(rejected).toHaveTextContent("document_rejected");
    expect(rejected).toHaveTextContent("PDF has 812 pages; the limit is 500");
    expect(screen.getByRole("link", { name: "View documents" })).toHaveAttribute(
      "href",
      "/collections/handbook?collection=handbook",
    );
  });

  test("flags a job that stopped updating as stalled", async () => {
    const old = new Date(Date.now() - 5 * 60_000).toISOString();
    api([job({ status: "running", processed: 1, updated_at: old })]);
    renderApp("/ingestion?collection=handbook&job=job-1");
    expect(
      await screen.findByText("Stalled (the server may have restarted)"),
    ).toBeInTheDocument();
  });

  test("a job the server does not know shows its error", async () => {
    api([]);
    renderApp("/ingestion?collection=handbook&job=gone");
    expect(await screen.findByRole("alert")).toHaveTextContent("ingestion job not found");
  });

  test("removing a selected file updates the upload button", async () => {
    api([]);
    renderApp("/ingestion?collection=handbook");
    await userEvent.upload(await screen.findByLabelText("Choose files"), [
      new File(["a"], "a.md"),
      new File(["b"], "b.md"),
    ]);
    await userEvent.click(screen.getByRole("button", { name: "Remove a.md" }));
    expect(screen.getByRole("button", { name: "Upload 1 file" })).toBeInTheDocument();
  });

  test("has no accessibility violations", async () => {
    api([DONE]);
    const { container } = renderApp("/ingestion?collection=handbook&job=job-1");
    await screen.findByRole("table", { name: "Upload results" });
    await expectNoAxeViolations(container);
  });
});
