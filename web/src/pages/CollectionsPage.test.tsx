import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, test } from "vitest";
import type { CollectionInfo } from "../api/types";
import { expectNoAxeViolations } from "../test/axe";
import { jsonResponse, mockApi } from "../test/fetch";
import { HANDBOOK, page } from "../test/fixtures";
import { renderApp } from "../test/render";

function api(initial: CollectionInfo[]) {
  let collections = [...initial];
  return mockApi([
    ["GET", /^\/collections\?/, () => jsonResponse(page(collections, null, 500))],
    [
      "POST",
      /^\/collections$/,
      (request) => {
        const { name } = JSON.parse(String(request.body)) as { name: string };
        if (collections.some((c) => c.name === name)) {
          return jsonResponse(
            {
              error: {
                code: "conflict",
                message: `Collection '${name}' already exists.`,
                request_id: "r1",
              },
            },
            409,
          );
        }
        const created = { ...HANDBOOK, name, document_count: 0, chunk_count: 0 };
        collections = [...collections, created];
        return jsonResponse(created, 201);
      },
    ],
    [
      "DELETE",
      /^\/collections\/([^/?]+)$/,
      (_request, match) => {
        collections = collections.filter((c) => c.name !== decodeURIComponent(match[1] ?? ""));
        return new Response(null, { status: 204 });
      },
    ],
  ]);
}

describe("CollectionsPage", () => {
  test("lists collections with counts and links", async () => {
    api([HANDBOOK]);
    renderApp("/collections");
    const table = await screen.findByRole("table", { name: "Collections" });
    const row = within(table).getByRole("row", { name: /handbook/ });
    expect(within(row).getByRole("link", { name: "handbook" })).toHaveAttribute(
      "href",
      "/collections/handbook?collection=handbook",
    );
    expect(row).toHaveTextContent("fastembed:BAAI/bge-small-en-v1.5");
    expect(row).toHaveTextContent("384");
  });

  test("shows an empty state when there are no collections", async () => {
    api([]);
    renderApp("/collections");
    expect(
      await screen.findByRole("region", { name: "Create your first collection" }),
    ).toBeInTheDocument();
  });

  test("creates a collection and makes it the active one", async () => {
    api([]);
    const { router } = renderApp("/collections");
    await userEvent.type(await screen.findByLabelText("New collection"), "notes");
    await userEvent.click(screen.getByRole("button", { name: "Create collection" }));
    expect(await screen.findByRole("link", { name: "notes" })).toBeInTheDocument();
    expect(router.state.location.search).toBe("?collection=notes");
    expect(screen.getByLabelText("New collection")).toHaveValue("");
  });

  test("validates the name before sending and shows server errors next to the field", async () => {
    api([HANDBOOK]);
    renderApp("/collections");
    const field = await screen.findByLabelText("New collection");
    await userEvent.type(field, "Bad Name");
    await userEvent.click(screen.getByRole("button", { name: "Create collection" }));
    expect(screen.getByRole("alert")).toHaveTextContent("lowercase letters");
    await userEvent.clear(field);
    await userEvent.type(field, "handbook");
    await userEvent.click(screen.getByRole("button", { name: "Create collection" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Collection 'handbook' already exists.",
    );
  });

  test("deletes a collection after typing its name", async () => {
    api([HANDBOOK]);
    renderApp("/collections?collection=handbook");
    await userEvent.click(await screen.findByRole("button", { name: "Delete handbook" }));
    await userEvent.type(screen.getByLabelText("Type handbook to confirm"), "handbook");
    await userEvent.click(screen.getByRole("button", { name: "Delete collection" }));
    await waitFor(() => expect(screen.queryByRole("link", { name: "handbook" })).toBeNull());
    expect(
      await screen.findByRole("region", { name: "Create your first collection" }),
    ).toBeInTheDocument();
  });

  test("has no accessibility violations", async () => {
    api([HANDBOOK]);
    const { container } = renderApp("/collections");
    await screen.findByRole("table", { name: "Collections" });
    await expectNoAxeViolations(container);
  });
});
