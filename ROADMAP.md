# Roadmap

Items below are **plans**, not features. The README lists what is implemented.

## v0.1.0 — Foundation (in progress)

Done in the current development version:

- [x] Core contracts, configuration, deterministic IDs
- [x] Ingestion for PDF, DOCX, Markdown, HTML, text, CSV, JSON/JSONL with safety limits
- [x] Five chunking strategies with exact provenance
- [x] Local embeddings (FastEmbed), embedded or server Qdrant, SQLite metadata
- [x] BM25, dense and hybrid retrieval with RRF; reranking with fallback; retrieval traces
- [x] Context assembly, grounded prompting, citation validation, abstention
- [x] Ollama, OpenAI, Anthropic and OpenAI-compatible providers with streaming
- [x] CLI, REST API, initial test suite, benchmark runner, Dockerfile and compose file

Remaining before tagging 0.1.0:

- [ ] Run the Docker Compose deployment end to end and fix what it reveals
- [ ] Run CI on a hosted repository (Linux and Windows)
- [x] Evaluate on at least one public BEIR dataset and publish the report (SciFact)
- [x] Make BM25 fast at 10k+ chunks (in-memory index updated incrementally; ADR 0002 update)
- [ ] Parser sandboxing (subprocess with time and memory limits)

## v0.2.0 — Developer experience

- Web interface (overview, collections, documents, upload and ingestion progress, query
  playground, retrieval inspector, citation viewer, model configuration, benchmark results,
  diagnostics, settings) built on the existing API
- Python SDK for the REST API
- sentence-transformers provider (enables BGE-M3 and other PyTorch-only models)
- vLLM, llama.cpp and Gemini generation adapters
- Improved document management (bulk operations, metadata updates without re-ingestion)
- OpenTelemetry traces and metrics export (opt-in)
- Evaluation endpoint and dashboard

## v0.3.0 — Research infrastructure

- Reproducible benchmark suite over several public datasets, including multilingual (e.g. MIRACL)
- Chunking experiments on long structured documents
- Query routing and adaptive retrieval depth
- Context allocation experiments (budgeting, compression)
- Entailment-based citation checking to complement lexical support
- PostgreSQL metadata store for multi-process deployments

## Later

Graph-based retrieval, multimodal ingestion, agentic retrieval, distributed indexing, additional
vector stores, a JavaScript SDK, external data connectors and fine-grained access control.
