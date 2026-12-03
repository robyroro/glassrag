# Reproducible benchmark suite — design

Date: 2026-12-03. Status: decided (first v0.3.0 item). Roadmap line: "Reproducible benchmark suite
over several public datasets, including multilingual (e.g. MIRACL)".

## Goal

One command reruns a fixed set of public retrieval benchmarks and produces a report whose numbers
another person can reproduce, and whose differences between configurations come with an
uncertainty estimate. The later v0.3.0 experiments (chunking, query routing, context allocation,
citation checking) are measured against this suite's baseline.

Today there is a benchmark runner (`rag-engine benchmark run`, one TOML file, one dataset) and one
public dataset (SciFact) that the user downloads and unpacks by hand. Nothing verifies that the
data on disk is the data a committed report used, there is no way to run several datasets as a
unit, and differences between variants are reported without any statistical test.

## Decisions

### Datasets

Six datasets, chosen to fit on one CPU machine overnight and to cover different tasks and
languages:

| Name | Source | Task | Language | Docs | Queries (split) | License |
|---|---|---|---|---:|---:|---|
| `scifact` | BEIR | claim → evidence abstracts | en | 5,183 | 300 (test) | CC BY-NC 2.0 |
| `nfcorpus` | BEIR | nutrition questions → medical papers | en | 3,633 | 323 (test) | see dataset |
| `arguana` | BEIR | argument → counter-argument | en | 8,674 | 1,406 (test) | CC BY-SA 4.0 |
| `scidocs` | BEIR | paper title → cited papers | en | 25,657 | 1,000 (test) | CC BY 4.0 |
| `miracl-sw` | MIRACL v1.0 | Wikipedia questions | Swahili | 131,924 | 482 (dev) | Apache-2.0 (topics, qrels), CC BY-SA 3.0 (Wikipedia) |
| `miracl-yo` | MIRACL v1.0 | Wikipedia questions | Yoruba | 49,043 | 119 (dev) | Apache-2.0 (topics, qrels), CC BY-SA 3.0 (Wikipedia) |

MIRACL's other languages have corpora of 0.3M to 33M passages; Swahili and Yoruba are the only
ones whose full corpus can be indexed on a laptop. Using the full corpus (not the MTEB
"hard negatives" subsets) keeps the numbers comparable with the MIRACL paper. MIRACL's test
qrels are hidden, so the dev split is used, as in most published MIRACL results.

FiQA (57k), TREC-COVID (171k) and larger BEIR sets are left out to keep a full run under a few
hours; the catalog makes adding them a data change.

### Catalog and fetching

A catalog in the package (`rag_engine/evaluation/catalog.py`) lists each dataset with its source
files (HTTPS URL pinned to an immutable revision where the host has one, byte size and SHA-256),
license, citation, homepage, expected document and query counts, the split, and the expected
fingerprint of the converted files (the SHA-256 `load_beir` already computes over
`corpus.jsonl`, `queries.jsonl` and `qrels/<split>.tsv`).

`rag-engine benchmark datasets fetch NAME...` downloads into `<root>/.downloads/` (default root
`benchmarks/datasets`), checks size and SHA-256 (a mismatch deletes the file and fails), converts
into `<root>/<name>.partial/` and renames it to `<root>/<name>/`, then checks the fingerprint. It
writes `<root>/<name>/dataset.json` with the provenance: catalog entry, the download hashes and the
fingerprint. It prints the license before downloading. Verified downloads are reused.

- BEIR zips are read member by member (only the expected names, never `extractall`), so a crafted
  archive cannot write outside the target. The files are copied byte for byte, so the fingerprint
  equals that of the upstream files.
- MIRACL is converted to the BEIR layout: `docid` becomes `_id`, topics become `queries.jsonl`,
  TREC qrels (`qid Q0 docid grade`) become `qrels/dev.tsv` with a header. The writer is
  deterministic (fixed key order, `ensure_ascii=False`, `\n` line ends), so the fingerprint is
  stable across machines. Grade-0 judgments are kept (metrics already count only grade > 0).
- A directory that already exists without `dataset.json` (for example a SciFact unpacked by hand)
  is adopted when its fingerprint matches the catalog, and refused otherwise unless `--force`.

`rag-engine benchmark datasets list` shows each entry, whether it is installed and whether its
fingerprint matches. `verify NAME...` recomputes fingerprints. Downloads use `httpx` (already a
dependency), follow redirects, and stream to disk.

### Running and recording

- Benchmark configs may say `extends = "<path>"`: the parent TOML is loaded first and the child is
  deep-merged over it (`variants`, a list, is replaced, not merged). Cycles are an error. This keeps
  the suite's six configs short and identical where they should be.
- New config key `ignore_identical_ids` (default `false`): drop a retrieved document whose ID equals
  the query ID before scoring. ArguAna needs it (1,298 of its 1,406 queries are also corpus
  documents, and retrieving the argument itself is not a hit); this is what the BEIR toolkit does.
  The key is explicit per config, so the config file still fully determines a run.
- The manifest gains `git` (commit, whether the work tree was dirty) and `dataset.catalog`
  (catalog name, expected fingerprint, whether it matched). A mismatch logs a warning; the run
  continues, because local or modified datasets are legitimate, but the report says so.

### Suite

A suite TOML names a list of benchmark configs, a baseline variant and a primary metric:

```toml
name = "retrieval-v1"
baseline = "bm25"
metric = "ndcg@10"
benchmarks = ["../configurations/suite/scifact.toml", ...]
```

`rag-engine benchmark suite run FILE [--max-queries N]` first loads every config and checks that
every dataset exists and matches the catalog (failing before any indexing, with the fetch command
to run), then runs each benchmark with the existing runner into
`<output>/<timestamp>_<suite>/`, and writes `suite.json` (git, times, configs, per-benchmark report
directories and dataset fingerprints) and `summary.md`:

1. the primary metric per dataset and variant, with a macro average over the datasets each variant
   ran on (and how many);
2. for every dataset, every variant against the baseline: mean difference, 95% bootstrap interval
   and a paired randomization p-value, Holm-adjusted over all comparisons in the suite.

Variant names are shared across the suite's datasets (`bm25`, `dense`, `hybrid`,
`hybrid-rerank`), even where the model behind `dense` differs (English vs multilingual); the
summary lists the models per dataset.

### Statistics

`rag_engine/evaluation/significance.py`, numpy only, seeded:

- paired bootstrap of the mean per-query difference: 10,000 resamples, percentile 95% interval;
- paired randomization (sign-flip) test, two-sided, 10,000 permutations, p = (count + 1) / (n + 1);
- Holm–Bonferroni adjustment.

Both tests use the per-query metric already in `per_query.jsonl`, over the judged queries common
to both sides.

### Comparing reports

`rag-engine benchmark compare BASE NEW [--metric ndcg@10] [--base-variant A --new-variant B]`
compares two report directories: for each variant present in both (or the named pair), base and
new value, difference, interval and p-value, over common query IDs. It warns when the dataset
fingerprints or query sets differ. The same report may be given twice to compare two variants.
This is the tool for the later experiments and for checking that a rerun reproduces a committed
report.

### Configurations shipped

- `benchmarks/configurations/suite/_english.toml`: `fastembed` `BAAI/bge-small-en-v1.5`,
  recursive 256/32 chunks, candidate_k 50; variants `bm25`, `dense`, `hybrid`, `hybrid-rerank`
  (`Xenova/ms-marco-MiniLM-L-6-v2`, depth 30). Same settings as the 2026-11-29 SciFact run.
- `_multilingual.toml`: `minishlab/potion-multilingual-128M` (a static multilingual embedding via
  fastembed: fast enough to embed 132k passages on a CPU); variants `bm25`, `dense`, `hybrid`. No
  reranker: the bundled one is English-only.
- one config per dataset extending the right base; `benchmarks/suites/retrieval-v1.toml`.

The suite is run once in full and the report committed, with an experiment-log entry. SciFact is
rerun twice to check run-to-run identity of the retrieval metrics.

## Out of scope

Answer-level (generation) benchmarks in the suite, GPU runs, persisting indexes between runs,
pinning Hugging Face model revisions at download time (revisions are recorded, as today), and
datasets larger than ~150k passages.

## Testing

Unit tests: catalog consistency, fetch with an `httpx.MockTransport` (checksum mismatch, zip with
traversal names, MIRACL conversion and deterministic fingerprint, adoption and refusal of an
existing directory), `extends` (merge, list replacement, cycles), `ignore_identical_ids`,
significance functions against known values, suite preflight failure, and a suite run end to end
on two small generated datasets with the hashing embedder, including `summary.md` and
`suite.json`. CLI tests for `datasets list`, `suite run` and `compare`. No test touches the
network.
