# Server limits — plan

Spec: `docs/superpowers/specs/2026-12-04-server-limits-design.md`.

1. Config: `api.request_timeout_s`, `ingestion_workers`, `ingestion_queue_size`,
   `ingestion_queue_bytes`, `max_concurrent_requests_per_key`; per key `rate_limit_per_minute`,
   `max_concurrent_requests`, `queries_per_day`, `upload_bytes_per_day`.
2. Metadata stores: migration 5 `api_usage`; `charge_usage` (atomic, within a limit) and
   `usage_for`; pruning. Contract tests on both stores.
3. `api/limits.py`: ASGI `RequestLimits` middleware (deadline before the first response message,
   per-identity concurrency), `IngestionQueue`, `Quotas`; per-key rate limiters; `Retry-After`.
4. App wiring: ingestion through the queue (`wait=true` too), quota charges on `/query` and
   uploads, `GET /usage`, shutdown of the queue.
5. SDK `usage()` (sync and async); `Retry-After` honoured on 503.
6. Tests; docs (REST API, configuration, deployment, threat model, README, CHANGELOG, ROADMAP).
