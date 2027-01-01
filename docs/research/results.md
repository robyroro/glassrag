# Measured results

Every result below comes from a report in [benchmarks/reports](../../benchmarks/reports) with its
exact configuration, software versions, model revisions and dataset fingerprint. The design and
analysis behind each run, including the decision rules fixed before the runs, are in the
[experiment log](experiment-log.md). The [README](../../README.md#results) has a short summary.

All runs used one CPU-only desktop (Ryzen 5 3600). Full reports, including hardware, model
revisions and per-query output, are in [benchmarks/reports](../../benchmarks/reports); the analysis is in
[docs/research/experiment-log.md](experiment-log.md).

**Benchmark suite `retrieval-v1`** (six public datasets, full corpora, 3,630 queries;
[report](../../benchmarks/reports/20261203T183644Z_retrieval-v1/summary.md)). nDCG@10, document-level
ranking from the top 30 chunk hits. English datasets use bge-small-en-v1.5; MIRACL uses the
multilingual potion-multilingual-128M static embeddings and has no reranker variant (the
MiniLM reranker is English-only):

| Dataset | Docs | Queries | BM25 | Dense | Hybrid (RRF) | Hybrid + rerank |
|---|---:|---:|---:|---:|---:|---:|
| SciFact | 5,183 | 300 | 0.665 | **0.719** | 0.712 | 0.705 |
| NFCorpus | 3,633 | 323 | 0.299 | 0.344 | 0.359 | **0.368** |
| ArguAna | 8,674 | 1,406 | 0.418 | **0.599** | 0.548 | 0.427 |
| SCIDOCS | 25,657 | 1,000 | 0.147 | **0.198** | 0.190 | 0.177 |
| MIRACL Swahili | 131,924 | 482 | **0.422** | 0.201 | 0.368 | - |
| MIRACL Yoruba | 49,043 | 119 | **0.505** | 0.286 | 0.422 | - |

On the four English datasets every dense-based variant beats BM25 (paired randomization test,
Holm-adjusted p < 0.05), except the reranker on ArguAna, probably because its task (finding the counter-argument)
does not suit a cross-encoder trained on question relevance. On Swahili and Yoruba BM25 is clearly
best: the static multilingual embeddings appear weak there, and hybrid fusion only partly recovers. A rerun
reproduces the metrics exactly (`benchmark compare` on SciFact and NFCorpus).

A transformer encoder fixes the multilingual gap. The `multilingual-v2` suite
([report](../../benchmarks/reports/20261204T054510Z_multilingual-v2/summary.md)) adds
`intfloat/multilingual-e5-small` (118M parameters, loaded from its ONNX export):

| Dataset | BM25 | Dense potion | Hybrid potion | Dense e5 | Hybrid e5 |
|---|---:|---:|---:|---:|---:|
| MIRACL Swahili | 0.422 | 0.201 | 0.368 | **0.681** | 0.610 |
| MIRACL Yoruba | 0.505 | 0.286 | 0.422 | 0.460 | **0.633** |

Hybrid retrieval with e5 beats BM25 on both languages (+0.188 and +0.128, Holm-adjusted
p < 0.001). Dense e5 is best on Swahili but not distinguishable from BM25 on Yoruba, where
fusion with BM25 adds 0.17. Indexing with e5 is about six times slower than with the static model
(23 chunks/s on Swahili). The [configuration guide](../guides/configuration.md#multilingual-collections)
shows the settings.

**Chunking on long documents** (Qasper: 416 NLP papers, mean 3,360 words, 1,309 questions with
annotated evidence paragraphs; [report](../../benchmarks/reports/20261203T214130Z_chunking-v1/summary.md)). Share of the evidence text inside the
first 1,024 tokens of retrieved chunks, searching within the question's paper:

| Chunking (256 tokens unless noted) | BM25 | Dense | Hybrid |
|---|---:|---:|---:|
| Fixed 128 / 256 / 512 | 0.619 / 0.602 / 0.548 | 0.694 / 0.657 / 0.595 | 0.699 / 0.662 / 0.604 |
| Recursive (default) | 0.651 | 0.720 | 0.726 |
| Recursive without contextual headers | 0.641 | 0.713 | 0.725 |
| Sentence | 0.604 | 0.677 | 0.674 |
| Paragraph | 0.651 | 0.721 | 0.727 |
| Structure (sections) | 0.677 | **0.762** | 0.753 |
| Structure, 512 tokens | 0.631 | 0.734 | 0.719 |

Structure-aware 256-token chunks beat the default with dense (+0.035) and hybrid (+0.027)
retrieval (Holm-adjusted p < 0.05); the gain is largest at small budgets (0.419 against 0.355
within 256 tokens, hybrid). Fixed and sentence chunks are worse; paragraph chunks behave like the
default. Searching all 416 papers instead, the right paper is in the top 10 for only about half of
the questions (they ask about "their model" or "the dataset" without naming the paper), and
evidence recall drops to between 0.13 and 0.25.

**Query routing and retrieval depth.** `retrieval.mode = "auto"` (a rule on the query's form)
matches hybrid on five suite datasets and beats it on ArguAna (+0.051 nDCG@10), whose long queries
it sends to dense retrieval. It routes almost no queries to BM25 (one in Swahili), although BM25
is best on Swahili and Yoruba. On Qasper, adaptive depth returns fewer hits when relevance drops
but finds no more evidence per token than a fixed `top_k`
([report](../../benchmarks/reports/20261204T004310Z_qasper-depth/summary.md)); the reranker adds +0.044 evidence recall at five hits.
Both features stay off by default.

**Context allocation.** With hybrid retrieval of 20 hits per question on Qasper, the per-document
cap of 3 limited the context inside one paper to about 610 tokens whatever the budget: removing
it raises the evidence in the context from 0.59 to 0.72 at 1,024 tokens and to 0.89 at 2,048. The
cap now applies only when the hits come from several documents. Extractive compression (keeping
the query-relevant sentences of more chunks) did not beat whole chunks at any budget and stays
off ([report](../../benchmarks/reports/20261204T014009Z_qasper-context/summary.md)).

**Entailment citation checking.** On SciFact claims and the abstracts cited for them (339
held-out pairs), a local NLI model (`cross-encoder/nli-deberta-v3-xsmall`, ONNX, sentence
windows) separates supporting citations from contradicting or unrelated ones better than lexical
support: AUROC 0.839 against 0.753 (+0.086 [+0.030, +0.146]). At the threshold chosen on the
training claims it accepts 69% of supported citations and flags 78% of contradicted ones, at
about 0.35 s per citation on CPU. Larger models were not distinguishable from it. The check is
opt-in (`grounding.entailment = "onnx"`)
([report](../../benchmarks/reports/20261204T030301Z_entailment-scifact/summary.md)).

**BEIR SciFact, earlier detailed run** (test split, 5,183 abstracts, 300 queries; dataset
downloaded separately, CC BY-NC 2.0). 95% bootstrap intervals over queries:

| Variant | nDCG@10 [95% CI] | Recall@10 | p50 retrieval latency |
|---|---:|---:|---:|
| BM25 | 0.665 [0.620, 0.711] | 0.781 | 200 ms |
| Dense, bge-small-en-v1.5 | 0.719 [0.675, 0.762] | 0.840 | 32 ms |
| Hybrid (RRF) | 0.712 [0.670, 0.755] | 0.845 | 211 ms |
| Hybrid + MiniLM-L6 reranker | 0.705 [0.663, 0.747] | 0.842 | 1,366 ms |
| Hybrid, fixed 128-token chunks | 0.723 [0.681, 0.765] | 0.853 | 325 ms |

Dense and hybrid variants beat BM25 (paired differences exclude zero); differences among the
dense-based variants are not distinguishable on 300 queries. The general-domain reranker did not
help on this scientific dataset. The latencies above were measured before the in-memory BM25
index: the sparse stage now takes about 1 ms at this size (see below).

**BM25 at scale** (SciFact corpus repeated up to 13 times, sparse stage only, 300 queries,
`scripts/bench_bm25.py`):

| Chunks | Postings | Query p50 / p95 | Query after a write p50 / max | Full rebuild | Per-query SQL (before) |
|---:|---:|---:|---:|---:|---:|
| 7.6k | 0.8M | 0.9 / 1.3 ms | 2.2 / 10 ms | 1.3 s | 203 ms |
| 99k | 10.2M | 4.9 / 8.2 ms | 6.1 / 14 ms | 13.1 s | 3,012 ms |

Rankings are identical to BM25 computed directly in SQL for all 300 queries (bitwise-equal
scores), also after 200 interleaved writes. A full rebuild happens only on the first query after
start-up or after a write by another process.

**Answer quality on Qasper** (`qasper-qa`, 300 test questions about NLP papers: 221
answerable, 79 that every annotator marked unanswerable; each asked about its own paper; hybrid
retrieval, the default context budget, temperature 0, through Ollama;
[report](../../benchmarks/reports/20261204T112356Z_qasper-answers/summary.md)):

| Model | Token F1 | Contains answer | False abstention | Correct abstention | Answers without citations | Entailed citations | Generation p50 |
|---|---:|---:|---:|---:|---:|---:|---:|
| qwen2.5:3b | 0.252 | 0.403 | 11.8% | 51.9% | 65.2% | 40.4% | 5.1 s |
| qwen2.5:7b | 0.262 | 0.480 | 9.5% | 59.5% | 0.9% | 43.8% | 13.0 s |

The 7B model contains the reference answer more often (+0.077 [+0.023, +0.131], paired
randomization p = 0.010) and nearly always cites its sources, where the 3B model leaves the
markers out of two answers in three. Token F1, the abstention rates and the entailed-citation
rate do not differ measurably on this sample. Both models decline only about half of the
unanswerable questions, and fewer than half of their citations are entailed by the cited
passage. Token F1 against Qasper's free-form references is low for both and understates correct
paraphrases; no model judges the answers. Generation ran on a consumer GPU (Radeon RX 6600 XT,
8 GB); a rerun reproduced the 3B results exactly.

**Multi-step retrieval on HotpotQA** (500 questions from the distractor dev set, each searching
all 66,635 paragraphs of the pooled set; hybrid retrieval, top 10; the same model writes the
follow-up query and the answer;
[report](../../benchmarks/reports/20261204T190017Z_hotpotqa-multistep/summary.md)). complete@k is the
share of questions with both supporting paragraphs in the top k:

| Model | Retrieval | complete@10 | complete@5 | Contains answer | Retrieval p50 |
|---|---|---:|---:|---:|---:|
| qwen2.5:3b | single-step | 0.780 | 0.654 | 0.456 | 0.17 s |
| qwen2.5:3b | multi-step | 0.794 | 0.674 | 0.456 | 1.5 s |
| qwen2.5:7b | single-step | 0.780 | 0.654 | 0.540 | 0.17 s |
| qwen2.5:7b | multi-step | 0.796 | 0.698 | 0.560 | 3.2 s |

The follow-up query finds the missing paragraph for a few bridge questions (the second fact is
about an entity named only in the first paragraph): complete@10 rises by 1.4 points with the 3B
model (9 questions gained, 2 lost; paired randomization p = 0.064) and by 1.6 points with the 7B
model (9 gained, 1 lost; p = 0.021). With the 7B model the second paragraph also ranks higher
(complete@5 +4.4 points, p < 0.001) and answers contain the reference slightly more often (+2.0
points, p = 0.053). Comparison questions name both entities and are already complete for 105 of
106 with one round. The cost is one model call per question, which takes retrieval from 0.17 s
to 1.5 s (3B) or 3.2 s (7B) on the GPU, so multi-step retrieval stays opt-in.

**Multi-step retrieval on MuSiQue** (500 questions from MuSiQue-Ans dev, each needing two, three
or four supporting paragraphs and searching all 21,100 paragraphs of the pooled set; otherwise as
on HotpotQA;
[report](../../benchmarks/reports/20261206T054241Z_musique-multistep/summary.md)):

| Model | Retrieval | complete@10 | 2-hop | 3-hop | 4-hop | Recall@10 | Retrieval p50 |
|---|---|---:|---:|---:|---:|---:|---:|
| either | single-step | 0.228 | 0.341 | 0.143 | 0.000 | 0.585 | 0.07 s |
| qwen2.5:3b | up to 2 rounds | 0.238 | 0.363 | 0.136 | 0.000 | 0.592 | 1.4 s |
| qwen2.5:3b | up to 3 rounds | 0.240 | 0.367 | 0.136 | 0.000 | 0.591 | 1.8 s |
| qwen2.5:7b | up to 2 rounds | 0.246 | 0.367 | 0.156 | 0.000 | 0.595 | 2.2 s |
| qwen2.5:7b | up to 3 rounds | 0.248 | 0.370 | 0.156 | 0.000 | 0.597 | 2.3 s |

MuSiQue is much harder than HotpotQA for this pipeline: one round finds every supporting
paragraph for a third of the 2-hop questions, a seventh of the 3-hop ones and none of the 76
4-hop ones. Follow-up queries help little. With the 7B model complete@10 rises by 1.8 points (9
questions gained, none lost; p = 0.004), although the model writes a follow-up for only 47 of the
500 questions. The 3B model writes one for 284, gains 9 and loses 4 (+1.0 point, p = 0.27). A
third round adds one question for either model, and nothing helps on 4-hop questions. Answers
contain the reference for 12–17% of the questions. The default stays one follow-up round, off.

**Graph expansion on MuSiQue and HotpotQA** (the same 500-question samples; after retrieval,
the chunks that the top 3 hits name, or that name them, are scored by their links and their BM25
match with the question, and the best 2 are placed at ranks 2 and 4; no model;
[MuSiQue report](../../benchmarks/reports/20261206T120229Z_musique-graph/summary.md),
[HotpotQA report](../../benchmarks/reports/20261206T140805Z_hotpotqa-graph/summary.md)):

| Dataset | Retrieval | complete@10 | complete@5 | MRR@10 | Retrieval p50 |
|---|---|---:|---:|---:|---:|
| MuSiQue | single-step | 0.228 | 0.150 | 0.768 | 0.06 s |
| MuSiQue | multi-step (qwen2.5:7b) | 0.246 | 0.162 | 0.772 | 2.2 s |
| MuSiQue | graph expansion | 0.286 | 0.214 | 0.752 | 0.06 s |
| MuSiQue | multi-step + graph | 0.304 | 0.220 | 0.755 | 2.0 s |
| HotpotQA | single-step | 0.780 | 0.654 | 0.925 | 0.17 s |
| HotpotQA | multi-step (qwen2.5:7b) | 0.796 | 0.698 | 0.926 | 3.2 s |
| HotpotQA | graph expansion | 0.852 | 0.736 | 0.916 | 0.18 s |

Graph expansion finds the paragraph about an entity the first paragraph names ("the author of
The Red Tree"): complete@10 rises by 5.8 points on MuSiQue (38 questions gained, 9 lost) and 7.2
on HotpotQA (40 gained, 4 lost), p < 0.001 for both, 3 and 4.5 times the gain of a follow-up
query and without a model call. The settings were chosen on MuSiQue development questions, so
HotpotQA is out of sample. The losses are supporting paragraphs at rank 9 or 10 pushed out by the
two placed chunks, and the same shift costs one to two points of MRR@10. On single-hop questions
(SciFact, NFCorpus) nDCG@10 fell by 0.7 and 1.1 points, so graph expansion stays opt-in. The
graph is built in memory on the first query after a write: 4.7 s for 21,523 chunks, 26 s for
68,257.

**Graph expansion placement** (the same samples, retrieval only; the default now places one
linked chunk at rank 6 and leaves the first five hits alone, chosen on MuSiQue and NFCorpus
development questions; reports:
[MuSiQue](../../benchmarks/reports/20261206T181754Z_musique-placement/summary.md),
[HotpotQA](../../benchmarks/reports/20261206T184531Z_hotpotqa-placement/summary.md),
[SciFact](../../benchmarks/reports/20261206T180222Z_scifact-placement/summary.md),
[NFCorpus](../../benchmarks/reports/20261206T175217Z_nfcorpus-placement/summary.md)):

| Placement | MuSiQue complete@10 | HotpotQA complete@10 | MRR@10 change (four sets) | SciFact nDCG@10 | NFCorpus nDCG@10 |
|---|---:|---:|---:|---:|---:|
| no graph expansion | 0.228 | 0.780 | – | 0.712 | 0.359 |
| two chunks at ranks 2 and 4 | 0.288 | 0.852 | −0.5 to −1.6 points | 0.705 | 0.348 |
| one chunk at rank 6 (default) | 0.268 | 0.834 | ±0.0 | 0.712 | 0.358 |

The rank-6 placement keeps two thirds of the multi-hop gain (p < 0.001 on both sets) and costs
nothing measurable on single-hop questions, but no longer helps within the top 5. At the
default `top_k` of 5 the placed chunk takes rank 5: complete@5 rose from 0.148 to 0.190 on
MuSiQue and from 0.654 to 0.752 on HotpotQA (p < 0.001), but nDCG@5 fell by 0.67 points on
NFCorpus (p = 0.019) and HotpotQA comparison questions lost 1.9 points, so graph expansion stays
off by default (reports:
[MuSiQue](../../benchmarks/reports/20261207T100212Z_musique-default/summary.md),
[HotpotQA](../../benchmarks/reports/20261207T102701Z_hotpotqa-default/summary.md),
[SciFact](../../benchmarks/reports/20261207T122427Z_scifact-default/summary.md),
[NFCorpus](../../benchmarks/reports/20261207T124458Z_nfcorpus-default/summary.md)). The engine's
writes update the graph in place, so only the first graph query of a collection waits for a
build ([upkeep report](../../benchmarks/reports/20261207_graph-upkeep/summary.md)).

**Graph expansion on by default** (the same samples and `top_k` 5; reports:
[MuSiQue](../../benchmarks/reports/20261209T132240Z_musique-protect/summary.md),
[HotpotQA](../../benchmarks/reports/20261209T135003Z_hotpotqa-protect/summary.md),
[SciFact](../../benchmarks/reports/20261209T152239Z_scifact-protect/summary.md),
[NFCorpus](../../benchmarks/reports/20261209T153707Z_nfcorpus-protect/summary.md)). Two settings
chosen on development questions remove those losses: a linked chunk is placed only if the top
hits are about it or mention what it is about (`min_about_link` 8), and a hit whose title the
question names is never pushed out (`protect_named`):

| Retrieval | MuSiQue complete@5 | HotpotQA complete@5 | HotpotQA comparison | SciFact nDCG@5 | NFCorpus nDCG@5 |
|---|---:|---:|---:|---:|---:|
| no graph expansion | 0.148 | 0.654 | 0.925 | 0.677 | 0.357 |
| graph expansion (0.8.0 settings) | 0.190 | 0.752 | 0.906 | 0.679 | 0.351 |
| graph expansion (default) | 0.196 | 0.778 | 0.934 | 0.677 | 0.358 |

Both multi-hop gains are significant (p < 0.001), no question type falls, SciFact is identical
query by query and NFCorpus changes on one query, so graph expansion is now on by default. These
samples also decided the earlier attempts, so the default was then checked on 1,000 HotpotQA
questions no experiment had used: complete@5 rose from 0.627 to 0.748 (p < 0.001), bridge
questions by 14.8 points and comparison questions by 0.5
([report](../../benchmarks/reports/20261209T185207Z_hotpotqa-fresh/summary.md); experiment log, 2026-12-10).
A full rerun under 0.10.0 gave the same 1,000 rankings in both variants
([report](../../benchmarks/reports/20261231T211058Z_hotpotqa-fresh/summary.md)).

**Graph expansion on 2WikiMultihopQA** (1,000 dev questions, 54,957 paragraphs, `top_k` 5, a dataset
no setting was chosen on, with the rule fixed before it was downloaded;
[report](../../benchmarks/reports/20270101T070832Z_2wikimultihopqa/summary.md)):

| complete@5 by question type | Questions | No graph | Graph expansion | Gained / lost |
|---|---:|---:|---:|---:|
| compositional | 389 | 0.231 | 0.571 | 136 / 4 |
| inference | 136 | 0.294 | 0.522 | 33 / 2 |
| comparison | 253 | 0.960 | 0.960 | 0 / 0 |
| bridge_comparison | 222 | 0.000 | 0.018 | 4 / 0 |
| all | 1,000 | 0.373 | 0.540 | 173 / 6 |

The overall gain is significant (p < 0.001) and no type loses. Bridge-comparison questions need four
paragraphs in the top 5 and the graph places at most one, so they stay near zero (the change is not
significant, p = 0.12). The questions are generated from Wikidata relations between the entities of
Wikipedia pages, which suits a method that follows entity links, so the gain may be smaller on other
documents (experiment log, 2027-01-01).

**Answerability check on Qasper** (the same 300 questions; before answering, the model is asked
whether the sources state the answer, and the query abstains if it says no;
[report](../../benchmarks/reports/20261205T074435Z_qasper-abstention/summary.md)):

| Model | Check | Correct abstention | False abstention | Contains answer | Model time p50 |
|---|---|---:|---:|---:|---:|
| qwen2.5:3b | off | 51.9% | 11.8% | 0.403 | 5.1 s |
| qwen2.5:3b | on | 94.9% | 65.2% | 0.154 | 4.7 s |
| qwen2.5:7b | off | 59.5% | 9.5% | 0.480 | 13.0 s |
| qwen2.5:7b | on | 74.7% | 15.4% | 0.462 | 11.3 s |

With the 7B model the check declines 15 points more of the unanswerable questions (paired
randomization p = 0.001) and 6 points more of the answerable ones (p = 0.001); of those 13
answerable questions the model had answered only 3 correctly, so answer accuracy barely moves
(−0.018, p = 0.125). The 3B model replies NO to most questions, so the check is not useful with
it. The check was tuned on the Qasper dev split, never on these questions, and stays opt-in
(`grounding.answerability_check`). Query time did not grow because Ollama reuses the processed
prompt for the answer.

The bundled **smoke corpus** (17 documents written for this project, 27 judged plus 3
unanswerable queries) saturates — most variants score 1.0 — and only checks that the pipeline and
metrics behave.

Answer-level run on the smoke corpus with `qwen2.5:3b` through Ollama (hybrid + reranking, temperature 0): the
reference answer string appeared in 18 of 27 answers (abstentions count as misses), all 3
unanswerable questions were declined, and every cited marker referred to a provided source. These
string-matching metrics are a coarse signal; see
[docs/research/experiment-log.md](experiment-log.md) for the per-query analysis.
