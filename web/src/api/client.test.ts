import { describe, expect, test } from "vitest";
import { jsonResponse, mockFetch } from "../test/fetch";
import { setApiKey } from "../lib/apiKey";
import { API_BASE, apiFetch, apiJson, newRequestId } from "./client";
import { ApiError } from "./errors";

describe("newRequestId", () => {
  test("is 32 hex characters, accepted by the server's X-Request-ID rule", () => {
    expect(newRequestId()).toMatch(/^[0-9a-f]{32}$/);
    expect(newRequestId()).not.toBe(newRequestId());
  });
});

describe("apiFetch", () => {
  test("prefixes the API path and sends a request ID", async () => {
    const { requests } = mockFetch(() => jsonResponse({ status: "ok" }));
    await apiFetch("/health");
    expect(requests[0]?.url).toBe(`${API_BASE}/health`);
    expect(requests[0]?.headers.get("X-Request-ID")).toMatch(/^[0-9a-f]{32}$/);
    expect(requests[0]?.headers.has("X-API-Key")).toBe(false);
  });

  test("sends the stored API key", async () => {
    setApiKey("secret-key");
    const { requests } = mockFetch(() => jsonResponse({}));
    await apiFetch("/collections");
    expect(requests[0]?.headers.get("X-API-Key")).toBe("secret-key");
  });

  test("turns the error envelope into an ApiError", async () => {
    mockFetch(() =>
      jsonResponse(
        {
          error: {
            code: "collection_not_found",
            message: "Collection 'x' does not exist.",
            request_id: "req-1",
          },
        },
        404,
      ),
    );
    const error = await apiFetch("/collections/x").catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({
      status: 404,
      code: "collection_not_found",
      message: "Collection 'x' does not exist.",
      requestId: "req-1",
    });
    expect((error as ApiError).needsApiKey).toBe(false);
  });

  test("401 and 403 ask for an API key", async () => {
    mockFetch(() =>
      jsonResponse({ error: { code: "unauthorized", message: "missing key", request_id: "r" } }, 401),
    );
    const error = (await apiFetch("/collections").catch((e: unknown) => e)) as ApiError;
    expect(error.needsApiKey).toBe(true);
  });

  test("a non-JSON error still becomes an ApiError with the sent request ID", async () => {
    const { requests } = mockFetch(() => new Response("Bad gateway", { status: 502 }));
    const error = (await apiFetch("/health").catch((e: unknown) => e)) as ApiError;
    expect(error.code).toBe("http_error");
    expect(error.status).toBe(502);
    expect(error.requestId).toBe(requests[0]?.headers.get("X-Request-ID"));
  });

  test("a network failure becomes network_error with status 0", async () => {
    mockFetch(() => {
      throw new TypeError("Failed to fetch");
    });
    const error = (await apiFetch("/health").catch((e: unknown) => e)) as ApiError;
    expect(error).toMatchObject({ status: 0, code: "network_error" });
    expect(error.message).toBe("Can't reach the server.");
  });

  test("an aborted request rethrows the AbortError", async () => {
    mockFetch(() => {
      throw new DOMException("aborted", "AbortError");
    });
    const error = await apiFetch("/health").catch((e: unknown) => e);
    expect(error).toBeInstanceOf(DOMException);
    expect((error as DOMException).name).toBe("AbortError");
  });
});

describe("apiJson", () => {
  test("parses JSON and returns undefined for 204", async () => {
    mockFetch((request) =>
      request.method === "DELETE" ? new Response(null, { status: 204 }) : jsonResponse({ a: 1 }),
    );
    await expect(apiJson<{ a: number }>("/x")).resolves.toEqual({ a: 1 });
    await expect(apiJson("/x", { method: "DELETE" })).resolves.toBeUndefined();
  });

  test("okStatuses lets a caller read a non-2xx body", async () => {
    mockFetch(() => jsonResponse({ status: "unavailable", checks: { vector_store: false } }, 503));
    await expect(apiJson("/health/ready", {}, [503])).resolves.toEqual({
      status: "unavailable",
      checks: { vector_store: false },
    });
    await expect(apiJson("/health/ready")).rejects.toMatchObject({ status: 503 });
  });
});
