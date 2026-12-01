import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, test } from "vitest";
import type { DocumentInfo } from "../api/types";
import { expectNoAxeViolations } from "../test/axe";
import { jsonResponse, mockApi } from "../test/fetch";
import { ERRORS_DOC, HANDBOOK, page } from "../test/fixtures";
import { renderApp } from "../test/render";

function docs(count: number): DocumentInfo[] {
  return Array.from({ length: count }, (_, i) => ({
    ...ERRORS_DOC,
    id: `doc-${i}`,
    title: `Document ${i}`,
  }));
}

function api(documents: DocumentInfo[]) {
  return mockApi([
    ["GET", /^\/collections\?/, () => jsonResponse(page([HANDBOOK], null, 500))],
    [
      "GET",
      /^\/collections\/handbook$/,
      () => jsonResponse({ ...HANDBOOK, document_count: documents.length }),
    ],
    [
      "GET",
      /^\/collections\/handbook\/documents\?limit=50&offset=(\d+)$/,
      (_request, match) => {
        const offset = Number(match[1]);
        const slice = documents.slice(offset, offset + 50);
        return jsonResponse({
          items: slice,
          limit: 50,
          offset,
          next_offset: slice.length === 50 ? offset + 50 : null,
        });
      },
    ],
    [
      "GET",
      /^\/collections\/missing$/,
      () =>
        jsonResponse(
          {
            error: {
              code: "collection_not_found",
              message: "Collection 'missing' does not exist.",
              request_id: "r9",
            },
          },
          404,
        ),
    ],
  ]);
}

describe("CollectionPage", () => {
  test("shows the collection summary and its documents", async () => {
    api([ERRORS_DOC]);
    renderApp("/collections/handbook?collection=handbook");
    expect(await screen.findByRole("heading", { name: "handbook" })).toBeInTheDocument();
    const table = await screen.findByRole("table", { name: "Documents in handbook" });
    const row = within(table).getByRole("row", { name: /Errors/ });
    expect(within(row).getByRole("link", { name: "Errors" })).toHaveAttribute(
      "href",
      "/collections/handbook/documents/doc-errors?collection=handbook",
    );
    expect(row).toHaveTextContent("text/markdown");
    expect(row).toHaveTextContent("1.5 KB");
  });

  test("pages through documents and keeps the offset in the URL", async () => {
    api(docs(60));
    const { router } = renderApp("/collections/handbook?collection=handbook");
    await screen.findByRole("link", { name: "Document 0" });
    expect(screen.getByText("Showing 1–50")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Next page" }));
    expect(await screen.findByRole("link", { name: "Document 50" })).toBeInTheDocument();
    expect(screen.getByText("Showing 51–60")).toBeInTheDocument();
    expect(router.state.location.search).toBe("?collection=handbook&offset=50");
    await userEvent.click(screen.getByRole("button", { name: "Previous page" }));
    expect(await screen.findByRole("link", { name: "Document 0" })).toBeInTheDocument();
  });

  test("an empty collection points to ingestion", async () => {
    api([]);
    renderApp("/collections/handbook?collection=handbook");
    const empty = await screen.findByRole("region", { name: "Upload documents to handbook" });
    expect(within(empty).getByRole("link", { name: "Go to ingestion" })).toHaveAttribute(
      "href",
      "/ingestion?collection=handbook",
    );
  });

  test("a missing collection shows the server's error", async () => {
    api([]);
    renderApp("/collections/missing");
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Collection 'missing' does not exist.",
    );
  });

  test("has no accessibility violations", async () => {
    api([ERRORS_DOC]);
    const { container } = renderApp("/collections/handbook?collection=handbook");
    await screen.findByRole("table", { name: "Documents in handbook" });
    await expectNoAxeViolations(container);
  });
});
