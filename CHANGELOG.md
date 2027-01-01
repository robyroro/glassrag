# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- 2WikiMultihopQA in the benchmark catalog (`2wikimultihopqa`: the dev set, the paragraphs of all
  12,576 questions in one corpus) and `benchmarks/configurations/graph/2wikimultihopqa.toml`. On
  1,000 questions graph expansion raised complete@5 from 0.373 to 0.540 (p < 0.001) with no
  question type lower, by a rule fixed before the dataset was downloaded.
- `scripts/multihop_analysis.py` compares variants per question type on any metric (`--metric`),
  with intervals and p-values, and takes the dataset directory (`--dataset`) for reports made on
  another machine.

## [0.10.0] - 2026-12-10

### Changed

- **Renamed to glassrag** (breaking; the name `rag-engine` is taken on PyPI). The Python package
  and distribution are `glassrag` (`import glassrag`), the command is `glassrag`, environment
  variables use the prefix `GLASSRAG_`, the config file is `glassrag.toml`, the default data
  directory is `.glassrag`, the TypeScript SDK is `glassrag-client` and the repository is
  `robyroro/glassrag`. Storage names keep their old prefix so existing databases keep working:
  the PostgreSQL schema `rag_engine`, the pgvector schema `rag_engine_vectors` and the vector
  collection prefix `rag_engine_`. The classes `RAGEngine`, `RagEngineError` and
  `RagEngineClient` keep their names. To upgrade, rename `rag-engine.toml` and `.rag-engine` and
  the `RAG_ENGINE_*` variables.
- The README is shorter, with a results summary; the detailed results moved to
  `docs/research/results.md`. Its links are absolute so they also work on PyPI, and the quick
  start installs from PyPI (`pip install "glassrag[all]"`).
- The package metadata has a new description and project URLs. glassrag is published on PyPI
  from this release on.

### Added

- `scripts/hotpotqa_fresh_split.py` writes the HotpotQA dev questions outside every sample used
  so far as the split `fresh`, and `benchmarks/configurations/graph/hotpotqa-fresh.toml`
  measures graph expansion on 1,000 of them. The 0.9.0 default is confirmed there: complete@5
  rose from 0.627 to 0.748 (p < 0.001), bridge questions by 14.8 points and comparison
  questions by 0.5 (experiment log, 2026-12-10).

## [0.9.0] - 2026-12-09

### Added

- Graph expansion gate: `retrieval.graph.min_about_link` (0: off; default 8) places a linked
  chunk only if its about links (one chunk about an entity, the other mentioning it) reach the
  threshold, so chunks that only share mentions with the top hits are not placed. The trace's
  `graph` stage reports each placed chunk's about-link score and how many neighbours the gate
  dropped (`below_about`).
- `retrieval.graph.protect_named` (default on): a placed chunk never pushes a hit whose document
  title the question names (as a whole phrase) out of `top_k`; the lowest unnamed hit gives way,
  or nothing is placed. The trace's `graph` stage reports `protect_named`, how many hits the
  question names (`named`) and how many linked chunks were not placed (`unplaced`).
  `benchmarks/configurations/graph/*-protect.toml` measure it.

### Changed

- Graph expansion is on by default (`retrieval.graph.enabled = true`, with `protect_named` and
  `min_about_link` 8). At the default `top_k` of 5, complete@5 rose from 0.148 to 0.196 on
  MuSiQue and from 0.654 to 0.778 on HotpotQA (p < 0.001), no hop count or question type fell
  (HotpotQA comparison questions +0.9 points, where ungated graph expansion lost 1.9), SciFact
  was identical query by query and NFCorpus nDCG@5 rose by 0.03 points (one query). This is the
  third decision on the same evaluation samples (experiment log, 2026-12-09). The graph stage
  takes 1 to 5 ms p50; the first graph query of a collection waits for its graph to be built
  (about 6 s for 21,523 chunks), and the API server builds all graphs in the background on
  start, about 3 KB of memory per chunk. Turn it off with `retrieval.graph.enabled = false`, or
  per request with `graph: false` or `--no-graph`.
- Benchmark configurations whose baselines mean "no graph expansion" set
  `retrieval.graph.enabled = false`, and the graph variants of earlier reports set
  `protect_named = false` and `min_about_link = 0`, so they keep measuring what their reports
  measured.

## [0.8.0] - 2026-12-07

### Added

- Graph expansion per request: `graph` on `/retrieval` and `/query`, `graph=` on
  `RAGEngine.retrieve`, `query` and `stream_query` and in both SDKs (`graph` option in the
  TypeScript SDK), and `--graph/--no-graph` on `rag-engine retrieve` and `query`. Unset, the
  server's `retrieval.graph.enabled` applies; the CLI trace lists the placed chunks.
- Graph expansion placement settings: `retrieval.graph.first_rank` (the hits above it keep their
  ranks) and `min_query_ratio` (a linked chunk must reach that fraction of the top hit's BM25
  score), with `benchmarks/configurations/graph/*-placement.toml`.

### Changed

- The entity graph is no longer rebuilt on the first graph query after a write. The engine's
  writes update it in place (about 0.2 ms per chunk), giving exactly the graph a rebuild would;
  a write by another process starts a rebuild in the background while queries use the previous
  graph, marked `stale` in the trace; the API builds all graphs in the background on start when
  graph expansion is on. On MuSiQue (21,523 chunks), 200 writes each followed by a graph query
  caused no rebuild (graph stage 2.9 ms p50, was a 5.8 s rebuild after every write). The graph
  takes about twice the memory (about 3 KB per chunk). `scripts/bench_graph.py` measures this.
- Benchmark configurations whose baseline is "no graph expansion" set
  `retrieval.graph.enabled = false` explicitly.
- Graph expansion stays off by default. At the default `top_k` of 5 (the placed chunk at rank 5)
  it raised complete@5 from 0.148 to 0.190 on MuSiQue and from 0.654 to 0.752 on HotpotQA
  (p < 0.001), but lowered nDCG@5 on NFCorpus by 0.67 points (p = 0.019) and complete@5 on
  HotpotQA comparison questions by 1.9 points, missing the rule fixed before the runs;
  `benchmarks/configurations/graph/*-default.toml` reproduce it.
- Graph expansion places one linked chunk at rank 6 by default (`expand_k` 2 → 1, `first_rank`
  6; it was two chunks at ranks 2 and 4). On 500 questions complete@10 rises from 0.228 to 0.268
  on MuSiQue and from 0.780 to 0.834 on HotpotQA (p < 0.001), with MRR@10 unchanged on four sets
  and nDCG@10 unchanged on SciFact and NFCorpus. Graph expansion itself stays off by default.

## [0.7.0] - 2026-12-06

### Added

- MuSiQue-Ans in the benchmark catalog (`musique`: the dev set, the paragraphs of all 2,417
  questions pooled into one corpus of 21,100, with two to four supporting paragraphs per question
  and the hop count in `metadata.type`), from a Hugging Face mirror pinned by commit and SHA-256,
  and `benchmarks/configurations/multihop/musique-multistep.toml`. On 500 questions multi-step
  retrieval raised complete@10 from 0.228 to 0.246 with qwen2.5:7b (p = 0.004) and to 0.238 with
  qwen2.5:3b (p = 0.27); a third round added one question, so the defaults do not change.
- Opt-in graph expansion (`[retrieval.graph]`, off by default): after retrieval, chunks linked to
  the top hits by the names they share (document titles and capitalized phrases, no model) are
  scored by their links and their BM25 match with the query and placed among the hits. The entity
  graph is built in memory from the stored chunks and rebuilt after a write; filters and access
  groups apply, it composes with multi-step retrieval and the trace gets a `graph` stage. On 500
  questions complete@10 rose from 0.228 to 0.286 on MuSiQue and from 0.780 to 0.852 on HotpotQA
  (p < 0.001), but nDCG@10 fell by about a point on SciFact and NFCorpus, so it stays off.
  Benchmark configurations in `benchmarks/configurations/multihop/*-graph.toml` and
  `benchmarks/configurations/graph/`.

### Changed

- GitHub Actions is no longer used: the CI and Security workflows are disabled (their files stay
  in `.github/workflows/`) and Dependabot version updates are removed. Tests, linting, type
  checks, `pip-audit` and the license check run locally before a merge.

## [0.6.0] - 2026-12-05

### Added

- Multi-step retrieval (`[retrieval.multi_step]`, off by default): retrieval runs in rounds, and
  before each follow-up round the generation model reads the question and the passages found so
  far and writes one short search query for the missing fact (or `NONE`). Each follow-up round's
  top `follow_up_k` hits are placed into the result (`merge = "quota"`, or `"rrf"`), which keeps
  `top_k` hits. Per request with `multi_step` (REST, Python and TypeScript SDKs) or
  `--multi-step/--single-step` (CLI). The trace gains a `multi_step` stage with each round's query,
  new hits and latency and the stop reason. A multi-step `/retrieval` counts against the API key's
  daily query quota. On 500 HotpotQA questions it raised complete@10 from 0.780 to 0.794
  (qwen2.5:3b) and 0.796 (qwen2.5:7b), at 1.5-3.2 s retrieval p50 instead of 0.17 s.
- HotpotQA in the benchmark catalog (`hotpotqa`: the distractor dev set, all 66,635 context
  paragraphs pooled into one corpus, 7,405 questions with two supporting paragraphs each), a
  multi-hop benchmark configuration and `scripts/multihop_analysis.py`.
- `complete@k` in benchmark reports: 1 when every relevant document is in the top k.
- Answerability check (`grounding.answerability_check`, off by default): before answering, the
  generation model is asked whether the sources state the answer, and the query abstains when it
  says no. Per request with `answerability_check` on `/query` (REST, Python and TypeScript SDKs)
  or `--check-answerable/--no-check-answerable` (CLI). Answers carry the check's reply and
  latency (`answerability`). On 300 Qasper test questions with qwen2.5:7b it raised correct
  abstentions from 59.5% to 74.7%, with false abstentions from 9.5% to 15.4%; with qwen2.5:3b it
  declines most answerable questions too.
- The Qasper dev split in the benchmark catalog (`qasper-qa-dev`: 281 papers, 952 questions, 60
  unanswerable), for tuning answer behaviour without the test questions, and
  `benchmarks/configurations/answers/qasper-abstention.toml`.

### Changed

- CI lints and format-checks `examples/` too; `examples/python_quickstart.py` no longer has a line
  over the length limit.
- The roadmap's "Later" list no longer names a JavaScript SDK (shipped in 0.5.0) and narrows
  access control to what is left beyond per-document groups.

### Fixed

- Multi-step retrieval drops an all-caps `NONE` that the model appends after a follow-up query
  (`Phylica origin NONE`) instead of searching for it; qwen2.5:7b did this on 38 replies in the
  HotpotQA run.

## [0.5.0] - 2026-12-04

### Added

- pgvector vector store (`[vector_store] provider = "pgvector"`): vectors in PostgreSQL, one table
  per collection in their own schema, with an HNSW index (or `index = "exact"`) and iterative
  index scans for filtered searches. A shared deployment can now run on PostgreSQL alone. Needs
  the `postgres` extra and pgvector 0.8.0 or later; `rag-engine doctor` reports the version.
- A vector store contract test suite that runs against the in-memory store, embedded Qdrant and
  pgvector. CI runs the whole test suite with metadata and vectors in PostgreSQL.
- Server limits. A request deadline (`api.request_timeout_s`, 300 s by default; 504
  `request_timeout`), a limit on requests in progress per key or client address
  (`api.max_concurrent_requests_per_key`, per key `max_concurrent_requests`; 429
  `too_many_requests`), and a bounded ingestion queue (`api.ingestion_workers`,
  `ingestion_queue_size`, `ingestion_queue_bytes`; 503 `ingestion_queue_full`) that `?wait=true`
  uploads also go through. Per key: `rate_limit_per_minute` overrides the server-wide rate, and
  `queries_per_day` and `upload_bytes_per_day` are daily quotas counted in the metadata store
  (429 `quota_exceeded`; migration 5 adds the `api_usage` table). `GET /api/v1/usage` and the
  SDK's `usage()` return the caller's limits and today's usage. Every 429 and 503 from these
  limits carries `Retry-After`.
- A TypeScript client for the REST API in `sdk/typescript` (package `rag-engine-client`): ESM,
  no runtime dependencies (the platform's `fetch`), for browsers, Node 20.3+, Deno and Bun. It
  covers every endpoint, streams answers as typed events, retries reads (honouring
  `Retry-After`) and never repeats writes. A server test fails when an API path has no client
  method. Not on npm yet; see `docs/guides/typescript-sdk.md`.

### Changed

- The Python SDK honours `Retry-After` on 503 as well as on 429.
- Uploads no longer start one ingestion task each: they wait in the bounded queue, which runs one
  job at a time by default (`api.ingestion_workers`).

### Fixed

- The Qdrant store raised an error when counting or deleting points of a collection that does not
  exist; it now returns 0 and does nothing, as the in-memory store does.
- CORS now allows `PATCH` and `PUT`, so browser clients on another origin can edit metadata
  and access groups, and exposes `X-Request-ID` and `Retry-After` to scripts.
- Format detection no longer rejects plain text that starts with `MZ`, `GIF8` or `Rar!` as a
  binary file. A Windows executable is now recognised only by a real PE header (the `e_lfanew`
  offset at 0x3C points at the `PE` signature), GIF only by `GIF87a`/`GIF89a`, and RAR only by
  `Rar!\x1a\x07`. A MIRACL Swahili passage (doc 47926#0) starting with "MZ" was dropped
  this way.

## [0.4.0] - 2026-12-04

### Added

- Per-document access control. Documents have `access_groups` (empty: visible to every key of
  the collection, which is what existing documents get). An API key with `groups` sees only
  documents without groups or sharing one with it, and changes only documents whose groups are a
  subset of its own; collection and evaluation routes are refused to it. Retrieval applies the
  groups inside the dense and lexical retrievers, before ranking, and checks each returned
  chunk's document in the metadata store. New: `PUT /collections/{name}/documents/{id}/access`,
  the `access_groups` ingestion form field, `rag-engine ingest --access-group` and `--public`,
  `RAGEngine.set_access_groups`, `access_groups` on `retrieve`, `query`, `stream_query`,
  `list_documents` and `get_document`, and the SDK's `documents.set_access_groups` and
  `upload(access_groups=...)`. The web console shows a document's groups.
- `embedding.pooling` (with `dimension`, `normalize` and `onnx_file`): load a Hugging Face model
  that fastembed does not list from the ONNX export in its repository, such as
  `intfloat/multilingual-e5-small`.
- `benchmarks/suites/multilingual-v2.toml`: multilingual-e5-small against BM25 and
  potion-multilingual-128M on MIRACL Swahili and Yoruba. Hybrid retrieval with e5 beats BM25 on
  both (nDCG@10 0.610 and 0.633 against 0.422 and 0.505); the configuration guide recommends it
  for multilingual collections.
- Answer-quality benchmark: the `qasper-qa` dataset (Qasper test questions including the 79 that
  every annotator marked unanswerable, from the same pinned archive) and
  `benchmarks/configurations/answers/qasper-answers.toml`, which compares two local models on
  answer token F1, abstention and entailed citations. On 300 questions qwen2.5:7b contains the
  reference answer more often than qwen2.5:3b (0.480 against 0.403) and nearly always cites its
  sources (the 3B model left the markers out of 65% of its answers); both decline only about half
  of the unanswerable questions.
- `unanswerable_queries` in benchmark configurations: `max_queries` samples answerable and
  unanswerable questions separately. Datasets without unanswerable questions sample as before.
- Queries may name their document in `metadata.document`; the document scope restricts queries
  without judged documents to it.
- Per-question answer scores (`token_f1`, `exact_match`, `contains_answer`, `false_abstention`,
  `correct_abstention`) in `rag-engine benchmark compare`, for paired tests between models.
- `generation.think` (Ollama): turn a thinking model's reasoning on or off.

### Changed

- Metadata store schema version 4 (SQLite and PostgreSQL) adds `documents.access_groups`; it is
  applied on open. Vector payloads of documents with groups gain an `access` list.
- `VectorStore.search` and `Retriever.retrieve` take an `access_groups` argument; custom
  implementations must accept it and return only points whose `access` list is missing, empty or
  shares a group with it.

## [0.3.0] - 2026-12-04

### Added

- Reproducible benchmark suite (`benchmarks/suites/retrieval-v1.toml`): BEIR SciFact, NFCorpus,
  ArguAna and SCIDOCS, and MIRACL Swahili and Yoruba (full corpora, dev split), run with
  `rag-engine benchmark suite run`. A preflight checks every dataset before indexing; the suite
  report adds the primary metric per dataset and variant, a macro average, and each variant
  against the baseline with a paired bootstrap interval and a paired randomization p-value
  (Holm-adjusted).
- Dataset catalog with pinned downloads (SHA-256, size) and converted-dataset fingerprints;
  `rag-engine benchmark datasets list|fetch|verify` downloads, verifies and converts datasets
  (MIRACL into the BEIR layout) and records their provenance in `dataset.json`.
- `rag-engine benchmark compare` compares two reports, or two variants of one, query by query.
- First suite report: `benchmarks/reports/20261203T183644Z_retrieval-v1` (results in the README).
- Passage-level evidence metrics for long documents: `evidence_recall@B` and `evidence_hit@B`
  within a token budget (`evidence_budgets`), located with the engine's own parser; `scopes`
  evaluates each variant within the query's document and across the corpus without re-indexing.
  Datasets may carry per-annotator `evidence` on queries and `"format"` on documents.
- `retrieval.mode = "auto"`: each query goes to sparse, dense or hybrid retrieval by a rule on its
  form (short identifier lookups to sparse, long queries to dense, the rest to hybrid); the trace
  records a `routing` stage, and the CLI, API, SDK and web console accept the mode.
- `retrieval.adaptive_depth`: return fewer than `top_k` hits when relevance (reranker score, dense
  similarity or BM25 score, min-max normalized) drops below `ratio` of the best hit; traced as an
  `adaptive_depth` stage. Off by default.
- `scripts/routing_analysis.py` evaluates `auto` routing exactly on a suite report; the benchmark
  key `evidence_returned` scores the hits a variant returns (count, tokens, evidence). Depth
  report: `benchmarks/reports/20261204T004310Z_qasper-depth`.
- `context.compression = "extractive"`: fill the budget with the query-relevant sentences of the
  candidates instead of whole chunks, scored with BM25 over the candidate sentences
  (`compression_scorer = "lexical"`) or the embedding model (`"dense"`) and mixed with the chunk's
  retrieval rank (`compression_rank_weight`). Off by default. Context items carry `spans`, the
  character ranges of the chunk they contain, also in the API's context event.
- Benchmark key `context_budgets`: evidence recall and hit of the assembled context, and its
  tokens and chunks, at each budget. Context report:
  `benchmarks/reports/20261204T014009Z_qasper-context`.
- Entailment citation checking (`grounding.entailment = "onnx"`): a local NLI cross-encoder
  (default `cross-encoder/nli-deberta-v3-xsmall`, ONNX Runtime, no PyTorch; needs the `fastembed`
  extra) scores each citation's `entailment`, `contradiction` and `entailed`, over windows of two
  sentences by default; `grounding.enforce` marks answers with no entailed citation
  `unsupported`. Evaluation runs report `entailed_citation_rate`; the web console shows a
  citation's entailment. `scripts/entailment_benchmark.py` measures the checks on SciFact claims;
  report: `benchmarks/reports/20261204T030301Z_entailment-scifact` (default threshold 0.09, chosen on the train
  split).
- Qasper in the dataset catalog (Markdown papers with evidence paragraphs) and the chunking suite
  `benchmarks/suites/chunking-v1.toml`: nine chunkings x three retrieval modes x two scopes. First
  report: `benchmarks/reports/20261203T214130Z_chunking-v1` (structure-aware chunks find the most evidence).
- Benchmark configs can `extends` a parent config and set `ignore_identical_ids` (needed for
  ArguAna). Manifests record the git commit and dirty state, and whether the dataset matches its
  catalog entry.
- PostgreSQL metadata store (`[metadata_store] provider = "postgres"`, extra `postgres`) for
  deployments where several processes or hosts share collections: the same tables, lexical index
  and evaluation storage as SQLite, the connection string read from an environment variable,
  schema migrations under an advisory lock, writers serialized across processes, and
  `rag-engine doctor` reporting the store in use. The store contract tests run against both
  stores (`RAG_ENGINE_TEST_POSTGRES_DSN`), and CI runs the whole suite on PostgreSQL.

### Changed

- `context.max_chunks_per_document` no longer applies when every hit comes from the same document:
  on Qasper the cap of 3 cut the evidence in a 2,048-token context from 0.89 to 0.59.
- Benchmark queries longer than the engine's query limit (4,000 characters) are truncated instead
  of failing the run; the manifest and summary record how many were (6 of ArguAna's 1,406).
- Benchmark `results.json` keeps aggregate metrics to six decimals (was four), so summary tables
  printing three are not rounded twice (0.41753 was stored as 0.4175 and printed as 0.417).
  Committed reports keep their values; the README and experiment log quote nDCG@10 computed from
  their per-query output.

## [0.2.0] - 2026-12-03

### Added

- Web console foundation served at `/ui/` (setting `api.ui_enabled`): a React application in
  `web/` with navigation, collection selection, theme switching and an API key prompt, packaged
  into the wheel and the Docker image. The screens follow in a later change.
- Web console screens for collections (list, create, delete), a collection's documents
  (paginated), one document with its chunks and their provenance, ingestion (upload, live job
  progress, per-file results, stalled-job warning) and the system (models, readiness, request
  metrics), plus a banner while the server is unreachable. Playwright end-to-end tests run in CI.
- Web console playground: retrieval and answer queries with mode, result count, reranking,
  candidate count, context budget, temperature and metadata filters; streamed answers whose `[n]`
  markers select the cited passage, highlighted inside its chunk with a position gutter; the
  retrieval trace (stages, warnings, context use and dropped candidates); Stop; partial answers kept
  when a stream breaks; a retrieval fallback when no generation model is configured; the last 20
  queries; and keyboard shortcuts (Ctrl+Enter, `/`, `[` and `]`).
- Live evaluation API: evaluation sets stored per collection (JSONL or CSV, questions with
  documents judged by source key, optional reference answers and unanswerable questions), runs
  against the live collection as background jobs with retrieval metrics and optional answer
  metrics, an environment snapshot per run, per-question results, Cancel, recovery of runs
  interrupted by a restart, and comparison of two runs question by question.
- Web console evaluation screens: upload sets (with missing documents and line-numbered problems),
  start runs with retrieval and answer options, follow progress, cancel or run again, read metrics
  by cut-off, latency, answer metrics, the snapshot and per-question results (weakest first, failed
  questions, ranked documents, answers and citations), open a question in the Playground with the
  run's parameters, and compare two runs (metric changes stated with a sign and a word, snapshot and
  parameter changes, regressed, improved, unchanged and failed questions).
- Python client `rag_engine.client`: `Client` and `AsyncClient` for every API endpoint, with
  streamed answers as `QueryEvent`s, uploads from paths or bytes, waiting for ingestion jobs and
  evaluation runs, iteration over every page, typed errors with request IDs, and retries of
  reads on connection errors, 429 and 502–504. Results use the engine's own models.
- Document management: set and remove metadata keys on one document or up to 500 at once
  without re-indexing (filters see the change at once), delete up to 500 documents in one
  request, and search the document list by title or source key. Available in the engine
  (`update_document_metadata`, `update_documents_metadata`, `delete_documents`,
  `list_documents(query=)`), the API (`PATCH .../documents/{id}`, `PATCH .../documents`,
  `POST .../documents/delete`, `?q=`), the CLI (`documents tag`, `documents delete ID...`,
  `documents list --query`), the Python client and the web console (a search box, row selection
  with bulk metadata edits and deletes, and a metadata editor on the document page).
- Generation providers `vllm` and `llamacpp` (local OpenAI-compatible servers with their default
  URLs, optional keys, streamed token usage for vLLM, and health checks that name the served
  models or report a model still loading) and `gemini` (the Gemini API with system instructions,
  JSON output, streaming, token usage and safety blocks reported as errors).
- `sentence_transformers` embedding and reranking providers for PyTorch-only models such as
  BGE-M3 (optional extra `sentence-transformers`, settings `device` and `trust_remote_code`).
- Opt-in OpenTelemetry export (`[telemetry]`, extra `otel`, included in `all`): spans for API
  requests (continuing `traceparent`), ingestion, retrieval and each retrieval stage, queries and
  generation (GenAI conventions with token usage), and metrics for request, retrieval and
  generation duration, token usage and ingested documents and chunks, over OTLP/HTTP or into the
  host application's providers. No document text, queries or answers are recorded; a remote
  endpoint needs `telemetry.allow_remote`. `rag-engine doctor` reports the telemetry setup.

### Changed

- The `VectorStore` protocol has a new method, `set_payload`, which third-party vector stores
  must implement.

- The evaluation set list fetches each set's latest run in one query, and results in set order are
  paged in SQL instead of being loaded in full for every page.
- Benchmark per-query answer records also carry `answerable`, token counts and generation
  latency; answer scoring is shared with live evaluation. Aggregate results are unchanged.
- Ingestion, streaming queries, document reads and deletes, and the embedding compatibility
  check confirm that a collection exists without counting its documents and chunks. At 99,000
  chunks a lookup took 4.05 ms with counts and 0.006 ms without.
- Evaluation responses are described by typed models in the OpenAPI schema (runs, aggregates,
  per-question results, comparisons); the JSON is unchanged. `QueryEvent` moved to
  `rag_engine.core.models` (still importable from `rag_engine` and `rag_engine.engine`).
- The minimum pydantic version is 2.12.
- The BM25 index snapshot is read one row per term straight into NumPy arrays. At 10.2M postings
  the first query after start-up builds the index in 13.1 s instead of 17.6 s, and the process
  peaks at 518 MB instead of 3.7 GB. `LexicalSnapshot` is now columnar.
- Evaluation runs started through the API run on threads the evaluator owns. Stopping the server
  ends a running evaluation after its current question (status `interrupted`, results kept)
  instead of waiting for the whole run; new runs are refused while shutting down.
- Tests ignore `RAG_ENGINE_*` variables set in the calling environment.

## [0.1.0] - 2026-12-01

### Added

- Document ingestion for PDF, DOCX, Markdown, HTML, plain text, CSV, JSON and JSON Lines with
  content-based format detection, normalization, fingerprinting, deduplication, versioning and
  safety limits (size, pages, characters, rows, nesting, zip bombs).
- Fixed, recursive, sentence, paragraph and structure-aware chunking with character offsets, page
  ranges, heading paths and stable chunk IDs.
- SQLite metadata store with a BM25 inverted index; embedded or server Qdrant and an in-memory
  vector store.
- Dense, sparse and hybrid retrieval with Reciprocal Rank Fusion or score fusion, metadata
  filters, optional cross-encoder reranking with fallback, and per-stage retrieval traces.
- Context assembly with token budgets, deduplication and per-document caps; delimited prompts;
  citation validation with lexical support scores; abstention.
- Generation adapters for Ollama, OpenAI, Anthropic and OpenAI-compatible servers with streaming,
  retries and normalized errors; remote providers require explicit opt-in.
- Python API, CLI (`init`, `doctor`, `config`, `collections`, `documents`, `ingest`, `retrieve`,
  `query`, `serve`, `benchmark`) and versioned REST API with API keys, collection scopes, request
  IDs, rate limiting and SSE streaming.
- Benchmark runner with BEIR-format datasets, retrieval and answer metrics, latency and memory
  measurements, and self-describing reports; bundled smoke corpus.
- Dockerfile, Docker Compose configuration, CI and security workflows.

### Changed

- Parsers run in a worker process with a time limit, a memory limit, crash containment and no
  access to credentials in the environment (`ingestion.isolation`, `parse_timeout_s`,
  `parse_memory_mb`, `worker_max_documents`; ADR 0004). `isolation = "none"` restores
  in-process parsing.
- `import rag_engine` loads the engine lazily; importing a submodule no longer imports
  everything.
- Docker Compose disables Qdrant's anonymous usage telemetry, and CI starts the stack and runs
  `scripts/compose_smoke.sh` (ingestion, retrieval, consistency check) against it.
- `generation.local_hosts` lists host names that run on this machine besides loopback, such as a
  Compose service. Generation providers at those hosts do not need `allow_remote`.
- BM25 queries use an in-memory index per collection instead of aggregating postings in SQL on
  every query: 3-5 ms instead of about 3 s at 99k chunks. The engine's own writes update the index
  in place (6 ms p50 for the first query after a write at 99k chunks, instead of a 17 s rebuild);
  writes by other processes are detected through a per-collection revision (schema v2).

### Fixed

- The Docker image did not create `/models`, so the `rag-models` volume was owned by root and the
  embedding model could not be downloaded; every ingestion failed. The documented Ollama profile
  could not work either, because the `ollama` service name counted as a remote host.
- Ingestion slowed down as a collection grew (112 ms per document at 67k documents): a chunk
  lookup by document used the per-collection index and scanned every chunk. It now stays at about
  18 ms per document.
- Results with equal BM25 scores could come back in a different order when the query terms were
  permuted, because scores were summed in query order. Terms are now summed in sorted order and
  ties are broken by chunk ID as documented.
