import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, test } from "vitest";
import { expectNoAxeViolations } from "../test/axe";
import { jsonResponse, mockFetch } from "../test/fetch";
import { renderApp } from "../test/render";

const COLLECTIONS = {
  items: [
    {
      name: "handbook",
      embedding_provider: "fastembed",
      embedding_model: "BAAI/bge-small-en-v1.5",
      dimension: 384,
      metric: "cosine",
      created_at: "2026-11-30T10:00:00Z",
      document_count: 12,
      chunk_count: 340,
    },
    {
      name: "scifact",
      embedding_provider: "fastembed",
      embedding_model: "BAAI/bge-small-en-v1.5",
      dimension: 384,
      metric: "cosine",
      created_at: "2026-11-29T10:00:00Z",
      document_count: 5183,
      chunk_count: 9921,
    },
  ],
  limit: 500,
  offset: 0,
  next_offset: null,
};

describe("AppShell", () => {
  test("shows navigation and redirects / to collections", async () => {
    mockFetch(() => jsonResponse(COLLECTIONS));
    const { router } = renderApp("/");
    const nav = screen.getByRole("navigation", { name: "Main" });
    for (const name of ["Collections", "Playground", "Evaluation", "Ingestion", "System"]) {
      expect(within(nav).getByRole("link", { name })).toBeInTheDocument();
    }
    await waitFor(() => expect(router.state.location.pathname).toBe("/collections"));
    expect(within(nav).getByRole("link", { name: "Collections" })).toHaveAttribute(
      "aria-current",
      "page",
    );
  });

  test("the collection selector lists collections and keeps the choice in the URL", async () => {
    mockFetch(() => jsonResponse(COLLECTIONS));
    const { router } = renderApp("/playground");
    const select = await screen.findByRole("combobox", { name: "Collection" });
    await waitFor(() => expect(within(select).getAllByRole("option")).toHaveLength(3));
    await userEvent.selectOptions(select, "scifact");
    expect(router.state.location.search).toBe("?collection=scifact");
    await userEvent.click(screen.getByRole("link", { name: "Ingestion" }));
    expect(router.state.location.pathname).toBe("/ingestion");
    expect(router.state.location.search).toBe("?collection=scifact");
  });

  test("asks for an API key on 401 and retries with it", async () => {
    const { requests } = mockFetch((request) =>
      request.headers.get("X-API-Key") === "secret-key"
        ? jsonResponse(COLLECTIONS)
        : jsonResponse({ error: { code: "unauthorized", message: "no key", request_id: "r1" } }, 401),
    );
    renderApp("/collections");
    const field = await screen.findByLabelText("API key");
    await userEvent.type(field, "secret-key");
    await userEvent.click(screen.getByRole("button", { name: "Save key" }));
    await waitFor(() => expect(screen.queryByLabelText("API key")).not.toBeInTheDocument());
    expect(requests.at(-1)?.headers.get("X-API-Key")).toBe("secret-key");
    expect(sessionStorage.getItem("rag-engine.api-key")).toBe("secret-key");
  });

  test("switches the theme", async () => {
    mockFetch(() => jsonResponse(COLLECTIONS));
    renderApp("/collections");
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Theme" }), "dark");
    expect(document.documentElement.dataset.theme).toBe("dark");
  });

  test("unknown paths show a not-found page inside the shell", () => {
    mockFetch(() => jsonResponse(COLLECTIONS));
    renderApp("/nowhere");
    expect(screen.getByRole("heading", { name: "Page not found" })).toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: "Main" })).toBeInTheDocument();
  });

  test("has no accessibility violations", async () => {
    mockFetch(() => jsonResponse(COLLECTIONS));
    const { container } = renderApp("/collections");
    await screen.findByRole("combobox", { name: "Collection" });
    await expectNoAxeViolations(container);
  });
});
