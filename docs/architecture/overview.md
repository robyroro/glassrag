# Architecture overview

rag-engine is one Python distribution (`src/rag_engine`) with subpackages that have a single
responsibility each. The engine depends only on the protocols in `core/protocols.py`; adapters for
models and storage are chosen in `factory.py` and can be replaced by passing instances to
`RAGEngine` directly.

```
rag_engine/
├── core/            data models, protocols, errors, deterministic IDs, token counters
├── config.py        typed settings (TOML + environment)
├── ingestion/       format detection, safe parsers, parser sandbox, normalization → ParsedDocument
├── chunking/        strategies returning character spans; chunk construction with provenance
├── embeddings/      FastEmbed (ONNX) and a hashing baseline
├── storage/         SQLite metadata + inverted index; Qdrant and in-memory vector stores
├── retrieval/       lexical tokenizer, BM25, dense retriever, fusion, query processing, pipeline,
│                    multi-step rounds, entity graph expansion
├── reranking/       cross-encoder reranker (FastEmbed)
├── context/         context assembly under a token budget
├── grounding/       prompt construction, citation extraction/validation, lexical support
├── generation/      HTTP plumbing and provider adapters (Ollama, OpenAI, Anthropic, compatible)
├── evaluation/      metrics, BEIR loader, benchmark runner
├── observability/   logging with redaction, request metrics
├── engine.py        the RAGEngine facade
├── factory.py       settings → components
├── api/             FastAPI application (optional extra)
└── cli/             Typer CLI and doctor checks
```

## Data flow

### Ingestion

1. **Detection** (`ingestion/detect.py`) uses magic bytes first and extensions second. A file
   whose content contradicts its extension is rejected.
2. **Parsing** (`ingestion/parsers.py`) produces *blocks* (heading, paragraph, code, table row,
   record) with page numbers where the format has them. Limits are enforced before expensive
   work: file size, pages, extracted characters, CSV rows, JSON depth, ZIP entry count, total
   uncompressed size and compression ratio. By default parsing runs in a worker process with
   time and memory limits (`ingestion/sandbox.py`, [ADR 0004](../adr/0004-parser-sandbox.md)).
3. **Normalization** (`ingestion/normalize.py`) applies NFC, removes control characters, collapses
   whitespace (except in code) and joins blocks into one text with *segments* recording the
   character range, kind, page and heading path of each block.
4. **Chunking** (`chunking/strategies.py`) returns character spans over that text. Because chunks
   are spans, provenance is exact: each chunk knows its character range, page range, heading path
   and (for CSV/JSON) row or record labels.
5. **Indexing** (`engine.py`): chunk text — optionally prefixed with title and heading path
   ("contextual headers") — is embedded and tokenized for BM25. Vectors are written first, then
   the document, chunks and postings are replaced in a single SQLite transaction, then vectors of
   the previous version are deleted.

Documents are identified by `(collection, source_key)`; their ID is stable across versions.
Re-ingesting identical bytes is a no-op (`unchanged`); identical bytes under another source key are
reported as `duplicate`. Chunk IDs are UUIDv5 of document ID, version, ordinal and text hash.

### Consistency model

SQLite is the source of truth. If a crash happens between the vector write and the SQLite commit,
the new vectors are orphans; the retrieval pipeline drops any candidate without a chunk row and
reports it in the trace warnings. `rag-engine collections verify` compares counts. The failure
mode is therefore extra storage, never stale or deleted content in results.

### Retrieval

```
query ─▶ QueryProcessor ─▶ ┬─ BM25Retriever (in-memory index) ─┬─▶ fusion ─▶ reranker ─▶ hydrate
                           └─ DenseRetriever (vector store)    ─┘
```

- BM25 scores come from an in-memory index per collection, built from the SQLite postings and
  kept current: the engine's own writes are applied as deltas, and a write by another process
  (detected through the collection revision) triggers a rebuild on the next query. See the
  update in [ADR 0002](../adr/0002-sqlite-source-of-truth-and-own-bm25.md).

- Dense and sparse run concurrently in hybrid mode. If the dense leg fails (for example the
  embedding model cannot load), hybrid retrieval continues with sparse results and records a
  warning; dense-only mode raises the error.
- Fusion is weighted Reciprocal Rank Fusion by default, or min-max normalized score fusion.
  Ties are broken by fused score, best individual rank, then chunk ID, so results are
  deterministic.
- The reranker scores the top `depth` candidates (at least `top_k`). Any reranker error keeps the
  first-stage order and is reported in the trace.
- Each stage records latency, its candidates and the semantics of its scores (`score_kind`:
  `bm25`, `cosine_similarity`, `rrf`, `cross_encoder_logit`, ...). Scores are only comparable
  within one stage and one query.

### Context assembly and generation

`ContextAssembler` walks hits in rank order and drops candidates for an explicit reason:
`below_min_score`, `duplicate` (token-set Jaccard against selected items), `document_cap`, or
`budget`. The last item that does not fit may be truncated at a sentence boundary. Items get
markers `[1]..[n]`.

The prompt places each item in a `<source id="n" ...>` block; delimiter look-alikes in document
text and in the question are neutralized. The model is told that sources are untrusted data and
how to abstain. After generation, `check_grounding`:

- detects abstention (`INSUFFICIENT_EVIDENCE`, or a reply made only of citation markers);
- turns markers that refer to provided sources into `Citation` objects with location and a
  query-relevant excerpt; other markers are returned as `invalid_citation_markers`;
- computes `lexical_support` for each citation (see the limitations in the README);
- sets status `answered` (at least one valid citation), `unsupported` (no valid citation) or
  `abstained`.

If retrieval yields no context, the engine abstains without calling the model.

## Interfaces

- **Python**: `RAGEngine` (collections, ingestion, documents, `retrieve`, `query`,
  `stream_query`, `verify_collection`, `reconfigure`).
- **CLI**: `rag_engine.cli.main` (Typer).
- **REST**: `rag_engine.api.app.create_app(settings, engine=None)`; see `docs/api/rest.md`.

## Concurrency

`SQLiteStore` serializes access with a lock over one connection in WAL mode; the embedded Qdrant
adapter serializes its calls. This is adequate for a single local process. Multiple API workers
or simultaneous CLI and API use require a Qdrant server; PostgreSQL metadata storage is planned for
multi-process deployments.
