"""Environment diagnostics for ``rag-engine doctor``.

Checks never download models or send document content anywhere. Generation providers are probed
with a lightweight model-listing request only.
"""

from __future__ import annotations

import importlib.util
import sys
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

from rag_engine.config import Settings, is_local_url, load_settings
from rag_engine.core.errors import RagEngineError
from rag_engine.factory import (
    build_generator,
    build_metadata_store,
    build_vector_store,
    describe_metadata_store,
)
from rag_engine.storage.metadata import MetadataStore

Status = Literal["ok", "warn", "fail", "info"]


@dataclass(frozen=True)
class Check:
    name: str
    status: Status
    detail: str

    def as_dict(self) -> dict[str, str]:
        return asdict(self)


def _model_cached(cache_dir: Path, model: str) -> bool:
    if not cache_dir.is_dir():
        return False
    leaf = model.rsplit("/", maxsplit=1)[-1].lower()
    return any(leaf in p.name.lower() for p in cache_dir.iterdir())


_PACKAGES = {
    "fastembed": ("fastembed", "fastembed"),
    "sentence_transformers": ("sentence_transformers", "sentence-transformers"),
}


def _missing_package(provider: str) -> str | None:
    """A failure message if the provider's optional package is not installed."""
    module, extra = _PACKAGES[provider]
    if importlib.util.find_spec(module) is None:
        return f"{module} is not installed (extra '{extra}')"
    return None


def run_checks(config: Path | None) -> list[Check]:
    checks: list[Check] = []
    version = sys.version_info
    checks.append(
        Check(
            "python",
            "ok" if version >= (3, 12) else "fail",
            f"{version.major}.{version.minor}.{version.micro}",
        )
    )
    try:
        settings = load_settings(config)
    except RagEngineError as exc:
        checks.append(Check("configuration", "fail", str(exc)))
        return checks
    checks.append(Check("configuration", "ok", f"data_dir={settings.data_dir}"))
    checks.extend(_storage_checks(settings))
    checks.extend(_model_checks(settings))
    checks.append(_generation_check(settings))
    checks.append(_telemetry_check(settings))
    for package, extra in (("fastapi", "server"), ("uvicorn", "server")):
        found = importlib.util.find_spec(package) is not None
        checks.append(
            Check(
                f"package {package}",
                "ok" if found else "info",
                "installed" if found else f"missing (extra '{extra}')",
            )
        )
    return checks


def _storage_checks(settings: Settings) -> list[Check]:
    checks: list[Check] = []
    try:
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=settings.data_dir):
            pass
        checks.append(Check("data directory", "ok", f"{settings.data_dir} is writable"))
    except OSError as exc:
        checks.append(Check("data directory", "fail", f"{settings.data_dir}: {exc}"))
        return checks
    store: MetadataStore | None = None
    try:
        store = build_metadata_store(settings)
        collections = store.list_collections(limit=1000)
        checks.append(
            Check(
                "metadata store",
                "ok",
                f"{describe_metadata_store(store)} schema v{store.schema_version}, "
                f"{len(collections)} collections",
            )
        )
        model = settings.embedding.model if settings.embedding.provider != "hashing" else None
        for c in collections:
            if model is not None and c.embedding_model != model:
                checks.append(
                    Check(
                        f"collection {c.name}",
                        "warn",
                        f"indexed with {c.embedding_model}, config uses {model}",
                    )
                )
    except Exception as exc:
        checks.append(Check("metadata store", "fail", str(exc)))
    finally:
        if store is not None:
            store.close()
    try:
        vectors = build_vector_store(settings)
        version = getattr(vectors, "version", None)
        vectors.close()
        cfg = settings.vector_store
        if cfg.provider == "pgvector":
            where = f"schema {cfg.schema_name}, pgvector {version}, index {cfg.index}"
        elif cfg.provider == "memory":
            where = "not persisted"
        else:
            where = str(cfg.url or settings.qdrant_path)
        checks.append(Check("vector store", "ok", f"{cfg.provider} ({where})"))
    except RagEngineError as exc:
        checks.append(Check("vector store", "fail", str(exc)))
    return checks


def _model_checks(settings: Settings) -> list[Check]:
    checks: list[Check] = []
    emb = settings.embedding
    if emb.provider == "hashing":
        checks.append(Check("embedding model", "warn", "hashing baseline (lexical, not semantic)"))
    elif (missing := _missing_package(emb.provider)) is not None:
        checks.append(Check("embedding model", "fail", missing))
    elif _model_cached(settings.model_cache_dir, emb.model):
        checks.append(
            Check("embedding model", "ok", f"{emb.model} cached in {settings.model_cache_dir}")
        )
    else:
        checks.append(
            Check("embedding model", "warn", f"{emb.model} not cached; it downloads on first use")
        )
    rr = settings.reranking
    if rr.provider == "none":
        checks.append(Check("reranker", "info", "disabled"))
    elif (missing := _missing_package(rr.provider)) is not None:
        checks.append(Check("reranker", "fail", missing))
    else:
        cache = rr.cache_dir or settings.model_cache_dir
        cached = _model_cached(cache, rr.model)
        checks.append(
            Check(
                "reranker",
                "ok" if cached else "warn",
                f"{rr.model} {'cached' if cached else 'not cached'}",
            )
        )
    return checks


def _generation_check(settings: Settings) -> Check:
    if settings.generation.provider == "none":
        return Check("generation", "info", "disabled (retrieval-only)")
    try:
        provider = build_generator(settings.generation)
    except RagEngineError as exc:
        return Check("generation", "fail", str(exc))
    if provider is None:
        return Check("generation", "info", "disabled")
    try:
        healthy, detail = provider.health()
    finally:
        close = getattr(provider, "close", None)
        if callable(close):
            close()
    remote = " (remote: prompts leave this machine)" if provider.is_remote else ""
    return Check(
        "generation",
        "ok" if healthy else "fail",
        f"{provider.provider}/{provider.model}: {detail}{remote}",
    )


def _telemetry_check(settings: Settings) -> Check:
    cfg = settings.telemetry
    signals = [name for name, on in (("traces", cfg.traces), ("metrics", cfg.metrics)) if on]
    if not cfg.enabled or not signals:
        return Check("telemetry", "info", "disabled")
    module = "opentelemetry" if cfg.exporter == "global" else "opentelemetry.sdk"
    if (
        importlib.util.find_spec("opentelemetry") is None
        or importlib.util.find_spec(module) is None
    ):
        return Check("telemetry", "fail", f"{module} is not installed (extra 'otel')")
    if cfg.exporter == "global":
        return Check("telemetry", "ok", f"{', '.join(signals)} to the host's OpenTelemetry setup")
    if not is_local_url(cfg.endpoint, cfg.local_hosts) and not cfg.allow_remote:
        return Check(
            "telemetry",
            "fail",
            f"endpoint {cfg.endpoint} is not on this machine; set telemetry.allow_remote = true",
        )
    return Check("telemetry", "ok", f"{', '.join(signals)} over OTLP/HTTP to {cfg.endpoint}")
