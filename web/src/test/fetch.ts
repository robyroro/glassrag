import { vi } from "vitest";

export interface RecordedRequest {
  url: string;
  method: string;
  headers: Headers;
  body: BodyInit | null | undefined;
  signal: AbortSignal | null | undefined;
}

export function jsonResponse(body: unknown, status = 200, headers: HeadersInit = {}): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });
}

/** Replace global fetch. `handler` answers each request; every request is recorded. */
export function mockFetch(handler: (request: RecordedRequest) => Response | Promise<Response>) {
  const requests: RecordedRequest[] = [];
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const request: RecordedRequest = {
      url: typeof input === "string" ? input : input instanceof URL ? input.href : input.url,
      method: init.method ?? "GET",
      headers: new Headers(init.headers),
      body: init.body,
      signal: init.signal,
    };
    requests.push(request);
    return handler(request);
  });
  vi.stubGlobal("fetch", fetchMock);
  return { requests, fetchMock };
}

type Handler = (
  request: RecordedRequest,
  match: RegExpMatchArray,
) => Response | Promise<Response>;

/**
 * Route API requests by method and path (without the /api/v1 prefix). Unmatched requests answer
 * 418 so the query client does not retry them as it would a 5xx.
 */
export function mockApi(routes: Array<[method: string, path: RegExp, handler: Handler]>) {
  return mockFetch((request) => {
    const path = request.url.replace(/^\/api\/v1/, "");
    for (const [method, pattern, handler] of routes) {
      const match = path.match(pattern);
      if (match && method === request.method) {
        return handler(request, match);
      }
    }
    return jsonResponse(
      {
        error: {
          code: "not_mocked",
          message: `${request.method} ${path} is not mocked`,
          request_id: null,
        },
      },
      418,
    );
  });
}
