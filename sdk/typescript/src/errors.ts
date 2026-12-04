import type { AssembledContext, RetrievalResult } from "./types.js";

/** Base class of every error the client throws. */
export class RagEngineError extends Error {
  readonly code: string;

  constructor(code: string, message: string, options?: { cause?: unknown }) {
    super(message, options);
    this.name = new.target.name;
    this.code = code;
  }
}

export interface ErrorDetail {
  loc?: (string | number)[];
  msg?: string;
  type?: string;
  [key: string]: unknown;
}

/** The server answered with an error status (or an error event in a stream). */
export class ApiError extends RagEngineError {
  readonly status: number;
  readonly requestId: string | null;
  readonly details: ErrorDetail[] | null;
  /** Seconds the server asked to wait (Retry-After), when it said. */
  readonly retryAfter: number | null;

  constructor(
    status: number,
    code: string,
    message: string,
    extra: { requestId?: string | null; details?: ErrorDetail[] | null; retryAfter?: number | null } = {},
  ) {
    super(code, message);
    this.status = status;
    this.requestId = extra.requestId ?? null;
    this.details = extra.details ?? null;
    this.retryAfter = extra.retryAfter ?? null;
  }
}

/** The server could not be reached or did not answer in time. */
export class TransportError extends RagEngineError {
  readonly requestId: string | null;

  constructor(message: string, requestId: string | null, options?: { cause?: unknown }) {
    super("transport_error", message, options);
    this.requestId = requestId;
  }
}

/** A streamed answer failed after it started; carries what had arrived. Its status is 200. */
export class StreamError extends ApiError {
  readonly retrieval: RetrievalResult | null;
  readonly context: AssembledContext | null;
  readonly text: string;

  constructor(
    code: string,
    message: string,
    received: {
      requestId: string | null;
      retrieval: RetrievalResult | null;
      context: AssembledContext | null;
      text: string;
    },
  ) {
    super(200, code, message, { requestId: received.requestId });
    this.retrieval = received.retrieval;
    this.context = received.context;
    this.text = received.text;
  }
}

/** A job or run did not finish within the time given to wait(). */
export class WaitTimeoutError<T = unknown> extends RagEngineError {
  /** The last state read. */
  readonly last: T;

  constructor(message: string, last: T) {
    super("wait_timeout", message);
    this.last = last;
  }
}
