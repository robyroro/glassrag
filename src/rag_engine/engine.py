"""The engine facade: the main Python entry point.

Example::

    from rag_engine import RAGEngine, load_settings

    with RAGEngine.from_settings(load_settings()) as engine:
        engine.create_collection("docs")
        engine.ingest_path("docs", "./my-documents")
        result = engine.retrieve("How do I rotate keys?", collection="docs")
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections import Counter
from collections.abc import Callable, Generator, Iterable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from types import TracebackType
from typing import Any, Self

from rag_engine.chunking.builder import build_chunks, index_text
from rag_engine.chunking.strategies import ChunkSizing, build_chunker
from rag_engine.config import Settings, load_settings
from rag_engine.context.assembler import ContextAssembler
from rag_engine.core import ids
from rag_engine.core.errors import (
    AccessDeniedError,
    CollectionNotFoundError,
    ConfigurationError,
    ConflictError,
    DocumentNotFoundError,
    InvalidInputError,
    ProviderError,
    RagEngineError,
)
from rag_engine.core.models import (
    Answer,
    AnswerabilityCheck,
    AnswerStatus,
    AssembledContext,
    BulkDeleteReport,
    ChatMessage,
    CollectionInfo,
    DeletedDocumentInfo,
    Document,
    DocumentChunk,
    GenerationOptions,
    GenerationResult,
    IngestionItemResult,
    IngestionReport,
    IngestionStatus,
    Metadata,
    MetadataFilter,
    MetadataUpdateReport,
    QueryEvent,
    RetrievalMode,
    RetrievalRequest,
    RetrievalResult,
    TokenUsage,
    can_read,
    can_write,
    normalize_access_groups,
    utc_now,
    validate_collection_name,
    validate_metadata_keys,
)
from rag_engine.core.protocols import (
    EmbeddingProvider,
    GenerationProvider,
    Reranker,
    TokenCounter,
    VectorRecord,
    VectorStore,
)
from rag_engine.core.tokens import build_token_counter
from rag_engine.factory import (
    build_embedder,
    build_entailment,
    build_generator,
    build_metadata_store,
    build_reranker,
    build_vector_store,
)
from rag_engine.grounding.citations import check_grounding
from rag_engine.grounding.entailment import EntailmentScorer
from rag_engine.grounding.prompts import (
    ANSWERABILITY_MAX_TOKENS,
    build_answerability_messages,
    build_messages,
    parse_answerability,
)
from rag_engine.ingestion.detect import SUPPORTED_EXTENSIONS, DocumentFormat, detect_format
from rag_engine.ingestion.parsers import parse
from rag_engine.ingestion.sandbox import ParserSandbox
from rag_engine.observability.telemetry import (
    NOOP,
    AttributeValue,
    Span,
    Telemetry,
    build_telemetry,
    error_type,
)
from rag_engine.retrieval.graph import GraphExpander, GraphIndexCache
from rag_engine.retrieval.lexical import build_tokenizer
from rag_engine.retrieval.multistep import MultiStepRetriever
from rag_engine.retrieval.pipeline import RetrievalPipeline
from rag_engine.retrieval.retrievers import BM25Retriever, DenseRetriever
from rag_engine.storage.metadata import MetadataStore

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[int, int, IngestionItemResult], None]


@dataclass(frozen=True)
class IngestionSource:
    """One document to ingest. ``source_key`` identifies the document across versions.

    ``access_groups`` sets the document's groups (empty: visible to every caller). ``None`` keeps
    the groups of the version it replaces; a new document then gets the ingesting caller's groups,
    or none for an unrestricted caller.
    """

    data: bytes
    filename: str
    source_key: str | None = None
    title: str | None = None
    source_uri: str | None = None
    mime_type: str | None = None
    metadata: Metadata = field(default_factory=dict)
    access_groups: Sequence[str] | None = None

    @property
    def key(self) -> str:
        return self.source_key or self.filename


@dataclass
class _Prepared:
    index: int
    source: IngestionSource
    document: Document
    chunks: list[DocumentChunk]
    term_frequencies: list[Counter[str]]
    texts: list[str]
    status: IngestionStatus
    started: float


def _ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000.0, 3)


MAX_BULK_DOCUMENTS = 500
RESERVED_METADATA_KEYS = frozenset({"document_id"})


def _payload(
    document_id: str, metadata: Metadata, access_groups: Sequence[str] = ()
) -> dict[str, Any]:
    """The vector payload of a document's chunks: what dense filtering reads. Public documents
    carry no ``access`` key, so payloads written before access groups existed stay public."""
    payload: dict[str, Any] = {"document_id": document_id, "user": dict(metadata)}
    if access_groups:
        payload["access"] = list(access_groups)
    return payload


def _document_groups(
    requested: Sequence[str] | None, caller: frozenset[str] | None
) -> tuple[str, ...] | None:
    """Validate the groups a caller asks for; ``None`` means "not specified"."""
    if requested is None:
        return None
    try:
        groups = normalize_access_groups(requested)
    except ValueError as exc:
        raise InvalidInputError(str(exc)) from exc
    if caller is not None and not can_write(groups, caller):
        raise AccessDeniedError(
            "access groups must be a non-empty subset of the groups of this API key"
        )
    return groups


def _ingest_groups(
    existing: Document | None, requested: tuple[str, ...] | None, caller: frozenset[str] | None
) -> tuple[str, ...]:
    """The groups an ingested version gets: the requested ones, else those of the version it
    replaces, else the caller's (none for an unrestricted caller)."""
    if existing is not None and not can_write(existing.access_groups, caller):
        raise AccessDeniedError("this source key belongs to a document this API key may not change")
    if requested is not None:
        return requested
    if existing is not None:
        return existing.access_groups
    return tuple(sorted(caller)) if caller is not None else ()


def _bulk_ids(document_ids: Sequence[str]) -> list[str]:
    if isinstance(document_ids, str):
        raise InvalidInputError("document_ids must be a list of IDs, not a string")
    ids = list(dict.fromkeys(document_ids))
    if not ids:
        raise InvalidInputError("at least one document ID is required")
    if len(ids) > MAX_BULK_DOCUMENTS:
        raise InvalidInputError(f"at most {MAX_BULK_DOCUMENTS} documents per request")
    return ids


def _metadata_patch(
    to_set: Metadata | None, to_remove: Sequence[str] | None
) -> tuple[Metadata, frozenset[str]]:
    values = dict(to_set or {})
    if isinstance(to_remove, str):
        raise InvalidInputError("remove must be a list of keys, not a string")
    removed = frozenset(to_remove or ())
    if not values and not removed:
        raise InvalidInputError("the patch sets and removes nothing")
    try:
        validate_metadata_keys(values)
        validate_metadata_keys(dict.fromkeys(removed))
    except ValueError as exc:
        raise InvalidInputError(str(exc)) from exc
    both = sorted(removed & values.keys())
    if both:
        raise InvalidInputError(f"keys cannot be both set and removed: {', '.join(both)}")
    reserved = sorted(RESERVED_METADATA_KEYS & values.keys())
    if reserved:
        raise InvalidInputError(f"reserved metadata key: {', '.join(reserved)}")
    return values, removed


class RAGEngine:
    def __init__(
        self,
        settings: Settings,
        *,
        store: MetadataStore,
        vectors: VectorStore,
        embedder: EmbeddingProvider,
        reranker: Reranker | None = None,
        generator: GenerationProvider | None = None,
        token_counter: TokenCounter | None = None,
        telemetry: Telemetry | None = None,
        entailment: EntailmentScorer | None = None,
    ) -> None:
        self.settings = settings
        self._entailment_override = entailment
        self.entailment: EntailmentScorer | None = entailment
        self._grounding: object = None
        self.telemetry: Telemetry = telemetry or NOOP
        self.store = store
        self.vectors = vectors
        self.embedder = embedder
        self.reranker = reranker
        self.generator = generator
        self.token_counter: TokenCounter = token_counter or build_token_counter(
            settings.chunking.token_counter
        )
        self.lexical = build_tokenizer(
            stopwords=settings.retrieval.sparse.stopwords,
            split_identifiers=settings.retrieval.sparse.split_identifiers,
        )
        chunking = settings.chunking
        self.chunker = build_chunker(
            chunking.strategy,
            self.token_counter,
            ChunkSizing(chunking.max_tokens, chunking.overlap_tokens, chunking.min_tokens),
        )
        self._executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="rag-engine")
        # Serializes committing a document version with metadata updates in this process, so an
        # update never pairs one version's chunk IDs with another version's rows.
        self._document_write_lock = threading.RLock()
        self.parser_sandbox = self._build_parser_sandbox()
        # Outlives reconfigure(): the graph depends on the stored chunks, not on query settings.
        self.graph_cache = GraphIndexCache(self.store)
        self._build_query_components()

    def _build_parser_sandbox(self) -> ParserSandbox | None:
        ingestion = self.settings.ingestion
        return ParserSandbox(ingestion) if ingestion.isolation == "process" else None

    def _build_query_components(self) -> None:
        settings = self.settings
        self.sparse = BM25Retriever(
            self.store, self.lexical, k1=settings.retrieval.sparse.k1, b=settings.retrieval.sparse.b
        )
        self.pipeline = RetrievalPipeline(
            store=self.store,
            sparse=self.sparse,
            dense=DenseRetriever(self.embedder, self.vectors, settings.embedding.metric),
            reranker=self.reranker,
            settings=settings.retrieval,
            rerank_settings=settings.reranking,
            executor=self._executor,
            contextual_headers=settings.chunking.contextual_headers,
            telemetry=self.telemetry,
        )
        self.assembler = ContextAssembler(
            self.token_counter, settings.context, embedder=self.embedder
        )
        if self._entailment_override is None and settings.grounding != self._grounding:
            # Built lazily: the model loads on the first answer that needs it.
            self.entailment = build_entailment(settings)
        self._grounding = settings.grounding

    def reconfigure(
        self,
        settings: Settings,
        *,
        reranker: Reranker | None,
        generator: GenerationProvider | None,
    ) -> None:
        """Swap query-time settings (retrieval, reranking, context, generation) in place.

        Settings that shape the index (embedding, chunking, lexical tokenization) must not change;
        indexed data would no longer match them.
        """
        for section in ("embedding", "chunking"):
            if getattr(settings, section) != getattr(self.settings, section):
                raise ConfigurationError(f"'{section}' settings cannot change without re-indexing")
        if settings.retrieval.sparse != self.settings.retrieval.sparse:
            raise ConfigurationError("lexical settings cannot change without re-indexing")
        old_generator = self.generator
        ingestion_changed = settings.ingestion != self.settings.ingestion
        self.settings = settings
        if ingestion_changed:
            if self.parser_sandbox is not None:
                self.parser_sandbox.close()
            self.parser_sandbox = self._build_parser_sandbox()
        self.reranker = reranker
        self.generator = generator
        close = getattr(old_generator, "close", None)
        if old_generator is not generator and callable(close):
            close()
        self._build_query_components()

    @classmethod
    def from_settings(cls, settings: Settings | None = None) -> RAGEngine:
        settings = settings or load_settings()
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        store = build_metadata_store(settings)
        telemetry = NOOP
        try:
            telemetry = build_telemetry(settings.telemetry)
            return cls(
                settings,
                store=store,
                vectors=build_vector_store(settings),
                embedder=build_embedder(settings),
                reranker=build_reranker(settings),
                generator=build_generator(settings.generation),
                telemetry=telemetry,
            )
        except BaseException:
            telemetry.shutdown()
            store.close()
            raise

    def close(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)
        if self.parser_sandbox is not None:
            self.parser_sandbox.close()
        self.vectors.close()
        self.store.close()
        close = getattr(self.generator, "close", None)
        if callable(close):
            close()
        self.telemetry.shutdown()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    # -- collections --------------------------------------------------------

    @staticmethod
    def _name(name: str) -> str:
        try:
            return validate_collection_name(name)
        except ValueError as exc:
            raise InvalidInputError(str(exc)) from exc

    def create_collection(self, name: str, *, exist_ok: bool = False) -> CollectionInfo:
        """Create a collection bound to the engine's current embedding model and metric."""
        self._name(name)
        if self.store.collection_exists(name):
            if exist_ok:
                return self.get_collection(name)
            raise ConflictError(f"Collection '{name}' already exists.")
        info = CollectionInfo(
            name=name,
            embedding_provider=self.embedder.provider,
            embedding_model=self.embedder.model,
            dimension=self.embedder.dimension,
            metric=self.settings.embedding.metric,
            created_at=utc_now(),
        )
        self.vectors.create_collection(name, info.dimension, info.metric)
        self.store.create_collection(info)
        return self.get_collection(name)

    def get_collection(self, name: str) -> CollectionInfo:
        return self.store.get_collection(self._name(name))

    def require_collection(self, name: str) -> None:
        """Raise ``CollectionNotFoundError`` unless the collection exists. Counts nothing."""
        if not self.store.collection_exists(self._name(name)):
            raise CollectionNotFoundError(name)

    def list_collections(self, limit: int = 100, offset: int = 0) -> list[CollectionInfo]:
        return self.store.list_collections(limit, offset)

    def delete_collection(self, name: str) -> None:
        """Delete a collection, its documents, chunks, lexical postings and vectors."""
        self.require_collection(name)
        self.store.delete_collection(name)
        self.sparse.evict(name)
        self.graph_cache.evict(name)
        self.vectors.drop_collection(name)

    def _compatible_collection(self, name: str) -> CollectionInfo:
        info = self.store.get_collection(self._name(name), with_counts=False)
        if info.embedding_model != self.embedder.model or info.dimension != self.embedder.dimension:
            raise ConfigurationError(
                f"collection '{name}' was indexed with "
                f"{info.embedding_provider}:{info.embedding_model} "
                f"({info.dimension} dimensions) but the engine is configured with "
                f"{self.embedder.provider}:{self.embedder.model} ({self.embedder.dimension}). "
                "Use the original embedding model or re-index into a new collection."
            )
        return info

    def verify_collection(self, name: str) -> dict[str, Any]:
        """Compare chunk rows with stored vectors. A mismatch indicates an interrupted write."""
        self.require_collection(name)
        chunk_count = len(self.store.chunk_ids(name))
        vector_count = self.vectors.count(name)
        return {
            "collection": name,
            "chunks": chunk_count,
            "vectors": vector_count,
            "consistent": chunk_count == vector_count,
        }

    # -- ingestion ----------------------------------------------------------

    def ingest_bytes(
        self,
        collection: str,
        data: bytes,
        filename: str,
        *,
        source_key: str | None = None,
        title: str | None = None,
        source_uri: str | None = None,
        mime_type: str | None = None,
        metadata: Metadata | None = None,
        access_groups: Sequence[str] | None = None,
        caller_groups: frozenset[str] | None = None,
    ) -> IngestionItemResult:
        """Ingest one document. ``access_groups`` are the document's groups (see
        :class:`IngestionSource`); ``caller_groups`` restrict the caller (``None``: none)."""
        report = self.ingest_sources(
            collection,
            [
                IngestionSource(
                    data,
                    filename,
                    source_key,
                    title,
                    source_uri,
                    mime_type,
                    dict(metadata or {}),
                    access_groups,
                )
            ],
            caller_groups=caller_groups,
        )
        return report.items[0]

    def ingest_path(
        self,
        collection: str,
        path: str | Path,
        *,
        recursive: bool = True,
        metadata: Metadata | None = None,
        access_groups: Sequence[str] | None = None,
        progress: ProgressCallback | None = None,
    ) -> IngestionReport:
        """Ingest a file or every supported file under a directory.

        Hidden files and directories and symbolic links are skipped. Source keys are paths relative
        to ``path`` (or the file name for a single file), so re-ingesting the same tree updates
        documents in place.
        """
        root = Path(path)
        files = self._discover(root, recursive=recursive)
        if not files:
            raise InvalidInputError(f"no supported files found at {root}")
        max_bytes = self.settings.ingestion.max_file_bytes
        base = root if root.is_dir() else root.parent

        def sources() -> Iterator[IngestionSource | IngestionItemResult]:
            for file in files:
                key = file.relative_to(base).as_posix()
                size = file.stat().st_size
                if size > max_bytes:
                    yield IngestionItemResult(
                        source=key,
                        status=IngestionStatus.FAILED,
                        error_code="document_rejected",
                        error=f"file size {size} bytes exceeds the limit of {max_bytes} bytes",
                    )
                    continue
                yield IngestionSource(
                    data=file.read_bytes(),
                    filename=file.name,
                    source_key=key,
                    source_uri=key,
                    metadata=dict(metadata or {}),
                    access_groups=access_groups,
                )

        return self.ingest_sources(collection, sources(), progress=progress, total=len(files))

    @staticmethod
    def _discover(root: Path, *, recursive: bool) -> list[Path]:
        if root.is_symlink():
            return []
        if root.is_file():
            return [root] if root.suffix.lower() in SUPPORTED_EXTENSIONS else []
        if not root.is_dir():
            raise InvalidInputError(f"path does not exist: {root}")
        found: list[Path] = []
        for directory, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith(".")) if recursive else []
            for name in sorted(filenames):
                file = Path(directory) / name
                if name.startswith(".") or file.is_symlink():
                    continue
                if file.suffix.lower() in SUPPORTED_EXTENSIONS:
                    found.append(file)
        return found

    def ingest_sources(
        self,
        collection: str,
        sources: Iterable[IngestionSource | IngestionItemResult],
        *,
        progress: ProgressCallback | None = None,
        total: int | None = None,
        caller_groups: frozenset[str] | None = None,
    ) -> IngestionReport:
        """Ingest documents with per-document error isolation.

        Embeddings are computed in batches spanning several documents for throughput; each document
        is then committed atomically. A failure affects only the documents involved.

        A caller restricted to ``caller_groups`` gives documents a non-empty subset of its groups
        and cannot replace a document it does not own (see :func:`can_write`).
        """
        with self.telemetry.span("rag.ingest", {"rag.collection": collection}) as span:
            report = self._ingest_sources(
                collection, sources, progress=progress, total=total, caller=caller_groups
            )
            statuses = {status.value: report.count(status) for status in IngestionStatus}
            chunks = sum(item.chunk_count for item in report.items if item.status in _WRITTEN)
            span.set_many({f"rag.ingest.{name}": count for name, count in statuses.items()})
            span.set_many({"rag.ingest.documents": len(report.items), "rag.ingest.chunks": chunks})
        self.telemetry.record_ingestion(collection, statuses, chunks)
        return report

    def _ingest_sources(
        self,
        collection: str,
        sources: Iterable[IngestionSource | IngestionItemResult],
        *,
        progress: ProgressCallback | None,
        total: int | None,
        caller: frozenset[str] | None = None,
    ) -> IngestionReport:
        started = time.perf_counter()
        self._compatible_collection(collection)
        results: dict[int, IngestionItemResult] = {}
        pending: list[_Prepared] = []
        pending_fingerprints: dict[str, str] = {}
        pending_chunks = 0
        group_size = max(64, self.settings.embedding.batch_size * 4)
        count = 0

        def finish(index: int, result: IngestionItemResult) -> None:
            results[index] = result
            if progress is not None:
                progress(len(results), total or 0, result)
            log = logger.warning if result.status is IngestionStatus.FAILED else logger.debug
            log(
                "ingest %s: %s (%d chunks)%s",
                result.source,
                result.status.value,
                result.chunk_count,
                f" - {result.error}" if result.error else "",
            )

        def flush() -> None:
            nonlocal pending_chunks
            if pending:
                for index, result in self._commit(collection, pending):
                    finish(index, result)
            pending.clear()
            pending_fingerprints.clear()
            pending_chunks = 0

        for index, source in enumerate(sources):
            count += 1
            if isinstance(source, IngestionItemResult):
                finish(index, source)
                continue
            if any(p.source.key == source.key for p in pending):
                flush()
            outcome = self._prepare(collection, index, source, pending_fingerprints, caller)
            if isinstance(outcome, IngestionItemResult):
                finish(index, outcome)
                continue
            pending.append(outcome)
            pending_fingerprints[outcome.document.fingerprint] = outcome.document.id
            pending_chunks += len(outcome.chunks)
            if pending_chunks >= group_size:
                flush()
        flush()
        ordered = tuple(results[i] for i in sorted(results))
        return IngestionReport(collection=collection, items=ordered, elapsed_ms=_ms(started))

    def _prepare(
        self,
        collection: str,
        index: int,
        source: IngestionSource,
        pending_fingerprints: dict[str, str],
        caller: frozenset[str] | None = None,
    ) -> _Prepared | IngestionItemResult:
        started = time.perf_counter()
        key = source.key

        def failed(code: str, message: str) -> IngestionItemResult:
            return IngestionItemResult(
                source=key,
                status=IngestionStatus.FAILED,
                error_code=code,
                error=message,
                elapsed_ms=_ms(started),
            )

        try:
            try:
                validate_metadata_keys(source.metadata)
            except ValueError as exc:
                raise InvalidInputError(str(exc)) from exc
            requested = _document_groups(source.access_groups, caller)
            existing = self.store.find_document_by_source(collection, key)
            groups = _ingest_groups(existing, requested, caller)
        except (InvalidInputError, AccessDeniedError) as exc:
            return failed(exc.code, str(exc))
        fingerprint = ids.fingerprint(source.data)
        if existing is not None and existing.fingerprint == fingerprint:
            if groups != existing.access_groups:
                self.set_access_groups(collection, [existing.id], groups)
            return IngestionItemResult(
                source=key,
                status=IngestionStatus.UNCHANGED,
                document_id=existing.id,
                version=existing.version,
                chunk_count=existing.chunk_count,
                elapsed_ms=_ms(started),
            )
        duplicate_id = pending_fingerprints.get(fingerprint)
        if duplicate_id is None:
            duplicate = self.store.find_document_by_fingerprint(
                collection, fingerprint, exclude_source_key=key
            )
            # A caller is never told the ID of a document it may not see; it gets its own copy.
            visible = duplicate is not None and can_read(duplicate.access_groups, caller)
            duplicate_id = duplicate.id if duplicate is not None and visible else None
        if duplicate_id is not None:
            return IngestionItemResult(
                source=key,
                status=IngestionStatus.DUPLICATE,
                duplicate_of=duplicate_id,
                elapsed_ms=_ms(started),
            )
        try:
            fmt: DocumentFormat = detect_format(source.data, source.filename, source.mime_type)
            if self.parser_sandbox is not None:
                parsed = self.parser_sandbox.parse(source.data, fmt)
            else:
                parsed = parse(source.data, fmt, self.settings.ingestion)
        except RagEngineError as exc:
            return failed(exc.code, str(exc))
        except Exception as exc:
            logger.exception("unexpected parser failure for %s", key)
            return failed("document_rejected", f"could not parse document ({type(exc).__name__})")

        now = utc_now()
        metadata: Metadata = {f"extracted_{k}": v for k, v in parsed.extracted_metadata.items()}
        metadata.update(source.metadata)
        document = Document(
            id=ids.document_id(collection, key),
            collection=collection,
            source_key=key,
            title=source.title or parsed.title or Path(source.filename).stem or key,
            source_uri=source.source_uri,
            mime_type=fmt.value,
            fingerprint=fingerprint,
            version=existing.version + 1 if existing else 1,
            size_bytes=len(source.data),
            chunk_count=0,
            metadata=metadata,
            access_groups=groups,
            created_at=existing.created_at if existing else now,
            updated_at=now,
        )
        spans = self.chunker.split(parsed)
        chunks = build_chunks(
            document, parsed, spans, strategy=self.chunker.name, counter=self.token_counter
        )
        document = document.model_copy(update={"chunk_count": len(chunks)})
        texts = [
            index_text(c, contextual_headers=self.settings.chunking.contextual_headers)
            for c in chunks
        ]
        return _Prepared(
            index=index,
            source=source,
            document=document,
            chunks=chunks,
            term_frequencies=[self.lexical.term_frequencies(t) for t in texts],
            texts=texts,
            status=IngestionStatus.UPDATED if existing else IngestionStatus.INDEXED,
            started=started,
        )

    def _commit(
        self, collection: str, prepared: Sequence[_Prepared]
    ) -> list[tuple[int, IngestionItemResult]]:
        results: list[tuple[int, IngestionItemResult]] = []
        all_texts = [t for p in prepared for t in p.texts]
        try:
            vectors = self.embedder.embed_documents(all_texts)
        except ProviderError as exc:
            return [
                (
                    p.index,
                    IngestionItemResult(
                        source=p.source.key,
                        status=IngestionStatus.FAILED,
                        error_code=exc.code,
                        error=str(exc),
                        elapsed_ms=_ms(p.started),
                    ),
                )
                for p in prepared
            ]
        offset = 0
        for item in prepared:
            item_vectors = vectors[offset : offset + len(item.chunks)]
            offset += len(item.chunks)
            records = [
                VectorRecord(
                    id=chunk.id,
                    vector=vector,
                    payload=_payload(
                        item.document.id, item.document.metadata, item.document.access_groups
                    ),
                )
                for chunk, vector in zip(item.chunks, item_vectors, strict=True)
            ]
            try:
                with self._document_write_lock:
                    self._store_version(collection, item, records)
            except RagEngineError as exc:
                results.append(
                    (
                        item.index,
                        IngestionItemResult(
                            source=item.source.key,
                            status=IngestionStatus.FAILED,
                            error_code=exc.code,
                            error=str(exc),
                            elapsed_ms=_ms(item.started),
                        ),
                    )
                )
                continue
            results.append(
                (
                    item.index,
                    IngestionItemResult(
                        source=item.source.key,
                        status=item.status,
                        document_id=item.document.id,
                        version=item.document.version,
                        chunk_count=len(item.chunks),
                        elapsed_ms=_ms(item.started),
                    ),
                )
            )
        return results

    def _store_version(
        self, collection: str, item: _Prepared, records: Sequence[VectorRecord]
    ) -> None:
        """Write one prepared document version: vectors first, then SQLite and the BM25 delta."""
        self.vectors.upsert(collection, records)
        try:
            with self._index_writing(collection) as record:
                stale = self.store.replace_document(
                    item.document, item.chunks, item.term_frequencies
                )
                record(chunks=item.chunks, term_frequencies=item.term_frequencies, removed=stale)
        except Exception:
            self.vectors.delete(collection, [c.id for c in item.chunks])
            raise
        if stale:
            try:
                self.vectors.delete(collection, stale)
            except ProviderError as exc:  # orphans are filtered at read time
                logger.warning("could not delete %d stale vectors: %s", len(stale), exc)

    @contextmanager
    def _index_writing(self, collection: str) -> Iterator[Callable[..., None]]:
        """Wrap one metadata-store write so the BM25 index and the entity graph take it as a
        delta. The body calls the yielded function with the chunks it stored (and their term
        frequencies) and the chunk IDs it removed."""
        with (
            self.sparse.writing(collection) as lexical,
            self.graph_cache.writing(collection) as graph,
        ):

            def record(
                *,
                chunks: Sequence[DocumentChunk] = (),
                term_frequencies: Sequence[Counter[str]] = (),
                removed: Sequence[str] = (),
            ) -> None:
                lexical(
                    added=[(c.id, tf) for c, tf in zip(chunks, term_frequencies, strict=True)],
                    removed=removed,
                )
                graph(
                    added=[(c.id, c.metadata.document_title, c.text) for c in chunks],
                    removed=removed,
                )

            yield record

    # -- documents ----------------------------------------------------------

    def list_documents(
        self,
        collection: str,
        limit: int = 100,
        offset: int = 0,
        query: str | None = None,
        access_groups: frozenset[str] | None = None,
    ) -> list[Document]:
        """List documents by source key; ``query`` keeps those whose title or source key contains
        it (ASCII case ignored); ``access_groups`` (a caller's) keeps those the caller may see."""
        self.require_collection(collection)
        return self.store.list_documents(collection, limit, offset, query or None, access_groups)

    def get_document(
        self, collection: str, document_id: str, access_groups: frozenset[str] | None = None
    ) -> Document:
        """Fetch a document; one the caller may not see is reported as not found."""
        self.require_collection(collection)
        document = self.store.get_document(collection, document_id)
        if not can_read(document.access_groups, access_groups):
            raise DocumentNotFoundError(document_id)
        return document

    def list_chunks(
        self, collection: str, document_id: str, access_groups: frozenset[str] | None = None
    ) -> list[DocumentChunk]:
        self.get_document(collection, document_id, access_groups)
        return self.store.list_chunks(collection, document_id)

    def _owned(
        self, collection: str, document_ids: Sequence[str], caller: frozenset[str] | None
    ) -> list[str]:
        """The given IDs a caller may change (all of them for an unrestricted caller)."""
        if caller is None:
            return list(document_ids)
        found = self.store.documents_by_ids(collection, document_ids)
        return [i for i in document_ids if i in found and can_write(found[i].access_groups, caller)]

    def delete_document(
        self, collection: str, document_id: str, caller_groups: frozenset[str] | None = None
    ) -> int:
        """Delete a document with its chunks, postings and vectors; return the chunk count.

        A document the caller may not change is reported as not found."""
        self.require_collection(collection)
        with self._document_write_lock:
            if not self._owned(collection, [document_id], caller_groups):
                raise DocumentNotFoundError(document_id)
            with self._index_writing(collection) as record:
                chunk_ids = self.store.delete_document(collection, document_id)
                record(removed=chunk_ids)
        self.vectors.delete(collection, chunk_ids)
        return len(chunk_ids)

    def delete_documents(
        self,
        collection: str,
        document_ids: Sequence[str],
        caller_groups: frozenset[str] | None = None,
    ) -> BulkDeleteReport:
        """Delete several documents in one transaction. IDs not in the collection, or of
        documents the caller may not change, are reported as missing, so repeating a request is
        safe."""
        self.require_collection(collection)
        ids = _bulk_ids(document_ids)
        with self._document_write_lock:
            owned = self._owned(collection, ids, caller_groups)
            with self._index_writing(collection) as record:
                deleted = self.store.delete_documents(collection, owned) if owned else {}
                record(removed=[c for chunk_ids in deleted.values() for c in chunk_ids])
        stale = [c for chunk_ids in deleted.values() for c in chunk_ids]
        try:
            self.vectors.delete(collection, stale)
        except ProviderError as exc:  # orphans are filtered at read time
            logger.warning("could not delete %d vectors: %s", len(stale), exc)
        return BulkDeleteReport(
            deleted=tuple(
                DeletedDocumentInfo(document_id=i, chunks_removed=len(c))
                for i, c in deleted.items()
            ),
            missing=tuple(i for i in ids if i not in deleted),
        )

    def update_document_metadata(
        self,
        collection: str,
        document_id: str,
        *,
        set: Metadata | None = None,
        remove: Sequence[str] | None = None,
        caller_groups: frozenset[str] | None = None,
    ) -> Document:
        """Set and remove metadata keys of one document without re-indexing it.

        Filters see the new values at once. Raises ``DocumentNotFoundError`` if it is missing or
        the caller may not change it.
        """
        report = self.update_documents_metadata(
            collection, [document_id], set=set, remove=remove, caller_groups=caller_groups
        )
        if not report.updated:
            raise DocumentNotFoundError(document_id)
        return report.updated[0]

    def update_documents_metadata(
        self,
        collection: str,
        document_ids: Sequence[str],
        *,
        set: Metadata | None = None,
        remove: Sequence[str] | None = None,
        caller_groups: frozenset[str] | None = None,
    ) -> MetadataUpdateReport:
        """Apply one metadata patch to several documents without re-indexing them.

        Vector payloads change first, then the metadata store in one transaction; if that fails,
        the old payloads are put back. IDs not in the collection, or of documents the caller may
        not change, are reported as missing.
        """
        self.require_collection(collection)
        to_set, to_remove = _metadata_patch(set, remove)
        ids = _bulk_ids(document_ids)
        with self._document_write_lock:
            found = {
                i: d
                for i, d in self.store.documents_by_ids(collection, ids).items()
                if can_write(d.access_groups, caller_groups)
            }
            chunk_ids = self.store.chunk_ids_by_document(collection, list(found))
            new_metadata: dict[str, Metadata] = {}
            for document_id, document in found.items():
                merged = {k: v for k, v in document.metadata.items() if k not in to_remove}
                merged.update(to_set)
                new_metadata[document_id] = merged
            changed: list[str] = []
            try:
                for document_id, metadata in new_metadata.items():
                    self.vectors.set_payload(
                        collection,
                        chunk_ids[document_id],
                        _payload(document_id, metadata, found[document_id].access_groups),
                    )
                    changed.append(document_id)
                self.store.update_documents_metadata(collection, new_metadata, utc_now())
            except BaseException:
                self._restore_payloads(collection, found, chunk_ids, changed)
                raise
            updated = self.store.documents_by_ids(collection, list(new_metadata))
        return MetadataUpdateReport(
            updated=tuple(updated[i] for i in ids if i in updated),
            missing=tuple(i for i in ids if i not in found),
        )

    def set_access_groups(
        self,
        collection: str,
        document_ids: Sequence[str],
        groups: Sequence[str],
        *,
        caller_groups: frozenset[str] | None = None,
    ) -> MetadataUpdateReport:
        """Replace the access groups of documents without re-indexing them.

        An empty ``groups`` makes the documents visible to every caller. A restricted caller may
        change only documents it owns, to a non-empty subset of its groups; other IDs, and IDs
        not in the collection, are reported as missing.

        Vector payloads change first, then the metadata store; if that fails, the old payloads
        are put back. Retrieval also checks the metadata store, so it is the record that counts.
        """
        self.require_collection(collection)
        ids = _bulk_ids(document_ids)
        new_groups = _document_groups(groups, caller_groups) or ()
        with self._document_write_lock:
            found = {
                i: d
                for i, d in self.store.documents_by_ids(collection, ids).items()
                if can_write(d.access_groups, caller_groups)
            }
            chunk_ids = self.store.chunk_ids_by_document(collection, list(found))
            changed: list[str] = []
            try:
                for document_id, document in found.items():
                    self.vectors.set_payload(
                        collection,
                        chunk_ids[document_id],
                        _payload(document_id, document.metadata, new_groups),
                    )
                    changed.append(document_id)
                self.store.set_access_groups(
                    collection, dict.fromkeys(found, new_groups), utc_now()
                )
            except BaseException:
                self._restore_payloads(collection, found, chunk_ids, changed)
                raise
            updated = self.store.documents_by_ids(collection, list(found))
        return MetadataUpdateReport(
            updated=tuple(updated[i] for i in ids if i in updated),
            missing=tuple(i for i in ids if i not in found),
        )

    def _restore_payloads(
        self,
        collection: str,
        documents: dict[str, Document],
        chunk_ids: dict[str, list[str]],
        changed: Sequence[str],
    ) -> None:
        for document_id in changed:
            try:
                self.vectors.set_payload(
                    collection,
                    chunk_ids[document_id],
                    _payload(
                        document_id,
                        documents[document_id].metadata,
                        documents[document_id].access_groups,
                    ),
                )
            except Exception:  # best effort: the original error is what the caller needs
                logger.exception("could not restore vector payloads of %s", document_id)

    # -- retrieval and generation ------------------------------------------

    def retrieve(
        self,
        query: str | RetrievalRequest,
        collection: str | None = None,
        *,
        top_k: int | None = None,
        mode: RetrievalMode | str | None = None,
        filters: MetadataFilter | None = None,
        rerank: bool | None = None,
        candidate_k: int | None = None,
        access_groups: frozenset[str] | None = None,
        multi_step: bool | None = None,
        graph: bool | None = None,
    ) -> RetrievalResult:
        """Retrieve chunks; ``access_groups`` (a caller's) limits them to documents it may see.

        With ``multi_step`` (default: ``retrieval.multi_step.enabled``) retrieval runs in rounds
        whose follow-up queries the generation model writes (see ``retrieval.multistep``). With
        ``graph`` (default: ``retrieval.graph.enabled``) chunks linked to the top hits by shared
        entities are placed among them (see ``retrieval.graph``).
        """
        if isinstance(query, RetrievalRequest):
            request = query
            if access_groups is not None:
                request = request.model_copy(update={"access_groups": access_groups})
            if multi_step is not None:
                request = request.model_copy(update={"multi_step": multi_step})
            if graph is not None:
                request = request.model_copy(update={"graph": graph})
        else:
            if collection is None:
                raise InvalidInputError("collection is required")
            try:
                request = RetrievalRequest(
                    query=query,
                    collection=collection,
                    top_k=top_k,
                    mode=RetrievalMode(mode) if mode else None,
                    filters=filters,
                    rerank=rerank,
                    candidate_k=candidate_k,
                    multi_step=multi_step,
                    graph=graph,
                    access_groups=access_groups,
                )
            except ValueError as exc:
                raise InvalidInputError(str(exc)) from exc
        self._compatible_collection(request.collection)
        attributes = {"rag.collection": request.collection}
        if request.top_k is not None:
            attributes["rag.retrieval.top_k"] = request.top_k  # type: ignore[assignment]
        multi = self.uses_multi_step(request.multi_step)
        generator = self._require_generator("multi-step retrieval") if multi else None
        with self.telemetry.span("rag.retrieve", attributes) as span:
            if generator is None:
                result = self.pipeline.retrieve(request)
            else:
                result = self._multi_step(request, generator, span)
            if self.uses_graph(request.graph):
                result = GraphExpander(
                    cache=self.graph_cache,
                    store=self.store,
                    sparse=self.sparse,
                    settings=self.settings.retrieval.graph,
                ).expand(request, result, top_k=request.top_k or self.settings.retrieval.top_k)
                stage = result.trace.stage("graph")
                if stage is not None:
                    span.set_many(
                        {
                            "rag.retrieval.graph_placed": len(stage.detail["placed"]),
                            "rag.retrieval.graph_built": stage.detail["built"],
                        }
                    )
            mode = result.trace.mode.value
            span.set_many(
                {
                    "rag.retrieval.mode": mode,
                    "rag.retrieval.top_k": request.top_k or self.settings.retrieval.top_k,
                    "rag.retrieval.hits": len(result.hits),
                    "rag.retrieval.warnings": len(result.trace.warnings),
                }
            )
        self.telemetry.record_retrieval(
            request.collection, mode, result.trace.total_latency_ms / 1000.0
        )
        return result

    def uses_multi_step(self, requested: bool | None) -> bool:
        """Whether a request with ``multi_step=requested`` retrieves in rounds."""
        return self.settings.retrieval.multi_step.enabled if requested is None else requested

    def warm_graphs(self) -> threading.Thread | None:
        """Build the entity graph of every collection in a background thread, one after another,
        so the first queries do not wait for one. Does nothing (returns None) unless graph
        expansion is on by default (``retrieval.graph.enabled``)."""
        if not self.settings.retrieval.graph.enabled:
            return None
        names: list[str] = []
        while page := self.store.list_collections(500, len(names)):
            names.extend(info.name for info in page)
        return self.graph_cache.warm(names)

    def uses_graph(self, requested: bool | None) -> bool:
        """Whether a request with ``graph=requested`` runs graph expansion."""
        return self.settings.retrieval.graph.enabled if requested is None else requested

    def _multi_step(
        self, request: RetrievalRequest, generator: GenerationProvider, span: Span
    ) -> RetrievalResult:
        settings = self.settings.retrieval
        options = GenerationOptions(
            temperature=0.0, max_tokens=settings.multi_step.max_query_tokens
        )
        retriever = MultiStepRetriever(
            retrieve=self.pipeline.retrieve,
            ask=lambda messages: self._generate(generator, messages, options, span),
            settings=settings.multi_step,
            rrf_k=settings.rrf_k,
        )
        result = retriever.run(request, top_k=request.top_k or settings.top_k)
        stage = result.trace.stage("multi_step")
        if stage is not None:
            span.set_many(
                {
                    "rag.retrieval.rounds": len(stage.detail["rounds"]),
                    "rag.retrieval.stop_reason": stage.detail["stop_reason"],
                }
            )
        return result

    def _require_generator(self, purpose: str | None = None) -> GenerationProvider:
        if self.generator is None:
            if purpose is not None:
                raise ConfigurationError(
                    f"{purpose} needs a generation provider; set [generation] in the config"
                )
            raise ConfigurationError(
                "no generation provider is configured; "
                "use retrieve() or set [generation] in the config"
            )
        return self.generator

    def _options(self, options: GenerationOptions | None) -> GenerationOptions:
        if options is not None:
            return options
        cfg = self.settings.generation
        return GenerationOptions(temperature=cfg.temperature, max_tokens=cfg.max_tokens)

    def _abstain(
        self,
        question: str,
        retrieval: RetrievalResult,
        context: AssembledContext,
        *,
        reason: str = "no relevant evidence was retrieved",
        answerability: AnswerabilityCheck | None = None,
    ) -> Answer:
        return Answer(
            query=question,
            collection=retrieval.collection,
            status=AnswerStatus.ABSTAINED,
            text="",
            citations=(),
            abstain_reason=reason,
            retrieval=retrieval,
            context=context,
            answerability=answerability,
        )

    def uses_answerability_check(self, requested: bool | None) -> bool:
        """Whether a query with ``answerability_check=requested`` asks the model first."""
        return self.settings.grounding.answerability_check if requested is None else requested

    def _check_answerability(
        self,
        generator: GenerationProvider,
        question: str,
        context: AssembledContext,
        span: Span,
    ) -> AnswerabilityCheck:
        options = GenerationOptions(temperature=0.0, max_tokens=ANSWERABILITY_MAX_TOKENS)
        result = self._generate(
            generator, build_answerability_messages(question, context), options, span
        )
        check = AnswerabilityCheck(
            answerable=parse_answerability(result.text),
            reply=result.text.strip()[:200],
            latency_ms=result.latency_ms,
        )
        span.set("rag.answer.answerable", check.answerable)
        return check

    def _declined(
        self,
        generator: GenerationProvider,
        question: str,
        retrieval: RetrievalResult,
        context: AssembledContext,
        requested: bool | None,
        span: Span,
    ) -> tuple[Answer | None, AnswerabilityCheck | None]:
        """Run the answerability check if it is on; an abstention when the model says no."""
        if not self.uses_answerability_check(requested):
            return None, None
        check = self._check_answerability(generator, question, context, span)
        if check.answerable:
            return None, check
        reason = "the model judged that the sources do not answer the question"
        return self._abstain(
            question, retrieval, context, reason=reason, answerability=check
        ), check

    def _answer(
        self,
        question: str,
        retrieval: RetrievalResult,
        context: AssembledContext,
        generation: GenerationResult,
        answerability: AnswerabilityCheck | None = None,
    ) -> Answer:
        grounding = self.settings.grounding
        check = check_grounding(
            generation.text,
            context,
            question,
            entailment=self.entailment,
            threshold=grounding.threshold,
            enforce=grounding.enforce,
        )
        return Answer(
            query=question,
            collection=retrieval.collection,
            status=check.status,
            text=generation.text.strip(),
            citations=check.citations,
            invalid_citation_markers=check.invalid_markers,
            abstain_reason=check.abstain_reason,
            retrieval=retrieval,
            context=context,
            generation=generation,
            answerability=answerability,
        )

    def query(
        self,
        question: str,
        collection: str,
        *,
        top_k: int | None = None,
        mode: RetrievalMode | str | None = None,
        filters: MetadataFilter | None = None,
        rerank: bool | None = None,
        budget_tokens: int | None = None,
        options: GenerationOptions | None = None,
        access_groups: frozenset[str] | None = None,
        multi_step: bool | None = None,
        graph: bool | None = None,
        answerability_check: bool | None = None,
    ) -> Answer:
        """Retrieve evidence, assemble context, generate an answer and validate its citations.

        With ``answerability_check`` (default: ``grounding.answerability_check``) the model is
        first asked whether the sources state the answer, and the query abstains when it says no.
        """
        generator = self._require_generator()
        with self.telemetry.span(
            "rag.query", {"rag.collection": collection, "rag.stream": False}
        ) as span:
            retrieval = self.retrieve(
                question,
                collection,
                top_k=top_k,
                mode=mode,
                filters=filters,
                rerank=rerank,
                access_groups=access_groups,
                multi_step=multi_step,
                graph=graph,
            )
            context = self.assembler.assemble(
                retrieval.hits, budget_tokens=budget_tokens, query=question
            )
            span.set_many(_context_attributes(context))
            if not context.items:
                answer = self._abstain(question, retrieval, context)
            else:
                declined, check = self._declined(
                    generator, question, retrieval, context, answerability_check, span
                )
                if declined is not None:
                    answer = declined
                else:
                    generation = self._generate(
                        generator, build_messages(question, context), self._options(options), span
                    )
                    answer = self._answer(question, retrieval, context, generation, check)
            span.set("rag.answer.status", answer.status.value)
            return answer

    def _generate(
        self,
        generator: GenerationProvider,
        messages: list[ChatMessage],
        options: GenerationOptions,
        parent: Span,
    ) -> GenerationResult:
        span = self.telemetry.start(
            f"chat {generator.model}",
            _generation_attributes(generator),
            kind="client",
            parent=parent,
        )
        started = time.perf_counter()
        try:
            with span.activate():
                generation = generator.generate(messages, options)
            span.set_many(_usage_attributes(generation.usage, generation.finish_reason))
        except BaseException as exc:
            span.fail(exc)
            self.telemetry.record_generation(
                generator.provider,
                generator.model,
                time.perf_counter() - started,
                error=error_type(exc),
            )
            raise
        finally:
            span.end()
        self.telemetry.record_generation(
            generator.provider, generator.model, time.perf_counter() - started, generation.usage
        )
        return generation

    def stream_query(
        self,
        question: str,
        collection: str,
        *,
        top_k: int | None = None,
        mode: RetrievalMode | str | None = None,
        filters: MetadataFilter | None = None,
        rerank: bool | None = None,
        budget_tokens: int | None = None,
        options: GenerationOptions | None = None,
        access_groups: frozenset[str] | None = None,
        multi_step: bool | None = None,
        graph: bool | None = None,
        answerability_check: bool | None = None,
    ) -> Iterator[QueryEvent]:
        """Like :meth:`query` but yields retrieval, context, text deltas and the final answer.

        Closing the iterator early closes the provider connection, cancelling generation.
        """
        generator = self._require_generator()
        # A generator cannot keep a span current across yields, so the spans are started detached
        # and activated only around the synchronous steps.
        root = self.telemetry.start("rag.query", {"rag.collection": collection, "rag.stream": True})
        try:
            with root.activate():
                retrieval = self.retrieve(
                    question,
                    collection,
                    top_k=top_k,
                    mode=mode,
                    filters=filters,
                    rerank=rerank,
                    access_groups=access_groups,
                    multi_step=multi_step,
                    graph=graph,
                )
            yield QueryEvent("retrieval", retrieval)
            context = self.assembler.assemble(
                retrieval.hits, budget_tokens=budget_tokens, query=question
            )
            root.set_many(_context_attributes(context))
            yield QueryEvent("context", context)
            if not context.items:
                answer = self._abstain(question, retrieval, context)
            else:
                with root.activate():
                    declined, check = self._declined(
                        generator, question, retrieval, context, answerability_check, root
                    )
                if declined is not None:
                    answer = declined
                else:
                    generation = yield from self._stream_generation(
                        generator, build_messages(question, context), self._options(options), root
                    )
                    answer = self._answer(question, retrieval, context, generation, check)
            root.set("rag.answer.status", answer.status.value)
            yield QueryEvent("answer", answer)
        except GeneratorExit:
            root.set("rag.cancelled", True)
            raise
        except BaseException as exc:
            root.fail(exc)
            raise
        finally:
            root.end()

    def _stream_generation(
        self,
        generator: GenerationProvider,
        messages: list[ChatMessage],
        options: GenerationOptions,
        parent: Span,
    ) -> Generator[QueryEvent, None, GenerationResult]:
        span = self.telemetry.start(
            f"chat {generator.model}",
            _generation_attributes(generator),
            kind="client",
            parent=parent,
        )
        started = time.perf_counter()
        parts: list[str] = []
        usage = TokenUsage()
        finish: str | None = None
        error: str | None = None
        stream = generator.stream(messages, options)
        try:
            for chunk in stream:
                if chunk.text:
                    parts.append(chunk.text)
                    yield QueryEvent("delta", chunk.text)
                if chunk.done:
                    usage = chunk.usage or usage
                    finish = chunk.finish_reason
            span.set_many(_usage_attributes(usage, finish))
        except GeneratorExit:
            span.set("rag.cancelled", True)
            raise
        except BaseException as exc:
            error = error_type(exc)
            span.fail(exc)
            raise
        finally:
            close = getattr(stream, "close", None)
            if callable(close):
                close()
            span.end()
            self.telemetry.record_generation(
                generator.provider, generator.model, time.perf_counter() - started, usage, error
            )
        return GenerationResult(
            text="".join(parts),
            provider=generator.provider,
            model=generator.model,
            usage=usage,
            finish_reason=finish,
            latency_ms=_ms(started),
        )


_WRITTEN = frozenset({IngestionStatus.INDEXED, IngestionStatus.UPDATED})


def _context_attributes(context: AssembledContext) -> dict[str, AttributeValue]:
    return {"rag.context.items": len(context.items), "rag.context.tokens": context.token_count}


def _generation_attributes(generator: GenerationProvider) -> dict[str, AttributeValue]:
    return {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": generator.provider,
        "gen_ai.request.model": generator.model,
    }


def _usage_attributes(usage: TokenUsage, finish_reason: str | None) -> dict[str, AttributeValue]:
    attributes: dict[str, AttributeValue] = {}
    if usage.prompt_tokens is not None:
        attributes["gen_ai.usage.input_tokens"] = usage.prompt_tokens
    if usage.completion_tokens is not None:
        attributes["gen_ai.usage.output_tokens"] = usage.completion_tokens
    if finish_reason:
        attributes["gen_ai.response.finish_reasons"] = [finish_reason]
    return attributes


__all__ = ["IngestionSource", "QueryEvent", "RAGEngine", "load_settings"]
