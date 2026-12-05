# Multi-step (agentic) retrieval — design

Date: 2026-12-04. Status: decided (first v0.6.0 item). Roadmap line: "Agentic retrieval" (from
"Later"). Builds on the benchmark runner (answer metrics, paired comparisons) and on the routing
work, which left "query rewriting or decomposition (a model call per query)" out of scope.

## Question

Some questions need two facts that no single passage holds: "Which country is the director of
film X from?" needs the passage that names the director, then the passage about that person. One
retrieval with the question finds the first passage; the second one shares few words with the
question. Can a local model that reads the first results and writes a follow-up search query
find the missing passage, and does it improve the answers? What does it cost in latency?

## Decisions

### Iterative follow-up queries, not upfront decomposition

`retrieval.multi_step` runs retrieval in rounds:

1. Round 1 retrieves with the question, exactly as single-step retrieval does.
2. Before each further round, the generation model gets the question and the passages found so
   far, and replies with either one short search query for the most important missing fact or
   `NONE` when the passages suffice. The engine retrieves with that query.
3. It stops at `max_steps` rounds, on `NONE`, on an empty or unusable reply, on a query it has
   already run (case and spacing ignored), or when the model call fails (with a trace warning;
   the rounds done so far are kept).

Upfront decomposition (the model splits the question before any retrieval) was rejected: for
bridge questions the second query depends on what the first round found (the director's name),
which a model cannot know beforehand. Iterative querying covers comparison questions too ("Are A
and B both ...?": the follow-up asks for whichever of A and B is missing).

### Rounds are merged by quota (changed during development)

Each round produces a ranked list from the normal pipeline (mode, routing, filters, access groups,
reranking and adaptive depth all apply per round). The first design fused the rounds with RRF
(`k = retrieval.rrf_k`, equal weights). On the development slice (below) RRF lost more complete
retrievals than it gained: with `top_k` fixed, two or three rounds of ten hits each left only a
third of the slots to the first round, whose hits at ranks 6–10 were often one of the two
supporting paragraphs.

The default is now a quota merge: rounds take turns position by position (the first round's
best, then each follow-up round's best, then the first round's second, ...), but a follow-up
round contributes only its top `follow_up_k` (default 3) hits; the first round fills the rest of
`top_k`. A follow-up query targets one missing fact, so its first hits are the ones that matter.
`merge = "rrf"` remains as an option. The result is cut to `top_k` like single-step retrieval, so
both return the same number of hits and compare fairly.

Appending each round's new passages after the previous ones was rejected: with `top_k` fixed, the
first round's weaker hits would push out the second round's best hit, which is the one the
feature exists to find.

### The model sees short passages and a strict prompt

The prompt shows at most `context_passages` (default 6) passages, the best of each round first,
each cut to `passage_words` (default 120) words, with its document title. Small local models
follow a narrow instruction better than an open one: the reply must be the query alone or `NONE`.

The first prompt asked whether the passages contain every needed fact; `qwen2.5:3b` answered
`NONE` to all 80 development questions and all 60 questions of a first smoke run. The prompt now
states that such questions usually need two facts from two passages and asks which needed fact
is not stated, naming the person, place or work it is about; `NONE` stays allowed. A two-line
"Found: / Search:" format was also tried and stopped as often as the first prompt.

### Development slice and defaults

Prompt, merge and round count were chosen on 80 HotpotQA dev questions drawn (seed 7) from the
questions outside the evaluation sample (seed 13, 500 questions; no overlap), over a smaller
corpus (their own context paragraphs plus 3,000 random ones), with `qwen2.5:3b`. complete@10:
single-step 0.800; RRF over 2 rounds 0.775 (+4/−6 questions); quota merge with 2 rounds and
`follow_up_k` 2 or 3: 0.812; 3 rounds: 0.812 (`follow_up_k` 2) and 0.800 (3). The third round
mostly rephrased the second query, so `max_steps` defaults to 2 (one follow-up). These numbers
are too small to show a gain; they only ruled out RRF and the first prompt. The evaluation
sample was not looked at before its run.
The parser takes the first non-empty line, drops a `Query:`/`Search:` prefix, quotes and trailing
punctuation, and rejects replies over 200 characters. The call uses temperature 0 and at most
`max_query_tokens` (default 48) tokens. Passages are retrieved content, so a passage could steer
the follow-up query; the query only searches the same collection under the same filters and
access groups, so the worst case is a useless round (stated in the threat model).

### Same generation provider, opt-in, visible in the trace

The follow-up queries use the configured `[generation]` provider: no second model setting. The
feature is off by default (`retrieval.multi_step.enabled = false`); a request turns it on or off
with `multi_step: true|false` (API, SDKs, CLI `--multi-step/--single-step`). Asking for it without
a generation provider is a configuration error. `/retrieval` documents that it calls the model
when multi-step is on, and charges the key's daily query quota in that case, as `/query` does.

The trace keeps round 1's stages and adds a `multi_step` stage: the fused candidates and, per
round, the query, the number of hits and new hits, retrieval and generation latency, plus the stop
reason. The trace's total latency covers all rounds.

## Benchmark

### Dataset: HotpotQA distractor (dev)

HotpotQA (Yang et al., EMNLP 2018, CC BY-SA 4.0) has 7,405 dev questions (5,918 bridge, 1,487
comparison), each with exactly two supporting Wikipedia paragraphs and eight distractor
paragraphs chosen by lexical similarity. The catalog entry `hotpotqa` pools the paragraphs of all
dev questions into one corpus (66,635 distinct paragraphs; a paragraph's ID hashes its title and
text, since 54 titles occur with two texts), so every question searches all 66,635 paragraphs,
including other questions' distractors. The two supporting paragraphs are the relevance
judgments; the answer string is the reference answer; the question type is in `metadata.type`.

The original server (curtis.ml.cmu.edu) did not answer over HTTPS on 2026-12-04, and the fetcher
refuses plain HTTP. The entry downloads `hotpot_dev_distractor_v1.json` from a Hugging Face mirror
pinned to a commit and verified by SHA-256; the converted counts (7,405 questions, two supporting
paragraphs each, all present in the question's context) match the published dataset.

### Metric: both supporting paragraphs

A multi-hop question is answerable only when both paragraphs are retrieved. Recall@k averages
over the two; a new metric `complete@k` is 1 when every relevant document is in the top k (the
"all supporting" measure of multi-hop retrieval papers). It is added to every benchmark report;
for single-relevant-document queries it equals hit_rate@k. Only the benchmark runner computes
it (live evaluation and the console keep their metric set).

### Run

`benchmarks/configurations/multihop/hotpotqa-multistep.toml`: 500 questions (seed 13), whole
corpus, hybrid retrieval with the default embedding model, `top_k` 10, k = 2, 5, 10. Variants,
all with answers generated (temperature 0, 64 answer tokens):

- `single-3b`, `multi-3b`: `qwen2.5:3b`, multi-step off / on (`max_steps` 2, quota merge,
  `follow_up_k` 3);
- `single-7b`, `multi-7b`: `qwen2.5:7b`, the same.

Paired tests (`benchmark compare`) on complete@10, recall@10 and token F1 between single and
multi per model; a breakdown by question type (`scripts/multihop_analysis.py`, which also counts
rounds and stop reasons per variant). The defaults stay as they are (multi-step off) unless the
result shows a significant gain, and even then it stays opt-in because it adds model calls to
retrieval.

### Result

Report `benchmarks/reports/20261204T190017Z_hotpotqa-multistep`. complete@10 single-step 0.780;
multi-step 0.794 with `qwen2.5:3b` (+0.014 [+0.002, +0.028], p = 0.064; 9 questions gained, 2
lost) and 0.796 with `qwen2.5:7b` (+0.016 [+0.004, +0.030], p = 0.021; 9 gained, 1 lost), all on
bridge questions. With the 7B model complete@5 rose from 0.654 to 0.698 (p < 0.001) and answers
contained the reference slightly more often (0.540 to 0.560, p = 0.053). Retrieval p50 grew from
0.17 s to 1.5 s (3B) and 3.2 s (7B). The gain is small but consistent across both models, and the
cost is a model call per question, so the defaults stay as they are: multi-step off, opt-in per
configuration or request. Analysis in the experiment log.

## Out of scope

- A second, smaller model for follow-up queries; learned or fine-tuned query writers.
- Tool-using agents beyond retrieval (calculators, web search), answer-then-verify loops.
- Multi-step retrieval in the web console's controls (its trace view shows the new stage).
- Other multi-hop datasets (MuSiQue, 2WikiMultiHopQA).

## Acceptance

- `retrieval.multi_step` settings; request flag through API, Python and TypeScript SDKs and CLI.
- Unit tests: reply parsing, stop rules (NONE, repeat, max_steps, failure), RRF merge and cut,
  trace stage, configuration error without a generator, quota charge on `/retrieval`.
- `hotpotqa` in the catalog with its fingerprint; conversion tested on a small fixture.
- `complete@k` tested; the report committed under `benchmarks/reports/`; results in README,
  experiment log, CHANGELOG and ROADMAP; threat model note.
