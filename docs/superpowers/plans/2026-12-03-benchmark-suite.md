# Benchmark suite — implementation plan

Spec: `docs/superpowers/specs/2026-12-03-benchmark-suite-design.md`. Branch `benchmark-suite`,
one PR. Each task ends with its tests passing, `ruff check`, `ruff format --check` and `mypy src`.

1. **Significance** — `evaluation/significance.py`: `paired_bootstrap_ci`, `paired_randomization_p`,
   `holm`, `PairedComparison` dataclass and `compare_paired(a, b, seed)`. Tests with hand-checked
   values (identical inputs → p = 1, interval [0, 0]; constant shift → interval at the shift;
   Holm ordering and monotonicity).
2. **Runner additions** — `extends` (with cycle detection, list replacement),
   `ignore_identical_ids`, manifest `git` and `dataset.catalog` (reads `dataset.json` if present).
   Tests in `tests/unit/test_benchmark_runner*.py` style with the hashing embedder.
3. **Catalog** — `evaluation/catalog.py`: `DatasetSpec`, `SourceFile`, the six entries with the
   hashes measured on 2026-12-03. Test: names unique, URLs HTTPS, hashes 64 hex, splits present.
4. **Fetch** — `evaluation/fetch.py`: download with verification and reuse, BEIR member copy,
   MIRACL conversion, `dataset.json`, adoption/refusal, `verify_dataset`, `dataset_status`.
   Tests with `httpx.MockTransport` and generated zips/gz files.
5. **Suite** — `evaluation/suite.py`: `load_suite`, preflight, `SuiteRunner`, `render_suite_summary`;
   report comparison `compare_reports` in `evaluation/report_compare.py`. End-to-end test on two
   generated datasets.
6. **CLI** — `benchmark datasets list|fetch|verify`, `benchmark suite run`, `benchmark compare`.
   CLI tests with Typer's runner.
7. **Configurations** — `benchmarks/configurations/suite/*.toml`, `benchmarks/suites/retrieval-v1.toml`;
   fetch all six datasets for real and record the measured fingerprints in the catalog.
8. **Runs** — SciFact twice (identity check with `benchmark compare`), then the full suite; commit
   the report.
9. **Docs** — evaluation guide (suite, datasets, compare, statistics), datasets README, benchmarks
   README, experiment log, README results table, CHANGELOG, ROADMAP.
