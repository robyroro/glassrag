# Context allocation experiments — plan

Spec: `docs/superpowers/specs/2026-12-03-context-allocation-design.md`.

1. `ContextSettings.compression`, `compression_scorer`, `compression_rank_weight`;
   `ContextItem.spans`.
2. Assembler: keep the whole-chunk path unchanged (now recording spans); add the extractive path
   (filters, sentence split, lexical or dense relevance, rank prior, greedy fill, rendering with
   gaps); the engine passes the question and its embedding model. Unit tests.
3. `select_excerpt` stays inside one piece of a compressed item; test.
4. Runner: `context_budgets` (exclusive with `evidence_budgets`), the `context_*@B` metrics from
   the assembled context, manifest and summary table; suites accept the metrics. Runner tests.
5. Web console type; configuration guide.
6. Measure on Qasper (`benchmarks/configurations/context/qasper-context.toml`), record in the
   experiment log, decide the defaults.
