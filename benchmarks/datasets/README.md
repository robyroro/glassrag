# Datasets

Datasets use the BEIR layout: `corpus.jsonl`, `queries.jsonl` and `qrels/<split>.tsv`.

## Bundled

- `smoke/` — 17 short documents written for this project (English, French, German, Spanish; one
  deliberately adversarial document containing an injected instruction), 27 judged queries and
  3 unanswerable queries with reference answers. Licensed Apache-2.0 with the rest of the
  repository. It is a pipeline check, not a benchmark: it is too small and too easy to separate
  methods.

## Public datasets (not included)

Public datasets such as those in BEIR can be evaluated by placing them in this directory, for
example `benchmarks/datasets/scifact/`. They are git-ignored and not redistributed. Licenses
differ per dataset (some are non-commercial); check the license of each dataset before
downloading, using or publishing results derived from it.
