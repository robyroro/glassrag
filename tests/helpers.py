"""Shared test helpers.

Tests run offline by default: the hashing embedder replaces model inference, the in-memory vector
store replaces Qdrant, and generation uses a scripted fake provider. Tests that need real models
or services carry the ``models``, ``ollama`` or ``qdrant_server`` markers and are skipped unless
explicitly selected with ``-m``.

The metadata store is SQLite. With ``RAG_ENGINE_TEST_POSTGRES_DSN`` set, the PostgreSQL store
tests run against that database (each test in its own schema, dropped at the end of the session),
and ``RAG_ENGINE_TEST_STORE=postgres`` makes every engine built by ``make_engine`` use PostgreSQL.
``RAG_ENGINE_TEST_VECTORS=pgvector`` makes those engines keep their vectors in that database too
(it needs the pgvector extension). The variables are read once at import, before the hermetic
environment fixture clears ``RAG_ENGINE_*`` variables.
"""

from __future__ import annotations

import io
import os
import uuid
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path

from rag_engine import RAGEngine
from rag_engine.config import Settings
from rag_engine.core.models import (
    ChatMessage,
    GenerationChunk,
    GenerationOptions,
    GenerationResult,
    TokenUsage,
)
from rag_engine.embeddings.providers import HashingEmbedder
from rag_engine.storage.metadata import MetadataStore, PostgresStore, SQLiteStore
from rag_engine.storage.pgvector import PgVectorStore
from rag_engine.storage.vectors import InMemoryVectorStore

REPO_ROOT = Path(__file__).resolve().parents[1]
SMOKE_DATASET = REPO_ROOT / "benchmarks" / "datasets" / "smoke"
SAMPLE_DOCS = REPO_ROOT / "examples" / "sample-docs"

TEST_POSTGRES_DSN = os.environ.get("RAG_ENGINE_TEST_POSTGRES_DSN") or None
TEST_STORE = os.environ.get("RAG_ENGINE_TEST_STORE", "sqlite")
TEST_SCHEMA_PREFIX = "rag_test_"
if TEST_STORE not in ("sqlite", "postgres"):
    raise RuntimeError("RAG_ENGINE_TEST_STORE must be 'sqlite' or 'postgres'")
if TEST_STORE == "postgres" and TEST_POSTGRES_DSN is None:
    raise RuntimeError("RAG_ENGINE_TEST_STORE=postgres needs RAG_ENGINE_TEST_POSTGRES_DSN")
TEST_VECTORS = os.environ.get("RAG_ENGINE_TEST_VECTORS", "memory")
if TEST_VECTORS not in ("memory", "pgvector"):
    raise RuntimeError("RAG_ENGINE_TEST_VECTORS must be 'memory' or 'pgvector'")
if TEST_VECTORS == "pgvector" and TEST_POSTGRES_DSN is None:
    raise RuntimeError("RAG_ENGINE_TEST_VECTORS=pgvector needs RAG_ENGINE_TEST_POSTGRES_DSN")


def new_postgres_schema() -> str:
    return TEST_SCHEMA_PREFIX + uuid.uuid4().hex[:16]


def make_postgres_store(schema: str | None = None) -> PostgresStore:
    """A PostgreSQL store in a fresh schema (or ``schema``, to open a second connection)."""
    if TEST_POSTGRES_DSN is None:
        raise RuntimeError("RAG_ENGINE_TEST_POSTGRES_DSN is not set")
    return PostgresStore(TEST_POSTGRES_DSN, schema=schema or new_postgres_schema())


def pgvector_available() -> bool:
    """Whether the test database can provide the pgvector extension."""
    if TEST_POSTGRES_DSN is None:
        return False
    import psycopg

    with psycopg.connect(TEST_POSTGRES_DSN, autocommit=True) as conn:
        row = conn.execute("SELECT 1 FROM pg_available_extensions WHERE name = 'vector'").fetchone()
    return row is not None


def make_pgvector_store(index: str = "hnsw", schema: str | None = None) -> PgVectorStore:
    """A pgvector store in a fresh schema (dropped with the other test schemas)."""
    if TEST_POSTGRES_DSN is None:
        raise RuntimeError("RAG_ENGINE_TEST_POSTGRES_DSN is not set")
    return PgVectorStore(
        TEST_POSTGRES_DSN,
        schema=schema or new_postgres_schema(),
        index=index,  # type: ignore[arg-type]
    )


def open_second_store(engine: RAGEngine) -> MetadataStore:
    """Another connection to the engine's metadata store, as a second process would open."""
    if isinstance(engine.store, PostgresStore):
        return make_postgres_store(engine.store.schema_name)
    return SQLiteStore(engine.settings.sqlite_path)


def raw_rows(
    store: MetadataStore, sql: str, params: Sequence[object] = ()
) -> list[tuple[object, ...]]:
    """Run raw SQL written with ``?`` placeholders on either store; rows as tuples."""
    with store._lock:
        if isinstance(store, PostgresStore):
            cursor = store._conn.execute(sql.replace("?", "%s"), params)
            return [tuple(row.values()) for row in cursor.fetchall()] if cursor.description else []
        return [tuple(row) for row in store._conn.execute(sql, params).fetchall()]


def make_store(settings: Settings) -> MetadataStore:
    """The metadata store for a test engine: SQLite, or PostgreSQL under TEST_STORE."""
    if TEST_STORE == "postgres":
        return make_postgres_store()
    return SQLiteStore(settings.sqlite_path)


class FakeGenerator:
    """Deterministic generation provider. ``respond`` maps the prompt messages to an answer."""

    provider = "fake"
    model = "fake-model"
    is_remote = False

    def __init__(
        self, respond: Callable[[Sequence[ChatMessage]], str] | str = "Answer [1]."
    ) -> None:
        self._respond = respond
        self.calls: list[list[ChatMessage]] = []

    def _text(self, messages: Sequence[ChatMessage]) -> str:
        self.calls.append(list(messages))
        return self._respond(messages) if callable(self._respond) else self._respond

    def generate(
        self, messages: Sequence[ChatMessage], options: GenerationOptions
    ) -> GenerationResult:
        return GenerationResult(
            text=self._text(messages),
            provider=self.provider,
            model=self.model,
            usage=TokenUsage(prompt_tokens=10, completion_tokens=5),
        )

    def stream(
        self, messages: Sequence[ChatMessage], options: GenerationOptions
    ) -> Iterator[GenerationChunk]:
        text = self._text(messages)
        for i in range(0, len(text), 4):
            yield GenerationChunk(text=text[i : i + 4])
        yield GenerationChunk(done=True, usage=TokenUsage(prompt_tokens=10, completion_tokens=5))

    def health(self) -> tuple[bool, str]:
        return True, "fake"


def make_settings(tmp_path: Path, **overrides: object) -> Settings:
    base: dict[str, object] = {
        "data_dir": tmp_path / "data",
        "embedding": {"provider": "hashing", "dimension": 256},
        "vector_store": {"provider": "memory"},
    }
    # Parsing in-process keeps most tests fast; test_parser_sandbox.py covers isolation.
    ingestion = {"isolation": "none", **dict(overrides.pop("ingestion", {}))}  # type: ignore[call-overload]
    base["ingestion"] = ingestion
    base.update(overrides)
    return Settings(**base)  # type: ignore[arg-type]


def make_engine(
    tmp_path: Path,
    *,
    generator: object | None = None,
    telemetry: object | None = None,
    **overrides: object,
) -> RAGEngine:
    settings = make_settings(tmp_path, **overrides)
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    return RAGEngine(
        settings,
        store=make_store(settings),
        vectors=make_pgvector_store() if TEST_VECTORS == "pgvector" else InMemoryVectorStore(),
        embedder=HashingEmbedder(256),
        generator=generator,  # type: ignore[arg-type]
        telemetry=telemetry,  # type: ignore[arg-type]
    )


# ---------------------------------------------------------------------------
# Binary fixtures generated in code, so the repository holds no opaque test files.
# ---------------------------------------------------------------------------


def make_pdf(pages: Sequence[str], title: str | None = None) -> bytes:
    """Build a minimal valid PDF with one text line per page (Helvetica, WinAnsi)."""

    def escape(text: str) -> str:
        return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    objects: list[bytes] = []
    page_ids = [4 + 2 * i for i in range(len(pages))]
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode())
    objects.append(
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
    )
    for i, text in enumerate(pages):
        content_id = page_ids[i] + 1
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {content_id} 0 R "
            f"/Resources << /Font << /F1 3 0 R >> >> >>".encode()
        )
        stream = f"BT /F1 12 Tf 72 720 Td ({escape(text)}) Tj ET".encode("cp1252")
        objects.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
    info_id = None
    if title:
        objects.append(f"<< /Title ({escape(title)}) >>".encode())
        info_id = len(objects)

    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(f"{number} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        out.write(f"{offset:010d} 00000 n \n".encode())
    trailer = f"<< /Size {len(objects) + 1} /Root 1 0 R"
    if info_id:
        trailer += f" /Info {info_id} 0 R"
    out.write(f"trailer\n{trailer} >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return out.getvalue()


def make_docx(
    blocks: Sequence[tuple[str, str]], table: Sequence[Sequence[str]] | None = None
) -> bytes:
    """Build a DOCX from ``(style, text)`` pairs, e.g. ``("Heading 1", "Intro")``."""
    import docx

    document = docx.Document()
    for style, text in blocks:
        document.add_paragraph(text, style=style)
    if table:
        grid = document.add_table(rows=len(table), cols=len(table[0]))
        for r, row in enumerate(table):
            for c, value in enumerate(row):
                grid.cell(r, c).text = value
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()
