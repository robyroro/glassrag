# Benchmarks

- `configurations/` — benchmark definitions (TOML). See `docs/guides/evaluation.md`.
  `configurations/suite/` holds the per-dataset configs of the benchmark suite.
- `suites/` — suite definitions: several benchmarks run as one unit with a combined summary.
- `datasets/` — the bundled smoke corpus; public datasets are fetched and verified here with
  `rag-engine benchmark datasets fetch` and are git-ignored.
- `reports/` — committed reports from runs that were actually executed. Each directory holds the
  manifest, aggregate results, raw per-query output and a summary. Do not edit them; rerun
  instead. The history and interpretation of each run is in `docs/research/experiment-log.md`.

```bash
uv run rag-engine benchmark run benchmarks/configurations/smoke-retrieval.toml
uv run rag-engine benchmark run benchmarks/configurations/smoke-generation.toml   # needs Ollama

uv run rag-engine benchmark datasets fetch
uv run rag-engine benchmark suite run benchmarks/suites/retrieval-v1.toml
uv run rag-engine benchmark compare benchmarks/reports/A benchmarks/reports/B
```
