# Entailment-based citation checking — plan

Spec: `docs/superpowers/specs/2026-12-03-entailment-citations-design.md`.

1. `grounding/entailment.py`: `EntailmentScore`, the `EntailmentScorer` protocol,
   `premise_windows`, `OnnxEntailment` (Hub download, labels from `config.json`, batched ONNX
   inference, window aggregation).
2. `GroundingSettings` (`grounding.*`), `build_entailment`, engine wiring (built lazily, kept across
   `reconfigure` when unchanged).
3. `check_grounding`: per-marker entailment and contradiction, `entailed`, `enforce`; `Citation`
   fields. Unit tests with a fake scorer.
4. Answer metrics: `citation_entailed` records and `entailed_citation_rate`; live evaluation
   citations carry the scores.
5. Web console: types, the evidence pane line and flags, the evaluation metric; component test.
6. `evaluation/entailment_eval.py` (SciFact pairs, AUROC, thresholds, bootstrap, report) and
   `scripts/entailment_benchmark.py`; unit tests on a synthetic archive.
7. Docs: configuration guide (reference and "Citation checking"), CHANGELOG.
8. Run the benchmark, commit the report, record it in the experiment log, set the defaults.
