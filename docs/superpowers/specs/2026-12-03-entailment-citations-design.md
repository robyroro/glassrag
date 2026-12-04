# Entailment-based citation checking — design

Date: 2026-12-03. Status: decided (fifth v0.3.0 item). Roadmap line: "Entailment-based citation
checking".

## Question

Citations are validated structurally (the marker points to a source in the context) and scored by
`lexical_support`, the share of the citing sentence's content words found in the source. A source
that says the opposite with the same words gets full lexical support. Can a local entailment
model tell supported citations from contradicted or unrelated ones well enough to report, and
optionally enforce?

## Decisions

### A local NLI cross-encoder, run with ONNX Runtime

An NLI cross-encoder reads (premise, hypothesis) and outputs probabilities of entailment, neutral
and contradiction. The premise is the cited context item (with its document title, as for lexical
support); the hypothesis is each sentence citing it. The engine runs the model with ONNX Runtime
and `tokenizers`, both already installed with fastembed, so the base install needs no PyTorch. The
files (`config.json`, `tokenizer.json`, `onnx/model.onnx`) come from the Hugging Face Hub into the
model cache on first use. Label indices come from `config.json` (`id2label`), and a model without
`entailment` and `contradiction` labels is refused.

Default model: `cross-encoder/nli-deberta-v3-xsmall` (Apache-2.0, 22M parameters, ONNX export in the
official repository). Larger ones (`-small`, `-base`, `nli-MiniLM2-L6-H768`) are measured too, and
the default is changed only if the experiment justifies its cost.

An LLM judge was rejected: it costs a generation call per citation, is not deterministic across
providers, and would make the check depend on the model being checked.

### Sentence windows, best window counts

NLI models are trained mostly on single-sentence premises (MNLI, SNLI), and a 256-token chunk is a
paragraph. With `premise = "sentences"` (default) the premise is split into overlapping windows of
`window_sentences` = 2 consecutive sentences; entailment is the best window's probability and
contradiction the highest window's (as in SummaC). `premise = "passage"` scores the whole text,
truncated to 512 tokens. The experiment compares both.

### Reported per citation; enforced only on request

`Citation` gains `entailment` (lowest over the citing sentences), `contradiction` (highest) and
`entailed` (`entailment >= threshold`). By default the answer status is unchanged; with
`grounding.enforce = true`, an answer with valid citations none of which is entailed becomes
`unsupported` ("no citation is entailed by its source"). The citations stay in the answer for
inspection. Evaluation runs report `entailed_citation_rate`, and the web console shows the
selected citation's entailment and flags unentailed or contradicted ones.

A sentence citing two sources is checked against each source separately, so a claim that needs
both is not entailed by either: a known limitation, kept because a combined premise would hide
which source fails.

### Measured on SciFact claims

SciFact (Wadden et al., 2020; CC BY-NC 2.0) has scientific claims with abstracts an expert judged
to SUPPORT or CONTRADICT them, plus abstracts cited for claims that turned out to have no evidence
(NEI). Every (claim, cited abstract) pair of the labelled splits is a citation to check: 919 train
and 340 dev pairs. `scripts/entailment_benchmark.py` downloads the release (SHA-256 pinned), scores
the pairs with lexical support and with each NLI configuration (model revisions pinned), and
writes a report:

- supported AUROC: SUPPORT against CONTRADICT and NEI, by the support score;
- at the threshold chosen on train (best balanced accuracy): SUPPORT accepted, CONTRADICT and NEI
  flagged, balanced accuracy, on dev;
- contradiction AUROC: CONTRADICT against SUPPORT, by the contradiction probability;
- the AUROC difference from lexical support on dev, with a bootstrap interval over claims.

The default `threshold` and `premise` are set from the train split only.

## Out of scope

- Checking answers sentence by sentence without citations (claim extraction).
- Fine-tuning an NLI model on domain data.
- A PyTorch (sentence-transformers) backend: the ONNX path covers the official exports.

## Acceptance

- Unit tests with a fake scorer (scores, aggregation, enforce), window aggregation, factory and
  engine wiring, the evaluation module (AUROC, thresholds, bootstrap, archive loading, report);
  a real-model test behind the `models` marker.
- The SciFact report committed and summarized in the experiment log, with the default threshold
  and premise mode stated.
