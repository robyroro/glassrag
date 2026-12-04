# Stronger multilingual retrieval — plan

Spec: `docs/superpowers/specs/2026-12-04-multilingual-retrieval-design.md`.

1. `EmbeddingSettings.pooling`, `normalize`, `onnx_file`; `FastEmbedProvider` registers unlisted
   models once per process and knows their dimension; factory wiring. Unit tests with a fake
   fastembed.
2. Suite `benchmarks/suites/multilingual-v2.toml` with configs in
   `benchmarks/configurations/multilingual/`; smoke-run on the bundled corpus.
3. Run the suite; record the report, README, experiment log and configuration guide; decide the
   recommendation.
