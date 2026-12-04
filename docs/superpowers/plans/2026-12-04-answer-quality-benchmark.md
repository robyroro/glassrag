# Answer-quality benchmark — plan

Spec: `docs/superpowers/specs/2026-12-04-answer-quality-benchmark-design.md`.

1. Catalog: `qasper-qa` from the `qasper` archive (`DatasetSpec.unanswerable_queries`); the
   converter adds questions every annotator marked unanswerable and `metadata.document` on every
   query. Pin its fingerprint and counts (1,389 queries, 79 unanswerable).
2. `EvalDataset.sample(max_queries, seed, unanswerable)`: unchanged without unanswerable
   questions, stratified with them; runner setting `unanswerable_queries`, recorded in the
   manifest.
3. Runner document scope: judged documents, else `metadata.document`.
4. Report loader: per-question answer scores for `benchmark compare`.
5. `generation.think` for Ollama.
6. Tests for each; config `benchmarks/configurations/answers/qasper-answers.toml`.
7. After the multilingual run: start Ollama, time one question per model, run the benchmark,
   compare the models (token F1, abstention), write the report into README, the experiment log
   and the CHANGELOG, then open the PR.
