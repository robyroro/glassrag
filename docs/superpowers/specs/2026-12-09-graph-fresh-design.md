# Graph expansion on by default: confirmation on fresh HotpotQA questions

Date: 2026-12-09. Status: rule fixed before the run. Result (2026-12-10): confirmed. Complete@5
rose from 0.627 to 0.748 (p < 0.001); bridge +14.8 points, comparison +0.5.

## Why

0.9.0 turned graph expansion on by default (`protect_named`, `min_about_link` 8) after it passed
the decision rule on the 2026-12-07 evaluation samples. Those samples had decided the two earlier
attempts too, and the conditions the gate and `protect_named` had to meet came from their
results, so the decision was a third look at the same test data (experiment log, 2026-12-09).
This run measures the default on questions no experiment has looked at.

## Data

HotpotQA distractor dev, pooled corpus (66,635 paragraphs). Of its 7,405 questions, 1,500 were
used: the evaluation sample (500, seed 13) and the development sample of the probes (1,000 of
the rest, seed 7). `scripts/hotpotqa_fresh_split.py` writes the other 5,905 (4,716 bridge, 1,189
comparison) as the split `fresh`; it was checked against the question ids of the probe output
and of the evaluation report (no overlap). MuSiQue has no unused dev questions (500 + 1,917 =
2,417), so it is not part of this check.

## Run

`graph/hotpotqa-fresh.toml`: 1,000 questions of `fresh` (seed 13), hybrid, bge-small-en-v1.5,
`top_k` 5, five hits returned, as in `graph/hotpotqa-protect.toml`. Variants: `single` (graph
expansion off) and `default` (graph expansion with the 0.9.0 defaults, written out).

## Rule

The default is confirmed if, against `single`, complete@5 rises with p < 0.05 (paired
randomization test, `rag-engine benchmark compare`) and neither bridge nor comparison questions
lose more than one point of complete@5. Otherwise graph expansion goes back to off by default in
a patch release, and the result is documented either way. nDCG@5 and Recall@5 are reported but
do not decide.
