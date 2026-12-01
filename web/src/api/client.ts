import { getApiKey } from "../lib/apiKey";
import { ApiError } from "./errors";

export const API_BASE = "/api/v1";

/** 32 hex characters. getRandomValues works on plain-HTTP origins, unlike randomUUID. */
export function newRequestId(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

function buildHeaders(init: HeadersInit | undefined): Headers {
  const headers = new Headers(init);
  const key = getApiKey();
  if (key) {
    headers.set("X-API-Key", key);
  }
  if (!headers.has("X-Request-ID")) {
    headers.set("X-Request-ID", newRequestId());
  }
  return headers;
}

export async function apiFetch(
  path: string,
  init: RequestInit = {},
  okStatuses: readonly number[] = [],
): Promise<Response> {
  const headers = buildHeaders(init.headers);
  const requestId = headers.get("X-Request-ID");
  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, { ...init, headers });
  } catch (cause) {
    if (cause instanceof DOMException && cause.name === "AbortError") {
      throw cause;
    }
    throw new ApiError({
      status: 0,
      code: "network_error",
      message: "Can't reach the server.",
      requestId,
    });
  }
  if (!response.ok && !okStatuses.includes(response.status)) {
    throw await ApiError.fromResponse(response, requestId);
  }
  return response;
}

export async function apiJson<T>(
  path: string,
  init: RequestInit = {},
  okStatuses: readonly number[] = [],
): Promise<T> {
  const response = await apiFetch(path, init, okStatuses);
  if (response.status === 204) {
    return undefined as T;
  }
  return (await response.json()) as T;
}
