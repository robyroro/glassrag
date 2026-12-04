# Chunking experiments on long structured documents — design

Date: 2026-12-03. Status: decided (second v0.3.0 item). Roadmap line: "Chunking experiments on
long structured documents". Builds on the benchmark suite (catalog, suites, paired tests).

## Question

Which chunking strategy should the engine use for long, sectioned documents, and does the answer
depend on the retriever or on whether the search runs inside one document or across a corpus?
The engine has five strategies (fixed, recursive, sentence, paragraph, structure) and adds
contextual headers (title and heading path) to the indexed text by default; none has been
measured on long documents.

## Why the existing metrics cannot answer it

The benchmark runner ranks documents (chunk hits mapped to their document). On short BEIR
abstracts that is the right unit, but for long documents every strategy finds the right paper;
what differs is whether the chunks a model reads contain the passage that answers the question.
Comparing strategies by "top k chunks" is also unfair: k chunks of 512 tokens are four times as
much text as k chunks of 128.

## Decisions

### Dataset: Qasper

Qasper (Dasigi et al., NAACL 2021; CC BY 4.0) test split v0.3: 416 NLP papers (mean 3,360 words,
up to 20,921) with section structure, 1,451 questions written from the title and abstract and
answered by annotators who marked evidence paragraphs in the full text. Added to the catalog as
`qasper`, fetched from the publisher's S3 archive (SHA-256 pinned), converted to:

- `corpus.jsonl`: one Markdown document per paper (`## Abstract`, then the sections; a section
  name `A ::: B` becomes `## A` / `### B`), each paragraph on one line, with the new optional field
  `"format": "md"` so the Markdown parser keeps headings;
- `queries.jsonl`: questions that have text evidence from at least one annotator (1,310; figure and
  table evidence, marked `FLOAT SELECTED`, is dropped, as are unanswerable questions), with
  `evidence` (per annotator, the paragraphs' text) and `answers`;
- `qrels/test.tsv`: each question judges its paper.

Of 5,285 evidence passages, 5,138 are found verbatim in the extracted text; the 147 others are
section titles in the `A ::: B` form, not passages, and are not scored.

### Metric: evidence recall within a token budget

New module `evaluation/evidence.py`; new config keys `evidence_budgets` (token budgets) and
`scopes`.

- Evidence passages are located in the document's extracted text: the runner parses each judged
  document with the engine's own parser, so the offsets match `SourceLocation.char_start/end` of
  the chunks (the stored chunk text is exactly that slice).
- For a budget of B tokens, retrieved chunks are taken in rank order until B is reached; the chunk
  that crosses B is cut proportionally by characters. Every strategy therefore reads at most B
  tokens (overlapping chunks spend budget on repeated text, which is their real cost).
- `evidence_recall@B`: per annotator, the mean fraction of each evidence paragraph's characters
  inside the selected spans; the best annotator counts (Qasper's evidence F1 also takes the best
  reference). `evidence_hit@B`: 1 when at least one paragraph is at least half covered.
- Budgets 256, 512, 1,024 and 2,048 tokens; the default context budget is 1,500.

The metrics go into `per_query.jsonl` like the others, so `benchmark compare` and suites work on
them unchanged (rows without evidence are skipped for these metrics).

### Scopes

`scopes = ["document", "corpus"]` evaluates each variant twice without re-indexing:

- `document`: retrieval restricted to the question's paper with a metadata filter (the runner now
  stores each document's corpus ID as metadata `bench_doc`): the "chat with this PDF" case, where
  chunking is all that matters;
- `corpus`: all 416 papers, where finding the paper is part of the task.

Result names get a `@scope` suffix when more than the corpus scope runs.

### Variants

Nine chunkings (each one index): fixed 128/256/512 tokens (overlap 1/8), recursive 256 (the
default), recursive 256 without contextual headers, sentence 256, paragraph 256, structure 256 and
structure 512; each searched with BM25, dense (`bge-small-en-v1.5`) and hybrid: 27 variants, 54
results with both scopes. Run as the suite `benchmarks/suites/chunking-v1.toml` with baseline
`recursive-256-hybrid@document` and primary metric `evidence_recall@1024`, so every other variant
gets a paired interval and a Holm-adjusted p-value against the default.

## Out of scope

Changing the default chunking (a decision for after the results, in its own change), new chunking
strategies, LLM answer quality on Qasper, and figure or table evidence.

## Testing

Unit tests for locating passages, budget filling, coverage and the per-annotator metric; the Qasper
conversion (Markdown nesting, dropped figure evidence and unanswerable answers, tar safety); runner
tests with two Markdown documents: evidence metrics, both scopes, the document filter, the summary
table, and config validation.
