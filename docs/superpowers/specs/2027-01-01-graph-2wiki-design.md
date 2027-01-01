# Graph expansion on by default: confirmation on 2WikiMultihopQA

Date: 2027-01-01. Status: rule fixed before the dataset was downloaded (commit 77e3a36). Result
(2027-01-01): confirmed. Complete@5 rose from 0.373 to 0.540 (p < 0.001) and no question type lost.

Everything below is as written before the download. Two notes from carrying it out: the mirror's
`dev.json` has the size and CRC-32 of the one in the authors' archive, so the Parquet copy was not
needed; and the converter rejects a question whose supporting title is missing instead of leaving it
out, since the file has none.

## Why

Graph expansion is on by default since 0.9.0 (`protect_named`, `min_about_link` 8). Its settings
were chosen on MuSiQue, HotpotQA, NFCorpus and SciFact development questions, and the default was
confirmed on 1,000 HotpotQA questions no experiment had used (2026-12-10; same rankings under
0.10.0, 2027-01-01). That confirmation used new questions but the same dataset and the same
66,635 paragraphs. 2WikiMultihopQA has not been used in this project in any way: no setting, prompt
or rule was chosen on it. This run asks whether the gain carries over to it with nothing changed.

## Data

2WikiMultihopQA (Ho et al., COLING 2020), development split: 12,576 questions, built from Wikipedia
and Wikidata, in the HotpotQA format. The test split has no public supporting facts, and the
training split is not needed.

| Type | Dev questions | Share | Expected in a sample of 1,000 |
|---|---:|---:|---:|
| compositional | 5,236 | 41.6% | about 416 |
| comparison | 3,040 | 24.2% | about 242 |
| bridge_comparison | 2,751 | 21.9% | about 219 |
| inference | 1,549 | 12.3% | about 123 |

The counts come from the Hugging Face statistics endpoint. Apart from one example shown on a mirror's
page, no question was read before this rule was written.

**Source.** `dev.json` from the mirror `kamelliao/2wikimultihopqa`, commit
`f4f0d7e4ae275d9281e90c46c93e66d6cdda3674`: 57,614,142 bytes, SHA-256
`79f77ae104088ea8e25b1a65dbece768d45771194663bc5660ec9a98070dadf5`. License: Apache-2.0 for the
official repository (`Alab-NII/2wikimultihop`); the paragraphs are Wikipedia text (CC BY-SA).

The mirror is third-party, as for HotpotQA and MuSiQue, so it is checked against the authors' files
before anything is indexed. The authors distribute a 259 MB archive on Dropbox (`data_ids_april7.zip`,
all splits), which is not a pinned URL. They also keep an official Hugging Face copy
(`xanhho/2WikiMultihopQA`, commit `612bc5039a457880d9e7d84c3b0a4cf154b70e4f`, `dev.parquet`,
30,056,098 bytes, SHA-256 `c0d8b60b9026b728fb07ad74c5252a0f188f6942e8ba5c02df4dfa369502ea8d`), but
reading Parquet would add a dependency to `glassrag benchmark datasets fetch`.

1. Read only the index of the official archive (a range request of a few KB) and compare the size
   and CRC-32 of its `dev.json` with the mirror's file. Equal: the mirror is the official file.
2. If they differ or the index cannot be read, download the official `dev.parquet` and compare
   every question: id, text, answer, type, supporting titles, and paragraph text after
   normalizing whitespace. `pyarrow` goes in a temporary environment, not in the project.
3. If the contents differ too, stop. The source is then chosen again before any retrieval run.

**Conversion.** As for HotpotQA: the context paragraphs of all dev questions are pooled into one
corpus, a paragraph's ID is a hash of its title and text, and the supporting paragraphs are judged
relevant. Differences:

- The sentences of a paragraph are joined with one space, after trimming each. The HotpotQA
  converter joins them directly, because its sentences carry their own leading spaces.
- `metadata` holds only the question type; the dataset has no difficulty level.
- One title with different texts gives different documents, as for HotpotQA. The number of such
  titles is reported, since a near-copy of a supporting paragraph counts as a miss.
- A question whose supporting title is missing from its context is left out and counted. More than
  1% of such questions stops the work before the run.

At ten paragraphs per question the corpus has at most 125,760 paragraphs before duplicates are
merged. The real number is known after conversion.

## Run

`graph/2wikimultihopqa.toml`: 1,000 dev questions (seed 13), hybrid, bge-small-en-v1.5, `top_k` 5,
five hits returned, as in `graph/hotpotqa-fresh.toml`. Variants: `single` (graph expansion off) and
`default` (graph expansion with the engine defaults, written out). The engine is 0.10.0 with the
new catalog entry and converter; retrieval code does not change. The commit is clean when the run
starts, and no question is retrieved before it. The smoke benchmark checks the setup.

The other 11,576 questions stay unused. MuSiQue has no unused dev questions left, which has already
ruled it out as a check once.

Indexing took 78 to 87 minutes for 66,635 paragraphs on this machine. At that speed the upper bound
of 125,760 paragraphs takes about 2.7 hours, and the 1,000 questions add a few minutes.

## Rule

Two conditions, both on complete@5 against `single`:

- **Gain:** complete@5 rises with p < 0.05 (two-sided paired randomization test,
  `glassrag benchmark compare`).
- **Guard:** none of the four question types loses more than one point.

| Result | Meaning | Default | What may be claimed |
|---|---|---|---|
| Gain and guard hold | Confirmed | stays on | the gain holds on HotpotQA and 2WikiMultihopQA |
| No significant change, guard holds | Does not carry over, no harm | stays on, on the HotpotQA evidence | the gain is shown on HotpotQA only |
| complete@5 falls with p < 0.05, or the guard fails | Harm | goes back to off in a patch release | a gain on HotpotQA with a loss on 2WikiMultihopQA |

These are the conditions of the HotpotQA check. The middle row is new: there a missing gain would
have switched the default off, because nothing else had confirmed it.

**Small types.** With about 123 inference questions, two net losses already exceed one point. If a
type fails the guard and its own paired test has p >= 0.05, that type is measured once more on all
its dev questions outside the sample, and that second result decides the guard for it. Both results
are reported. There is no second measurement for the gain condition or for a type that passed.

**Reported, not deciding:** nDCG@5, Recall@5, MRR@5, Hit@2, complete@2, questions gained and lost
per type, and latency.

**Expected before the run.** The gain should come from compositional and inference questions, where
the second paragraph is reached through an entity in the first. Comparison questions name both
entities, so little should change. Bridge-comparison questions need four paragraphs in five hits,
and graph expansion places at most one, so complete@5 should be low in both variants.

The result is published either way, with the full report. No setting is changed after seeing it. A
later change to graph expansion would need a check on questions outside this sample.

## Steps

1. Commit this file before the download, so the rule is dated ahead of the data.
2. Download the mirror's `dev.json`, verify its SHA-256 and compare it with the official copy.
3. Add the catalog entry (counts and fingerprint measured after conversion), the converter and its
   tests: pooling, sentence joining, a missing supporting title, and rejected records.
4. Add `graph/2wikimultihopqa.toml`, and a `--metric` option to `scripts/multihop_analysis.py`, which
   counts gained and lost questions for complete@10 only and prints no p-value per type.
5. Run ruff, mypy, pytest and the smoke benchmark; commit, so the run starts from a clean tree.
6. Run the benchmark in the background.
7. Apply the rule. Add the report, an experiment log entry, a results section and the dataset to the
   guides.
