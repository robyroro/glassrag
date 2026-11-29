"""Security regression tests: untrusted input handling and isolation boundaries."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from helpers import make_engine
from rag_engine import RAGEngine
from rag_engine.core.errors import InvalidInputError
from rag_engine.core.models import IngestionStatus


def test_symlinks_and_hidden_files_are_not_followed(engine: RAGEngine, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("TOP-SECRET-TOKEN", encoding="utf-8")
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "ok.txt").write_text("public text", encoding="utf-8")
    (corpus / ".env.txt").write_text("HIDDEN", encoding="utf-8")
    try:
        os.symlink(outside / "secret.txt", corpus / "link.txt")
        os.symlink(outside, corpus / "linked-dir", target_is_directory=True)
    except OSError:
        pytest.skip("creating symlinks is not permitted on this system")
    report = engine.ingest_path("docs", corpus)
    assert [i.source for i in report.items] == ["ok.txt"]
    assert engine.retrieve("TOP-SECRET-TOKEN", "docs", mode="sparse").hits == ()


def test_api_upload_names_cannot_traverse(tmp_path: Path) -> None:
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from rag_engine.api.app import create_app

    rag = make_engine(tmp_path)
    with TestClient(create_app(rag.settings, engine=rag)) as client:
        client.post("/api/v1/collections", json={"name": "docs"})
        response = client.post(
            "/api/v1/ingestion?wait=true",
            data={"collection": "docs"},
            files=[("files", ("../../etc/passwd.txt", b"root:x:0:0", "text/plain"))],
        )
        assert response.json()["items"][0]["source"] == "passwd.txt"
        assert not (tmp_path / "etc").exists()
    rag.close()


def test_script_content_is_not_indexed(engine: RAGEngine) -> None:
    html = b"<p>Visible text</p><script>stealCookies('XSSPAYLOAD')</script><style>.x{}</style>"
    engine.ingest_bytes("docs", html, "page.html")
    assert engine.retrieve("XSSPAYLOAD stealCookies", "docs", mode="sparse").hits == ()


def test_html_entities_are_returned_as_text_not_markup(engine: RAGEngine) -> None:
    engine.ingest_bytes("docs", b"<p>&lt;img src=x onerror=alert(1)&gt;</p>", "x.html")
    chunk = engine.retrieve("img onerror", "docs", mode="sparse").hits[0].chunk
    assert chunk.text == "<img src=x onerror=alert(1)>"  # clients must render this as text


def test_filter_keys_cannot_inject_sql(engine: RAGEngine) -> None:
    engine.ingest_bytes("docs", b"hello world", "a.txt", metadata={"team": "a"})
    with pytest.raises(InvalidInputError):
        engine.retrieve("hello", "docs", filters={"team') OR 1=1 --": "x"})
    assert (
        engine.retrieve("hello", "docs", mode="sparse", filters={"team": "a' OR '1'='1"}).hits == ()
    )


def test_collection_names_are_restricted(engine: RAGEngine) -> None:
    for name in ("../x", "a/b", "UPPER", "", "x" * 64, "name with space"):
        with pytest.raises(InvalidInputError):
            engine.create_collection(name)


def test_oversized_files_are_rejected_before_reading(tmp_path: Path) -> None:
    with make_engine(tmp_path, ingestion={"max_file_bytes": 10}) as rag:
        rag.create_collection("docs")
        (tmp_path / "big.txt").write_bytes(b"x" * 100)
        item = rag.ingest_path("docs", tmp_path / "big.txt").items[0]
        assert item.status is IngestionStatus.FAILED and item.error_code == "document_rejected"
