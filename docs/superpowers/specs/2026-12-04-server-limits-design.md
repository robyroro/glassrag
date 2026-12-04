# Server limits — design

Date: 2026-12-04. Status: decided (second v0.5.0 item). Roadmap line: "Server limits: request
timeouts, a bounded ingestion queue and per-key quotas".

## Question

The threat model lists three gaps under "API abuse and resource exhaustion": no request timeouts
at the server level, no queueing of background ingestion, no per-key quotas. Today one slow
generation holds a request open as long as the provider allows, every upload starts its own
ingestion task (all uploaded bytes held in memory until their turn), and the only per-key control
is one global rate. What is the smallest set of limits that bounds what one client can make the
server hold, without a new service?

## Request timeouts

- `api.request_timeout_s` (default 300; 0 disables). If an API request has not started its
  response by then, the server answers `504 request_timeout`. Once a response has started (a
  streamed answer), the deadline no longer applies; a stream is bounded by `generation.timeout_s`.
- Implemented as pure ASGI middleware (not `BaseHTTPMiddleware`, whose cancellation is unsafe):
  the route runs as a task; the middleware waits for the first response message, the end of the
  task or the deadline. On the deadline it sends the error and drops the route's later messages.
- The route is not cancelled. A synchronous route runs in a worker thread that cannot be
  interrupted, and cancelling its task would only stop counting work that is still running: the
  client gets its answer at the deadline, the thread finishes in the background and counts
  against its caller's concurrency limit until it does. The docs say so.
- `/ui` (static files) and the health routes are exempt.

## Bounded ingestion queue

- Uploads go to an `IngestionQueue`: `api.ingestion_workers` threads (default 1) and at most
  `api.ingestion_queue_size` waiting jobs (default 16) holding at most `api.ingestion_queue_bytes`
  of uploaded data (default 512 MiB). A job that does not fit is refused before anything is
  stored: `503 ingestion_queue_full` with `Retry-After`. Jobs keep their states (`queued`,
  `running`, `completed`, `failed`).
- `?wait=true` uploads go through the same queue and the request waits for their job, so a
  synchronous upload cannot bypass the limit.
- On shutdown the queue stops taking jobs, marks the jobs that have not started as `failed`, and
  waits up to 10 seconds for running jobs. Jobs of other processes sharing a PostgreSQL store are
  never touched.

## Per-key limits and quotas

On `[[api.api_keys]]`, all optional (unset: no limit for that key):

- `rate_limit_per_minute`: overrides `api.rate_limit_per_minute` for this key (0: unlimited).
- `max_concurrent_requests`: API requests of this key in progress at once, streams included until
  they end. Over it: `429 too_many_requests`. The global default is
  `api.max_concurrent_requests_per_key` (0: unlimited); without API keys it applies per client
  address.
- `queries_per_day`: `POST /query` calls (each one calls the generator) per UTC day.
- `upload_bytes_per_day`: uploaded bytes per UTC day.

Daily usage is counted in the metadata store (table `api_usage`: key name, UTC day, kind,
amount; one migration in SQLite and PostgreSQL), so processes sharing a store share the quota. A
charge is a single atomic statement that adds the amount only if the total stays within the
quota, so concurrent requests cannot overshoot. Over a quota: `429 quota_exceeded` with
`Retry-After` until the next UTC midnight. A refused request is not charged; an accepted upload or
query is charged even if it later fails. Rows older than 31 days are deleted on the first charge of
a day.

`GET /api/v1/usage` returns the caller's limits and today's usage, so clients can show how much is
left. Without API keys it returns no quotas.

Every 429 and 503 from these limits carries `Retry-After` (whole seconds); the rate limiter's 429
gains one too. The Python SDK already honours `Retry-After` on 429.

## Not in scope

Quotas on retrieval or evaluation runs (evaluation needs a key with access to whole collections,
that is, an operator), token-based quotas, distributed rate limiting (the per-minute rate stays
per process, as documented), and killing a synchronous route's thread at its deadline.

## Tests

Timeout (a slow route gets 504; a stream that started is not cut; health and UI are exempt);
queue (full queue gives 503 and stores nothing, byte limit, `wait=true` waits through the queue,
shutdown fails queued jobs); concurrency limit per key and per address; per-key rate override;
quotas on both metadata stores (atomic charge, refused requests not charged, day rollover with an
injected clock, pruning), the 429 bodies and headers, `GET /usage`; SDK `usage()`.
