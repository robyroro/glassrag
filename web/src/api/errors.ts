/** An error from the REST API, built from its `{"error": {...}}` envelope. */

export interface ApiErrorInit {
  status: number;
  code: string;
  message: string;
  requestId: string | null;
  details?: unknown;
}

interface ErrorEnvelope {
  error?: { code?: string; message?: string; request_id?: string | null; details?: unknown };
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId: string | null;
  readonly details: unknown;

  constructor(init: ApiErrorInit) {
    super(init.message);
    this.name = "ApiError";
    this.status = init.status;
    this.code = init.code;
    this.requestId = init.requestId;
    this.details = init.details;
  }

  /** The server rejected or lacks the API key; the console should ask for one. */
  get needsApiKey(): boolean {
    return this.status === 401 || this.status === 403;
  }

  static async fromResponse(response: Response, sentRequestId: string | null): Promise<ApiError> {
    const requestId = response.headers.get("X-Request-ID") ?? sentRequestId;
    try {
      const body = (await response.json()) as ErrorEnvelope;
      if (body.error?.code && body.error.message) {
        return new ApiError({
          status: response.status,
          code: body.error.code,
          message: body.error.message,
          requestId: body.error.request_id ?? requestId,
          details: body.error.details,
        });
      }
    } catch {
      // Not JSON: fall through to a generic error.
    }
    return new ApiError({
      status: response.status,
      code: "http_error",
      message: `The server answered ${response.status} ${response.statusText}`.trim(),
      requestId,
    });
  }
}
