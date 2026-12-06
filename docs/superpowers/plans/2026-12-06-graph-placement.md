# Graph expansion placement — plan

Spec: `docs/superpowers/specs/2026-12-06-graph-placement-design.md`.

1. `GraphSettings.first_rank` and `min_query_ratio`; placement from `first_rank`; the ratio gate
   on the top hit's BM25 score in the same `score_ids` call; trace detail. Unit tests: today's
   placement unchanged at the defaults, hits above `first_rank` keep their ranks, a neighbour
   already above it stays, the gate drops low matches and lets everything through when the top
   hit has no BM25 score.
2. Development: one scratch configuration per set (MuSiQue slice, NFCorpus dev) with the 32-cell
   grid, run detached from a worktree; pick the setting by the spec's rule; record the grid.
3. Evaluation configurations `benchmarks/configurations/graph/*-placement.toml` for the four sets
   (hybrid, graph with today's placement, graph with the chosen one), run detached; analyse with
   `scripts/multihop_analysis.py` and `rag-engine benchmark compare`.
4. Apply the decision rule; set the defaults if it passes.
5. Docs: experiment log, README, configuration guide, changelog, roadmap.
6. Local checks (ruff, mypy, pytest), commit, PR. Merge on the user's go.
