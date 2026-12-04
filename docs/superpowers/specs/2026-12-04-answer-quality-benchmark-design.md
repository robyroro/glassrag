# Answer-quality benchmark on Qasper — design

Date: 2026-12-04. Status: decided (v0.4.0 item). Roadmap line: "Answer-quality benchmark".

## Question

The benchmarks so far measure retrieval and what reaches the context. None measures the answers a
local model writes from that context: whether they are right, whether the model declines when the
paper does not answer the question, and whether its citations hold up. What do two small local
models achieve end to end on Qasper, and is the difference between them real?

## Dataset

Qasper test questions are asked about one paper each; annotators answered them from the full text
or marked them unanswerable. The current `qasper` conversion keeps only answerable questions with
evidence. A new catalog entry, `qasper-qa`, converts the same pinned download:

- answerable questions as in `qasper` (answers, evidence, the paper as the judged document);
- unanswerable questions: every annotator marked the question unanswerable. They get
  `answerable: false`, no relevance judgments, and the paper in `metadata.document`.

Questions with some annotators answering without evidence and none unanswerable are dropped, as
in `qasper`. `qasper` itself is unchanged, so earlier reports keep their fingerprint.

The dataset format gains an optional `metadata.document`: the corpus ID the "document" scope
restricts a query to when it has no judged document. The runner's document scope uses the judged
documents first, then `metadata.document`, and skips the query otherwise (as now).

## Sample

`qasper-qa` has 1,389 questions: 1,310 answerable and 79 unanswerable. Two models on a CPU take tens of seconds per
answer, so the run uses a fixed sample of 300 questions. `max_queries` sampling becomes
stratified when a dataset has unanswerable questions: a new `unanswerable_queries` setting fixes
how many of the sample are unanswerable (default: their share of the dataset). The run takes all
79 unanswerable questions and 221 answerable ones. With all-answerable datasets the sample is drawn
exactly as before, so existing configurations select the same queries.

## Run

- Scope: document (the question's paper only), as in Qasper's task. Hybrid retrieval, recursive
  chunks of 256 tokens, the default context assembly and budget.
- Models: `qwen2.5:3b` and `qwen3:4b` through Ollama, temperature 0, at most 256 answer tokens.
  qwen3 runs with thinking off: `generation.think` (new, Ollama only) sends Ollama's `think`
  flag; unset keeps the model's default.
- Changed after the first run: the installed `qwen3:4b` tag is a thinking-only build (its
  template always opens `<think>`), so with thinking off its reasoning lands in the answer and
  fills the 256 tokens; with thinking on it needs about a minute per answer. The second model is
  `qwen2.5:7b` instead, which also makes the comparison one of model size within one family.
  `generation.think` stays: it works for hybrid thinking models.
- Citation entailment on (`grounding.entailment = "onnx"`, the xsmall model, threshold 0.09),
  not enforced, so it measures without changing the answers.

## Metrics

Already computed by the runner: answer token F1, exact match and containment on answerable
questions (an abstention scores 0); false abstention rate (answerable), correct abstention rate
(unanswerable); citation validity; entailed citation rate; latency and tokens.

Paired tests between the two models: the report loader adds per-question answer scores
(`token_f1`, `exact_match`, `contains_answer`, and `correct_abstention`/`false_abstention` as
0/1 on the questions they apply to) to the per-query metrics, so `rag-engine benchmark compare
--metric token_f1 --base-variant ... --new-variant ...` gives the bootstrap interval and
randomization p-value it gives for retrieval metrics.

Metrics stay deterministic string comparisons: no model judges the answers. Token F1 against
Qasper's free-form references understates correct paraphrases; the report says so.

## Out of scope

- Larger models (no GPU here), LLM-as-judge scoring, prompt tuning.
- Changing the abstention rule or the prompt; the benchmark measures the current behaviour.

## Acceptance

- `qasper-qa` in the catalog with its fingerprint; conversion and document-scope fallback tested.
- Stratified sampling tested, including that all-answerable datasets sample as before.
- `generation.think` tested at the payload level; report loader answer metrics tested.
- Report committed under `benchmarks/reports/`, results in README and the experiment log, with
  the paired comparison.
