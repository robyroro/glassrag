import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, test } from "vitest";
import type { DocumentInfo, MetadataValue } from "../api/types";
import { expectNoAxeViolations } from "../test/axe";
import { jsonResponse, mockApi } from "../test/fetch";
import { ERRORS_DOC, HANDBOOK, page } from "../test/fixtures";
import { renderApp } from "../test/render";

const PATH = "/collections/handbook?collection=handbook";

function api(initial: DocumentInfo[], { failDelete = false } = {}) {
  let documents = [...initial];
  const patches: unknown[] = [];
  const deletes: unknown[] = [];
  const { requests } = mockApi([
    ["GET", /^\/collections\?/, () => jsonResponse(page([HANDBOOK], null, 500))],
    [
      "GET",
      /^\/collections\/handbook$/,
      () => jsonResponse({ ...HANDBOOK, document_count: documents.length }),
    ],
    [
      "GET",
      /^\/collections\/handbook\/documents\?limit=50&offset=0(?:&q=(.*))?$/,
      (_request, match) => {
        const q = decodeURIComponent(match[1] ?? "").toLowerCase();
        const items = documents.filter((d) => d.title.toLowerCase().includes(q));
        return jsonResponse({ items, limit: 50, offset: 0, next_offset: null });
      },
    ],
    [
      "PATCH",
      /^\/collections\/handbook\/documents$/,
      (request) => {
        const body = JSON.parse(String(request.body)) as {
          document_ids: string[];
          set: Record<string, MetadataValue>;
          remove: string[];
        };
        patches.push(body);
        const updated = documents
          .filter((d) => body.document_ids.includes(d.id))
          .map((d) => ({ ...d, metadata: { ...d.metadata, ...body.set } }));
        return jsonResponse({
          updated,
          missing: body.document_ids.filter((id) => !documents.some((d) => d.id === id)),
        });
      },
    ],
    [
      "POST",
      /^\/collections\/handbook\/documents\/delete$/,
      (request) => {
        const body = JSON.parse(String(request.body)) as { document_ids: string[] };
        deletes.push(body);
        if (failDelete) {
          return jsonResponse(
            { error: { code: "vector_store_error", message: "Qdrant is down", request_id: "r2" } },
            502,
          );
        }
        const gone = documents.filter((d) => body.document_ids.includes(d.id));
        documents = documents.filter((d) => !body.document_ids.includes(d.id));
        return jsonResponse({
          deleted: gone.map((d) => ({ document_id: d.id, chunks_removed: d.chunk_count })),
          missing: [],
        });
      },
    ],
  ]);
  return { patches, deletes, requests };
}

const DOCS: DocumentInfo[] = ["Alpha", "Beta", "Gamma"].map((title, i) => ({
  ...ERRORS_DOC,
  id: `doc-${i}`,
  title,
  source_key: `${title.toLowerCase()}.md`,
}));

async function select(...titles: string[]) {
  for (const title of titles) {
    await userEvent.click(await screen.findByRole("checkbox", { name: `Select ${title}` }));
  }
}

describe("CollectionPage bulk actions", () => {
  test("searches by title and keeps the search in the URL", async () => {
    const { requests } = api(DOCS);
    const { router } = renderApp(`${PATH}&offset=0`);
    await screen.findByRole("link", { name: "Alpha" });
    await userEvent.type(screen.getByRole("searchbox", { name: "Search documents" }), "bet");
    await waitFor(() => expect(screen.queryByRole("link", { name: "Alpha" })).toBeNull());
    expect(screen.getByRole("link", { name: "Beta" })).toBeInTheDocument();
    expect(router.state.location.search).toBe("?collection=handbook&q=bet");
    expect(requests.filter((r) => r.url.includes("q=")).length).toBe(1);
  });

  test("says when nothing matches", async () => {
    api(DOCS);
    renderApp(`${PATH}&q=zzz`);
    expect(await screen.findByText("No documents match “zzz”.")).toBeInTheDocument();
    expect(screen.getByRole("searchbox", { name: "Search documents" })).toHaveValue("zzz");
  });

  test("selecting shows the toolbar; select all and clear", async () => {
    api(DOCS);
    renderApp(PATH);
    await select("Alpha");
    const bar = screen.getByRole("toolbar", { name: "Selected documents" });
    expect(bar).toHaveTextContent("1 document selected");
    await userEvent.click(screen.getByRole("checkbox", { name: "Select all documents on this page" }));
    expect(bar).toHaveTextContent("3 documents selected");
    await userEvent.click(within(bar).getByRole("button", { name: "Clear selection" }));
    expect(screen.queryByRole("toolbar")).toBeNull();
  });

  test("sets and removes metadata on the selected documents", async () => {
    const { patches } = api(DOCS);
    renderApp(PATH);
    await select("Alpha", "Gamma");
    await userEvent.click(screen.getByRole("button", { name: "Edit metadata" }));
    const form = screen.getByRole("form", { name: "Edit metadata of selected documents" });
    await userEvent.type(within(form).getByRole("textbox", { name: "Key of field 1" }), "team");
    await userEvent.type(within(form).getByRole("textbox", { name: "Value of team" }), "sec");
    await userEvent.type(within(form).getByRole("textbox", { name: "Keys to remove" }), "draft, old");
    await userEvent.click(within(form).getByRole("button", { name: "Apply to 2 documents" }));
    expect(await screen.findByRole("status")).toHaveTextContent(
      "Updated metadata on 2 documents.",
    );
    expect(patches).toEqual([
      { document_ids: ["doc-0", "doc-2"], set: { team: "sec" }, remove: ["draft", "old"] },
    ]);
    expect(screen.queryByRole("toolbar")).toBeNull();
  });

  test("refuses an empty or contradictory patch", async () => {
    const { patches } = api(DOCS);
    renderApp(PATH);
    await select("Alpha");
    await userEvent.click(screen.getByRole("button", { name: "Edit metadata" }));
    const form = screen.getByRole("form", { name: "Edit metadata of selected documents" });
    await userEvent.click(within(form).getByRole("button", { name: "Apply to 1 document" }));
    expect(within(form).getByText("Add a field to set or a key to remove.")).toBeInTheDocument();
    await userEvent.type(within(form).getByRole("textbox", { name: "Key of field 1" }), "team");
    await userEvent.type(within(form).getByRole("textbox", { name: "Keys to remove" }), "team");
    await userEvent.click(within(form).getByRole("button", { name: "Apply to 1 document" }));
    expect(within(form).getByText("Set or remove each key, not both: team.")).toBeInTheDocument();
    expect(patches).toEqual([]);
  });

  test("deletes the selected documents after confirmation", async () => {
    const { deletes } = api(DOCS);
    renderApp(PATH);
    await select("Alpha", "Beta");
    await userEvent.click(screen.getByRole("button", { name: "Delete" }));
    await userEvent.click(screen.getByRole("button", { name: "Yes, delete 2 documents" }));
    expect(await screen.findByRole("status")).toHaveTextContent(
      "Deleted 2 documents (4 chunks).",
    );
    await waitFor(() => expect(screen.queryByRole("link", { name: "Alpha" })).toBeNull());
    expect(screen.getByRole("link", { name: "Gamma" })).toBeInTheDocument();
    expect(deletes).toEqual([{ document_ids: ["doc-0", "doc-1"] }]);
  });

  test("a failed delete keeps the selection and shows the error", async () => {
    api(DOCS, { failDelete: true });
    renderApp(PATH);
    await select("Alpha");
    await userEvent.click(screen.getByRole("button", { name: "Delete" }));
    await userEvent.click(screen.getByRole("button", { name: "Yes, delete 1 document" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Qdrant is down");
    expect(screen.getByRole("toolbar")).toHaveTextContent("1 document selected");
  });

  test("has no accessibility violations with the bulk form open", async () => {
    api(DOCS);
    const { container } = renderApp(PATH);
    await select("Alpha");
    await userEvent.click(screen.getByRole("button", { name: "Edit metadata" }));
    await expectNoAxeViolations(container);
  });
});
