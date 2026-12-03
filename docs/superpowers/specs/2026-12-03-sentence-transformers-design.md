# sentence-transformers provider

Date: 2026-12-03. Roadmap item: v0.2.0, "sentence-transformers provider (enables BGE-M3 and other
PyTorch-only models)". Decided without review rounds, as agreed for the v0.2.0 items.

## Decisions

- **Two providers, one module.** `embedding.provider = "sentence_transformers"` and
  `reranking.provider = "sentence_transformers"`, both in
  `rag_engine/embeddings/sentence_transformers.py`. They implement the existing `Embedder` and
  `Reranker` protocols, so the engine, collections and traces need no change. The collection
  records provider `sentence_transformers`, so the model check catches a provider switch.
- **Optional extra, outside `all`.** `sentence-transformers>=6,<7` pulls in PyTorch (1 GB CPU,
  several GB with CUDA). Keeping it out of `all` keeps the Docker image, CI and `uv sync` small.
  A missing package raises `DependencyMissingError` naming the extra, and `doctor` reports it for
  either provider.
- **Lazy loading.** The model loads on first use, matching FastEmbed, so building an engine stays
  cheap and `doctor`/`config` never import PyTorch.
- **Prompts.** `encode_query` / `encode_document` are used when present (sentence-transformers
  ≥ 5), so models with built-in prompts behave as their authors intended. `query_prefix` and
  `passage_prefix` are still prepended for models without them. Older objects fall back to
  `encode`.
- **Dimension.** `get_embedding_dimension`, then `get_sentence_embedding_dimension`, then one probe
  encoding, because some models report `None`.
- **New settings.** `device` (default: PyTorch chooses) and `trust_remote_code` (default `false`)
  on both sections. Remote code stays off unless the operator opts in, because it executes Python
  from the model repository.
- **Errors.** Load and inference failures become `EmbeddingError` / `RerankerError`, which the API
  already maps to 502 and the retrieval pipeline already treats as a reranker fallback.
- **Vectors.** Returned as float32 without extra normalization; the configured metric applies as
  for FastEmbed.

## Testing

Unit tests replace the library with a fake module (no PyTorch in CI): settings wiring, lazy load,
prompt methods and the `encode` fallback, prefixes, batch size, remote code off by default, error
mapping, reranker pairs, an engine round trip and the doctor message. One `models`-marked test runs
`all-MiniLM-L6-v2` and `ms-marco-MiniLM-L6-v2` for real; it passed locally with
sentence-transformers 6.3.0 and torch 2.15.0 (CPU).
