# Configuration

Settings are resolved in this order (first wins):

1. keyword arguments to `load_settings(...)`;
2. environment variables `GLASSRAG_<SECTION>__<KEY>` (for example `GLASSRAG_RETRIEVAL__TOP_K=8`);
3. the TOML file given with `--config`, named by `GLASSRAG_CONFIG`, or `./glassrag.toml`;
4. defaults.

Unknown keys are rejected. A relative `data_dir` in a config file is resolved against the file's
directory. `glassrag config show` prints the effective configuration and
`glassrag config validate` checks it.

Secrets are never read from the file. Settings named `api_key_env` hold the *name* of an
environment variable; the cloud providers default to `OPENAI_API_KEY`, `ANTHROPIC_API_KEY` and
`GEMINI_API_KEY`.

## Reference

| Key | Default | Meaning |
|---|---|---|
| `data_dir` | `.glassrag` | SQLite database, embedded Qdrant data and model cache |
| **embedding** | | |
| `provider` | `fastembed` | `fastembed` (ONNX, local), `sentence_transformers` (PyTorch, local; see [PyTorch models](#pytorch-models-sentence-transformers)) or `hashing` (offline lexical baseline for tests) |
| `model` | `BAAI/bge-small-en-v1.5` | For `fastembed`, any model listed by `fastembed.TextEmbedding.list_supported_models()`, or another Hugging Face repository with an ONNX export when `pooling` is set; for `sentence_transformers`, a Hugging Face repository or a local path |
| `dimension` | — | Required for `hashing` and with `pooling` |
| `pooling` | — | `fastembed` only: `mean` or `cls`. Loads a model fastembed does not list from the ONNX export in its repository (see [Multilingual collections](#multilingual-collections)) |
| `normalize`, `onnx_file` | `true`, `onnx/model.onnx` | With `pooling`: L2-normalize the vectors; the ONNX file's path in the repository |
| `batch_size`, `threads` | 32, auto | Inference batching and ONNX threads |
| `query_prefix`, `passage_prefix` | `""` | Model-specific instructions, e.g. `"query: "` / `"passage: "` for E5 models |
| `metric` | `cosine` | `cosine`, `dot`, `euclidean` |
| `cache_dir` | `<data_dir>/models` | Model download cache |
| `device` | auto | `sentence_transformers` only: `cpu`, `cuda`, `cuda:1`, `mps` |
| `trust_remote_code` | `false` | `sentence_transformers` only: run Python code shipped in the model repository |
| **vector_store** | | |
| `provider` | `qdrant` | `qdrant`, `pgvector` (needs the `postgres` extra; see [Vectors in PostgreSQL](#vectors-in-postgresql-pgvector)) or `memory` (no persistence) |
| `path` | `<data_dir>/qdrant` | Embedded Qdrant directory (single process) |
| `url` | — | Qdrant server URL; overrides `path` |
| `api_key_env` | — | Environment variable holding the Qdrant API key |
| `collection_prefix` | `rag_engine_` | Prefix for Qdrant collection names and pgvector table names |
| `timeout_s` | 10 | Qdrant request timeout; pgvector connection timeout |
| `dsn_env` | `GLASSRAG_POSTGRES_DSN` | pgvector: environment variable holding the PostgreSQL connection string |
| `schema_name` | `rag_engine_vectors` | pgvector: schema for the vector tables, created if missing |
| `index` | `hnsw` | pgvector: `hnsw` (approximate, fast) or `exact` (no index; every search scans the collection) |
| `hnsw_m`, `hnsw_ef_construction`, `hnsw_ef_search` | 16, 64, 100 | pgvector: HNSW graph degree, build effort and search effort |
| **metadata_store** | | Collections, documents, chunks, the lexical index, jobs and evaluations; see [Shared metadata store](#shared-metadata-store-postgresql) |
| `provider` | `sqlite` | `sqlite` (`<data_dir>/metadata.sqlite3`) or `postgres` (needs the `postgres` extra) |
| `dsn_env` | `GLASSRAG_POSTGRES_DSN` | Environment variable holding the PostgreSQL connection string |
| `schema_name` | `rag_engine` | PostgreSQL schema for the tables, created if missing |
| `connect_timeout_s` | 10 | Connection timeout |
| **chunking** | | |
| `strategy` | `recursive` | `fixed`, `recursive`, `sentence`, `paragraph`, `structure`; on long sectioned documents `structure` found the most evidence (see the experiment log, 2026-12-04) |
| `max_tokens`, `overlap_tokens`, `min_tokens` | 256, 32, 16 | Sizes in counter tokens; small trailing fragments merge into the previous chunk |
| `token_counter` | `regex` | `regex` (words + punctuation) or `hf:<tokenizer>` (Hugging Face `tokenizers`) |
| `contextual_headers` | `true` | Prefix title and heading path to the embedded/indexed text |
| **retrieval** | | |
| `mode` | `hybrid` | `dense`, `sparse`, `hybrid`, or `auto` (routed per query; see [Query routing and adaptive depth](#query-routing-and-adaptive-depth)) |
| `top_k`, `candidate_k` | 5, 50 | Results returned (at most, with adaptive depth); candidates per first-stage retriever |
| `routing.lookup_max_words`, `routing.long_query_words` | 4, 32 | `auto` mode: a query of at most this many words with identifiers or quoted text goes to `sparse`; one of at least this many words goes to `dense` |
| `adaptive_depth.enabled`, `.ratio`, `.min_k` | `false`, 0.5, 1 | Return fewer than `top_k` hits when relevance drops below `ratio` of the best hit, never fewer than `min_k` |
| `multi_step.enabled` | `false` | Retrieve in rounds whose follow-up queries the generation model writes; needs `[generation]` (see [Multi-step retrieval](#multi-step-retrieval)) |
| `multi_step.max_steps`, `.merge`, `.follow_up_k` | 2, `quota`, 3 | Rounds including the first; how rounds are combined (`quota`: each follow-up's top `follow_up_k` hits get a place, or `rrf`) |
| `multi_step.context_passages`, `.passage_words`, `.max_query_tokens` | 6, 120, 48 | What the model reads before writing a follow-up query, and the reply's token limit |
| `graph.enabled` | `true` | Place chunks linked to the top hits by shared entities among the hits; no model needed (see [Graph expansion](#graph-expansion)) |
| `graph.seed_k`, `.expand_k` | 3, 1 | Top hits whose entities are followed; linked chunks placed among the hits |
| `graph.first_rank`, `.min_query_ratio` | 6, 0 | Rank of the first placed chunk (the hits above it keep their ranks; lowered to fit `top_k`); place a linked chunk only if its BM25 score reaches this fraction of the top hit's |
| `graph.min_about_link` | 8 | Place a linked chunk only if its about links (one chunk about an entity, the other mentioning it) score at least this much; 0: no threshold |
| `graph.protect_named` | `true` | Never let a placed chunk push a hit whose document title the question names out of `top_k`; the lowest unnamed hit gives way, or nothing is placed |
| `graph.max_entity_chunks`, `.co_mention_weight`, `.query_weight` | 50, 0.25, 1.0 | Entities linked to more chunks are not followed; weight of links between chunks that both mention an entity; weight of a linked chunk's BM25 match with the query |
| `fusion` | `rrf` | `rrf` or `convex` (min-max normalized weighted sum) |
| `rrf_k`, `dense_weight`, `sparse_weight` | 60, 1.0, 1.0 | Fusion parameters |
| `sparse.k1`, `sparse.b` | 1.2, 0.75 | BM25 parameters |
| `sparse.stopwords` | `none` | `none` or `english` |
| `sparse.split_identifiers` | `true` | Index parts of identifiers such as `ERR_CONN_RESET` |
| **reranking** | | |
| `provider` | `none` | `none`, `fastembed` or `sentence_transformers`. Measured: no consistent gain over hybrid on the short BEIR documents, +0.044 evidence recall within long papers (Qasper), about 0.7 s per query on CPU |
| `model` | `Xenova/ms-marco-MiniLM-L-6-v2` | Any `fastembed` `TextCrossEncoder` model (e.g. `BAAI/bge-reranker-base`), or a sentence-transformers `CrossEncoder` repository |
| `device`, `trust_remote_code` | auto, `false` | `sentence_transformers` only, as for embeddings |
| `depth` | 20 | Candidates reranked (at least `top_k`) |
| **context** | | |
| `budget_tokens` | 1500 | Maximum context tokens passed to the model |
| `max_chunks_per_document` | 3 | Source diversity cap, applied only when the hits come from more than one document (`null` disables it) |
| `min_score` | — | Drop hits below this final score (score semantics depend on mode) |
| `dedup_jaccard` | 0.85 | Token-set similarity at which a hit counts as a duplicate |
| `ordering` | `rank` | `rank` or `document` (group by document, reading order) |
| `compression` | `none` | `extractive`: keep the query-relevant sentences of more chunks instead of whole chunks; see [Context compression](#context-compression) |
| `compression_scorer`, `compression_rank_weight` | `lexical`, 0.3 | Sentence relevance: `lexical` (BM25 over the candidate sentences) or `dense` (the embedding model); weight of the chunk's retrieval rank in a sentence's score |
| **grounding** | | Citation checking; see [Citation checking](#citation-checking) |
| `entailment` | `none` | `onnx`: check each citation with a local natural language inference model |
| `model`, `onnx_file`, `revision` | `cross-encoder/nli-deberta-v3-xsmall`, `onnx/model.onnx`, latest | Hugging Face repository of an NLI cross-encoder with an ONNX export and `config.json` labels |
| `premise`, `window_sentences` | `sentences`, 2 | Score windows of consecutive sentences of the cited text and keep the best (`sentences`), or the whole text as one premise (`passage`) |
| `threshold` | 0.09 | Entailment probability at which a citation counts as entailed (chosen on SciFact for the default model; recalibrate for another model) |
| `enforce` | `false` | Mark an answer `unsupported` when none of its citations is entailed |
| `answerability_check` | `false` | Before answering, ask the generation model whether the sources state the answer and abstain if it says no; see [Answerability check](#answerability-check) |
| `max_length`, `batch_size`, `threads`, `cache_dir` | 512, 16, auto, `<data_dir>/models` | Inference options |
| **generation** | | |
| `provider` | `none` | `none`, `ollama`, `vllm`, `llamacpp`, `openai`, `anthropic`, `gemini`, `openai_compatible` |
| `model` | — | Required when a provider is set |
| `base_url` | provider default | Ollama `http://127.0.0.1:11434`, vLLM `http://127.0.0.1:8000/v1`, llama.cpp `http://127.0.0.1:8080/v1`; required for `openai_compatible` |
| `allow_remote` | `false` | Must be `true` for any endpoint not on this machine |
| `local_hosts` | `[]` | Host names that run on this machine besides loopback, e.g. `["ollama"]` for a Compose service; they do not need `allow_remote` |
| `temperature`, `max_tokens`, `timeout_s`, `max_retries` | 0.0, 512, 120, 2 | Request options |
| `think` | unset | Ollama only: `false` turns a hybrid thinking model's reasoning off (for example the original `qwen3` releases), `true` on; unset keeps the model's default. Thinking-only builds cannot turn it off: with `false` their reasoning appears in the answer |
| **ingestion** | | `max_file_bytes` (50 MiB), `max_pages` (2000), `max_extracted_chars` (10 M), `max_archive_uncompressed_bytes` (200 MiB), `max_archive_ratio` (100), `max_archive_entries` (10 000), `max_csv_rows` (200 000), `max_json_depth` (64), `isolation` (`process` or `none`), `parse_timeout_s` (60), `parse_memory_mb` (1024), `worker_max_documents` (1000) |
| **api** | | `host` (`127.0.0.1`), `port` (8000), `api_keys` (each with `name`, `sha256`, `collections` and optional access `groups`; see [Access groups](../api/rest.md#access-groups)), `allow_unauthenticated_remote` (`false`), `cors_origins`, `rate_limit_per_minute` (0), `max_upload_bytes` (50 MiB), `max_upload_files` (32), `ui_enabled` (`true`), `request_timeout_s` (300), `max_concurrent_requests_per_key` (0), `ingestion_workers` (1), `ingestion_queue_size` (16), `ingestion_queue_bytes` (512 MiB); per key also `rate_limit_per_minute`, `max_concurrent_requests`, `queries_per_day`, `upload_bytes_per_day` (see [Limits and quotas](../api/rest.md#limits-and-quotas)) |
| **evaluation** | | `max_set_items` (1000): most questions one evaluation set may hold |
| **logging** | | `level` (`INFO`), `json_format` (`false`) |
| **telemetry** | | Opt-in OpenTelemetry export; see [Telemetry](#telemetry). `enabled` (`false`), `exporter` (`otlp` or `global`), `endpoint` (`http://127.0.0.1:4318`), `headers_env`, `allow_remote` (`false`), `local_hosts`, `traces` and `metrics` (`true`), `sample_ratio` (1.0), `metric_interval_s` (60), `timeout_s` (5), `service_name` (`glassrag`), `resource_attributes` |

## Telemetry

glassrag can export OpenTelemetry traces and metrics to a collector you run (the OpenTelemetry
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

An application that embeds glassrag and configures OpenTelemetry itself sets
`exporter = "global"`: glassrag then records into the application's tracer and meter providers,
and its spans nest under the application's. With `otlp`, glassrag uses its own providers and
never replaces the application's global ones.

Exports are batched. On shutdown glassrag flushes what is pending; an unreachable collector
delays shutdown by at most `timeout_s` per signal. Telemetry settings take effect at startup.

## Shared metadata store (PostgreSQL)

By default the metadata store is an SQLite file under `data_dir`: collections, documents, chunks
and their text, the BM25 postings, ingestion jobs and evaluations. One process owns it. To share
one store between several API processes or hosts, put it in PostgreSQL (14 or later):

```bash
pip install "glassrag[all,postgres]"
export GLASSRAG_POSTGRES_DSN="postgresql://rag@db.internal:5432/rag"
export PGPASSWORD="<password>"   # or a ~/.pgpass entry: libpq reads either
```

```toml
[metadata_store]
provider = "postgres"
schema_name = "rag_engine"

[vector_store]
url = "http://qdrant.internal:6333"   # embedded Qdrant is single-process too
```

or keep the vectors in the same database with `[vector_store] provider = "pgvector"` (see
[Vectors in PostgreSQL](#vectors-in-postgresql-pgvector)).

The tables are created in `schema_name` on first start, and later schema versions are applied
under an advisory lock, so several processes can start at once. The connection string is read
only from the environment variable named by `dsn_env`, so passwords stay out of the configuration
file; `glassrag doctor` reports which store is in use and its schema version.

Both stores return the same results for the same data (the test suite runs the store contract
against both), with one difference: a metadata filter value `true` matches only the JSON value
`true` in PostgreSQL, while SQLite also matches the number 1. Writes are serialized across
processes with an advisory lock, as SQLite serializes them, and every process rebuilds its
in-memory BM25 index when the collection revision changes. There is no migration tool from
SQLite: re-ingest the documents into the new store. Back up the schema with `pg_dump` together
with the vector store.

## Vectors in PostgreSQL (pgvector)

A shared deployment can keep its vectors in PostgreSQL instead of a Qdrant server, so that it
needs one database. The database must provide the [pgvector](https://github.com/pgvector/pgvector)
extension, 0.8.0 or later (for example the `pgvector/pgvector` image, or the `postgresql-17-pgvector`
package):

```toml
[metadata_store]
provider = "postgres"

[vector_store]
provider = "pgvector"
schema_name = "rag_engine_vectors"   # default; the metadata store uses "rag_engine"
index = "hnsw"                       # default; "exact" scans every vector
```

Both stores read the connection string from `GLASSRAG_POSTGRES_DSN` by default (set
`vector_store.dsn_env` to use another database). On first start glassrag runs
`CREATE EXTENSION IF NOT EXISTS vector`; if its role may not, a superuser has to create the
extension once. Each collection is one table in `schema_name` with an HNSW index for the
collection's metric. Searches with metadata filters or access groups use pgvector's iterative
index scan, so a selective filter still returns `top_k` hits in distance order. pgvector's HNSW
index supports at most 2,000 dimensions; wider models need `index = "exact"`.

Results match the other vector stores: the same scores per metric, the same filter semantics
(`true` does not match the number 1) and the same access rules; one contract test suite runs
against all of them. HNSW is approximate: in the test suite it finds at least 95% of the exact
top 10 on 2,000 random vectors, and `hnsw_ef_search` trades speed for recall. pgvector has not
been benchmarked against Qdrant at scale in this project. Switching vector stores means
re-ingesting the documents.

## Query routing and adaptive depth

With `retrieval.mode = "auto"` each query is sent to one retriever chosen from its surface form,
with no model call:

- a short lookup (at most `routing.lookup_max_words` words, containing an identifier such as
  `ERR_CONN_RESET`, `v1.2.3` or `getUserById`, or quoted text) goes to `sparse`, which matches
  it exactly;
- a long query (at least `routing.long_query_words` words, such as a pasted paragraph) goes to
  `dense`;
- everything else goes to `hybrid`.

The trace records the decision as a `routing` stage (`detail.chosen`, `detail.reason`,
`detail.features`), and the web console shows it in the playground's trace pane. A mode given
explicitly in a request is used as is.

With `retrieval.adaptive_depth.enabled = true` a query returns up to `top_k` hits and stops early
when relevance drops off: the relevance of each candidate is taken from the reranker score when
reranking is on, else the dense similarity, else the BM25 score; it is min-max normalized over
the candidates, and hits are kept while it stays at least `ratio` times the best one. At least
`min_k` hits are always returned. The trace records an `adaptive_depth` stage with the signal
used and the number of hits kept.

Both are off by default. On the benchmark datasets `auto` matched hybrid except on ArguAna, whose
long queries it sends to dense retrieval (+0.051 nDCG@10), and adaptive depth found no more
evidence per token than a fixed `top_k` of similar size. Details are in the
[experiment log](../research/experiment-log.md) (2026-12-04); the benchmark runner can measure
both on your own data (`evidence_returned` in [Evaluation](evaluation.md)).

## Multi-step retrieval

Some questions need two facts that no single passage holds ("Which country is the director of
film X from?"): one retrieval with the question finds the passage that names the director, but
the passage about the director shares few words with the question. With multi-step retrieval
the engine retrieves in rounds:

1. the first round retrieves with the question, as usual;
2. the generation model reads the question and the passages found so far (at most
   `context_passages`, each cut to `passage_words` words) and replies with one short search query
   for the missing fact, or `NONE`;
3. the engine retrieves with that query, and repeats until `max_steps` rounds, a `NONE`, an
   unusable reply, a query it already ran, or a failed model call (the rounds done are kept, with
   a warning in the trace).

With `merge = "quota"` the top `follow_up_k` hits of each follow-up round are placed into the
result (rounds take turns, so they rank near the top) and the first round fills the rest of
`top_k`; `merge = "rrf"` fuses all rounds instead, which let the follow-up rounds push out good
first-round hits in development. Either way the result has at most `top_k` hits, like
single-step retrieval. When the model replies `NONE` right away, the result is the single-step
result unchanged.

It is off by default. Turn it on for every request with `retrieval.multi_step.enabled = true`, or
per request with `multi_step: true` (REST and SDKs) or `--multi-step` (CLI); `multi_step: false`
turns it off for one request. It uses the configured `[generation]` provider, so each multi-step
retrieval costs one model call per follow-up round; on `/retrieval` it counts against the API
key's daily query quota, like `/query`. The trace records a `multi_step` stage with each round's
query, its new hits, retrieval and generation latency, and the stop reason.

On 500 HotpotQA questions searching 66,635 Wikipedia paragraphs (hybrid retrieval, top 10), one
follow-up round raised the share of questions with both supporting paragraphs in the top 10 from
0.780 to 0.794 with `qwen2.5:3b` and to 0.796 with `qwen2.5:7b` (p = 0.064 and 0.021), all on
questions whose second fact is about an entity named in the first passage. The 7B model also
ranked the second paragraph higher (both in the top 5: 0.654 to 0.698) and replied `NONE` for 69%
of the questions, the 3B model for 26%. Retrieval p50 went from 0.17 s to 1.5 s (3B) and 3.2 s
(7B) on a consumer GPU. Turn it on where questions combine facts from several documents and a
few seconds per retrieval are acceptable; for single-fact questions it adds latency for little
gain. Details are in the [experiment log](../research/experiment-log.md).

On MuSiQue, whose questions need two to four paragraphs (500 questions, 21,100 paragraphs), the
gain was as small: complete@10 rose from 0.228 to 0.246 with `qwen2.5:7b` (p = 0.004), which
wrote a follow-up for only 9% of the questions, and to 0.238 with `qwen2.5:3b` (p = 0.27).
`max_steps = 3` added one question for either model and nothing on 4-hop questions, which one
round never completes; keep the default of 2. Retrieval p50 went from 0.07 s to 1.4 s (3B) and
2.2 s (7B).

Passages are retrieved content and can influence the follow-up query. The query only searches
the same collection, under the same filters and access groups as the request, so a misleading
passage can waste a round but cannot reach other documents.

## Graph expansion

Multi-hop questions often need a passage that the question does not describe but a passage it
does describe names: "Who is the spouse of the Green performer?" finds the album page, which
mentions Steve Hillage, whose page names his spouse. Graph expansion follows such names without
a model:

- every chunk is *about* its document's title (also without a trailing "(...)" and before a
  comma) and *mentions* the proper-noun phrases in its text (runs of capitalized words, plus any
  shorter part of a run that is some chunk's title);
- after retrieval, the entities of the top `seed_k` hits lead to linked chunks. A link weighs 1
  when one chunk mentions what the other is about, and `co_mention_weight` when both mention it
  (or are both about it); rarer entities weigh more, and entities linked to more than
  `max_entity_chunks` chunks are not followed;
- linked chunks are ranked by their link score plus `query_weight` times their BM25 match with
  the question (each scaled to the best one); with `min_query_ratio` above 0, a linked chunk
  whose BM25 score is below that fraction of the top hit's is dropped; with `min_about_link`
  above 0, so is one whose *about links* (the links of weight 1, where one chunk mentions what
  the other is about) score below it, so chunks that only share mentions with the top hits are
  not placed;
- the top `expand_k` are placed from rank `first_rank` on, taking turns with the remaining hits;
  the hits above `first_rank` keep their ranks, and the hits fill the rest of `top_k`. By default
  one linked chunk takes rank 6; when `top_k` is smaller, `first_rank` is lowered so the placed
  chunks fit (with `top_k` 5: rank 5);
- with `protect_named`, a hit whose document title the question names (as a whole phrase:
  "Who was born first, Andy Warhol or Alexander Butler?" names the page "Alexander Butler") is
  never pushed out of `top_k` by a placed chunk: the lowest unnamed hit from `first_rank` on
  gives way, or nothing is placed. Without it, a comparison question can lose the page about its
  second entity to a chunk linked to the first.

The entity graph is held in memory per collection, built from the stored chunks by the first
graph query (which waits for it: 21,523 chunks take about 6 s, 68,257 about 25 s). With
`retrieval.graph.enabled = true` the API server builds every collection's graph in the background
when it starts. After that the graph is never rebuilt for the engine's own writes: each ingestion
or deletion updates it in place (about 0.2 ms per chunk), with exactly the links a rebuild would
give. A write by another process (a second server or the CLI on the same database) starts a
rebuild in the background; until it is done, queries use the previous graph and the trace marks
it `stale`. Neighbours respect the request's filters and access groups, so a stale graph can miss
links but not show what a caller may not see. The graph takes about 3 KB of memory per
chunk. It composes with multi-step retrieval (graph expansion runs on the merged rounds), and the
trace records a `graph` stage with the seeds, entities, neighbour count, the placed chunks and
their link and query scores (and with `min_about_link`, their about-link score), how many
neighbours each threshold dropped (`below_ratio`, `below_about`), with `protect_named` how many
hits the question names (`named`) and how many linked chunks were not placed (`unplaced`), whether the query waited for a
build (`built`, `build_ms`) and whether the graph was `stale`.

It is on by default, with `min_about_link` 8 and `protect_named`. Turn it off for every request
with `retrieval.graph.enabled = false`, or per request with `graph: false` (REST and SDKs) or
`--no-graph` (CLI); `graph: true` or `--graph` turns it on for one request when it is off. It calls no model, so a graph request is not charged against the query quota. The
extractor relies on capitalization, so in scripts without case (Chinese, Japanese, Arabic, ...)
chunks are linked only through document titles, and documents whose titles are file names gain
little.

On 500 MuSiQue questions (two to four paragraphs each, 21,100 paragraphs, hybrid retrieval, top
10), graph expansion raised the share of questions with every supporting paragraph in the top 10
from 0.228 to 0.286 (p < 0.001), more than a follow-up query from qwen2.5:7b (0.246) at 4.5 ms
instead of 2.2 s per question; on top of multi-step retrieval it reached 0.304. On 500 HotpotQA
questions (66,635 paragraphs), with the settings chosen on MuSiQue, it raised the same share from
0.780 to 0.852 (p < 0.001). Building the graph took 4.7 s for 21,523 chunks and 26 s for 68,257
(about 100 MiB).

That first placement put two linked chunks at ranks 2 and 4, which cost where the first hits were
already right: MRR@10 fell by one to two points on every set, and nDCG@10 by 0.7 points on
SciFact and 1.1 on NFCorpus, whose questions need one passage. The default placement, one linked
chunk at rank 6, was chosen on development questions of MuSiQue and NFCorpus. It keeps two thirds
of the gain (complete@10 from 0.228 to 0.286 before and 0.268 now on MuSiQue, from 0.780 to
0.852 before and 0.834 now on HotpotQA, p < 0.001) with MRR@10 unchanged on all four sets and nDCG@10 unchanged on SciFact and NFCorpus
(−0.02 and −0.04 points, not significant), but it no longer helps within the top 5.

In 0.8.0 graph expansion stayed off by default. With the default `top_k` of 5 the placed chunk takes rank
5, where it still helps multi-hop questions (complete@5 from 0.148 to 0.190 on MuSiQue and from
0.654 to 0.752 on HotpotQA, p < 0.001) but costs where the first five hits were right: nDCG@5 fell
by 0.67 points on NFCorpus (p = 0.019), HotpotQA comparison questions lost 1.9 points of
complete@5 (2 of 106), and SciFact was unchanged. That missed the rule fixed before the runs.
With `top_k` 6 or more the placed chunk leaves the first five hits alone. See the experiment log (2026-12-06 and
2026-12-07) for the per-question analysis.

Two changes fixed those losses, and graph expansion is now on by default with both. The gate
`min_about_link` 8 places only chunks that the top hits are about or mention (on NFCorpus, whose
titles are article titles, links were almost all co-mentions such as "Vitamin D"), and
`protect_named` keeps the page about a comparison question's second entity. Against no graph
expansion at `top_k` 5, complete@5 rose from 0.148 to 0.196 on MuSiQue and from 0.654 to 0.778
on HotpotQA (p < 0.001; comparison questions +0.9 points), SciFact was identical query by query,
and on NFCorpus one query gained and none lost. A collection without entity-like titles mostly
gets nothing placed, at 1 to 5 ms per query plus the graph's build and memory (above). The
evaluation samples had decided the earlier attempts too, so the default was confirmed on 1,000
HotpotQA questions no experiment had used: complete@5 from 0.627 to 0.748 (p < 0.001), comparison
questions +0.5 points (experiment log, 2026-12-10). On 1,000 questions of 2WikiMultihopQA, a dataset
no setting was chosen on, it rose from 0.373 to 0.540 (p < 0.001) with no question type lower. Almost
none of its questions that need four paragraphs were completed (0.018), because one chunk is placed
per query by default (`expand_k` 1; experiment log, 2027-01-01).

## Context compression

The context assembler fills `context.budget_tokens` with whole chunks in rank order and cuts the
one that crosses the budget. With `context.compression = "extractive"` it fills the budget with
sentences instead: after the same score filter, deduplication and per-document cap, every
sentence of the candidates is scored against the question (`compression_scorer`: `lexical`, BM25
with English stopwords removed, no model; or `dense`, cosine similarity with the collection's
embedding model), mixed with its chunk's retrieval rank (`compression_rank_weight`), and the best
sentences are added while they fit. Each chunk that kept a sentence becomes one source holding
its kept sentences verbatim, in reading order, with ` … ` between pieces that are not adjacent.

Citations still point to the chunk, and each context item lists the character ranges of the
chunk it contains (`spans`).

Measured on Qasper (questions over one paper, budgets of 512 to 2,048 tokens), no compression
setting put more evidence into the context than whole chunks: the lexical scorer with the default
rank weight lost 0.07 evidence recall at 512 tokens and 0.04 at 1,024, the dense scorer lost
0.01-0.04, and a rank weight of 0.6 was indistinguishable from whole chunks. Compression stays
off by default; it may still suit documents where the relevant sentences are scattered rather
than in whole paragraphs. Details are in the [experiment log](../research/experiment-log.md)
(2026-12-04); the benchmark runner measures it on your data with `context_budgets` (see
[Evaluation](evaluation.md)).

The per-document cap keeps one document from filling the context when several are retrieved. It
does not apply when every hit comes from the same document (a metadata filter on one document,
or a one-document collection): there it would only cut the context short. On Qasper, a cap of 3
within one paper held 0.59 of the evidence at 1,024 and 2,048 tokens, against 0.72 and 0.89
without it.

## Citation checking

Every answer's citation markers are checked against the context: markers that point to no
source are reported as invalid, and each valid citation gets `lexical_support`, the share of the
citing sentence's content words found in the source. That is cheap but cannot tell a source that
supports a sentence from one that uses the same words to say the opposite.

With `grounding.entailment = "onnx"` each citation is also read by a natural language inference
(NLI) cross-encoder, run locally with ONNX Runtime (no PyTorch): the cited text is the premise and
each sentence citing it the hypothesis. The citation gets `entailment` (the lowest probability,
over its citing sentences, that the source entails the sentence), `contradiction` (the highest
probability that it contradicts one) and `entailed` (`entailment >= threshold`). The model files
are downloaded from the Hugging Face Hub on the first answer (about 290 MB for the default
model); pin `revision` for reproducible results. The web console shows the entailment of the
selected citation and flags citations that are not entailed or look contradicted.

NLI models are trained mostly on one-sentence premises, so by default the cited text is split
into windows of `window_sentences` sentences and the best window counts. With `enforce = true`
an answer none of whose citations is entailed gets the status `unsupported`; otherwise the scores
are reported and the status is unchanged. ONNX Runtime, `tokenizers` and `huggingface_hub` come
with the `fastembed` extra (included in `all`).

Measured on SciFact (scientific claims and the abstracts cited for them, judged as supporting,
contradicting or giving no evidence; 339 held-out pairs), the default model with sentence windows
separates supported citations from the others better than lexical support (AUROC 0.839 against
0.753). At the default threshold it accepts 69% of supported citations and flags 78% of
contradicted and 86% of no-evidence ones, for about 0.35 s per citation of a scientific
abstract on a 12-thread CPU. The threshold is low because NLI models trained on short, everyday premises
give small entailment probabilities to technical text; it was chosen on SciFact's training
claims and is specific to the model, so measure it again if you change `model` or `premise`
(`scripts/entailment_benchmark.py`). Whole-passage premises were no better than lexical support,
and larger models (DeBERTa-v3 small and base) were not distinguishable from the default at 1.5 to
3 times the cost. Details are in the [experiment log](../research/experiment-log.md)
(2026-12-04). The check stays off by default because it downloads a model and adds latency to
every answer; `enforce` stays off because about three in ten supported citations fall below the
threshold.

## Answerability check

The answer prompt tells the model to reply `INSUFFICIENT_EVIDENCE` when the sources do not
contain the answer, but small local models often answer anyway, especially when the sources
discuss the question's topic without answering it. With `grounding.answerability_check = true`
the engine first sends the model the same sources and question with one more instruction: "Do
the sources above state the answer to the question? Reply YES if they state it, NO if they do
not. Reply with one word." If the reply starts with NO (or NONE, or `INSUFFICIENT_EVIDENCE`), the
query abstains without generating an answer (`abstain_reason`: "the model judged that the
sources do not answer the question"); any other reply, including an unclear one, answers as
usual. The answer carries `answerability` with the check's `answerable`, `reply` and
`latency_ms`.

It costs one more model call per question, with a reply of at most 4 tokens but the whole
context as input. Per request, `answerability_check: true|false` on `/query` (REST and SDKs) or
`--check-answerable/--no-check-answerable` (CLI) overrides the setting.

Whether it helps depends on the model. On 300 Qasper test questions (79 that the paper does not
answer), with `qwen2.5:7b` it raised correct abstentions from 59.5% to 74.7% and false
abstentions from 9.5% to 15.4%; of the 13 more answerable questions it declined, the model had
answered only 3 correctly before, so the share of answers containing the reference fell only
from 0.480 to 0.462 (p = 0.125). With `qwen2.5:3b` it replied NO to most questions: correct
abstentions rose to 94.9%, but false abstentions to 65.2% and the answers containing the
reference fell from 0.403 to 0.154. Try it on questions from your own collection, with your
model, before turning it on. With Ollama the whole query was not slower (7B: 11.3 s p50 against
13.0 s): the answer reuses the prompt the check has already processed, and declined questions
skip the answer. A provider without prompt caching processes the context twice. Details are in
the [experiment log](../research/experiment-log.md).

## Multilingual collections

The default model is English-only. For other languages, use `intfloat/multilingual-e5-small`
(MIT, about 100 languages, 384 dimensions) with hybrid retrieval. fastembed does not list it, so
it is loaded from the ONNX export in its repository with mean pooling:

```toml
[embedding]
model = "intfloat/multilingual-e5-small"
pooling = "mean"
dimension = 384
query_prefix = "query: "
passage_prefix = "passage: "

[retrieval]
mode = "hybrid"
```

On MIRACL Swahili and Yoruba this configuration reaches nDCG@10 0.610 and 0.633, against 0.422
and 0.505 for BM25 and 0.368 and 0.422 for hybrid retrieval with the static
`minishlab/potion-multilingual-128M`. Dense e5 alone is better on Swahili (0.681) but no better
than BM25 on Yoruba; hybrid is the safer choice for languages with less training data. Indexing
is the cost: about 15-23 chunks/s on a 12-thread CPU, six times slower than the static model.
Details are in the [experiment log](../research/experiment-log.md) (2026-12-04).

The same settings load other ONNX exports: `pooling` is the model's pooling (`cls` for BGE
models, `mean` for E5 and most sentence-transformers models), and `onnx_file` the file's path when
it is not `onnx/model.onnx`.

## Changing models

A collection records the embedding model and dimension it was created with. Using a collection
with a different embedding configuration raises an error instead of returning meaningless
results; re-index into a new collection to switch models.

## PyTorch models (sentence-transformers)

FastEmbed covers the common ONNX models. Models published only for PyTorch, such as
[BGE-M3](https://huggingface.co/BAAI/bge-m3) (multilingual, 8192-token input, 1024 dimensions),
run through the `sentence_transformers` provider. It needs the optional extra, which pulls in
PyTorch (about 1 GB for the CPU build, several GB with CUDA):

```bash
pip install "glassrag[sentence-transformers]"
# CPU only: install the CPU build of PyTorch first to skip the CUDA libraries
pip install torch --index-url https://download.pytorch.org/whl/cpu
```

The extra is not part of `all` and not in the Docker image.

```toml
[embedding]
provider = "sentence_transformers"
model = "BAAI/bge-m3"
device = "cuda"        # omit to let PyTorch choose
batch_size = 16

[reranking]
provider = "sentence_transformers"
model = "BAAI/bge-reranker-v2-m3"
```

Models that define their own query and document prompts get them automatically (through
`encode_query` and `encode_document`); `query_prefix` and `passage_prefix` are added on top, so
leave them empty for such models. Models download into `cache_dir` on first use.

Some repositories ship Python code that runs when the model loads. glassrag refuses it unless
`trust_remote_code = true`; enable it only for repositories you trust, ideally pinned to a local
copy. `glassrag doctor` reports a missing extra for either provider.

## Local inference servers

```toml
[generation]
provider = "vllm"              # vllm serve Qwen/Qwen2.5-7B-Instruct --port 8001
model = "Qwen/Qwen2.5-7B-Instruct"
base_url = "http://127.0.0.1:8001/v1"
```

- **vLLM** defaults to `http://127.0.0.1:8000/v1`, the same port as glassrag's API, so run one
  of them on another port. `model` must be a name vLLM serves; `glassrag doctor` lists the
  served names when it is not. Streamed answers report token counts.
- **llama.cpp** (`provider = "llamacpp"`, `llama-server`) defaults to
  `http://127.0.0.1:8080/v1`. The server runs one model and ignores the name, so `model` is only
  a label. `doctor` reports a model that is still loading separately from an unreachable server.
- Both accept an optional key (`--api-key` on the server) through `api_key_env`. On another
  machine they need `allow_remote = true`, or the host in `local_hosts` if it is this machine.
- Other OpenAI-compatible servers (LM Studio, TGI, LiteLLM) use `openai_compatible` with an
  explicit `base_url`.

## Cloud providers

```toml
[generation]
provider = "openai"            # or "anthropic" or "gemini"
model = "<model id>"
allow_remote = true            # acknowledges that retrieved text is sent to the provider
```

The API key is read from `OPENAI_API_KEY`, `ANTHROPIC_API_KEY` or `GEMINI_API_KEY` (or the
variable named by `api_key_env`). There is no automatic fallback between providers. Gemini uses
the Gemini API with an API key from Google AI Studio (not Vertex AI); the key is sent in a header,
never in the URL. A prompt that Gemini's safety settings block fails with a `generation_error`
naming the reason; an answer stopped for safety comes back empty and is reported as unsupported.
