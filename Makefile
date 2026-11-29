# Convenience targets. Each one is a thin wrapper around a uv command shown in CONTRIBUTING.md.
.PHONY: install format lint typecheck test test-models test-ollama check bench-smoke audit licenses build

install:
	uv sync

format:
	uv run ruff format src tests

lint:
	uv run ruff check src tests
	uv run ruff format --check src tests

typecheck:
	uv run mypy

test:
	uv run pytest

test-models:
	uv run pytest -m models

test-ollama:
	uv run pytest -m ollama

check: lint typecheck test

bench-smoke:
	uv run rag-engine benchmark run benchmarks/configurations/smoke-retrieval.toml

audit:
	uv run pip-audit --skip-editable

licenses:
	uv run pip-licenses --from=mixed --order=license --fail-on="GNU General Public License v3 (GPLv3);GNU Affero General Public License v3 (AGPLv3)"

build:
	uv build
