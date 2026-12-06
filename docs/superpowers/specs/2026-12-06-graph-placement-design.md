# Graph expansion placement — design

Date: 2026-12-06. Status: decided (first v0.8.0 item). Follows the graph expansion reports
(`20261206T120229Z_musique-graph`, `20261206T140805Z_hotpotqa-graph` and the single-hop checks
`20261206T153424Z_scifact-graph-check`, `20261206T154824Z_nfcorpus-graph-check`).

## Question

Graph expansion raised complete@10 by 5.8 points on MuSiQue and 7.2 on HotpotQA, but it stays
off by default because it places the two linked chunks at ranks 2 and 4 on every query. Hits
that were already right move down: MRR@10 fell by one to two points on every set, comparison
questions lost complete@5 on HotpotQA (0.925 → 0.802), and nDCG@10 fell by 0.7 points on SciFact
and 1.1 on NFCorpus, whose questions need one passage. Can a placement that leaves the first hits
alone, or places a linked chunk only when it matches the question, keep most of the multi-hop
gain without the single-hop cost?

## Two settings

`[retrieval.graph]` gets two settings; the defaults are set from the development data:

- `first_rank` (2 to 50; 2 is today's behaviour): the rank of the first placed chunk. The hits
  above it keep their ranks; from there the placed chunks and the remaining hits take turns
  (placed, hit, placed, ...). A placed chunk that is already a hit above `first_rank` keeps its
  place; one further down moves up to its slot, as today.
- `min_query_ratio` (0 to 10; 0 is today's behaviour): a linked chunk is placed only if its BM25
  score for the query is at least this fraction of the top hit's BM25 score (both computed on
  the collection's BM25 index, in the same `score_ids` call that ranks the neighbours). A chunk
  about an entity the question does not ask about scores low and is dropped. When the top hit
  has no BM25 score (no query term in it), every candidate passes.

Neither needs a model or changes the graph. The trace's `graph` stage reports both settings and
how many of the top `expand_k` neighbours the ratio dropped.

## Development data

Two development sets, both outside the evaluation samples, retrieval only:

- multi-hop: the MuSiQue development slice of the earlier items (120 dev questions, seed 7);
  measured on complete@10, then complete@5;
- single-hop: NFCorpus dev (324 questions, the BEIR dev split; the evaluation uses test), with
  the retrieval-v1 index settings; measured on nDCG@10 against hybrid without graph expansion.

Grid: `first_rank` 2/3/4/6, `min_query_ratio` 0/0.25/0.5/1, `expand_k` 1/2, other settings at
their defaults. The chosen setting is the one with the best MuSiQue complete@10 among those that
lower NFCorpus dev nDCG@10 by at most 0.2 points; ties go to the larger `first_rank`, then the
smaller ratio. If none qualifies, the item reports that and the defaults do not change.

## Evaluation

The same samples and index settings as the graph reports, retrieval only: MuSiQue (500
questions, seed 13), HotpotQA (500, seed 13), SciFact test (300) and NFCorpus test (323). Each
run has hybrid retrieval without graph expansion (it must reproduce the earlier reports), graph
expansion with today's placement and with the chosen one. Reported: complete@10 and complete@5
per hop count and question type, nDCG@10, MRR@10, paired tests (`rag-engine benchmark compare`).
HotpotQA and SciFact are out of sample for every setting.

## Decision rule

The chosen placement becomes the default of `first_rank` and `min_query_ratio` if, against
hybrid without graph expansion, it raises complete@10 on MuSiQue and HotpotQA with p < 0.05,
lowers no hop count or question type by more than a point, and lowers nDCG@10 and MRR@10 on
SciFact and NFCorpus test by at most 0.3 points each, with no significant drop (p >= 0.05).

If it also passes, graph expansion qualifies to be on by default, but the switch waits for the
graph to stop blocking the first query after a write (incremental updates or a background
rebuild), the next item: a default must not add a rebuild of seconds to queries on a collection
that is being written. Either way the result goes into the README, the experiment log and the
configuration guide.

## Out of scope

Incremental or background graph updates, LLM entity extraction, learned placement or a
reranker over the linked chunks, and per-request placement settings.

## Outcome

The development data chose `expand_k` 1, `first_rank` 6 and no ratio (MuSiQue slice complete@10
0.233 → 0.292, NFCorpus dev nDCG@10 −0.13 points). On the evaluation sets it passed the rule:
complete@10 0.228 → 0.268 (MuSiQue) and 0.780 → 0.834 (HotpotQA), p < 0.001, no hop count or
question type down, nDCG@10 and MRR@10 on SciFact and NFCorpus within 0.04 points (p > 0.4). The
defaults changed accordingly; `first_rank` is lowered when `top_k` is too small for it (rank 5 at
the engine's default `top_k` 5, not measured). Graph expansion stays off until the next item.
See the experiment log, 2026-12-06.

