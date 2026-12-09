"""CLI commands against an offline configuration (hashing embedder, embedded Qdrant)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from helpers import SAMPLE_DOCS, SMOKE_DATASET
from rag_engine.cli.main import app

runner = CliRunner()

CONFIG = """
data_dir = "data"
[embedding]
provider = "hashing"
dimension = 256
[vector_store]
provider = "{vector_store}"
"""


@pytest.fixture
def config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "rag-engine.toml"
    path.write_text(CONFIG.format(vector_store="qdrant"), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    return path


def run(*args: str) -> tuple[int, str]:
    result = runner.invoke(app, list(args))
    return result.exit_code, result.stdout + (result.stderr if result.stderr_bytes else "")


def test_init_writes_a_valid_config(tmp_path: Path) -> None:
    code, out = run("init", str(tmp_path))
    assert code == 0 and (tmp_path / "rag-engine.toml").is_file()
    assert run("init", str(tmp_path))[0] == 1
    code, out = run("config", "validate", "--config", str(tmp_path / "rag-engine.toml"))
    assert code == 0 and "valid" in out


def test_ingest_retrieve_and_manage(config: Path) -> None:
    code, out = run("ingest", str(SAMPLE_DOCS), "-C", "docs", "--config", str(config))
    assert code == 0, out
    assert "6 indexed" in out

    code, out = run("retrieve", "ECONNRESET", "-C", "docs", "--config", str(config), "--json")
    result = json.loads(out)
    assert code == 0 and "ECONNRESET" in result["hits"][0]["chunk"]["text"]

    code, out = run(
        "retrieve",
        "Retry-After header",
        "-C",
        "docs",
        "--config",
        str(config),
        "--trace",
        "--mode",
        "sparse",
        "--no-graph",
    )
    assert code == 0 and "sparse" in out and "total" in out
    assert "graph" not in out

    code, out = run(
        "retrieve", "Retry-After header", "-C", "docs", "--config", str(config), "--trace",
    )  # fmt: skip
    assert code == 0 and any(line.startswith("graph ") for line in out.splitlines()), out

    code, out = run("collections", "list", "--config", str(config), "--json")
    assert json.loads(out)[0]["document_count"] == 6

    code, out = run("documents", "list", "-C", "docs", "--config", str(config), "--json")
    doc_id = json.loads(out)[0]["id"]
    assert run("documents", "delete", doc_id, "-C", "docs", "--config", str(config))[0] == 0
    assert run("collections", "verify", "docs", "--config", str(config))[0] == 0
    assert run("collections", "delete", "docs", "--yes", "--config", str(config))[0] == 0


def test_document_search_tag_and_bulk_delete(config: Path) -> None:
    assert run("ingest", str(SAMPLE_DOCS), "-C", "docs", "--config", str(config))[0] == 0
    code, out = run("documents", "list", "-C", "docs", "--config", str(config), "--json")
    docs = json.loads(out)
    first, second = docs[0], docs[1]

    code, out = run(
        "documents", "list", "-C", "docs", "-q", first["source_key"].upper(),
        "--config", str(config), "--json",
    )  # fmt: skip
    assert code == 0 and [d["id"] for d in json.loads(out)] == [first["id"]]

    code, out = run(
        "documents", "tag", first["id"], second["id"], "-C", "docs",
        "--set", "team=sec", "--set", "level=2", "--set", "label=007",
        "--config", str(config), "--json",
    )  # fmt: skip
    assert code == 0, out
    updated = json.loads(out)["updated"]
    assert [d["metadata"]["team"] for d in updated] == ["sec", "sec"]
    assert updated[0]["metadata"]["level"] == 2
    assert updated[0]["metadata"]["label"] == "007"  # not valid JSON, so kept as text

    code, out = run(
        "retrieve", "the", "-C", "docs", "--filter", "team=sec", "--config", str(config), "--json"
    )
    assert {h["chunk"]["metadata"]["document_id"] for h in json.loads(out)["hits"]} <= {
        first["id"],
        second["id"],
    }

    code, out = run(
        "documents", "tag", first["id"], "-C", "docs", "--remove", "team",
        "--config", str(config),
    )  # fmt: skip
    assert code == 0 and "team" not in out

    code, out = run(
        "documents", "tag", "nope", "-C", "docs", "--set", "a=1", "--config", str(config)
    )
    assert code == 1 and "not found: nope" in out

    code, out = run(
        "documents", "delete", first["id"], second["id"], "nope", "-C", "docs",
        "--config", str(config),
    )  # fmt: skip
    assert code == 1 and out.count("deleted document") == 2 and "not found: nope" in out
    assert run("collections", "verify", "docs", "--config", str(config))[0] == 0


def test_errors_are_reported_without_tracebacks(config: Path) -> None:
    code, out = run("retrieve", "x", "-C", "missing", "--config", str(config))
    assert code == 1 and "collection_not_found" in out and "Traceback" not in out
    code, out = run("query", "x", "-C", "missing", "--config", str(config))
    assert code == 1


def test_doctor_json(config: Path) -> None:
    code, out = run("doctor", "--config", str(config), "--json")
    checks = {c["name"]: c["status"] for c in json.loads(out)}
    assert code == 0
    assert checks["metadata store"] == "ok" and checks["vector store"] == "ok"
    assert checks["generation"] == "info"


def test_benchmark_command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    bench = tmp_path / "bench.toml"
    bench.write_text(
        f"""
name = "cli-smoke"
dataset = "{SMOKE_DATASET.as_posix()}"
k_values = [1, 5]
[base.embedding]
provider = "hashing"
dimension = 128
[[variants]]
name = "sparse"
retrieval = {{ mode = "sparse" }}
""",
        encoding="utf-8",
    )
    code, out = run("benchmark", "run", str(bench), "--output", str(tmp_path / "reports"))
    assert code == 0, out
    assert "| sparse |" in out


def test_ingest_sets_access_groups(config: Path, tmp_path: Path) -> None:
    doc = tmp_path / "memo.md"
    doc.write_text("# Memo\n\nA legal memo.", encoding="utf-8")
    base = ("ingest", str(doc), "-C", "docs", "--config", str(config))
    code, out = run(*base, "--access-group", "legal", "--access-group", "hr")
    assert code == 0, out

    def groups() -> list[str]:
        code, out = run("documents", "list", "-C", "docs", "--config", str(config), "--json")
        assert code == 0, out
        return json.loads(out)[0]["access_groups"]

    assert groups() == ["hr", "legal"]
    assert run(*base)[0] == 0  # unchanged content, no groups given: they stay
    assert groups() == ["hr", "legal"]
    assert run(*base, "--public")[0] == 0
    assert groups() == []
    code, out = run(*base, "--public", "--access-group", "x")
    assert code != 0
    code, out = run(*base, "--access-group", "not valid")
    assert code == 2 and "invalid access group" in out
