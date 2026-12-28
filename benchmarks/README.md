# Benchmarks

The [HotpotQA T4 experiments](reports/hotpotqa-t4/README.md) compare answer accuracy
and citation selection on 1,000 questions. The report links to four Colab notebooks,
raw predictions and paired comparisons for both retrieval variants.

- `configurations/` — benchmark definitions (TOML). See `docs/guides/evaluation.md`.
  `configurations/suite/` holds the per-dataset configs of the benchmark suite.
- `suites/` — suite definitions: several benchmarks run as one unit with a combined summary.
- `datasets/` — the bundled smoke corpus; public datasets are fetched and verified here with
  `glassrag benchmark datasets fetch` and are git-ignored.
- `reports/` — committed reports from runs that were actually executed. Each directory holds the
  manifest, aggregate results, raw per-query output and a summary. Do not edit them; rerun
  instead. The history and interpretation of each run is in `docs/research/experiment-log.md`.

```bash
uv run glassrag benchmark run benchmarks/configurations/smoke-retrieval.toml
uv run glassrag benchmark run benchmarks/configurations/smoke-generation.toml   # needs Ollama

uv run glassrag benchmark datasets fetch
uv run glassrag benchmark suite run benchmarks/suites/retrieval-v1.toml
uv run glassrag benchmark compare benchmarks/reports/A benchmarks/reports/B
```
