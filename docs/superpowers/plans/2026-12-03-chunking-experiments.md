# Chunking experiments — implementation plan

Spec: `docs/superpowers/specs/2026-12-03-chunking-experiments-design.md`. Branch
`chunking-experiments`, stacked on `benchmark-suite`.

1. Dataset loader: corpus `format`, query `evidence` (validated).
2. `evaluation/evidence.py`: locate, select within a budget, coverage, metrics. Unit tests.
3. Runner: `scopes`, `evidence_budgets`, `bench_doc` metadata and filter, evidence located once
   per run with the engine parser, metrics in rows and results, summary table. Reports skip rows
   without the metric; suites accept evidence metrics and scoped variant names. Tests.
4. Catalog `qasper` (tar member read safely) and converter; test with a generated archive.
5. Configs: `benchmarks/configurations/chunking/qasper.toml`, `benchmarks/suites/chunking-v1.toml`.
6. Fetch Qasper, run the suite, commit the report, write the experiment-log entry and docs.
