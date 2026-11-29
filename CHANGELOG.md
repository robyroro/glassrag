# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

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
