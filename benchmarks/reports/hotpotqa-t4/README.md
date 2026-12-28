# HotpotQA answer and citation experiments on a Tesla T4

We evaluated the same 1,000 questions with and without graph expansion. With the graph,
Qwen answered 348 questions exactly after we separated inline citations. For 206 of those
answers, the two-step selector also picked exactly the two reference documents.

## Results

Each column counts questions out of 1,000. A success requires an exact answer after
normalization and the complete reference set with no extra documents. Both searches
use the same 1,000 questions. The 50-question pilot is part of this sample.

| How passages were selected | Hybrid (single) | Hybrid with graph (default) |
| --- | ---: | ---: |
| Alongside the answer (original) | 61 | 59 |
| Separate selection, variable count (current) | 80 | 92 |
| Two passages in one call (control) | 148 | 174 |
| Two passages in two calls (two_step) | 167 | 206 |

Retrieval supplied all required documents in 627 cases without the graph and 748 with it.
Answer exact match increased from 31.2% to 34.8%. The last three methods reuse the same
answers and ranked passages. They change only the citations. The adjusted evaluator splits
valid trailing passage numbers from single-line answers. The strict evaluator preserves
the entire first line. Under strict scoring, control and two_step scored 105 and 122
without the graph, and 120 and 148 with the graph.

The primary paired comparison is two_step against control. With the graph, two_step gained
56 cases and lost 24 (+3.2 percentage points). Without the graph it gained 40 and lost 21
(+1.9 points). On the graph rankings the bridge subset went from 138 to 173 out of 810,
and the comparison subset went from 36 to 33 out of 190. The two-step calls took 33 min
8 s in aggregate on T4, compared with 19 min 15 s for control, excluding model loading.

Both new methods use the HotpotQA question type and require two distinct sources for
each attempted answer. All questions in this sample have two reference documents.
The original separate selector could abstain. A forced pair can include an irrelevant
source when evidence is missing. Document ID agreement alone cannot establish that the
passages support every claim. These experiments reuse a development split and compare
methods developed after inspecting earlier runs.

[All scores and subsets](dual/scores.csv) · [Paired gains, losses and exact two-sided McNemar tests](dual/comparison.csv)

## Run in Colab

Select a T4 GPU and choose **Run all**. The notebooks use Romanian instructions
and English model prompts. Each loads its own inputs and verifies their SHA-256 hashes.
Later runs fetch earlier predictions from this report. You can run the last notebook
directly. Drive checkpoints are optional.

1. [Pilot (50 questions)](../../notebooks/glassrag_hotpotqa_50_T4.ipynb) · [Open in Colab](https://colab.research.google.com/github/robyroro/glassrag/blob/main/benchmarks/notebooks/glassrag_hotpotqa_50_T4.ipynb) · [Results](pilot/summary.json)
2. [Answer generation (1,000 questions)](../../notebooks/glassrag_hotpotqa_1000_T4.ipynb) · [Open in Colab](https://colab.research.google.com/github/robyroro/glassrag/blob/main/benchmarks/notebooks/glassrag_hotpotqa_1000_T4.ipynb) · [Results](answers/summary.json)
3. [Separate citation selection](../../notebooks/glassrag_hotpotqa_citations_1000_T4.ipynb) · [Open in Colab](https://colab.research.google.com/github/robyroro/glassrag/blob/main/benchmarks/notebooks/glassrag_hotpotqa_citations_1000_T4.ipynb) · [Results](citations/summary.json)
4. [Two passages in one or two steps](../../notebooks/glassrag_hotpotqa_two_step_1000_T4.ipynb) · [Open in Colab](https://colab.research.google.com/github/robyroro/glassrag/blob/main/benchmarks/notebooks/glassrag_hotpotqa_two_step_1000_T4.ipynb) · [Results](dual/summary.json)

The archived [retrieval rankings](../20261209T185207Z_hotpotqa-fresh/per_query.jsonl) fix passage order for
both variants. The notebooks reconstruct the evaluation input from the pinned HotpotQA
download in the [dataset catalog](../../datasets/README.md). Identical contexts share
one prediction. The full answer run reused 72 pilot generations and added 1,463.
The first citation run reused the answers and selected sources for 1,138 unique
prompts. The other 397 were abstentions. The final experiment made 3,414 calls
across the same 1,138 prompts. Its timer covers prompt preparation and decoding.
GPU time and exact output can vary between Colab sessions.

## Inspect the files

Each directory contains the original summary, settings and raw predictions keyed by
prompt hash. In answers.jsonl, use the question ID and retrieval variant to join runs.
The final file has one row per question, variant and scoring rule. Filter it by evaluation
(strict or adjusted) before counting. For the adjusted scores, the joint indicator is
one when both answer and citation set match. In the first two directories the answer
metric is called em and the citation metric is citation_exact.

The public export omits the benchmark questions, reference answers and passage texts.
Recreate them with the data cell in a notebook. The original Colab downloads also
contain review files with passages for manual checks. [Archive hashes](archives.json)
identify the original ZIPs, including those local review files.

## Attribution

HotpotQA is by Yang et al. (2018). See the [paper](https://aclanthology.org/D18-1259/),
[dataset](https://hotpotqa.github.io/) and [CC BY-SA 4.0 license](https://creativecommons.org/licenses/by-sa/4.0/).
The model is [Qwen2.5-7B-Instruct](https://huggingface.co/Qwen/Qwen2.5-7B-Instruct).
The settings files record the model revision, quantization and package versions.
