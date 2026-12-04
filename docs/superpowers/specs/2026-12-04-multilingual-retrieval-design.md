# Stronger multilingual retrieval — design

Date: 2026-12-04. Status: decided (v0.4.0 item). Roadmap line: "Stronger multilingual retrieval".

## Question

In the retrieval-v1 suite BM25 beat dense retrieval on MIRACL Swahili (nDCG@10 0.422 against
0.201) and Yoruba (0.505 against 0.286). The dense model there, `minishlab/potion-multilingual-128M`,
is a static lookup-table embedding chosen because it embeds a 132k-passage corpus in minutes. Does
a transformer encoder that a CPU can still index in hours close the gap, and should hybrid
retrieval with it become the recommendation for multilingual collections?

## Model

`intfloat/multilingual-e5-small` (MIT; 118M parameters, 12 layers, 384 dimensions; trained for
retrieval in about 100 languages, including Swahili and Yoruba). Larger encoders were ruled out by
cost: on the test machine (12 logical CPUs, no GPU) e5-small embeds about 24 MIRACL passages per
second, so Swahili takes about 1.5 hours to index; `multilingual-e5-large` and
`jina-embeddings-v3` (about 5 times the compute per token) would take most of a day for Swahili
alone. `paraphrase-multilingual-MiniLM-L12-v2`, which fastembed lists, is a paraphrase model not
trained for retrieval.

## Engine change: unlisted fastembed models

fastembed only loads models it lists, and it does not list e5-small. The repository ships an
ONNX export (`onnx/model.onnx`) with the tokenizer files at its root, which fastembed can load
once the model is registered with its pooling and dimension. New embedding settings:

- `embedding.pooling` (`mean` or `cls`, default unset): register `embedding.model` as a custom
  fastembed model with this pooling; requires `embedding.dimension`;
- `embedding.normalize` (default true) and `embedding.onnx_file` (default `onnx/model.onnx`).

Registration happens once per process, before the model loads; listed models are never
re-registered. The dimension is known without loading the model. E5 models need the prefixes
`query: ` and `passage: `, which `query_prefix` and `passage_prefix` already provide.

## Experiment

Suite `benchmarks/suites/multilingual-v2.toml`: MIRACL Swahili and Yoruba (full corpora, dev
split), the same chunking and BM25 as retrieval-v1, five variants per language: BM25, dense and
hybrid with potion, dense and hybrid with e5-small. The potion variants are repeated so that all
comparisons are paired on one run. Baseline BM25, metric nDCG@10, Holm-adjusted paired tests.

## Decisions to take from the results

- Whether the configuration guide recommends e5-small (dense or hybrid) for multilingual
  collections, and with which caveat on indexing cost.
- The default embedding model stays `BAAI/bge-small-en-v1.5`: changing it re-indexes every
  collection, and the English suite is where most users start.

## Acceptance

- Unit tests for custom model registration (pooling, dimension, prefixes, single registration,
  missing dimension).
- The suite report committed, the README table and experiment log updated, the configuration
  guide documenting the settings and the recommendation.
