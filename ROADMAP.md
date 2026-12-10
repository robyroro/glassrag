# Roadmap

Items below are **plans**, not features. The README lists what is implemented.

## v0.1.0 — Foundation (released 2026-12-01)

Done:

- [x] Core contracts, configuration, deterministic IDs
- [x] Ingestion for PDF, DOCX, Markdown, HTML, text, CSV, JSON/JSONL with safety limits
- [x] Five chunking strategies with exact provenance
- [x] Local embeddings (FastEmbed), embedded or server Qdrant, SQLite metadata
- [x] BM25, dense and hybrid retrieval with RRF; reranking with fallback; retrieval traces
- [x] Context assembly, grounded prompting, citation validation, abstention
- [x] Ollama, OpenAI, Anthropic and OpenAI-compatible providers with streaming
- [x] CLI, REST API, initial test suite, benchmark runner, Dockerfile and compose file

Release checklist:

- [x] Run the Docker Compose deployment end to end and fix what it reveals
- [x] Run CI on a hosted repository (Linux and Windows)
- [x] Evaluate on at least one public BEIR dataset and publish the report (SciFact)
- [x] Make BM25 fast at 10k+ chunks (in-memory index updated incrementally; ADR 0002 update)
- [x] Parser sandboxing (subprocess with time and memory limits; ADR 0004)

## v0.2.0 — Developer experience (released 2026-12-03)

- [x] Web interface (overview, collections, documents, upload and ingestion progress, query
  playground, retrieval inspector, citation viewer, model configuration, diagnostics)
- [x] Python SDK for the REST API (`glassrag.client`)
- [x] sentence-transformers provider (enables BGE-M3 and other PyTorch-only models)
- [x] vLLM, llama.cpp and Gemini generation adapters
- [x] Improved document management (bulk operations, metadata updates without re-ingestion)
- [x] OpenTelemetry traces and metrics export (opt-in)
- [x] Evaluation endpoint and dashboard

## v0.3.0 — Research infrastructure (released 2026-12-04)

- [x] Reproducible benchmark suite over several public datasets, including multilingual (e.g.
  MIRACL)
- [x] Chunking experiments on long structured documents
- [x] Query routing and adaptive retrieval depth
- [x] Context allocation experiments (budgeting, compression)
- [x] Entailment-based citation checking to complement lexical support
- [x] PostgreSQL metadata store for multi-process deployments

## v0.4.0 — Answer quality and access control (released 2026-12-04)

- [x] Answer-quality benchmark on public data (Qasper): answer F1, abstention on unanswerable
  questions and citation entailment, with two local generation models
- [x] Stronger multilingual retrieval: a transformer encoder (multilingual-e5-small) for MIRACL,
  where the static model lost to BM25
- [x] Per-document access control: documents carry access groups and API keys see only the
  documents of their groups, in every retrieval mode and listing

## v0.5.0 — Shared deployments and clients (released 2026-12-04)

- [x] Vectors in PostgreSQL (pgvector), so that a shared deployment needs one database
- [x] Server limits: request timeouts, a bounded ingestion queue and per-key quotas
- [x] JavaScript/TypeScript SDK for the REST API

## v0.6.0 — Harder questions (released 2026-12-05)

- [x] Multi-step (agentic) retrieval: the generation model writes follow-up search queries,
  measured on a public multi-hop benchmark (HotpotQA)
- [x] Abstention on unanswerable questions: an opt-in answerability check before answering,
  tuned on the Qasper dev split and measured on the test questions

## v0.7.0 — Multi-hop retrieval (released 2026-12-06)

- [x] Multi-step retrieval on questions that need more than two hops (MuSiQue): more rounds
  measured against the default; the defaults stay
- [x] Graph-based retrieval: opt-in expansion over a rule-based entity graph, measured on
  MuSiQue and HotpotQA (and on single-hop sets, where it costs, so it stays off by default)

## v0.8.0 — Graph expansion placement and updates (released 2026-12-07)

- [x] Graph expansion placement that keeps the first hits: one linked chunk at rank 6 keeps two
  thirds of the multi-hop gain with no measurable cost on single-hop sets
- [x] Graph updates that do not block the first query after a write: the engine's writes
  update the graph in place, and writes by another process rebuild it in the background
- [x] Graph expansion on by default, measured at `top_k` 5: it helps multi-hop questions but
  costs on NFCorpus (nDCG@5 −0.67 points, p = 0.019), so it stays off by default

## v0.9.0 — Graph expansion on by default (released 2026-12-09)

- [x] An about-link gate (`min_about_link`) and protection of the pages the question names
  (`protect_named`): complete@5 +4.8 points on MuSiQue and +12.4 on HotpotQA with no question
  type lower and SciFact and NFCorpus unchanged, so graph expansion is on by default

## v0.10.0 — glassrag on PyPI (released 2026-12-10)

- [x] Confirm graph expansion on by default on a fresh sample of multi-hop questions (1,000
  unused HotpotQA questions: complete@5 +12.1 points, no question type lower)
- [x] Rename the project to glassrag and publish it on PyPI (`pip install glassrag`)

## Later

Multimodal ingestion, distributed indexing, additional vector stores, external data connectors
and access control finer than per-document groups.
