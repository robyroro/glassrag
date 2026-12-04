# Context allocation experiments (budgeting, compression) — design

Date: 2026-12-03. Status: decided (fourth v0.3.0 item). Roadmap line: "Context allocation
experiments (budgeting, compression)". Builds on the passage-level evidence metrics (chunking
experiments) and `evidence_returned` (query routing).

## Question

The context assembler decides what the generation model reads: it filters, removes near
duplicates, caps chunks per document (`max_chunks_per_document`, default 3), fills
`budget_tokens` (default 1,500) with whole chunks in rank order and cuts the last one. Two
choices have never been measured:

1. **Budgeting.** How much evidence does the context hold at a given budget, and what does the
   per-document cap cost? In "chat with this document" every candidate comes from one document,
   so a cap of 3 limits the context to 3 chunks whatever the budget.
2. **Compression.** A chunk usually holds a few sentences that matter and others that do not.
   Keeping only the relevant sentences of more chunks might put more evidence into the same
   budget.

## Measure

The runner gets `context_budgets = [B, ...]`: for each query with located evidence and each
budget, it assembles the context from the variant's retrieved hits exactly as `query` would
(`assemble(hits, budget_tokens=B, query=...)`), maps the text each context item contains back to
character offsets in the document, and scores:

- `context_evidence_recall@B` and `context_evidence_hit@B`, defined as `evidence_recall@B` and
  `evidence_hit@B` but on the assembled context rather than on a rank-order fill;
- `context_tokens@B` and `context_chunks@B`, what the context costs.

So each context item records `spans`: the character ranges of its chunk's text it contains
(the whole text, a truncated prefix, or the kept sentences). The field is new and optional in the
API, so clients that ignore it are unaffected.

`context_budgets` uses the variant's own `top_k` and is exclusive with `evidence_budgets`, whose
rank-order fill would be a second, different budget on the same run.

## Compression

`context.compression = "extractive"` (default `"none"`) replaces the whole-chunk fill. After the
same filtering, deduplication and per-document cap:

1. each eligible chunk is split into sentences (the chunker's sentence segmentation);
2. each sentence gets a relevance score to the query, min-max normalized over all sentences:
   - `compression_scorer = "lexical"`: BM25 of the sentence for the query, with document
     frequencies taken over the candidate sentences and English stopwords removed (sentences are
     short, so function words would dominate); no model, microseconds;
   - `compression_scorer = "dense"`: cosine similarity between the query embedding and the
     sentence embedding, with the collection's embedding model (sentence vectors cached in a
     bounded LRU);
3. the final score mixes it with the chunk's retrieval rank, so that a strong chunk's sentences
   are preferred over isolated matches elsewhere:
   `score = (1 - w) * relevance + w * (1 - position / candidates)`, with
   `w = compression_rank_weight`, 0.3;
4. sentences are added greedily by score while they fit in the budget;
5. each chunk that kept a sentence becomes a context item whose text is its kept sentences in
   reading order, adjacent ones contiguous and gaps marked with ` … `. Items follow the configured
   ordering; chunks that kept nothing are reported as dropped for the budget.

`w = 0.3` was fixed before the evaluation (a mild rank prior). The experiment also reports 0 and
0.6 as a sensitivity check, not to tune it.

Abstractive compression (a model summarizing each chunk) is out of scope: it needs a generation
call per chunk, breaks the rule that context text is verbatim source text, and could not be
scored against the evidence offsets.

Citations still point to the chunk: each item's text is verbatim text of its chunk, and the
excerpt shown for a citation is taken from a single contiguous piece of it.

## Experiment

`benchmarks/configurations/context/qasper-context.toml`: Qasper, one index (recursive chunks of
256 tokens), hybrid retrieval with `top_k = 20`, both scopes (inside the paper, across papers),
budgets 512, 1,024 and 2,048 tokens. Variants: the default assembler (cap 3); no effective cap
(20); extractive compression with the lexical scorer (w 0, 0.3, 0.6) and with the dense scorer
(w 0.3), without the cap.

## Decisions to take from the results

- Whether the cap should apply when all candidates come from one document.
- Whether extractive compression becomes the default (only with a significant gain at the
  default budget and no large loss at any budget).

## Acceptance

- Unit tests for compression (selection, budget, spans, ordering, dropped reasons) and for the
  excerpt choice on compressed items; runner test for the context metrics.
- The setting works through the API (the context event carries `spans`), the SDK and the web
  console (no UI change needed beyond the type).
- The results are recorded in the experiment log, with the decisions above.
