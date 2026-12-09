# Graph expansion: keep the pages the question names

Date: 2026-12-09. Status: design fixed before the development runs. Result (2026-12-09): the
selection rule chose `protect_named` with `min_about_link` 8, and it passed the decision rule
(complete@5 +4.8 points on MuSiQue and +12.4 on HotpotQA, p < 0.001; no question type lower;
SciFact identical, NFCorpus +0.03 points), so graph expansion is on by default with both.

## Problem

At `top_k` 5 the about-link gate kept NFCorpus and SciFact unchanged, but every candidate lowered
HotpotQA comparison questions by 3.1 to 3.7 points, so no gate qualified (experiment log,
2026-12-09). In all seven HotpotQA dev comparison questions that graph expansion makes
incomplete (eight with `min_about_link` 8), the page about the *second entity the question names* sits at rank 5, and the chunk
placed there (linked to the first entity, which fills ranks 1 to 4) pushes it out:

| Question | Rank 5 without graph | Rank 5 with graph |
|---|---|---|
| Edward Albee or J. M. Barrie? | J. M. Barrie | The Zoo Story |
| Dangal or The Man from Snowy River II? | Dangal (film) | Snowy River |
| Pizza Inn or Papa Gino's? | Pizza Inn | Tudor's Biscuit World |
| Did Lewis Allen or Danny DeVito ...? | Lewis Allen (director) | Hoffa |

(and Keri Hulme, Mike Bryan, Alexander Butler; with the gate also Monsters vs. Aliens).

This design was made after reading those questions, so HotpotQA dev comparison questions no
longer test it cleanly; the evaluation samples do.

## Rule

A chunk is *named by the question* if one of its document title's about keys (`about_keys`: the
title, without a trailing "(...)", before a comma) occurs in the question as a whole phrase,
compared in the same normal form as entity keys (NFKC, casefolded, "’" as "'", whitespace
collapsed) with no letter or digit right before or after it. Whole-phrase matching, not the
question's extracted names: the name extractor drops initials ("J. M. Barrie" gives "barrie")
and splits "Monsters vs. Aliens".

With `retrieval.graph.protect_named` on, placement keeps named chunks:

1. the candidates are the hits within `top_k` before expansion and the chunks to place, merged in
   today's order (hits above `first_rank`, then placed chunks and hits taking turns);
2. walking that order while places in `top_k` are left, a candidate is kept if it is named, or
   if the places left are more than the named candidates after it;
3. the kept candidates, in order, are the result. A chunk to place that is not kept is not
   placed; if none is kept, the hits are returned unchanged.

So a named hit is never pushed out of `top_k` by a placed chunk: the lowest unnamed hit gives way
instead, and when every hit from `first_rank` on is named, nothing is placed. A placed chunk that
is itself named is kept like a named hit. Hits above `first_rank` keep their places (there is
always room for the named candidates after them), and hits beyond `top_k` are never pulled up. Off (the
default until the decision rule below says otherwise), placement is today's.

The trace's `graph` stage reports `protect_named`, how many named hits were kept (`named`) and
how many chunks to place were dropped by the rule (`unplaced`); `placed` lists only the chunks
that landed.

## Development data

The probe of the gate item (outside the evaluation samples, retrieval only, `top_k` 5, graph
defaults, hybrid, bge-small-en-v1.5): MuSiQue dev without the evaluation sample (1,917
questions), HotpotQA dev without it (1,000, seed 7), NFCorpus dev (324), SciFact train (809).
Variants: no graph expansion, graph expansion, `protect_named`, and `protect_named` with
`min_about_link` 4, 6 and 8.

**Selection rule.** Among the variants with `protect_named` that lower nDCG@5 against no graph
expansion by at most 0.1 points on NFCorpus dev and SciFact train, and lower HotpotQA comparison
questions' complete@5 by at most 0.5 points (the condition the design was made for), choose the
one with the largest sum of complete@5 gains on MuSiQue and HotpotQA dev; ties go to the stricter
gate. If none qualifies, the item reports that and nothing changes by default.

## Evaluation

`graph/*-protect.toml`: the four runs of `graph/*-default.toml` (MuSiQue 500 and HotpotQA 500,
seed 13; SciFact test 300; NFCorpus test 323) with three variants: no graph expansion, graph
expansion, and the chosen variant.

**Decision rule** (the 2026-12-07 rule, unchanged). The chosen variant becomes the default
(graph expansion on, with `protect_named` and its `min_about_link`) if, against no graph
expansion at `top_k` 5, it raises complete@5 on MuSiQue and HotpotQA with p < 0.05, lowers no hop
count or question type by more than a point, and lowers nDCG@5 and Recall@5 on SciFact and
NFCorpus test by at most 0.3 points each with no significant drop (p >= 0.05). Otherwise graph
expansion stays off and `protect_named` lands off.

The evaluation sets decided the two previous attempts too, so a pass here is a third look at the
same test data; the experiment log says so.
