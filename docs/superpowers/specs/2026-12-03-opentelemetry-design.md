# OpenTelemetry traces and metrics export

Date: 2026-12-03. Roadmap item: v0.2.0, "OpenTelemetry traces and metrics export (opt-in)".
Decided without review rounds, as agreed for the v0.2.0 items.

## Goals

- Operators can send traces and metrics from the server, the CLI and library use to their own
  collector (Jaeger, Tempo, Grafana Alloy, the OpenTelemetry Collector, ...).
- Off by default. Nothing is imported, collected or sent until `telemetry.enabled = true`.
- No document content leaves the process through telemetry.

## Settings: `[telemetry]`

| Key | Default | Meaning |
|---|---|---|
| `enabled` | `false` | Master switch |
| `exporter` | `otlp` | `otlp`: rag-engine exports over OTLP/HTTP itself. `global`: use the tracer and meter providers the host process configured (an application embedding the library, or `opentelemetry-instrument`) |
| `endpoint` | `http://127.0.0.1:4318` | OTLP/HTTP base URL; `/v1/traces` and `/v1/metrics` are appended |
| `headers_env` | — | Environment variable holding `key=value,key=value` headers (collector authentication) |
| `allow_remote`, `local_hosts` | `false`, `[]` | Same rule as generation: an endpoint off this machine must be allowed explicitly |
| `traces`, `metrics` | `true`, `true` | Signals to export |
| `sample_ratio` | `1.0` | Parent-based trace ID ratio sampling |
| `metric_interval_s` | `60` | Metric export period |
| `timeout_s` | `5` | Exporter request timeout; an unreachable collector delays shutdown by at most this much per signal |
| `service_name` | `rag-engine` | `service.name` resource attribute |
| `resource_attributes` | `{}` | Extra resource attributes, e.g. `deployment.environment` |

OTLP over gRPC is not offered: it needs `grpcio`, a large native dependency, and every collector
accepts OTLP/HTTP. Standard `OTEL_*` variables are not read for the endpoint, so the remote guard
cannot be bypassed by the environment; `exporter = "global"` is the escape hatch for setups that
configure OpenTelemetry themselves.

## Packaging

Extra `otel` = `opentelemetry-sdk` and `opentelemetry-exporter-otlp-proto-http` (`>=1.40,<2`),
included in `all` so the Docker image can export. Enabling telemetry without it raises
`DependencyMissingError` naming the extra.

## Design

`rag_engine/observability/telemetry.py` defines a small facade, `Telemetry`, with a no-op
implementation (`NOOP`, no OpenTelemetry import) and an OpenTelemetry one. The engine owns one
(`RAGEngine.telemetry`, built by the factory, injectable for tests and library users) and flushes
and shuts it down on `close()` when it built the providers. Providers are private instances, not
the global ones, so an embedding application's own OpenTelemetry setup is never replaced. Context
propagation still uses the global context, so engine spans nest under the host's spans.

Spans (names and attributes):

| Span | Kind | Attributes |
|---|---|---|
| `{METHOD} {route}` | server | `http.request.method`, `http.route`, `http.response.status_code`, `rag.request_id`; parent taken from an incoming `traceparent` |
| `rag.ingest` | internal | `rag.collection`, `rag.ingest.documents`, `rag.ingest.chunks` (written), and a count per status: `rag.ingest.indexed`, `.updated`, `.unchanged`, `.duplicate`, `.failed` |
| `rag.retrieve` | internal | `rag.collection`, `rag.retrieval.mode`, `rag.retrieval.top_k`, `rag.retrieval.hits`, `rag.retrieval.warnings` |
| `rag.retrieve.<stage>` | internal | one per pipeline stage (`query_processing`, `sparse`, `dense`, `fusion`, `rerank`), `rag.candidates` |
| `rag.query` | internal | `rag.collection`, `rag.answer.status`, `rag.context.items`, `rag.context.tokens`, `rag.stream`, `rag.cancelled` |
| `chat {model}` | client | GenAI conventions: `gen_ai.operation.name`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.response.finish_reasons`; `rag.cancelled` when the client stops reading |

Metrics:

| Instrument | Unit | Attributes |
|---|---|---|
| `http.server.request.duration` (histogram) | s | method, route, status code |
| `rag.retrieval.duration` (histogram) | s | collection, mode |
| `gen_ai.client.operation.duration` (histogram) | s | operation, provider, model, `error.type` on failure |
| `gen_ai.client.token.usage` (histogram) | {token} | operation, provider, model, `gen_ai.token.type` |
| `rag.ingestion.documents` (counter) | {document} | `rag.collection`, `rag.status` |
| `rag.ingestion.chunks` (counter) | {chunk} | collection |

### What is never recorded

Query text, document text, answers, file names, metadata values and exception messages. Errors
set the span status to ERROR with the rag-engine error code (or exception class) and an
`error.type` attribute; `record_exception` is not used because messages can quote paths or
provider responses. Collection and model names are recorded.

### Streaming

`stream_query` is a generator, so its spans are not made current across `yield`s (detaching a
context in another frame fails). The `rag.query` span is started detached and activated only
around the synchronous steps; the generation span is its explicit child. A client that stops
reading ends the spans with `rag.cancelled = true` and no error.

The HTTP server span ends when the response headers are sent; for streamed answers the
`rag.query` span (its child) carries the full duration.

### Out of scope

Logs export (logging already goes to stdout/JSON), evaluation-run spans, exemplars, gRPC, and
changing telemetry settings without a restart (`reconfigure` keeps the existing instance).

Also: `rag-engine doctor` reports whether telemetry is disabled, where it exports, a missing extra
or a remote endpoint that is not allowed. It does not contact the collector.

## Testing

Unit tests with the SDK's in-memory span exporter and metric reader injected through the facade:
span names, hierarchy, attributes, absence of query text in every exported attribute, error
status, the streaming cancel path, `traceparent` continuation through the API, metric points,
`exporter = "global"`, the remote endpoint guard, the missing-dependency error, the doctor check and that the no-op path imports nothing from
OpenTelemetry. A manual check against a local OTLP/HTTP receiver decoded the exported spans,
metrics, headers and resource attributes; with the collector down, `close()` returned after
2 × `timeout_s`.
