import { screen, within } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import type { ModelInfo } from "../api/types";
import { expectNoAxeViolations } from "../test/axe";
import { jsonResponse, mockApi } from "../test/fetch";
import { MODELS, page } from "../test/fixtures";
import { renderApp } from "../test/render";

const METRICS = {
  routes: {
    "GET /api/v1/collections": {
      responses: { "200": 40, "401": 2 },
      latency_ms: { window: 42, p50: 3.2, p95: 9.9 },
    },
    "POST /api/v1/query": {
      responses: { "200": 5, "502": 1 },
      latency_ms: { window: 6, p50: 812, p95: 1904 },
    },
  },
};

function api(models: ModelInfo, ready: boolean) {
  mockApi([
    ["GET", /^\/collections\?/, () => jsonResponse(page([], null, 500))],
    ["GET", /^\/models$/, () => jsonResponse(models)],
    [
      "GET",
      /^\/health\/ready$/,
      () =>
        jsonResponse(
          {
            status: ready ? "ready" : "unavailable",
            checks: { metadata_store: true, vector_store: ready },
          },
          ready ? 200 : 503,
        ),
    ],
    ["GET", /^\/metrics$/, () => jsonResponse(METRICS)],
  ]);
}

describe("SystemPage", () => {
  test("shows configured models", async () => {
    api(MODELS, true);
    renderApp("/system");
    const models = await screen.findByRole("region", { name: "Models" });
    expect(await within(models).findByText("fastembed:BAAI/bge-small-en-v1.5")).toBeVisible();
    expect(models).toHaveTextContent("384 dimensions");
    expect(models).toHaveTextContent("None configured");
    expect(models).toHaveTextContent("ollama:qwen2.5:3b");
  });

  test("says when no generation model is configured", async () => {
    api({ ...MODELS, generation: null }, true);
    renderApp("/system");
    expect(
      await screen.findByText("None configured. Answer queries are unavailable."),
    ).toBeVisible();
  });

  test("shows readiness, including a failing store", async () => {
    api(MODELS, false);
    renderApp("/system");
    const readiness = await screen.findByRole("region", { name: "Readiness" });
    expect(await within(readiness).findByText("Unavailable")).toBeVisible();
    expect(within(readiness).getByRole("listitem", { name: /Vector store/ })).toHaveTextContent(
      "Failing",
    );
    expect(
      within(readiness).getByRole("listitem", { name: /Metadata store/ }),
    ).toHaveTextContent("OK");
  });

  test("summarizes request metrics per route", async () => {
    api(MODELS, true);
    renderApp("/system");
    const table = await screen.findByRole("table", { name: "Requests per route" });
    const query = within(table).getByRole("row", { name: /POST \/api\/v1\/query/ });
    expect(query).toHaveTextContent("6");
    expect(query).toHaveTextContent("812 ms");
    expect(query).toHaveTextContent("1904 ms");
    const rows = within(table).getAllByRole("row");
    expect(rows[1]).toHaveTextContent("GET /api/v1/collections");
  });

  test("has no accessibility violations", async () => {
    api(MODELS, true);
    const { container } = renderApp("/system");
    await screen.findByRole("table", { name: "Requests per route" });
    await expectNoAxeViolations(container);
  });
});
