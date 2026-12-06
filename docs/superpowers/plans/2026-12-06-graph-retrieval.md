# Graph-based retrieval — plan

Spec: `docs/superpowers/specs/2026-12-06-graph-retrieval-design.md`. Branch `graph-retrieval`,
executed inline. Checks before the PR (no CI): ruff check/format, mypy, pytest.

1. **Entity extraction** — `retrieval/entities.py`: `about_keys(title)`, `mention_keys(text,
   known)`, `normalize_key`. Tests: runs, connectors, sentence-initial common words, possessives,
   "the" prefix, parentheticals and commas in titles, sub-spans that match known titles, numbers
   ignored, uncased scripts give nothing.
2. **Graph index** — `retrieval/graph.py`: `EntityGraph` (built from `(chunk_id, title, text)`
   rows: entity IDs, about/mention postings per entity, df, idf), `GraphIndexCache` (per
   collection, keyed by `collection_revision`, build lock, `evict`), `GraphExpander.expand(request,
   result, top_k)` (seeds, neighbour scores, BM25 query match on the restricted set, placement,
   trace stage). Tests on a small hand-made corpus: bridge found, co-mention weight, hub entities
   skipped, filters and access respected, no-op cases, rebuild after a write, trace contents.
3. **BM25 subset scoring** — `BM25Retriever.score_ids(query, collection, chunk_ids)` over the
   cached index's `search(..., allowed)`. Test against a full search.
4. **Config and engine** — `GraphSettings` under `RetrievalSettings.graph`; the engine owns one
   `GraphIndexCache` (survives `reconfigure`, evicted on `delete_collection`) and applies the
   expander in `retrieve` after single- or multi-step retrieval; telemetry attributes. Runner
   rows record the graph stage (placed count). Engine tests: off by default, on through settings,
   composes with multi-step (fake generator).
5. **Tuning** — scratch script on the MuSiQue dev slice (one index, all variants), choose
   defaults, record in the experiment log.
6. **Evaluation** — configs `musique-graph.toml`, `hotpotqa-graph.toml`; run detached; build-time
   measurement on HotpotQA (66k chunks).
7. **Docs** — report copied to `benchmarks/reports`, README results and limitation, configuration
   guide section, evaluation guide, experiment log, CHANGELOG, ROADMAP item, architecture overview.
8. **Checks and PR** — local checks, push, PR; merge waits for the user's go.
