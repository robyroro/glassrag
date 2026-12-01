import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";
import { jsonResponse, mockFetch } from "./test/fetch";

test("the browser router serves the console under /ui", async () => {
  mockFetch(() => jsonResponse({ items: [], limit: 500, offset: 0, next_offset: null }));
  window.history.replaceState(null, "", "/ui/collections");
  const { App } = await import("./App");
  render(<App />);
  expect(await screen.findByRole("heading", { name: "Collections" })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Collections" })).toHaveAttribute(
    "href",
    "/ui/collections",
  );
});
