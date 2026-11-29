# Benchmarks

- `configurations/` — benchmark definitions (TOML). See `docs/guides/evaluation.md`.
- `datasets/` — the bundled smoke corpus; public datasets are downloaded here locally and are
  git-ignored.
- `reports/` — committed reports from runs that were actually executed. Each directory holds the
  manifest, aggregate results, raw per-query output and a summary. Do not edit them; rerun
  instead. The history and interpretation of each run is in `docs/research/experiment-log.md`.

```bash
uv run rag-engine benchmark run benchmarks/configurations/smoke-retrieval.toml
uv run rag-engine benchmark run benchmarks/configurations/smoke-generation.toml   # needs Ollama
```
