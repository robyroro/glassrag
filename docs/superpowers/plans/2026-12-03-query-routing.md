# Query routing and adaptive depth — plan

Spec: `docs/superpowers/specs/2026-12-03-query-routing-design.md`.

1. `RetrievalMode.AUTO`; `RoutingSettings` and `AdaptiveDepthSettings` under `retrieval`.
2. `retrieval/routing.py`: `query_features`, `QueryRouter`, `relevance_signal`, `adaptive_cut`;
   unit tests first.
3. Pipeline: a `routing` stage before retrieval when the mode is `auto`, and an `adaptive_depth`
   stage before building hits; pipeline test.
4. Runner: `evidence_returned` (exclusive with `evidence_budgets`), the `returned_*` metrics, and a
   summary table; runner tests.
5. `evaluation/routing_analysis.py` and `scripts/routing_analysis.py`; suite-level test.
6. Web console: `auto` in the mode selects; the routing decision and the adaptive cut in the trace
   pane; component test.
7. Docs: configuration guide, README CLI line, CHANGELOG.
8. Measure: the routing analysis on the retrieval-v1 report; the depth experiment on Qasper;
   record both in the experiment log and the README.
