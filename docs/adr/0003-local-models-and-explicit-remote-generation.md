# ADR 0003: Local ONNX models by default; remote generation only by explicit opt-in

- Status: accepted
- Date: 2026-11-29

## Context

The project must run without paid APIs and without a GPU, and must never send document text to a
third party unless the operator chose that. Candidates for local embeddings were
sentence-transformers (PyTorch) and FastEmbed (ONNX Runtime). BGE-M3 was considered as a
multilingual default.

## Decision

- Use FastEmbed for embeddings and cross-encoder reranking. It needs no PyTorch, runs well on CPU
  and exposes models with permissive licenses. Default embedding: `BAAI/bge-small-en-v1.5`
  (384 dimensions, MIT). Default reranker when enabled: `Xenova/ms-marco-MiniLM-L-6-v2`
  (Apache-2.0). Multilingual option: `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`.
- Do not default to BGE-M3: FastEmbed's text-embedding catalogue (version 0.9) does not include it,
  and at about 2 GB it is a poor CPU default. A sentence-transformers adapter that could serve it
  is planned.
- Provide a deterministic hashing embedder for tests and offline runs, clearly labelled as
  non-semantic.
- Generation providers are HTTP adapters (Ollama, vLLM, llama.cpp, OpenAI, Anthropic, Gemini, OpenAI-compatible) without
  vendor SDKs. Any endpoint that is not on the local machine requires
  `generation.allow_remote = true`, and there is no automatic fallback between providers.

## Consequences

- `pip install "rag-engine[all]"` works on CPU-only machines; first use downloads about 70 MB.
- English is the strongest default. Multilingual retrieval needs a configuration change and
  re-indexing.
- Adding a provider means implementing a small protocol; no SDK version coupling.
