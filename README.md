<div align="center">

# glassrag

**Retrieval you can see through.**

A local-first retrieval and RAG engine for your own documents. It explains every retrieval
decision, checks every citation and measures every change.

[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](https://github.com/robyroro/glassrag/blob/main/LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-3776ab.svg)](https://github.com/robyroro/glassrag/blob/main/pyproject.toml)
[![Status: pre-alpha](https://img.shields.io/badge/status-pre--alpha%200.10.0-orange.svg)](#known-limitations)
[![Runs on CPU](https://img.shields.io/badge/runs%20on-CPU%2C%20no%20API%20keys-2ea44f.svg)](#requirements)

[Quick start](#quick-start) · [Features](#features) · [Results](#results) ·
[Documentation](https://github.com/robyroro/glassrag/blob/main/docs/guides/configuration.md) · [Roadmap](https://github.com/robyroro/glassrag/blob/main/ROADMAP.md)

</div>

> **Status: pre-alpha (0.10.0).** The core pipeline works end to end and is tested, but the
> public API may still change and it has not been run in production. The project was called
> `rag-engine` until 0.9.0. See [Known limitations](#known-limitations).

## Why glassrag

Most retrieval-augmented generation stacks are easy to start and hard to trust. It is unclear why
a passage was retrieved, whether a citation actually exists, what a change did to quality, or
where document text is being sent. glassrag is built around those questions:

- 🔍 **Inspectable retrieval.** Every query returns a trace with the candidates and latency of
  each stage: query processing, BM25, dense search, fusion, reranking and graph expansion.
- ✅ **Validated citations.** Answers can only cite sources that were actually placed in the
  model's context; anything else is reported as an invalid citation. The engine abstains when no
  evidence is retrieved, and a local entailment model can check that a source supports the claim.
- 📏 **Measurable changes.** A benchmark runner writes machine-readable reports with the exact
  configuration, software versions, model revisions and dataset fingerprint, and compares runs
  query by query with p-values. Defaults change only when a rule fixed before the run says so.
- 💻 **Local first.** Embeddings, reranking and vector search run on the CPU, and generation can use
  Ollama. Cloud providers are opt-in and must be explicitly allowed to receive document text.

It is not a framework for agents or chains. The core (ingestion, chunking, retrieval, ranking,
context assembly, evaluation) is implemented in this repository; external libraries are used
only for well-defined jobs such as PDF parsing, ONNX inference and vector storage.

## Results

Measured on one CPU-only desktop; every number links to a full report in the
[detailed results](https://github.com/robyroro/glassrag/blob/main/docs/research/results.md).

| What | Result |
|---|---|
| Hybrid retrieval on four English BEIR sets | Beats BM25 on all four (nDCG@10, Holm-adjusted p < 0.05) |
| Multilingual retrieval with multilingual-e5-small | +0.19 and +0.13 nDCG@10 over BM25 on MIRACL Swahili and Yoruba |
| Graph expansion for multi-hop questions (on by default, no model) | Every supporting paragraph in the top 5 for 75% of 1,000 unseen HotpotQA questions, up from 63% (p < 0.001), at 5 ms per query |
| Structure-aware chunking on long papers (Qasper) | +0.035 evidence recall over the default with dense retrieval |
| Local entailment check for citations | AUROC 0.839 against 0.753 for lexical support (SciFact) |
| BM25 at 99k chunks | 4.9 ms p50 per query, identical to BM25 computed in SQL |

The [preprint on Zenodo (v3.0)](https://doi.org/10.5281/zenodo.25863948) covers retrieval on HotpotQA and
2WikiMultihopQA, plus answer accuracy and citation selection on HotpotQA. The
[dataset on Hugging Face](https://huggingface.co/datasets/robertvindgardos/glassrag-hotpotqa-results)
includes the rankings, generated answers and citations for all 1,000 HotpotQA questions.

No claims are made about quality relative to other systems; see
[Known limitations](#known-limitations).

## Quick start

Install from PyPI into a virtual environment (Python 3.12 or newer):

```bash
pip install "glassrag[all]"   # local embeddings, embedded Qdrant, REST API and web console
glassrag init                 # writes glassrag.toml with local defaults
glassrag ingest path/to/your/docs --collection demo
glassrag retrieve "your question" --collection demo --trace
```

Or from a clone of this repository, with the sample documents:

```bash
uv sync                    # creates .venv with all extras and dev tools
uv run glassrag init       # writes glassrag.toml with local defaults
uv run glassrag ingest examples/sample-docs --collection demo
uv run glassrag retrieve "Which status code means the client sent too many requests?" --collection demo --trace
```

The first `ingest` downloads `BAAI/bge-small-en-v1.5` (about 70 MB, served by FastEmbed as a
quantized ONNX export) into `.glassrag/models`. Everything else stays in `.glassrag/`.

To generate answers locally with Ollama:

```bash
ollama pull qwen2.5:3b
export GLASSRAG_GENERATION__PROVIDER=ollama GLASSRAG_GENERATION__MODEL=qwen2.5:3b
uv run glassrag query "Which port does PostgreSQL use by default?" --collection demo
```

On Windows PowerShell use `$env:GLASSRAG_GENERATION__PROVIDER="ollama"` and so on, or set the
values in the `[generation]` section of `glassrag.toml`.

`uv run glassrag doctor` checks the configuration, storage, cached models and the generation
provider (drop the `uv run` prefix when glassrag was installed with pip).

## Features

| Area | Implemented |
|---|---|
| Ingestion | PDF, DOCX, Markdown, HTML, plain text, CSV, JSON, JSON Lines; content-based format detection; size, page, character, nesting and zip-bomb limits; SHA-256 fingerprints, deduplication, versioned re-ingestion, deletion |
| Chunking | Fixed token windows, recursive, sentence, paragraph and structure-aware strategies; overlap; deterministic chunk IDs; heading paths, page ranges and character offsets for every chunk |
| Retrieval | Dense (FastEmbed ONNX models, or PyTorch models such as BGE-M3 through sentence-transformers), sparse (BM25 over an SQLite inverted index, identifier-aware tokenization, CJK bigrams), hybrid with Reciprocal Rank Fusion or score fusion, metadata filters, optional cross-encoder reranking with fallback, opt-in multi-step retrieval (the generation model writes follow-up search queries), graph expansion (on by default: chunks linked to the top hits by the names they share, no model), per-stage traces |
| Storage | SQLite for metadata and the lexical index, or PostgreSQL to share them between processes and hosts; Qdrant embedded (no server), Qdrant server or pgvector in the same PostgreSQL; in-memory store for tests |
| Generation | Ollama, vLLM, llama.cpp, OpenAI, Anthropic, Gemini and other OpenAI-compatible servers; streaming; retries; normalized errors |
| Grounding | Token-budgeted context assembly with deduplication and per-document caps; delimited, injection-resistant prompts; citation validation; optional entailment and answerability checks; abstention |
| Interfaces | Python API, CLI, web console, Python and TypeScript SDKs, versioned REST API with API keys, collection scopes, per-document access groups, request IDs, rate limits, request deadlines, per-key daily quotas, a bounded ingestion queue and SSE streaming |
| Observability | Structured logs, in-process request metrics, and opt-in OpenTelemetry traces and metrics over OTLP/HTTP (HTTP requests, ingestion, retrieval stages, generation with token usage; no document text) |
| Evaluation | Recall/Precision/MRR/nDCG/Hit@k, complete@k (all relevant documents retrieved), EM, token F1, answer containment, citation validity, abstention rates, latency percentiles, indexing throughput, memory; paired bootstrap intervals and randomization tests |

Planned work is listed in [ROADMAP.md](https://github.com/robyroro/glassrag/blob/main/ROADMAP.md). Nothing in the roadmap is implemented unless
it appears in the table above.

## How it works

```
            ┌──────────────┐   ┌──────────────┐   ┌──────────────────────┐
 files ───▶ │  ingestion   │──▶│   chunking   │──▶│ embeddings + lexical │
            │ detect/parse │   │ spans + prov.│   │    term frequencies  │
            └──────────────┘   └──────────────┘   └──────────┬───────────┘
                                                             ▼
                          ┌───────────────────┐   ┌─────────────────────┐
                          │ SQLite / Postgres │   │ Qdrant / pgvector / │
                          │ (metadata, chunks,│   │ in-memory (vectors) │
                          └─────────┬─────────┘   └──────────┬──────────┘
                                    ▼                        ▼
 query ─▶ normalize ─▶ ┌──── BM25 ────┐  ┌──── dense ────┐
                       └──────┬───────┘  └──────┬────────┘
                              └──▶ fusion (RRF) ◀┘ ─▶ rerank (optional) ─▶ graph expansion ─▶ hits + trace
                                                                                                  │
                         context assembly (budget, dedup, diversity) ◀────────────────────────────┘
                                         │
                            generation provider ─▶ citation validation ─▶ answer
```

SQLite is the source of truth; vectors whose chunk no longer exists are ignored at read time, so
an interrupted write can never surface deleted content. Details are in
[docs/architecture/overview.md](https://github.com/robyroro/glassrag/blob/main/docs/architecture/overview.md).

## Usage

### Python

```python
from glassrag import RAGEngine, load_settings

with RAGEngine.from_settings(load_settings()) as engine:
    engine.create_collection("handbook", exist_ok=True)
    report = engine.ingest_path("handbook", "docs/", metadata={"team": "platform"})
    print(f"{len(report.items)} files, {report.failed} failed")

    result = engine.retrieve("How are API keys rotated?", collection="handbook", top_k=5,
                             filters={"team": "platform"})
    for hit in result.hits:
        loc = hit.chunk.metadata.location
        print(hit.rank, hit.score_kind, round(hit.score, 4), hit.chunk.metadata.document_title,
              loc.page_start, " > ".join(loc.heading_path))
    for stage in result.trace.stages:
        print(stage.name, stage.latency_ms, len(stage.candidates))

    # Requires a configured generation provider.
    answer = engine.query("How are API keys rotated?", collection="handbook")
    print(answer.status, answer.text)
    for citation in answer.citations:
        print(citation.marker, citation.document_title, citation.excerpt)
```

Components are plain constructor arguments, so any of them can be replaced with your own
implementation of the protocols in `glassrag/core/protocols.py`. A runnable script is in
[examples/python_quickstart.py](https://github.com/robyroro/glassrag/blob/main/examples/python_quickstart.py).

### CLI

```text
glassrag init                         create glassrag.toml
glassrag doctor [--json]              diagnose configuration, storage, models, providers
glassrag config validate | show       validate or print the effective configuration
glassrag collections create|list|delete|verify
glassrag ingest PATH... -C NAME [--access-group G]  ingest files or directories (recursive)
glassrag documents list [-q TEXT] | tag ID... --set k=v --remove k | delete ID... -C NAME
glassrag retrieve QUERY -C NAME [--mode dense|sparse|hybrid|auto] [--filter k=v] [--trace] [--json]
glassrag query QUESTION -C NAME [--stream] [--json]
glassrag serve [--host 127.0.0.1 --port 8000]
glassrag benchmark run CONFIG.toml
glassrag benchmark datasets list|fetch|verify   public benchmark datasets, checksum-verified
glassrag benchmark suite run SUITE.toml         several benchmarks with a combined summary
glassrag benchmark compare BASE NEW             two reports query by query, with p-values
```

### REST API, web console and SDKs

`glassrag serve` starts the API on `127.0.0.1:8000` with OpenAPI docs at `/docs`. Endpoints live
under `/api/v1`:
- `health`, `models` and `metrics`;
- `collections` and `collections/{name}/documents`;
- `collections/{name}/eval-sets` and `collections/{name}/eval-runs` for evaluation;
- `ingestion`, `retrieval` and `query` (JSON or server-sent events).

Examples and the authentication model are in [docs/api/rest.md](https://github.com/robyroro/glassrag/blob/main/docs/api/rest.md). The server
refuses to listen on a non-loopback address unless API keys are configured or that is explicitly
overridden.

The **web console** at <http://127.0.0.1:8000/ui/> is served when it is built into the package;
release wheels and the Docker image include it. It does the following:
- manages collections and documents (search, metadata edits, bulk deletes) and uploads files;
- has a playground that streams answers, links each citation to the highlighted passage and shows
  the retrieval trace;
- stores question sets on a collection, runs them, shows metrics per question and compares runs.

It uses the same API keys as the REST API.

- **Python:** `glassrag.client` wraps the API with `Client` and `AsyncClient`, with the same
  result types as the in-process engine ([guide](https://github.com/robyroro/glassrag/blob/main/docs/guides/python-sdk.md)).
- **JavaScript and TypeScript:** `sdk/typescript` (`glassrag-client`) covers the same API with
  `fetch` and no dependencies, in browsers, Node, Deno and Bun
  ([guide](https://github.com/robyroro/glassrag/blob/main/docs/guides/typescript-sdk.md)).

## Configuration

Settings come from (highest priority first) `GLASSRAG_*` environment variables, a
`glassrag.toml` file, and defaults. Nested keys use `__`, for example
`GLASSRAG_RETRIEVAL__MODE=sparse`. Secrets are never read from the config file; providers name
an environment variable instead. See [docs/guides/configuration.md](https://github.com/robyroro/glassrag/blob/main/docs/guides/configuration.md).

## Deployment with Docker

```bash
docker compose up --build                    # API + Qdrant server on 127.0.0.1
docker compose --profile ollama up --build   # also run Ollama
```

The stack has been run end to end: ingestion, sparse, dense and hybrid retrieval with filters,
grounded answers with streaming, restart persistence and the CLI inside the container.
`scripts/compose_smoke.sh` checks it; it ran in GitHub Actions on every change up to 0.6.0.
Configuration for the Ollama profile, upgrades and backups is in
[docs/guides/deployment.md](https://github.com/robyroro/glassrag/blob/main/docs/guides/deployment.md).

## Evaluation

```bash
uv run glassrag benchmark run benchmarks/configurations/smoke-retrieval.toml
uv run glassrag benchmark datasets fetch       # seven public datasets, verified by SHA-256
uv run glassrag benchmark suite run benchmarks/suites/retrieval-v1.toml
```

Datasets use the BEIR layout. The suite's six datasets (four English BEIR sets and MIRACL Swahili
and Yoruba) are downloaded from their publishers, checked against pinned hashes and converted.
They are not redistributed here; check each dataset's license. Suite reports compare every
variant with BM25 query by query, with bootstrap intervals and Holm-adjusted p-values.
Methodology and metric definitions are in [docs/guides/evaluation.md](https://github.com/robyroro/glassrag/blob/main/docs/guides/evaluation.md).

The full results (retrieval suite, multilingual retrieval, chunking, routing, context
allocation, entailment, answer quality, multi-step retrieval, graph expansion and the
answerability check) are in [docs/research/results.md](https://github.com/robyroro/glassrag/blob/main/docs/research/results.md). The analysis
behind each run is in the [experiment log](https://github.com/robyroro/glassrag/blob/main/docs/research/experiment-log.md).

## Requirements

- Python 3.12 or newer. It is tested on 3.12 and 3.14 on Windows 11; up to 0.6.0 every change was
  also tested on Linux with 3.12-3.14 in GitHub Actions, which is now turned off.
- [uv](https://docs.astral.sh/uv/) for development; pip works for installation.
- About 70 MB of disk for the default embedding model, plus about 80 MB if the optional reranker
  is enabled, downloaded on first use from the Hugging Face Hub.
- Optional: [Ollama](https://ollama.com/) for local answer generation, and Docker for the compose
  setup.

No GPU is required. The numbers above were measured on a 6-core desktop CPU.

## Known limitations

- **Citation validity is not citation correctness.** By default the engine verifies only that a
  cited marker refers to a source that was in the context. The optional entailment check
  (`grounding.entailment = "onnx"`) estimates whether the source supports the sentence, but on
  SciFact it still misses about three in ten supported citations and lets about one in five
  contradicted ones through; a sentence that needs two sources together is not entailed by
  either. With small local models we observed correct retrieval followed by a wrong,
  validly-cited answer.
- **Graph expansion relies on titles and capitalization.** Its entities are document titles and
  capitalized phrases, so it links little in scripts without case or in collections whose titles
  are file names. The first graph query of a collection waits for the graph to be built (25 s
  for 68k chunks on the test machine) unless the server built it on start, and the graph takes
  about 3 KB of memory per chunk.
- **Evaluation coverage is limited.** Six public retrieval datasets (four English BEIR sets of
  short documents, MIRACL Swahili and Yoruba), passage-level retrieval on one long-document set
  (Qasper, English NLP papers), three multi-hop sets (HotpotQA, MuSiQue and 2WikiMultihopQA,
  Wikipedia paragraphs) and a toy corpus. Answer quality has been measured on Qasper, HotpotQA
  and MuSiQue with two small local models, using string-matching metrics only, and no claims are
  made about quality relative to other systems.
- **Small local models often answer unanswerable questions.** On Qasper, qwen2.5:3b and 7b
  declined about half of the questions the paper does not answer, and qwen2.5:3b left citation
  markers out of most answers. The opt-in answerability check raises this to three in four with
  qwen2.5:7b, at the cost of declining 6% more answerable questions; with qwen2.5:3b it declines
  most questions.
- **Indexing is slow on CPU**: about 10 chunks/s for SciFact abstracts with the default model on
  the test machine, almost entirely ONNX inference time.
- **Token counts are approximate by default.** The default counter counts words and punctuation,
  which undercounts subword tokens. A Hugging Face tokenizer can be configured
  (`chunking.token_counter = "hf:<name>"`).
- **The parser sandbox limits time, memory and crashes, not file or network access.** Parsers run
  in a worker process (see [ADR 0004](https://github.com/robyroro/glassrag/blob/main/docs/adr/0004-parser-sandbox.md)); macOS does not enforce
  its memory limit. Use a container for file system and network confinement.
- **No OCR.** Scanned PDFs without a text layer produce no text. Page numbers are physical page
  indexes, not printed page labels.
- **Embedded Qdrant is single-process.** Use a Qdrant server when the API and CLI must run at the
  same time. The in-memory vector store does not persist.
- **The first BM25 query after start-up rebuilds the in-memory index** from SQLite: 1.3 s at
  7.6k chunks and 13.1 s at 99k chunks (10.2M postings; the process peaks at about 520 MB). A
  write by another process triggers the same rebuild. Writes made through the engine do not.
- **The PostgreSQL store shares metadata, not work.** Ingestion jobs run on the process that
  accepted them, every process keeps its own in-memory BM25 index (rebuilt after another process
  writes), and vectors need a store every process can reach: a Qdrant server or pgvector. An
  existing SQLite store or vector store is not migrated; re-ingest the documents.

## Contributing and security

Contributions are welcome; start with [CONTRIBUTING.md](https://github.com/robyroro/glassrag/blob/main/CONTRIBUTING.md). Please report security
issues privately as described in [SECURITY.md](https://github.com/robyroro/glassrag/blob/main/SECURITY.md), not in public issues.

## Citing

If you use glassrag in research, please cite it with the metadata in
[CITATION.cff](https://github.com/robyroro/glassrag/blob/main/CITATION.cff); GitHub's "Cite this repository" button reads it.

## License

Apache License 2.0. See [LICENSE](https://github.com/robyroro/glassrag/blob/main/LICENSE) and [NOTICE](https://github.com/robyroro/glassrag/blob/main/NOTICE). Model weights downloaded at
runtime are subject to their own licenses (the defaults are MIT or Apache-2.0); see
[docs/guides/licensing.md](https://github.com/robyroro/glassrag/blob/main/docs/guides/licensing.md).
