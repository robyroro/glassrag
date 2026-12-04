# Query routing and adaptive retrieval depth — design

Date: 2026-12-03. Status: decided (third v0.3.0 item). Roadmap line: "Query routing and adaptive
retrieval depth". Builds on the benchmark suite (paired tests, suite reports) and on the
chunking experiments (passage-level evidence metrics on Qasper).

## Questions

1. Hybrid retrieval is the default because it was the best mode on average, but on single
   queries BM25 or dense retrieval often wins. Can a rule that looks only at the query pick the
   mode per query and beat always-hybrid?
2. Every query returns `top_k` hits, however many are relevant. Can the engine return fewer
   hits when relevance drops off, keeping the evidence while reading fewer tokens?

## Decisions

### Routing is a rule on the query's surface form, not a model

`retrieval.mode = "auto"` routes with three rules, in order:

- a short query (at most `routing.lookup_max_words` = 4 words) that contains an identifier
  (letters mixed with digits, `_ . / :` inside a word, camelCase) or quoted text is a lookup and
  goes to `sparse`;
- a long query (at least `routing.long_query_words` = 32 words) goes to `dense`: BM25 over a
  paragraph is slow and dominated by common terms, while the embedding has enough context;
- everything else goes to `hybrid`.

A learned router (a classifier over query features, or an LLM call) was rejected: it needs
labelled routing data the project does not have, adds latency or a model dependency to every
query, and could not be evaluated honestly on the same benchmarks it was trained on. The
thresholds were fixed from the reasoning above before any evaluation and are not tuned on the
benchmark results.

The trace gets a `routing` stage (`requested`, `chosen`, `reason`, `features`), and the trace's
`mode` is the chosen one. A mode passed explicitly with a request bypasses routing.

### Routing is evaluated offline, exactly

A router that only reads the query picks one of the modes the suite already ran on the same
index, so its per-query score is exactly that mode's per-query score. `scripts/routing_analysis.py`
reads a suite report (`bm25`, `dense`, `hybrid` variants), routes each query, and reports the
routed mean against hybrid with a paired bootstrap interval and a paired randomization test
(Holm-adjusted over the benchmarks), plus the per-query oracle as an upper bound. No retrieval is
re-run, so the evaluation costs seconds and has no run-to-run noise.

### Adaptive depth keeps hits relative to the best one

With `retrieval.adaptive_depth.enabled`, the pipeline takes a relevance value per final
candidate from the strongest signal available, in this order: the reranker score (through a
sigmoid), the dense similarity, the BM25 score. Fused RRF scores are never used, because they
depend only on ranks. Candidates the chosen stage did not score get that stage's lowest score.
Values are min-max normalized over the candidates, and hits are kept in rank order while the
normalized value is at least `ratio` times the best one, with at least `min_k` hits and at most
`top_k`. The trace gets an `adaptive_depth` stage (`signal`, `kept`, `top_k`, `ratio`, `min_k`).

A fixed absolute score threshold was rejected: similarity and BM25 scales differ between models,
collections and queries. The existing `context.min_score` remains for users who want one.

### Adaptive depth is measured on evidence per token

The runner gets `evidence_returned = true`: instead of filling a fixed token budget, it scores the
hits the variant actually returns: their number, their tokens, and the share of the annotated
evidence they contain (`returned_evidence_recall`, `returned_evidence_hit`). It is exclusive with
`evidence_budgets`, because a budget would hide the depth policy. The experiment
(`benchmarks/configurations/depth/qasper-depth.toml`) runs on Qasper inside each question's paper,
on one index (recursive chunks of 256 tokens), comparing fixed depths 3/5/8/12 with adaptive depth
(up to 12, `min_k` 2, ratio 0.3/0.5/0.7), and fixed versus adaptive depth after reranking.

## Out of scope

- Query rewriting or decomposition (a model call per query).
- Routing between collections or indexes.
- Choosing `candidate_k` per query.

## Acceptance

- `auto` mode and adaptive depth work through the API, the CLI, the SDK and the web console,
  and both are visible in the trace.
- Unit tests for the rules, the relevance signal and the cut; pipeline and runner integration
  tests.
- The routing analysis on retrieval-v1 and the depth experiment on Qasper are recorded in the
  experiment log, with the decision on defaults stated (both stay off unless the results show a
  significant gain).
