# Graph-based retrieval — design

Date: 2026-12-06. Status: decided (second v0.7.0 item). Follows the MuSiQue run
(`2026-12-05-musique-multistep-design.md`, report `20261206T054241Z_musique-multistep`).

## Question

Multi-step retrieval barely helped on MuSiQue: complete@10 0.228 → 0.246 with qwen2.5:7b, 3-hop
questions stay rare hits and 4-hop questions are never complete, mostly because the model replies
`NONE` to 88–97% of follow-up requests. The missing paragraph usually names an entity that a
paragraph already found mentions ("the Green performer" → the album page mentions Steve Hillage →
the Steve Hillage page). Can a graph of the entities that chunks mention and are about find those
paragraphs without a model, at a cost of milliseconds per query, and does it beat or complement
multi-step retrieval on MuSiQue and HotpotQA?

## Approach: an entity graph built without a model

Graph RAG systems usually extract entities and relations with an LLM at ingestion (GraphRAG,
LightRAG, HippoRAG's OpenIE). On local models that costs about a second per chunk (six hours for
MuSiQue's 21,100 paragraphs with qwen2.5:3b) and makes ingestion depend on a generation provider.
This design uses a rule-based extractor instead and leaves LLM extraction for later, once the
cheap graph's ceiling is known.

**Entities of a chunk.** Each chunk has two sets of normalized entity keys:

- *about*: its document title, and the title without a trailing parenthetical ("Green (Steve
  Hillage album)" → "green") or the part before a comma ("Springfield, Illinois" → "springfield").
- *mentions*: proper-noun phrases in its text. A phrase is a maximal run of capitalized words,
  which may contain the connectors `of`, `the`, `de`, `da`, `di`, `del`, `der`, `van`, `von`,
  `la`, `le`, `du`, `al`, `bin`, `ibn` but not start or end with one. A sentence-initial word that
  is a common word ("The", "In", "He", ...) is dropped from the run. Each run counts as a mention
  (when it has at most 8 words), and so does every shorter span of it (up to 6 words) that is some
  chunk's *about* key, so "American jazz guitarist Grant Green" (runs "American", "Grant Green")
  and "Academy Award winner Tom Hanks" both link to the "tom hanks" page.

Keys are case-folded, with whitespace collapsed, a leading "the " and a trailing possessive "'s"
removed. Numbers and years are not entities. The extractor relies on capitalization, so it works
for English and other Latin-script languages; scripts without case (CJK, Arabic) get *about* links
only. That limitation is documented.

**Graph.** Chunks and entities form a bipartite graph. An entity linked to more than
`max_entity_chunks` chunks (default 50) is ignored at query time: "United States" connects
everything and nothing. Entity weight is `log(1 + N / df)` with N the chunk count and df the
number of chunks linked to it.

**Storage.** None. The graph is derived from the stored chunks: the first graph query on a
collection reads its chunk IDs and chunks (`MetadataStore.chunk_ids`, `get_chunks`, in batches)
and builds an in-memory index, cached per collection and keyed by `collection_revision`, the same
counter the BM25 index uses. Any write makes the next graph query rebuild it. This needs no schema
migration and works the same on SQLite and PostgreSQL. The rebuild costs seconds per 100k chunks
(measured and reported); incremental updates like the BM25 index's deltas are a later step if the
feature earns a default.

## Query: expand from the hits already found

Graph expansion runs after retrieval (single-step or multi-step) and before the result is
returned:

1. **Seeds**: the top `seed_k` hits (default 3), weight `1 / rank`.
2. **Neighbours**: every chunk that shares a usable entity with a seed. A link counts fully when
   one side is *about* the entity and the other mentions it (the seed mentions Steve Hillage, the
   neighbour is the Steve Hillage page, or the other way round); two chunks that both mention it,
   or are both about it, count `co_mention_weight` (default 0.25; 0 disables).
   `graph(c) = Σ_seeds w_s · Σ_shared e weight(e) · link(s, c, e)`. Seeds are not neighbours.
3. **Query match**: neighbours are many (an album page names its label, producer, studio and
   country) and the question says which one is wanted ("spouse"). Each neighbour's BM25 score for
   the query is computed on the collection's BM25 index restricted to the neighbours. The final
   score is `graph(c) / max graph + query_weight · bm25(c) / max bm25`.
4. **Placement**: the top `expand_k` neighbours (default 2) are interleaved with the original hits
   the way multi-step's quota merge places a follow-up round: original 1st, neighbour 1st,
   original 2nd, neighbour 2nd, ... and the original hits fill the rest up to `top_k`. A neighbour
   that is already among the hits further down moves up to its slot.

Filters and access groups apply: neighbours are restricted to `filtered_chunk_ids` of the request,
which reads the metadata store (the source of truth), so a neighbour is never a chunk the caller
may not see. Expansion with no seeds or no neighbour returns the result unchanged.

The trace gets a `graph` stage: seeds, usable entities, neighbour count, the placed chunk IDs with
their graph and query scores, whether the index was (re)built and how long that took. Placed hits
carry `stage_scores["graph"]`. Hits are renumbered and, like multi-step's merge, scored by
reciprocal rank (`score_kind` `merged_graph`).

## Configuration

`[retrieval.graph]`: `enabled` (false), `seed_k` (3), `expand_k` (2), `max_entity_chunks` (50),
`co_mention_weight` (0.25), `query_weight` (1.0), set from the development slice. Server-wide only
in this item: per-request switches, console controls and SDK parameters wait until the feature
has earned them. It needs no model and no extra dependency, so it works without `[generation]`
and composes with multi-step retrieval (graph expansion runs on the merged rounds).

## Development slice and evaluation

Settings are chosen on the MuSiQue development slice used for multi-step tuning (120 dev
questions, seed 7, outside the evaluation sample), retrieval only: `seed_k` 3/5/10, `expand_k`
2/3/5, `co_mention_weight` 0/0.25, `query_weight` 0/1, compared on complete@10 (then complete@5).
HotpotQA gets no tuning of its own, so its run tests the MuSiQue choice out of sample.

Evaluation, same samples, embedding model and hybrid retrieval as the multi-step reports (500
questions, seed 13, `top_k` 10):

- `benchmarks/configurations/multihop/musique-graph.toml`: single-step and graph, retrieval only;
  plus answers with qwen2.5:7b for single-step and graph.
- `benchmarks/configurations/multihop/hotpotqa-graph.toml`: single-step and graph, retrieval only.

Reported: complete@k, recall@k, per hop count (MuSiQue) or question type (HotpotQA), retrieval
latency including the graph stage, graph build time and memory, paired tests (`rag-engine
benchmark compare`), and the multi-step numbers from the earlier reports next to them (same
sample and index settings; the single-step rows must match those reports exactly).

## Decision rule

Graph expansion stays off by default unless it raises complete@10 on both datasets with p < 0.05
and lowers no hop count or question type by more than a point; even then the default changes only
if build time stays under a minute per 100k chunks. Either way the result goes into the README,
the experiment log and the configuration guide.

## Out of scope

LLM entity or relation extraction, personalized PageRank over the whole graph, persisting the
graph or updating it incrementally, per-request switches and console or SDK controls, entity
linking across spellings ("Hillage" alone, aliases), and graph-based answers (community
summaries).

## Outcome

Both multi-hop sets passed the rule (complete@10: MuSiQue 0.228 → 0.286, HotpotQA 0.780 → 0.852,
p < 0.001; no hop count or question type fell; build 22–38 s per 100k chunks). A check the rule
had left out, single-hop BEIR sets, showed nDCG@10 −0.7 (SciFact, p = 0.11) and −1.1 points
(NFCorpus, p < 0.001), and MRR@10 fell by one to two points on every set, so the default stays
off and the feature is documented as opt-in for multi-hop collections. See the experiment log,
2026-12-06.
