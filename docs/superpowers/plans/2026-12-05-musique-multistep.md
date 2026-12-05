# Multi-step retrieval on MuSiQue — plan

Spec: `docs/superpowers/specs/2026-12-05-musique-multistep-design.md`. One branch
(`musique-multistep`), one PR. No GitHub Actions: checks run locally before the PR is merged.

1. Catalog entry `musique` and its converter (pooled corpus, hop count in `metadata.type`), with
   conversion tests; fetch, pin the fingerprint, verify. Datasets README rows.
2. Development slice (scratch script, not committed): 120 questions (seed 7) outside the
   evaluation sample (seed 13, 500), whole corpus, retrieval only, qwen2.5:3b and 7b; single-step,
   `max_steps` 2/3/4 with the current prompt, 3/4 with the "chain" prompt. Pick prompt and round
   count; record the slice numbers in the experiment log.
3. If the chain prompt wins: change it in `retrieval/multistep.py` with a test, and note that the
   HotpotQA numbers were measured with the old prompt.
4. `benchmarks/configurations/multihop/musique-multistep.toml`; run it (500 questions, answers on);
   copy the report into `benchmarks/reports/`.
5. Analysis by hop count (`scripts/multihop_analysis.py`), paired tests (`benchmark compare`).
6. Docs: README results, experiment log entry and next-experiments line, configuration guide,
   evaluation guide, CHANGELOG, ROADMAP v0.7.0 section.
7. Local checks (ruff, mypy, pytest), merge `main` in, push, PR; merge on the user's go.
