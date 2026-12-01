import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, test } from "vitest";
import { expectNoAxeViolations } from "../test/axe";
import { jsonResponse, mockApi } from "../test/fetch";
import { ERRORS_CHUNKS, ERRORS_DOC, HANDBOOK, page } from "../test/fixtures";
import { renderApp } from "../test/render";

const PATH = "/collections/handbook/documents/doc-errors?collection=handbook";

function api() {
  const deleted: string[] = [];
  const { requests } = mockApi([
    ["GET", /^\/collections\?/, () => jsonResponse(page([HANDBOOK], null, 500))],
    ["GET", /^\/collections\/handbook$/, () => jsonResponse(HANDBOOK)],
    ["GET", /^\/collections\/handbook\/documents\?/, () => jsonResponse(page([]))],
    ["GET", /^\/collections\/handbook\/documents\/doc-errors$/, () => jsonResponse(ERRORS_DOC)],
    [
      "GET",
      /^\/collections\/handbook\/documents\/doc-errors\/chunks$/,
      () => jsonResponse({ items: ERRORS_CHUNKS }),
    ],
    [
      "DELETE",
      /^\/collections\/handbook\/documents\/doc-errors$/,
      () => {
        deleted.push("doc-errors");
        return jsonResponse({ document_id: "doc-errors", chunks_removed: 2 });
      },
    ],
  ]);
  return { deleted, requests };
}

describe("DocumentPage", () => {
  test("shows document metadata", async () => {
    api();
    renderApp(PATH);
    expect(await screen.findByRole("heading", { name: "Errors" })).toBeInTheDocument();
    const meta = screen.getByRole("table", { name: "Document details" });
    expect(meta).toHaveTextContent("errors.md");
    expect(meta).toHaveTextContent("text/markdown");
    expect(meta).toHaveTextContent("1.5 KB");
    expect(meta).toHaveTextContent("team");
    expect(meta).toHaveTextContent("net");
  });

  test("lists chunks with their provenance as plain text", async () => {
    api();
    renderApp(PATH);
    const list = await screen.findByRole("list", { name: "Chunks" });
    const items = within(list).getAllByRole("listitem");
    expect(items).toHaveLength(2);
    expect(items[0]).toHaveTextContent("#0");
    expect(items[0]).toHaveTextContent("Errors › Connection");
    expect(items[0]).toHaveTextContent("chars 0–52");
    expect(items[0]).toHaveTextContent("12 tokens");
    expect(items[0]).toHaveTextContent("ECONNRESET means the peer reset the TCP connection.");
  });

  test("deletes the document after confirmation and returns to the collection", async () => {
    const { deleted, requests } = api();
    const { router } = renderApp(PATH);
    await userEvent.click(await screen.findByRole("button", { name: "Delete document" }));
    await userEvent.click(screen.getByRole("button", { name: "Yes, delete document" }));
    expect(await screen.findByRole("heading", { name: "handbook" })).toBeInTheDocument();
    expect(deleted).toEqual(["doc-errors"]);
    expect(router.state.location.pathname).toBe("/collections/handbook");
    // The deleted document's own queries must not be fetched again (they would 404).
    const afterDelete = requests.slice(requests.findIndex((r) => r.method === "DELETE") + 1);
    expect(afterDelete.filter((r) => r.url.includes("/documents/doc-errors"))).toEqual([]);
  });

  test("has no accessibility violations", async () => {
    api();
    const { container } = renderApp(PATH);
    await screen.findByRole("list", { name: "Chunks" });
    await expectNoAxeViolations(container);
  });
});
