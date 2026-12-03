import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, test } from "vitest";
import type { DocumentInfo, MetadataValue } from "../api/types";
import { expectNoAxeViolations } from "../test/axe";
import { jsonResponse, mockApi } from "../test/fetch";
import { ERRORS_CHUNKS, ERRORS_DOC, HANDBOOK, page } from "../test/fixtures";
import { renderApp } from "../test/render";

const PATH = "/collections/handbook/documents/doc-errors?collection=handbook";

function api(patchStatus = 200) {
  const deleted: string[] = [];
  const patches: unknown[] = [];
  let current: DocumentInfo = ERRORS_DOC;
  const { requests } = mockApi([
    ["GET", /^\/collections\?/, () => jsonResponse(page([HANDBOOK], null, 500))],
    ["GET", /^\/collections\/handbook$/, () => jsonResponse(HANDBOOK)],
    ["GET", /^\/collections\/handbook\/documents\?/, () => jsonResponse(page([]))],
    ["GET", /^\/collections\/handbook\/documents\/doc-errors$/, () => jsonResponse(current)],
    [
      "GET",
      /^\/collections\/handbook\/documents\/doc-errors\/chunks$/,
      () => jsonResponse({ items: ERRORS_CHUNKS }),
    ],
    [
      "PATCH",
      /^\/collections\/handbook\/documents\/doc-errors$/,
      (request) => {
        const body = JSON.parse(String(request.body)) as {
          set: Record<string, MetadataValue>;
          remove: string[];
        };
        patches.push(body);
        if (patchStatus !== 200) {
          return jsonResponse(
            { error: { code: "invalid_input", message: "bad patch", request_id: "r1" } },
            patchStatus,
          );
        }
        const metadata = { ...current.metadata, ...body.set };
        for (const key of body.remove) {
          delete metadata[key];
        }
        current = { ...current, metadata };
        return jsonResponse(current);
      },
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
  return { deleted, patches, requests };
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
    const metadata = screen.getByRole("table", { name: "Metadata" });
    expect(within(metadata).getByRole("row", { name: "team net" })).toBeInTheDocument();
  });

  test("edits metadata and sends only the changes", async () => {
    const { patches } = api();
    renderApp(PATH);
    await userEvent.click(await screen.findByRole("button", { name: "Edit metadata" }));
    const value = screen.getByRole("textbox", { name: "Value of team" });
    await userEvent.clear(value);
    await userEvent.type(value, "security");
    await userEvent.click(screen.getByRole("button", { name: "Add field" }));
    await userEvent.type(screen.getByRole("textbox", { name: "Key of field 2" }), "level");
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Type of level" }), "number");
    await userEvent.type(screen.getByRole("textbox", { name: "Value of level" }), "2");
    await userEvent.click(screen.getByRole("button", { name: "Save metadata" }));
    const metadata = await screen.findByRole("table", { name: "Metadata" });
    expect(within(metadata).getByRole("row", { name: "team security" })).toBeInTheDocument();
    expect(within(metadata).getByRole("row", { name: "level 2" })).toBeInTheDocument();
    expect(patches).toEqual([{ set: { team: "security", level: 2 }, remove: [] }]);
  });

  test("removing a field sends it in remove", async () => {
    const { patches } = api();
    renderApp(PATH);
    await userEvent.click(await screen.findByRole("button", { name: "Edit metadata" }));
    await userEvent.click(screen.getByRole("button", { name: "Remove team" }));
    await userEvent.click(screen.getByRole("button", { name: "Save metadata" }));
    expect(await screen.findByText("No metadata.")).toBeInTheDocument();
    expect(patches).toEqual([{ set: {}, remove: ["team"] }]);
  });

  test("shows field errors and saves nothing", async () => {
    const { patches } = api();
    renderApp(PATH);
    await userEvent.click(await screen.findByRole("button", { name: "Edit metadata" }));
    await userEvent.click(screen.getByRole("button", { name: "Add field" }));
    await userEvent.type(screen.getByRole("textbox", { name: "Key of field 2" }), "document_id");
    await userEvent.click(screen.getByRole("button", { name: "Save metadata" }));
    expect(screen.getByText('"document_id" is reserved.')).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Key of document_id" })).toHaveAttribute(
      "aria-invalid",
      "true",
    );
    await userEvent.click(screen.getByRole("button", { name: "Remove document_id" }));
    await userEvent.click(screen.getByRole("button", { name: "Save metadata" }));
    expect(screen.getByText("Nothing changed.")).toBeInTheDocument();
    expect(patches).toEqual([]);
  });

  test("keeps the form open when saving fails", async () => {
    api(400);
    renderApp(PATH);
    await userEvent.click(await screen.findByRole("button", { name: "Edit metadata" }));
    await userEvent.click(screen.getByRole("button", { name: "Remove team" }));
    await userEvent.click(screen.getByRole("button", { name: "Save metadata" }));
    expect(await screen.findByText("bad patch")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save metadata" })).toBeEnabled();
  });

  test("the metadata editor has no accessibility violations", async () => {
    api();
    const { container } = renderApp(PATH);
    await userEvent.click(await screen.findByRole("button", { name: "Edit metadata" }));
    await screen.findByRole("list", { name: "Chunks" });
    await expectNoAxeViolations(container);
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
