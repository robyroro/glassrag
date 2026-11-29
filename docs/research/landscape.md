# Landscape notes

A summary of how related open-source projects approach retrieval, written to position this
project. It is based on the projects' public documentation and general familiarity, not on a
fresh code audit; details change quickly, so verify against current releases before relying on
any specific claim. No code from these projects is used in rag-engine.

| Project | What it is | Relevant patterns | Trade-offs we noted |
|---|---|---|---|
| LangChain | General LLM application framework | Large catalogue of loaders, splitters, retrievers and vector-store integrations behind common interfaces | Breadth means many abstraction layers; retrieval behaviour depends on the chosen integration, and inspecting why a passage was retrieved requires extra tooling |
| LlamaIndex | Data framework for LLM applications | Node/document model with relationships, many index types, query engines, evaluation helpers | Rich but large surface; defaults often involve LLM calls (e.g. for synthesis or routing) |
| Haystack | Pipeline framework from deepset | Explicit, typed component pipelines; document stores; hybrid retrieval and rankers as components | Closest in spirit (explicit pipelines); still a general framework rather than a focused engine |
| RAGFlow | Application with deep document understanding | Layout-aware parsing (tables, figures), template-based chunking, UI-centric | Heavier deployment (multiple services); parsing quality is the focus |
| LightRAG | Graph-enhanced RAG research project | Entity/relation extraction into a graph plus vector retrieval, dual-level retrieval | Indexing requires LLM calls per chunk; cost and latency at ingestion |
| GraphRAG (Microsoft) | Graph-based RAG for global questions | Community detection and hierarchical summaries over an LLM-extracted graph | Strong for corpus-level questions; expensive indexing |
| Qdrant | Vector database | HNSW, payload filtering, sparse vectors, hybrid queries, local and server modes | A storage engine rather than a RAG pipeline; we use it as one |
| DSPy | Framework for programming and optimizing LM pipelines | Declarative modules with optimizers that tune prompts/weights against metrics | Complementary: optimizes the generation side against an evaluation set |
| sentence-transformers | Library for embedding and cross-encoder models | Training and inference of bi-encoders and rerankers | Model layer; requires PyTorch |

## Common failure modes these tools leave to the user

- Retrieval that silently degrades when exact identifiers matter (pure dense search).
- Citations that are formatted but not validated against what was actually retrieved.
- Evaluation that is separate from the pipeline, making it hard to tie a metric change to a
  configuration change.
- Defaults that call hosted models, so document text leaves the machine unexpectedly.

## Where rag-engine differs

The goal is not feature parity. rag-engine is a focused engine with: explicit traces for every
retrieval stage, citation validation and abstention as part of the core, deterministic and
reproducible evaluation reports, local-first defaults with explicit remote opt-in, and a small
dependency surface. Whether these choices produce better results than other systems is an
empirical question that has not been tested yet; no comparative claims are made.

## Literature referenced in the code

- Robertson, S. and Zaragoza, H. (2009). *The Probabilistic Relevance Framework: BM25 and Beyond.*
  Foundations and Trends in Information Retrieval.
- Cormack, G. V., Clarke, C. L. A. and Büttcher, S. (2009). *Reciprocal Rank Fusion outperforms
  Condorcet and individual rank learning methods.* SIGIR.
- Thakur, N. et al. (2021). *BEIR: A Heterogeneous Benchmark for Zero-shot Evaluation of
  Information Retrieval Models.* NeurIPS Datasets and Benchmarks.
- Rajpurkar, P. et al. (2016). *SQuAD: 100,000+ Questions for Machine Comprehension of Text.*
  EMNLP (answer normalization, EM and F1).

## Research direction

"Adaptive hybrid retrieval and dynamic context selection" — routing between sparse, dense and
hybrid retrieval, choosing retrieval depth and context budget per query, and detecting when
evidence is insufficient. Related work exists (for example adaptive retrieval and query
complexity routing in recent RAG literature); a proper literature review is required before any
novelty claim. The experimental framework (benchmark runner with per-query traces) is the first
step; see `docs/research/experiment-log.md`.
