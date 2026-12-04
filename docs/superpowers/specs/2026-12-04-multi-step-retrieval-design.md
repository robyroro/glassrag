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

### Rounds are merged with reciprocal rank fusion

Each round produces a ranked list from the normal pipeline (mode, routing, filters, access groups,
reranking and adaptive depth all apply per round). The final ranking fuses the rounds with RRF
(`k = retrieval.rrf_k`, equal weights), so the top passages of every round reach the top of the
list and a passage found by several rounds rises; ties keep round order. The result is cut to
`top_k` like single-step retrieval, so both return the same number of hits and compare fairly.

Appending each round's new passages after the previous ones was rejected: with `top_k` fixed, the
first round's weaker hits would push out the second round's best hit, which is the one the
feature exists to find.

### The model sees short passages and a strict prompt

The prompt shows at most `context_passages` (default 6) passages, the best of each round first,
each cut to `passage_words` (default 120) words, with its document title. Small local models
follow a narrow instruction better than an open one: the reply must be the query alone or `NONE`.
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
for single-relevant-document queries it equals hit_rate@k. It is computed by the benchmark runner only (live evaluation and the console keep their metric set).

### Run

`benchmarks/configurations/multihop/hotpotqa-multistep.toml`: 500 questions (seed 13), whole
corpus, hybrid retrieval with the default embedding model, `top_k` 10, k = 2, 5, 10. Variants,
all with answers generated (temperature 0, 64 answer tokens):

- `single-3b`, `multi-3b`: `qwen2.5:3b`, multi-step off / on (`max_steps` 3);
- `single-7b`, `multi-7b`: `qwen2.5:7b`, the same.

Paired tests (`benchmark compare`) on complete@10, recall@10 and token F1 between single and
multi per model; a breakdown by question type (`scripts/multihop_analysis.py`, which also counts
rounds and stop reasons per variant). The defaults stay as they are (multi-step off) unless the
result shows a significant gain, and even then it stays opt-in because it adds model calls to
retrieval.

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
