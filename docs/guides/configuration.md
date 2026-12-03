# Configuration

Settings are resolved in this order (first wins):

1. keyword arguments to `load_settings(...)`;
2. environment variables `RAG_ENGINE_<SECTION>__<KEY>` (for example `RAG_ENGINE_RETRIEVAL__TOP_K=8`);
3. the TOML file given with `--config`, named by `RAG_ENGINE_CONFIG`, or `./rag-engine.toml`;
4. defaults.

Unknown keys are rejected. A relative `data_dir` in a config file is resolved against the file's
directory. `rag-engine config show` prints the effective configuration and
`rag-engine config validate` checks it.

Secrets are never read from the file. Settings named `api_key_env` hold the *name* of an
environment variable; the cloud providers default to `OPENAI_API_KEY` and `ANTHROPIC_API_KEY`.

## Reference

| Key | Default | Meaning |
|---|---|---|
| `data_dir` | `.rag-engine` | SQLite database, embedded Qdrant data and model cache |
| **embedding** | | |
| `provider` | `fastembed` | `fastembed` (ONNX, local) or `hashing` (offline lexical baseline for tests) |
| `model` | `BAAI/bge-small-en-v1.5` | Any model listed by `fastembed.TextEmbedding.list_supported_models()` |
| `dimension` | — | Required for `hashing` |
| `batch_size`, `threads` | 32, auto | Inference batching and ONNX threads |
| `query_prefix`, `passage_prefix` | `""` | Model-specific instructions, e.g. `"query: "` / `"passage: "` for E5 models |
| `metric` | `cosine` | `cosine`, `dot`, `euclidean` |
| `cache_dir` | `<data_dir>/models` | Model download cache |
| **vector_store** | | |
| `provider` | `qdrant` | `qdrant` or `memory` (no persistence) |
| `path` | `<data_dir>/qdrant` | Embedded Qdrant directory (single process) |
| `url` | — | Qdrant server URL; overrides `path` |
| `api_key_env` | — | Environment variable holding the Qdrant API key |
| `collection_prefix` | `rag_engine_` | Prefix for Qdrant collection names |
| **chunking** | | |
| `strategy` | `recursive` | `fixed`, `recursive`, `sentence`, `paragraph`, `structure` |
| `max_tokens`, `overlap_tokens`, `min_tokens` | 256, 32, 16 | Sizes in counter tokens; small trailing fragments merge into the previous chunk |
| `token_counter` | `regex` | `regex` (words + punctuation) or `hf:<tokenizer>` (Hugging Face `tokenizers`) |
| `contextual_headers` | `true` | Prefix title and heading path to the embedded/indexed text |
| **retrieval** | | |
| `mode` | `hybrid` | `dense`, `sparse`, `hybrid` |
| `top_k`, `candidate_k` | 5, 50 | Results returned; candidates per first-stage retriever |
| `fusion` | `rrf` | `rrf` or `convex` (min-max normalized weighted sum) |
| `rrf_k`, `dense_weight`, `sparse_weight` | 60, 1.0, 1.0 | Fusion parameters |
| `sparse.k1`, `sparse.b` | 1.2, 0.75 | BM25 parameters |
| `sparse.stopwords` | `none` | `none` or `english` |
| `sparse.split_identifiers` | `true` | Index parts of identifiers such as `ERR_CONN_RESET` |
| **reranking** | | |
| `provider` | `none` | `none` or `fastembed` |
| `model` | `Xenova/ms-marco-MiniLM-L-6-v2` | Any `fastembed` `TextCrossEncoder` model (e.g. `BAAI/bge-reranker-base`) |
| `depth` | 20 | Candidates reranked (at least `top_k`) |
| **context** | | |
| `budget_tokens` | 1500 | Maximum context tokens passed to the model |
| `max_chunks_per_document` | 3 | Source diversity cap (`null` disables it) |
| `min_score` | — | Drop hits below this final score (score semantics depend on mode) |
| `dedup_jaccard` | 0.85 | Token-set similarity at which a hit counts as a duplicate |
| `ordering` | `rank` | `rank` or `document` (group by document, reading order) |
| **generation** | | |
| `provider` | `none` | `none`, `ollama`, `openai`, `anthropic`, `openai_compatible` |
| `model` | — | Required when a provider is set |
| `base_url` | provider default | Ollama `http://127.0.0.1:11434`; required for `openai_compatible` |
| `allow_remote` | `false` | Must be `true` for any endpoint not on this machine |
| `local_hosts` | `[]` | Host names that run on this machine besides loopback, e.g. `["ollama"]` for a Compose service; they do not need `allow_remote` |
| `temperature`, `max_tokens`, `timeout_s`, `max_retries` | 0.0, 512, 120, 2 | Request options |
| **ingestion** | | `max_file_bytes` (50 MiB), `max_pages` (2000), `max_extracted_chars` (10 M), `max_archive_uncompressed_bytes` (200 MiB), `max_archive_ratio` (100), `max_archive_entries` (10 000), `max_csv_rows` (200 000), `max_json_depth` (64), `isolation` (`process` or `none`), `parse_timeout_s` (60), `parse_memory_mb` (1024), `worker_max_documents` (1000) |
| **api** | | `host` (`127.0.0.1`), `port` (8000), `api_keys`, `allow_unauthenticated_remote` (`false`), `cors_origins`, `rate_limit_per_minute` (0), `max_upload_bytes` (50 MiB), `max_upload_files` (32), `ui_enabled` (`true`) |
| **evaluation** | | `max_set_items` (1000): most questions one evaluation set may hold |
| **logging** | | `level` (`INFO`), `json_format` (`false`) |
| **telemetry** | | Opt-in OpenTelemetry export; see [Telemetry](#telemetry). `enabled` (`false`), `exporter` (`otlp` or `global`), `endpoint` (`http://127.0.0.1:4318`), `headers_env`, `allow_remote` (`false`), `local_hosts`, `traces` and `metrics` (`true`), `sample_ratio` (1.0), `metric_interval_s` (60), `timeout_s` (5), `service_name` (`rag-engine`), `resource_attributes` |

## Telemetry

rag-engine can export OpenTelemetry traces and metrics to a collector you run (the OpenTelemetry
Collector, Grafana Alloy, Jaeger, Tempo and others accept OTLP/HTTP). It is off by default and
needs the `otel` extra, which `all` and the Docker image include.

```toml
[telemetry]
enabled = true
endpoint = "http://127.0.0.1:4318"   # OTLP/HTTP; /v1/traces and /v1/metrics are appended
# headers_env = "OTEL_HEADERS"        # e.g. OTEL_HEADERS="authorization=Bearer abc"
resource_attributes = { "deployment.environment" = "staging" }
```

To try it locally, run Jaeger and open <http://localhost:16686>:

```bash
docker run --rm -p 16686:16686 -p 4318:4318 jaegertracing/jaeger:latest
```

What is exported:

- **Spans**: one server span per API request (continuing an incoming `traceparent`), `rag.ingest`,
  `rag.retrieve` with a child span per stage (`query_processing`, `sparse`, `dense`, `fusion`,
  `rerank`), `rag.query`, and `chat {model}` for generation with the GenAI semantic conventions
  (provider, model, input and output tokens, finish reason).
- **Metrics**: `http.server.request.duration`, `rag.retrieval.duration`,
  `gen_ai.client.operation.duration`, `gen_ai.client.token.usage`, `rag.ingestion.documents` and
  `rag.ingestion.chunks`.

Spans and metrics carry collection names, model names, counts, timings, statuses and error codes.
Queries, document text, answers, file names, metadata values and exception messages are never
recorded.

As with generation, an endpoint that is not on this machine needs `allow_remote = true` (or the host
in `local_hosts`, for a Compose service). The standard `OTEL_EXPORTER_OTLP_*` variables are not
read for the endpoint, so the environment cannot redirect telemetry past that check.

An application that embeds rag-engine and configures OpenTelemetry itself sets
`exporter = "global"`: rag-engine then records into the application's tracer and meter providers,
and its spans nest under the application's. With `otlp`, rag-engine uses its own providers and
never replaces the application's global ones.

Exports are batched. On shutdown rag-engine flushes what is pending; an unreachable collector
delays shutdown by at most `timeout_s` per signal. Telemetry settings take effect at startup.

## Changing models

A collection records the embedding model and dimension it was created with. Using a collection
with a different embedding configuration raises an error instead of returning meaningless
results; re-index into a new collection to switch models.

## Cloud providers

```toml
[generation]
provider = "openai"            # or "anthropic"
model = "<model id>"
allow_remote = true            # acknowledges that retrieved text is sent to the provider
```

The API key is read from `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` (or the variable named by
`api_key_env`). There is no automatic fallback between providers.
