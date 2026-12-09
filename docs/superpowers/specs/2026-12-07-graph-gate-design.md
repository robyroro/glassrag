# Graph expansion gate

Date: 2026-12-07. Status: design fixed before the development runs; the gate and its threshold
are chosen by the rule below. Result (2026-12-09): no gate qualified (every candidate lowered
HotpotQA comparison questions by 3.1 to 3.7 points), so the evaluation was not run and the
setting stays off by default (experiment log, 2026-12-09).

## Problem

At the engine's default `top_k` of 5, graph expansion raised complete@5 on MuSiQue (+4.2 points)
and HotpotQA (+9.8), but NFCorpus nDCG@5 fell by 0.67 points (p = 0.019) and HotpotQA comparison
questions lost 1.9 points, so it stayed off by default (experiment log, 2026-12-07). The expander
always places its best neighbour when there is one: on NFCorpus every query got a linked chunk at
rank 5, and 38 of the 324 development queries lost nDCG@5 against 10 that gained.

A first look at NFCorpus dev (BEIR dev split, 324 queries) shows why: the placed chunk is almost
never linked to a seed through a page *about* an entity that the other side *mentions* (28 of
324 placements have any such link). NFCorpus titles are article titles, not entity names, so its
links are co-mentions (both chunks mention "Vitamin D") at weight 0.25. Multi-hop bridges are the
other kind: the album page mentions Steve Hillage, the Steve Hillage page is about him.

## Gate

A neighbour's link score splits into two parts: links where one side is about the entity and the
other mentions it (weight 1), and same-side links (both mention it or both are about it, weight
`co_mention_weight`). The first part, the *cross-link score*, is the neighbour score
`EntityGraph.neighbours` gives with `co_mention_weight` 0, so it needs no change to the graph.

Candidate gates, each applied like `min_query_ratio` (neighbours are ranked as today, those that
fail are dropped, the best remaining one is placed; if none remains, nothing is placed and the
hits are returned unchanged):

- cross-link score above 0, or at least 2, 3, 4, 5, 6 or 8;
- cross-link share of the link score at least 0.5, 0.75 or 0.9;
- link score at least 3, 5 or 8 (no split; for comparison).

The chosen gate becomes one setting in `[retrieval.graph]` (0 or absent: no gate, today's
behaviour). The trace's `graph` stage reports the setting, each placed chunk's cross-link score
and how many top neighbours the gate dropped.

## Development data

All outside the evaluation samples, retrieval only, at `top_k` 5 with the graph defaults
(`seed_k` 3, `expand_k` 1, `first_rank` 6, hybrid, bge-small-en-v1.5), one index per set:

- MuSiQue dev without the evaluation sample (seed 13/500): 1,917 questions;
- HotpotQA dev without the evaluation sample: 1,000 questions drawn with seed 7;
- NFCorpus dev (324 queries) and SciFact train (809), with the evaluation index settings.

Every gate is computed from the same graph lookups per query (scratch probe, not committed); the
ungated variant must reproduce the engine's graph expansion exactly.

**Selection rule** (fixed before the multi-hop development data was read). Among the gates that
lower nDCG@5 against no graph expansion by at most 0.1 points on NFCorpus dev and on SciFact
train, and lower HotpotQA comparison questions' complete@5 by at most 0.5 points, choose the one
with the largest sum of complete@5 gains on MuSiQue and HotpotQA dev; ties go to the stricter
gate. If no gate qualifies, the item reports that and nothing changes by default.

## Evaluation

The four `graph/*-default.toml` runs again (MuSiQue 500 and HotpotQA 500, seed 13; SciFact test
300; NFCorpus test 323), each with a third variant: graph expansion with the chosen gate.

**Decision rule** (the 2026-12-07 rule, unchanged). Graph expansion with the gate becomes on by
default if, against no graph expansion at `top_k` 5, it raises complete@5 on MuSiQue and HotpotQA
with p < 0.05, lowers no hop count or question type by more than a point, and lowers nDCG@5 and
Recall@5 on SciFact and NFCorpus test by at most 0.3 points each with no significant drop
(p >= 0.05). Otherwise it stays off, and the gate setting lands with its measured default.

The evaluation sets decided the previous attempt too, so a pass here is a second look at the
same test data; the experiment log says so.
