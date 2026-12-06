# Multi-step retrieval on MuSiQue — design

Date: 2026-12-05. Status: decided (first v0.7.0 item). Builds on multi-step retrieval
(`2026-12-04-multi-step-retrieval-design.md`) and its HotpotQA run, which ends with "Measure
multi-step retrieval ... on MuSiQue or 2WikiMultiHopQA, whose questions need more than two hops"
(experiment log, next experiments 7).

## Question

On HotpotQA one follow-up round raised complete@10 by 1.4–1.6 points, all on bridge questions;
the first round already finds both paragraphs for most questions. MuSiQue was built so that a
question cannot be answered from one paragraph and its hops cannot be skipped, and a third of its
questions need three or four paragraphs. Does multi-step retrieval help more there, do the extra
rounds that HotpotQA did not need (`max_steps` 3 or 4) pay off on 3- and 4-hop questions, and
should the default change?

## Dataset: MuSiQue-Ans (dev)

MuSiQue (Trivedi et al., TACL 2022, CC BY 4.0) composes 2- to 4-hop questions from single-hop
Wikipedia questions. MuSiQue-Ans dev has 2,417 answerable questions (1,252 two-hop, 760
three-hop, 405 four-hop; the ID prefix `2hop`, `3hop1`, `3hop2`, `4hop1`–`4hop3` names the
shape), each with 20 paragraphs (17–19 for 16 questions) of which 2–4 are supporting. The test
split has no public labels.

The catalog entry `musique` pools the paragraphs of all dev questions into one corpus of 21,100
distinct paragraphs (ID: hash of title and text, `mq-` prefix, since titles repeat with other
texts), so every question searches all of them. The supporting paragraphs are the relevance
judgments (6,404), the answer and its aliases are the reference answers, and `metadata.type` is
the hop count (`2-hop`, `3-hop`, `4-hop`; `scripts/multihop_analysis.py` breaks results down by
it), `metadata.shape` the ID prefix. The converter rejects records with an unknown hop count, no
supporting paragraph or `answerable: false`.

The authors distribute the data from Google Drive, which has no stable file URL. The entry
downloads `musique_ans_v1.0_dev.jsonl` from a Hugging Face mirror (`dgslibisey/MuSiQue`) pinned to
a commit and verified by SHA-256; a second, independent mirror (`bdsaglam/musique`) holds a file
with the same hash, and the converted counts match the paper's dev statistics.

## Development slice

Prompt and round count are chosen on 120 dev questions drawn (seed 7) from the 1,917 questions
outside the evaluation sample (seed 13, 500 questions; no overlap), over the whole pooled corpus,
retrieval only, with both models. Compared: single-step; `max_steps` 2, 3 and 4 with the current
prompt; `max_steps` 3 and 4 with a prompt that says the question needs "a chain of two or more
facts, usually each in a different passage, where each fact leads to the next" instead of "two
facts". The prompt is kept unless the chain wording helps on the slice, since changing it would
also change HotpotQA behaviour. The evaluation sample is not looked at before its run.

## Run

`benchmarks/configurations/multihop/musique-multistep.toml`: 500 questions (seed 13), hybrid
retrieval with the default embedding model, `top_k` 10, k = 2, 5, 10, quota merge with
`follow_up_k` 3, the same model writing follow-up queries and answers (temperature 0). Variants
per model (qwen2.5:3b, qwen2.5:7b): single-step, multi-step with the default `max_steps` 2, and
multi-step with the round count chosen on the slice if it differs. Reported: complete@k, recall@k,
answer contains/token F1/exact match against the answer and its aliases, retrieval latency, per
hop count; paired tests from `rag-engine benchmark compare`.

## Decision rule

The default `max_steps` changes only if more rounds raise complete@10 on the evaluation sample
for both models without lowering it on 2-hop questions; multi-step stays off by default unless
its gain is clear at both model sizes (p < 0.05) and the latency is stated next to it. Either
way the result goes into the README, the experiment log and the configuration guide.

## Out of scope

2WikiMultiHopQA, upfront question decomposition, a separate model for follow-up queries, and
changing the merge (a placement that keeps the first round's top hits is a later experiment).
