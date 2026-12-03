# Licensing of dependencies and models

rag-engine is licensed under Apache-2.0. Dependencies were reviewed on 2026-11-29 with
`pip-licenses` against the locked environment (`uv.lock`); CI fails on GPL/AGPL licenses.

## Runtime dependencies

| Package | License | Purpose |
|---|---|---|
| pydantic, pydantic-settings | MIT | models and settings |
| numpy | BSD-3-Clause (with bundled permissive components) | vector math |
| httpx | BSD-3-Clause | provider HTTP clients |
| pypdf | BSD-3-Clause | PDF text extraction |
| python-docx | MIT | DOCX parsing |
| typer | MIT | CLI |
| fastembed (extra) | Apache-2.0 | ONNX embedding and reranking |
| onnxruntime (via fastembed) | MIT | model inference |
| tokenizers, huggingface-hub (via fastembed) | Apache-2.0 | tokenization, model download |
| py_rust_stemmers (via fastembed) | MIT (license file in the wheel; metadata omits it) | |
| sentence-transformers (optional extra, not in `all`) | Apache-2.0 | PyTorch embedding and reranking |
| torch, transformers, scikit-learn, scipy (via sentence-transformers) | BSD-3-Clause / Apache-2.0 / BSD-3-Clause / BSD-3-Clause | model inference |
| opentelemetry-sdk, opentelemetry-exporter-otlp-proto-http (extra `otel`) | Apache-2.0 | trace and metric export |
| protobuf, googleapis-common-protos, requests (via the OTLP exporter) | BSD-3-Clause / Apache-2.0 / Apache-2.0 | OTLP encoding and transport |
| qdrant-client (extra) | Apache-2.0 | vector store |
| psycopg, psycopg-binary (extra `postgres`, not in `all` or the Docker image) | LGPL-3.0-only | PostgreSQL metadata store; used unmodified as a separately installed library |
| fastapi, uvicorn, python-multipart (extra) | MIT / BSD-3-Clause / Apache-2.0 | API server |

A few transitive packages are under MPL-2.0 (certifi, tqdm, pathspec). They are used unmodified,
which is compatible with distributing rag-engine under Apache-2.0.

## Models (downloaded at runtime, not redistributed)

| Model | License (as listed by FastEmbed) | Used for |
|---|---|---|
| `BAAI/bge-small-en-v1.5` (served as `Qdrant/bge-small-en-v1.5-onnx-Q`) | MIT | default embedding |
| `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` | Apache-2.0 | multilingual benchmark variant |
| `Xenova/ms-marco-MiniLM-L-6-v2` | Apache-2.0 | default reranker |
| `BAAI/bge-m3`, `BAAI/bge-reranker-v2-m3` | MIT, Apache-2.0 | sentence-transformers examples |
| `qwen2.5:3b` via Ollama | see the model card | local generation in examples and benchmarks |

On Linux, the default PyPI build of PyTorch also installs NVIDIA CUDA libraries under NVIDIA's
own license; the CPU build from the PyTorch index does not.

Check the license of any other model before use. Some models listed by FastEmbed are
non-commercial (for example `jinaai/jina-embeddings-v3`, CC BY-NC 4.0).

## Data

The smoke corpus in `benchmarks/datasets/smoke` and the documents in `examples/sample-docs` were
written for this project and are distributed under Apache-2.0. Public benchmark datasets are not
included; their licenses vary and must be checked before use.
