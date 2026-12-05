# Abstention on unanswerable questions — design

Date: 2026-12-05. Status: decided (second v0.6.0 item). Builds on the answer-quality
benchmark (`qasper-qa`, 2026-12-04), which found that qwen2.5:3b and qwen2.5:7b decline only
about half of the Qasper questions their paper does not answer (51.9% and 59.5%), and on the
entailment checker.

## Question

The grounded-answer prompt already tells the model to reply `INSUFFICIENT_EVIDENCE` when the
sources do not contain the answer. Small local models often answer anyway: a paper usually
discusses the topic of the question without stating the answer ("Do they evaluate on X?"), and
the model fills the gap. Can the engine decline more of these questions without declining
answerable ones, and what does it cost?

Success: more correct abstentions on unanswerable questions, false abstentions on answerable ones
not measurably higher, and answer accuracy (contains-answer) not measurably lower, on the
`qasper-qa` test sample used for the baseline.

## Data and method

Tuning uses only the Qasper **dev** split (`qasper-qa-dev`, new catalog entry: the
`qasper-train-dev-v0.3.tgz` archive from the same host, member `qasper-dev-v0.3.json`; 281 papers,
952 questions, 60 that every annotator marked unanswerable). Development runs sample all 60
unanswerable dev questions and 100 answerable ones (seed 7), each asked about its own paper with
the benchmark's retrieval settings (bge-small-en-v1.5, recursive 256-token chunks, hybrid, top 8,
default context budget). The test sample (`qasper-answers.toml`: 300 questions, all 79
unanswerable) is run once, at the end, with the chosen settings, and compared query by query
with the baseline report `20261204T112356Z_qasper-answers`.

## Candidates

### Retrieval-score gate (rejected)

Decline before generation when the best passage scores low. On all 952 dev questions, the top
score separates unanswerable from answerable questions poorly (AUROC for "low score means
unanswerable"): cross-encoder rerank 0.634, dense cosine 0.579, BM25 0.499. A rerank threshold
that declines 20% of the unanswerable questions also declines 10% of the answerable ones. Within
one paper, the passages about the question's topic score high whether or not they answer it.

### Stricter answer prompt (rejected)

The prompt's abstain rule (rule 5 of the system prompt) was repeated at the end of the user
message, after the question, where small models attend most ("tail"), and in a longer form that
adds "a paper often discusses the topic of a question without answering it" ("tail2"). On the
development sample (60 unanswerable, 100 answerable dev questions):

| Model, prompt | Correct abstention | False abstention | Contains answer |
|---|---:|---:|---:|
| qwen2.5:3b, current | 26/60 | 16/100 | 32/100 |
| qwen2.5:3b, tail | 50/60 | 49/100 | 22/100 |
| qwen2.5:3b, tail2 | 53/60 | 65/100 | 17/100 |
| qwen2.5:7b, current | 26/60 | 11/100 | 42/100 |
| qwen2.5:7b, tail | 53/60 | 41/100 | 28/100 |

Both prompts move along the same trade-off rather than improving it: for each unanswerable
question they newly decline, they also decline about one answerable question, and answer
accuracy falls by 10 to 15 points. The default prompt is unchanged.

### Answerability check (chosen, opt-in)

Before answering, the engine sends the same messages as the answer (system prompt, numbered
sources, question) with one more instruction appended: "Do the sources above state the answer to
the question? Reply YES if they state it, NO if they do not. Reply with one word." (temperature 0,
at most 4 tokens). A reply starting with NO, NONE or `INSUFFICIENT_EVIDENCE` makes the query
abstain without generating the answer; anything else, including an unclear reply, answers as
usual. On the development sample:

| Model | Correct abstention | False abstention | Contains answer |
|---|---:|---:|---:|
| qwen2.5:3b, without | 26/60 | 16/100 | 32/100 |
| qwen2.5:3b, with check | 57/60 | 64/100 | 17/100 |
| qwen2.5:7b, without | 26/60 | 11/100 | 42/100 |
| qwen2.5:7b, with check | 36/60 | 18/100 | 40/100 |

With qwen2.5:7b the check declined 10 more unanswerable questions and 7 more answerable ones, of
which the model had answered only 2 correctly: most of the answerable questions it declines were
being answered wrongly. With qwen2.5:3b the check replied NO to most questions and is not useful.
The check is therefore off by default (`grounding.answerability_check = false`), can be turned on
per configuration or per request (`answerability_check` on `/query`, the SDKs,
`--check-answerable` in the CLI), and the guide says to measure it with the model in use. It
costs one more model call per question with a short reply; its reply and latency are recorded on
the answer (`answer.answerability`).

The check reuses the answer prompt so the model sees exactly what it would answer from, and a
separate call (rather than asking for a verdict and the answer in one reply) keeps the answer
prompt and its parsing unchanged when the check is off.

### Label noise

Qasper's unanswerable questions are those every annotator marked unanswerable. Some of them read
as answerable from the paper (on the dev split: "What is the performance of their method?",
"What type of inflections are considered?"), probably because annotators read only part of the
paper or the answer is in a table. Correct abstention therefore cannot reach 100% without
declining answerable questions, whatever the method.

## Evaluation

`benchmarks/configurations/answers/qasper-abstention.toml`: the baseline configuration with the
check on, for both models. Each variant is compared query by query with the same model in the
baseline report (`benchmark compare`), on correct abstention, false abstention, contains-answer
and token F1. The defaults stay as they are unless the check helps without a measurable loss in
answer accuracy, and even then it stays opt-in because it adds a model call.

### Result

Report `benchmarks/reports/20261205T074435Z_qasper-abstention`, compared query by query with
`20261204T112356Z_qasper-answers`. qwen2.5:7b: correct abstention 59.5% to 74.7% (+0.152
[+0.076, +0.228], p = 0.001), false abstention 9.5% to 15.4% (+0.059 [+0.027, +0.095],
p = 0.001), contains-answer 0.480 to 0.462 (−0.018 [−0.036, −0.005], p = 0.125). qwen2.5:3b:
94.9%, 65.2% and 0.154, as on the dev split. The dev results held for both models. The check
stays off by default and is documented as model-dependent.

## Out of scope

- A dedicated answerability classifier or a fine-tuned model.
- Abstention calibrated from token probabilities (Ollama's chat API does not return them for
  every model).
- Changing the default answer prompt.
