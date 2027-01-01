# Datasets

Datasets use the BEIR layout: `corpus.jsonl`, `queries.jsonl` and `qrels/<split>.tsv`.

## Bundled

- `smoke/` — 17 short documents written for this project (English, French, German, Spanish; one
  deliberately adversarial document containing an injected instruction), 27 judged queries and
  3 unanswerable queries with reference answers. Licensed Apache-2.0 with the rest of the
  repository. It is a pipeline check, not a benchmark: it is too small and too easy to separate
  methods.

## Public datasets (not included)

Public datasets are not redistributed. The catalog (`src/glassrag/evaluation/catalog.py`) lists
the six datasets of the retrieval suite, Qasper (the chunking suite), `qasper-qa` and
`qasper-qa-dev` (answer quality and abstention) and three multi-hop sets, `hotpotqa`, `musique` and
`2wikimultihopqa` (multi-step retrieval and graph expansion); they are installed here with:

```bash
glassrag benchmark datasets fetch              # the whole catalog, or name some: scifact qasper
glassrag benchmark datasets verify
```

Downloads go to `.downloads/` and are checked against the catalog's size and SHA-256; each
converted dataset is checked against its fingerprint and gets a `dataset.json` with its provenance.
Everything here except the smoke set is git-ignored.

| Name | Source | License (summary; check the source) | Cite |
|---|---|---|---|
| `scifact` | BEIR `scifact.zip` | CC BY-NC 2.0 (non-commercial) | Wadden et al., EMNLP 2020 |
| `nfcorpus` | BEIR `nfcorpus.zip` | CC BY-SA 4.0 as redistributed by BEIR | Boteva et al., ECIR 2016 |
| `arguana` | BEIR `arguana.zip` | CC BY-SA 4.0 as redistributed by BEIR | Wachsmuth et al., ACL 2018 |
| `scidocs` | BEIR `scidocs.zip` | CC BY 4.0 | Cohan et al., ACL 2020 |
| `miracl-sw` | Hugging Face `miracl/miracl` and `miracl/miracl-corpus` (pinned commits), dev split | Apache-2.0 (topics, judgments); Wikipedia passages CC BY-SA 3.0 | Zhang et al., TACL 2023 |
| `miracl-yo` | as above | as above | as above |
| `qasper` | AllenAI S3 `qasper-test-and-evaluator-v0.3.tgz`, test split | CC BY 4.0 | Dasigi et al., NAACL 2021 |
| `qasper-qa` | the same archive; adds the 79 questions every annotator marked unanswerable (`answerable: false`, paper in `metadata.document`) | as above | as above |
| `qasper-qa-dev` | AllenAI S3 `qasper-train-dev-v0.3.tgz`, dev split, in the same form (for tuning) | as above | as above |
| `hotpotqa` | Hugging Face mirror `namlh2004/hotpotqa` (pinned commit) of `hotpot_dev_distractor_v1.json`; context paragraphs of all questions pooled | CC BY-SA 4.0 | Yang et al., EMNLP 2018 |
| `musique` | Hugging Face mirror `dgslibisey/MuSiQue` (pinned commit) of `musique_ans_v1.0_dev.jsonl`; paragraphs of all questions pooled | CC BY 4.0 | Trivedi et al., TACL 2022 |
| `2wikimultihopqa` | Hugging Face mirror `kamelliao/2wikimultihopqa` (pinned commit) of `dev.json`; context paragraphs of all questions pooled | Apache-2.0 (official repository); Wikipedia paragraphs CC BY-SA | Ho et al., COLING 2020 |

BEIR archives: Thakur et al., NeurIPS Datasets and Benchmarks 2021. The SciFact archive is the
same file (SHA-256 `536e14446a0ba56ed1398ab1055f39fe852686ecad24a6306c80c490fa8e0165`) that the
2026-11-29 report used. MIRACL is converted to the BEIR layout: `docid` becomes `_id`, the topics
become `queries.jsonl` and the TREC qrels become `qrels/dev.tsv` (grade-0 judgments are kept and
count as not relevant). The MIRACL test judgments are not public, so the dev split is evaluated.

Qasper is converted to one Markdown document per paper (`"format": "md"`; `## Abstract`, then the
sections, with `A ::: B` section names nested as `## A` / `### B`). Its queries are the 1,310 test
questions with text evidence from at least one annotator, each carrying the evidence paragraphs
per annotator; figure and table evidence and unanswerable answers are dropped. Each question
judges its own paper.

Other datasets in the BEIR layout can be placed here by hand, for example from the BEIR project;
licenses differ per dataset (some are non-commercial).
