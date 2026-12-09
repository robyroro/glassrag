"""Configuration.

Precedence (highest first): explicit keyword overrides, ``RAG_ENGINE_*`` environment variables
(nested with ``__``, e.g. ``RAG_ENGINE_RETRIEVAL__TOP_K=8``), the TOML config file, defaults.

Secrets are never read from the config file. Components that need credentials name an environment
variable (``api_key_env``) and read it when they are constructed.
"""

from __future__ import annotations

import os
import re
from collections.abc import Collection
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    TomlConfigSettingsSource,
)

from rag_engine.core.errors import ConfigurationError
from rag_engine.core.models import DistanceMetric, RetrievalMode, normalize_access_groups

DEFAULT_CONFIG_FILENAME = "rag-engine.toml"
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "[::1]"})
# A DNS host name or an IPv4 address, without scheme, port or path.
_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
_HOST_NAME = re.compile(rf"(?=.{{1,253}}$){_LABEL}(?:\.{_LABEL})*")

_config_file: ContextVar[Path | None] = ContextVar("rag_engine_config_file", default=None)


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EmbeddingSettings(_Section):
    provider: Literal["fastembed", "sentence_transformers", "hashing"] = "fastembed"
    model: str = "BAAI/bge-small-en-v1.5"
    dimension: int | None = Field(
        default=None, ge=8, le=8192, description="Required for 'hashing'; inferred otherwise."
    )
    batch_size: int = Field(default=32, ge=1, le=1024)
    threads: int | None = Field(default=None, ge=1)
    cache_dir: Path | None = None
    query_prefix: str = ""
    passage_prefix: str = ""
    pooling: Literal["mean", "cls"] | None = Field(
        default=None,
        description=(
            "fastembed only: use a Hub model fastembed does not list, from its ONNX export, with "
            "this pooling. Needs 'dimension'."
        ),
    )
    normalize: bool = Field(default=True, description="fastembed custom models: L2-normalize.")
    onnx_file: str = Field(
        default="onnx/model.onnx", description="fastembed custom models: path in the repository."
    )
    metric: DistanceMetric = DistanceMetric.COSINE
    device: str | None = Field(
        default=None,
        description="sentence_transformers only: 'cpu', 'cuda', 'cuda:1' or 'mps' (default: auto).",
    )
    trust_remote_code: bool = Field(
        default=False,
        description=(
            "sentence_transformers only: run Python code shipped with the model repository. "
            "Enable only for repositories you trust."
        ),
    )


class VectorStoreSettings(_Section):
    provider: Literal["qdrant", "pgvector", "memory"] = "qdrant"
    path: Path | None = Field(
        default=None, description="Embedded Qdrant storage directory (default: <data_dir>/qdrant)."
    )
    url: str | None = Field(default=None, description="Qdrant server URL; overrides 'path'.")
    api_key_env: str | None = None
    collection_prefix: str = Field(default="rag_engine_", pattern=r"^[a-z0-9_]{0,32}$")
    timeout_s: float = Field(default=10.0, gt=0)
    dsn_env: str = Field(
        default="RAG_ENGINE_POSTGRES_DSN",
        description="pgvector: environment variable holding the PostgreSQL connection string.",
    )
    schema_name: str = Field(
        default="rag_engine_vectors",
        pattern=r"^[a-z_][a-z0-9_]{0,62}$",
        description="pgvector: schema for the vector tables (created if missing).",
    )
    index: Literal["hnsw", "exact"] = Field(
        default="hnsw",
        description="pgvector: an HNSW index (approximate) or none (every search is exact).",
    )
    hnsw_m: int = Field(default=16, ge=2, le=100)
    hnsw_ef_construction: int = Field(default=64, ge=4, le=1000)
    hnsw_ef_search: int = Field(default=100, ge=1, le=1000)


class MetadataStoreSettings(_Section):
    provider: Literal["sqlite", "postgres"] = Field(
        default="sqlite",
        description="sqlite: <data_dir>/metadata.sqlite3; postgres: a shared PostgreSQL database.",
    )
    dsn_env: str = Field(
        default="RAG_ENGINE_POSTGRES_DSN",
        description="Environment variable holding the PostgreSQL connection string.",
    )
    schema_name: str = Field(
        default="rag_engine",
        pattern=r"^[a-z_][a-z0-9_]{0,62}$",
        description="PostgreSQL schema for the tables (created if missing).",
    )
    connect_timeout_s: float = Field(default=10.0, gt=0)


class ChunkingSettings(_Section):
    strategy: Literal["fixed", "recursive", "sentence", "paragraph", "structure"] = "recursive"
    max_tokens: int = Field(default=256, ge=16, le=8192)
    overlap_tokens: int = Field(default=32, ge=0)
    min_tokens: int = Field(
        default=16,
        ge=0,
        description="Trailing fragments smaller than this merge into the previous chunk.",
    )
    token_counter: str = "regex"  # noqa: S105 - a tokenizer name, not a credential
    contextual_headers: bool = Field(
        default=True,
        description="Prefix the document title and heading path to the embedded/indexed text.",
    )

    @model_validator(mode="after")
    def _check_overlap(self) -> ChunkingSettings:
        if self.overlap_tokens >= self.max_tokens:
            raise ValueError("overlap_tokens must be smaller than max_tokens")
        return self


class SparseSettings(_Section):
    k1: float = Field(default=1.2, ge=0)
    b: float = Field(default=0.75, ge=0, le=1)
    stopwords: Literal["none", "english"] = "none"
    split_identifiers: bool = Field(
        default=True,
        description="Also index the parts of identifiers such as 'ERR_CONN_RESET' or 'v1.2.3'.",
    )


class RoutingSettings(_Section):
    """Rules of ``mode = "auto"`` (see ``rag_engine.retrieval.routing``)."""

    lookup_max_words: int = Field(
        default=4,
        ge=0,
        description="Queries this short that contain identifiers or quoted text use sparse.",
    )
    long_query_words: int = Field(
        default=32, ge=1, description="Queries at least this long use dense."
    )


class AdaptiveDepthSettings(_Section):
    """Return fewer than ``top_k`` hits when relevance drops off."""

    enabled: bool = False
    min_k: int = Field(default=1, ge=1, description="Always return at least this many hits.")
    ratio: float = Field(
        default=0.5,
        ge=0.0,
        le=1.0,
        description="Keep hits whose normalized relevance is at least this fraction of the best.",
    )


class MultiStepSettings(_Section):
    """Retrieval in rounds: the generation model writes follow-up search queries.

    See ``rag_engine.retrieval.multistep``. Needs a ``[generation]`` provider.
    """

    enabled: bool = False
    max_steps: int = Field(
        default=2, ge=1, le=5, description="Retrieval rounds, including the first one."
    )
    context_passages: int = Field(
        default=6, ge=1, le=20, description="Passages shown to the model before each round."
    )
    passage_words: int = Field(
        default=120, ge=10, le=1000, description="Each passage is cut to this many words."
    )
    max_query_tokens: int = Field(
        default=48, ge=8, le=512, description="Token limit of the follow-up query reply."
    )
    merge: Literal["quota", "rrf"] = Field(
        default="quota",
        description="quota: each follow-up round's top follow_up_k hits get a place and the first "
        "round fills the rest; rrf: reciprocal rank fusion of all rounds.",
    )
    follow_up_k: int = Field(
        default=3, ge=1, le=50, description="Hits each follow-up round places (quota merge)."
    )


class GraphSettings(_Section):
    """Graph expansion: add chunks linked to the top hits by shared entities.

    See ``rag_engine.retrieval.graph``. Needs no model; the entity graph is built in memory from
    the stored chunks on the first query and updated in place by the engine's writes. On by
    default since the 2026-12-09 evaluation, with ``protect_named`` and ``min_about_link`` 8.
    """

    enabled: bool = True
    seed_k: int = Field(default=3, ge=1, le=50, description="Top hits whose entities are followed.")
    expand_k: int = Field(
        default=1, ge=1, le=50, description="Linked chunks placed among the hits."
    )
    max_entity_chunks: int = Field(
        default=50,
        ge=2,
        le=100_000,
        description="Entities linked to more chunks than this are too common to follow.",
    )
    co_mention_weight: float = Field(
        default=0.25,
        ge=0.0,
        le=1.0,
        description="Weight of a link between two chunks that both mention (or are both about) an "
        "entity; a chunk mentioning what the other is about weighs 1.",
    )
    query_weight: float = Field(
        default=1.0,
        ge=0.0,
        le=10.0,
        description="Weight of a linked chunk's BM25 match with the query, next to its link score.",
    )
    first_rank: int = Field(
        default=6,
        ge=2,
        le=50,
        description="Rank of the first placed chunk; the hits above it keep their ranks. Lowered "
        "when needed so the placed chunks fit within top_k.",
    )
    min_query_ratio: float = Field(
        default=0.0,
        ge=0.0,
        le=10.0,
        description="Place a linked chunk only if its BM25 score for the query is at least this "
        "fraction of the top hit's (0: no threshold).",
    )
    min_about_link: float = Field(
        default=8.0,
        ge=0.0,
        le=100.0,
        description="Place a linked chunk only if its links through entities that one side is "
        "about and the other mentions score at least this much (0: no threshold).",
    )
    protect_named: bool = Field(
        default=True,
        description="Never let a placed chunk push a hit whose document title the question "
        "names out of top_k: the lowest unnamed hit gives way, or nothing is placed.",
    )


class RetrievalSettings(_Section):
    mode: RetrievalMode = RetrievalMode.HYBRID
    top_k: int = Field(default=5, ge=1, le=200)
    candidate_k: int = Field(default=50, ge=1, le=1000)
    fusion: Literal["rrf", "convex"] = "rrf"
    rrf_k: int = Field(default=60, ge=1)
    dense_weight: float = Field(default=1.0, ge=0)
    sparse_weight: float = Field(default=1.0, ge=0)
    sparse: SparseSettings = Field(default_factory=SparseSettings)
    routing: RoutingSettings = Field(default_factory=RoutingSettings)
    adaptive_depth: AdaptiveDepthSettings = Field(default_factory=AdaptiveDepthSettings)
    multi_step: MultiStepSettings = Field(default_factory=MultiStepSettings)
    graph: GraphSettings = Field(default_factory=GraphSettings)


class RerankingSettings(_Section):
    provider: Literal["none", "fastembed", "sentence_transformers"] = "none"
    model: str = "Xenova/ms-marco-MiniLM-L-6-v2"
    depth: int = Field(default=20, ge=1, le=500)
    batch_size: int = Field(default=16, ge=1)
    cache_dir: Path | None = None
    threads: int | None = Field(default=None, ge=1)
    device: str | None = Field(default=None, description="sentence_transformers only.")
    trust_remote_code: bool = Field(default=False, description="sentence_transformers only.")


class ContextSettings(_Section):
    budget_tokens: int = Field(default=1500, ge=64)
    max_chunks_per_document: int | None = Field(
        default=3,
        ge=1,
        description="Source diversity cap; applies only when the hits come from several documents.",
    )
    min_score: float | None = Field(
        default=None, description="Drop hits whose final retrieval score is below this value."
    )
    dedup_jaccard: float = Field(default=0.85, gt=0, le=1)
    min_truncated_tokens: int = Field(default=48, ge=0)
    ordering: Literal["rank", "document"] = "rank"
    compression: Literal["none", "extractive"] = Field(
        default="none",
        description="extractive: keep the query-relevant sentences of more chunks in the budget.",
    )
    compression_scorer: Literal["lexical", "dense"] = "lexical"
    compression_rank_weight: float = Field(default=0.3, ge=0, le=1)


class GroundingSettings(_Section):
    entailment: Literal["none", "onnx"] = Field(
        default="none",
        description="onnx: check each citation with a local NLI cross-encoder (ONNX Runtime).",
    )
    model: str = "cross-encoder/nli-deberta-v3-xsmall"
    onnx_file: str = "onnx/model.onnx"
    revision: str | None = None
    cache_dir: Path | None = None
    premise: Literal["sentences", "passage"] = "sentences"
    window_sentences: int = Field(default=2, ge=1, le=10)
    threshold: float = Field(
        default=0.09,
        gt=0,
        lt=1,
        description="Chosen on SciFact train claims for the default model.",
    )
    enforce: bool = Field(
        default=False,
        description="Mark an answer unsupported when none of its citations is entailed.",
    )
    answerability_check: bool = Field(
        default=False,
        description="Before answering, ask the generation model whether the sources state the "
        "answer, and decline when it says no (one extra short model call).",
    )
    max_length: int = Field(default=512, ge=32, le=4096)
    batch_size: int = Field(default=16, ge=1)
    threads: int | None = Field(default=None, ge=1)


class GenerationSettings(_Section):
    provider: Literal[
        "none", "ollama", "openai", "anthropic", "gemini", "openai_compatible", "vllm", "llamacpp"
    ] = "none"
    model: str | None = None
    base_url: str | None = None
    api_key_env: str | None = None
    temperature: float = Field(default=0.0, ge=0, le=2)
    max_tokens: int = Field(default=512, ge=1, le=32768)
    timeout_s: float = Field(default=120.0, gt=0)
    max_retries: int = Field(default=2, ge=0, le=10)
    think: bool | None = Field(
        default=None,
        description="Ollama only: turn a thinking model's reasoning on or off. Unset keeps the "
        "model's default.",
    )
    allow_remote: bool = Field(
        default=False,
        description=(
            "Must be true for any provider that sends prompts off this machine. Retrieved document "
            "text is part of every prompt."
        ),
    )
    local_hosts: list[str] = Field(
        default_factory=list,
        description=(
            "Host names that run on this machine besides localhost, such as a Compose service "
            "('ollama'). Providers at these hosts do not need allow_remote."
        ),
    )

    @field_validator("local_hosts")
    @classmethod
    def _host_names(cls, hosts: list[str]) -> list[str]:
        for host in hosts:
            if not _HOST_NAME.fullmatch(host):
                raise ValueError(f"local_hosts: {host!r} is not a host name")
        return [host.lower() for host in hosts]

    @model_validator(mode="after")
    def _check(self) -> GenerationSettings:
        if self.provider != "none" and not self.model:
            raise ValueError(f"generation.model is required for provider '{self.provider}'")
        if self.think is not None and self.provider != "ollama":
            raise ValueError("generation.think is supported by the ollama provider only")
        return self


class IngestionSettings(_Section):
    max_file_bytes: int = Field(default=50 * 1024 * 1024, ge=1)
    max_pages: int = Field(default=2000, ge=1)
    max_extracted_chars: int = Field(default=10_000_000, ge=1)
    max_archive_uncompressed_bytes: int = Field(default=200 * 1024 * 1024, ge=1)
    max_archive_ratio: float = Field(default=100.0, gt=1)
    max_archive_entries: int = Field(default=10_000, ge=1)
    max_csv_rows: int = Field(default=200_000, ge=1)
    max_json_depth: int = Field(default=64, ge=1)
    isolation: Literal["process", "none"] = Field(
        default="process",
        description=(
            "'process' parses each document in a worker process with time and memory limits; "
            "'none' parses in-process (faster to start, no containment)."
        ),
    )
    parse_timeout_s: float = Field(default=60.0, gt=0, description="Wall-clock limit per document.")
    parse_memory_mb: int = Field(
        default=1024,
        ge=128,
        description="Memory limit of the parser worker (not enforced on macOS).",
    )
    worker_max_documents: int = Field(
        default=1000, ge=1, description="Replace the parser worker after this many documents."
    )


class ApiKeySettings(_Section):
    name: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$", description="Hex SHA-256 of the API key.")
    collections: list[str] = Field(default_factory=lambda: ["*"])
    groups: list[str] | None = Field(
        default=None,
        description="Access groups. Unset: every document of its collections. Set: only "
        "documents without groups or sharing one; it changes only documents it owns.",
    )
    rate_limit_per_minute: int | None = Field(
        default=None, ge=0, description="Overrides api.rate_limit_per_minute; 0: unlimited."
    )
    max_concurrent_requests: int | None = Field(
        default=None,
        ge=0,
        description="Requests in progress at once; overrides the global default; 0: unlimited.",
    )
    queries_per_day: int | None = Field(
        default=None, ge=0, description="POST /query calls per UTC day. Unset: unlimited."
    )
    upload_bytes_per_day: int | None = Field(
        default=None, ge=0, description="Uploaded bytes per UTC day. Unset: unlimited."
    )

    @field_validator("groups")
    @classmethod
    def _valid_groups(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        if not value:
            raise ValueError("groups must name at least one group; leave it unset for none")
        return list(normalize_access_groups(value))


class ApiSettings(_Section):
    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)
    api_keys: list[ApiKeySettings] = Field(default_factory=list)
    allow_unauthenticated_remote: bool = False
    cors_origins: list[str] = Field(default_factory=list)
    rate_limit_per_minute: int = Field(default=0, ge=0, description="0 disables rate limiting.")
    max_upload_bytes: int = Field(default=50 * 1024 * 1024, ge=1)
    max_upload_files: int = Field(default=32, ge=1)
    request_timeout_s: float = Field(
        default=300.0,
        ge=0,
        description="Answer 504 if a request has not started its response by then; 0 disables.",
    )
    max_concurrent_requests_per_key: int = Field(
        default=0,
        ge=0,
        description="Requests in progress at once per API key (per client address without "
        "keys); 0: unlimited.",
    )
    ingestion_workers: int = Field(default=1, ge=1, le=64)
    ingestion_queue_size: int = Field(
        default=16, ge=1, description="Ingestion jobs that may wait for a worker."
    )
    ingestion_queue_bytes: int = Field(
        default=512 * 1024 * 1024,
        ge=1,
        description="Uploaded bytes that waiting and running ingestion jobs may hold.",
    )
    ui_enabled: bool = Field(
        default=True,
        description="Serve the web console at /ui when its built files are installed.",
    )


class LoggingSettings(_Section):
    level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    json_format: bool = False


class TelemetrySettings(_Section):
    """Opt-in OpenTelemetry export. Document text, queries and answers are never recorded."""

    enabled: bool = False
    exporter: Literal["otlp", "global"] = Field(
        default="otlp",
        description=(
            "'otlp' exports over OTLP/HTTP to 'endpoint'; 'global' uses the tracer and meter "
            "providers the host process configured."
        ),
    )
    endpoint: str = Field(
        default="http://127.0.0.1:4318",
        description="OTLP/HTTP base URL; /v1/traces and /v1/metrics are appended.",
    )
    headers_env: str | None = Field(
        default=None,
        description="Environment variable holding 'key=value,key=value' exporter headers.",
    )
    allow_remote: bool = Field(
        default=False,
        description="Must be true for an endpoint that is not on this machine.",
    )
    local_hosts: list[str] = Field(
        default_factory=list,
        description="Host names on this machine besides localhost, e.g. a Compose service.",
    )
    traces: bool = True
    metrics: bool = True
    sample_ratio: float = Field(default=1.0, ge=0, le=1)
    metric_interval_s: float = Field(default=60.0, ge=1)
    timeout_s: float = Field(
        default=5.0, gt=0, description="Exporter request timeout; also bounds the shutdown flush."
    )
    service_name: str = Field(default="rag-engine", min_length=1, max_length=200)
    resource_attributes: dict[str, str] = Field(default_factory=dict)

    @field_validator("local_hosts")
    @classmethod
    def _host_names(cls, hosts: list[str]) -> list[str]:
        for host in hosts:
            if not _HOST_NAME.fullmatch(host):
                raise ValueError(f"local_hosts: {host!r} is not a host name")
        return [host.lower() for host in hosts]

    @field_validator("endpoint")
    @classmethod
    def _http_url(cls, url: str) -> str:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValueError("telemetry.endpoint must be an http(s) URL")
        return url.rstrip("/")


class EvaluationSettings(_Section):
    max_set_items: int = Field(
        default=1000, ge=1, le=100_000, description="Most questions one evaluation set may hold."
    )


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="RAG_ENGINE_",
        env_nested_delimiter="__",
        extra="forbid",
        validate_default=True,
    )

    data_dir: Path = Path(".rag-engine")
    embedding: EmbeddingSettings = Field(default_factory=EmbeddingSettings)
    vector_store: VectorStoreSettings = Field(default_factory=VectorStoreSettings)
    metadata_store: MetadataStoreSettings = Field(default_factory=MetadataStoreSettings)
    chunking: ChunkingSettings = Field(default_factory=ChunkingSettings)
    retrieval: RetrievalSettings = Field(default_factory=RetrievalSettings)
    reranking: RerankingSettings = Field(default_factory=RerankingSettings)
    context: ContextSettings = Field(default_factory=ContextSettings)
    grounding: GroundingSettings = Field(default_factory=GroundingSettings)
    generation: GenerationSettings = Field(default_factory=GenerationSettings)
    ingestion: IngestionSettings = Field(default_factory=IngestionSettings)
    api: ApiSettings = Field(default_factory=ApiSettings)
    evaluation: EvaluationSettings = Field(default_factory=EvaluationSettings)
    logging: LoggingSettings = Field(default_factory=LoggingSettings)
    telemetry: TelemetrySettings = Field(default_factory=TelemetrySettings)

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        sources: list[PydanticBaseSettingsSource] = [init_settings, env_settings]
        config_file = _config_file.get()
        if config_file is not None:
            sources.append(TomlConfigSettingsSource(settings_cls, toml_file=config_file))
        return tuple(sources)

    @field_validator("data_dir")
    @classmethod
    def _expand(cls, value: Path) -> Path:
        return value.expanduser()

    @property
    def sqlite_path(self) -> Path:
        return self.data_dir / "metadata.sqlite3"

    @property
    def qdrant_path(self) -> Path:
        return self.vector_store.path or self.data_dir / "qdrant"

    @property
    def model_cache_dir(self) -> Path:
        return self.embedding.cache_dir or self.data_dir / "models"

    def redacted(self) -> dict[str, Any]:
        """Configuration safe to display: contains environment variable names, never secrets."""
        return self.model_dump(mode="json")


def find_config_file(explicit: Path | None = None) -> Path | None:
    if explicit is not None:
        if not explicit.is_file():
            raise ConfigurationError(f"config file not found: {explicit}")
        return explicit
    env_path = os.environ.get("RAG_ENGINE_CONFIG")
    if env_path:
        path = Path(env_path)
        if not path.is_file():
            raise ConfigurationError(f"RAG_ENGINE_CONFIG points to a missing file: {path}")
        return path
    default = Path.cwd() / DEFAULT_CONFIG_FILENAME
    return default if default.is_file() else None


def load_settings(config_file: Path | None = None, **overrides: Any) -> Settings:
    """Load settings from the config file, environment and overrides.

    A relative ``data_dir`` in a config file is resolved against the directory of that file, so a
    server started from another working directory uses the same data.
    """
    path = find_config_file(config_file)
    token = _config_file.set(path.resolve() if path else None)
    try:
        settings = Settings(**overrides)
    except ValueError as exc:
        raise ConfigurationError(f"invalid configuration: {exc}") from exc
    finally:
        _config_file.reset(token)
    if path is not None and not settings.data_dir.is_absolute() and "data_dir" not in overrides:
        settings = settings.model_copy(
            update={"data_dir": path.resolve().parent / settings.data_dir}
        )
    return settings


def is_local_url(url: str, extra_hosts: Collection[str] = ()) -> bool:
    """Whether ``url`` points at this machine: loopback, ``*.localhost`` or a listed host."""
    host = urlparse(url).hostname or ""
    return host in LOCAL_HOSTS or host.endswith(".localhost") or host in extra_hosts
