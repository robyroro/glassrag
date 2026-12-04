"""Build engine components from :class:`~rag_engine.config.Settings`.

This is the only place that maps configuration names to concrete adapter classes. Library users
who want custom components can skip it and pass instances to :class:`~rag_engine.RAGEngine`.
"""

from __future__ import annotations

import logging
import os
from typing import TYPE_CHECKING

from rag_engine.config import GenerationSettings, Settings
from rag_engine.core.errors import ConfigurationError
from rag_engine.core.protocols import EmbeddingProvider, GenerationProvider, Reranker, VectorStore
from rag_engine.embeddings.providers import FastEmbedProvider, HashingEmbedder
from rag_engine.generation.providers import (
    AnthropicProvider,
    GeminiProvider,
    LlamaCppProvider,
    OllamaProvider,
    OpenAIChatProvider,
    VLLMProvider,
)
from rag_engine.reranking.providers import FastEmbedReranker
from rag_engine.storage.metadata import MetadataStore, PostgresStore, SQLiteStore
from rag_engine.storage.vectors import InMemoryVectorStore, QdrantVectorStore

if TYPE_CHECKING:
    from rag_engine.grounding.entailment import EntailmentScorer

logger = logging.getLogger(__name__)


def _secret(
    env_name: str | None, default_env: str | None, *, required: bool, what: str
) -> str | None:
    name = env_name or default_env
    value = os.environ.get(name) if name else None
    if required and not value:
        raise ConfigurationError(f"{what} requires an API key in the environment variable {name}")
    return value or None


def build_embedder(settings: Settings) -> EmbeddingProvider:
    cfg = settings.embedding
    if cfg.provider == "hashing":
        return HashingEmbedder(dimension=cfg.dimension or 512)
    if cfg.provider == "sentence_transformers":
        from rag_engine.embeddings.sentence_transformers import SentenceTransformersEmbedder

        return SentenceTransformersEmbedder(
            cfg.model,
            cache_dir=settings.model_cache_dir,
            device=cfg.device,
            batch_size=cfg.batch_size,
            query_prefix=cfg.query_prefix,
            passage_prefix=cfg.passage_prefix,
            trust_remote_code=cfg.trust_remote_code,
        )
    return FastEmbedProvider(
        cfg.model,
        cache_dir=settings.model_cache_dir,
        threads=cfg.threads,
        batch_size=cfg.batch_size,
        query_prefix=cfg.query_prefix,
        passage_prefix=cfg.passage_prefix,
        pooling=cfg.pooling,
        normalize=cfg.normalize,
        onnx_file=cfg.onnx_file,
        dimension=cfg.dimension,
    )


def build_metadata_store(settings: Settings) -> MetadataStore:
    cfg = settings.metadata_store
    if cfg.provider == "sqlite":
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        return SQLiteStore(settings.sqlite_path)
    dsn = os.environ.get(cfg.dsn_env)
    if not dsn:
        raise ConfigurationError(
            f"the PostgreSQL metadata store needs a connection string in {cfg.dsn_env}"
        )
    return PostgresStore(dsn, schema=cfg.schema_name, connect_timeout=cfg.connect_timeout_s)


def describe_metadata_store(store: MetadataStore) -> str:
    """``SQLite`` or ``PostgreSQL``, for diagnostics."""
    return "PostgreSQL" if isinstance(store, PostgresStore) else "SQLite"


def build_vector_store(settings: Settings) -> VectorStore:
    cfg = settings.vector_store
    if cfg.provider == "memory":
        return InMemoryVectorStore()
    if cfg.provider == "pgvector":
        from rag_engine.storage.pgvector import PgVectorStore

        dsn = os.environ.get(cfg.dsn_env)
        if not dsn:
            raise ConfigurationError(
                f"the pgvector vector store needs a connection string in {cfg.dsn_env}"
            )
        return PgVectorStore(
            dsn,
            schema=cfg.schema_name,
            prefix=cfg.collection_prefix,
            index=cfg.index,
            hnsw_m=cfg.hnsw_m,
            hnsw_ef_construction=cfg.hnsw_ef_construction,
            hnsw_ef_search=cfg.hnsw_ef_search,
            connect_timeout=cfg.timeout_s,
        )
    api_key = _secret(cfg.api_key_env, None, required=False, what="Qdrant")
    return QdrantVectorStore(
        path=None if cfg.url else settings.qdrant_path,
        url=cfg.url,
        api_key=api_key,
        prefix=cfg.collection_prefix,
        timeout_s=cfg.timeout_s,
    )


def build_reranker(settings: Settings) -> Reranker | None:
    cfg = settings.reranking
    if cfg.provider == "none":
        return None
    if cfg.provider == "sentence_transformers":
        from rag_engine.embeddings.sentence_transformers import SentenceTransformersReranker

        return SentenceTransformersReranker(
            cfg.model,
            cache_dir=cfg.cache_dir or settings.model_cache_dir,
            device=cfg.device,
            batch_size=cfg.batch_size,
            trust_remote_code=cfg.trust_remote_code,
        )
    return FastEmbedReranker(
        cfg.model,
        cache_dir=cfg.cache_dir or settings.model_cache_dir,
        threads=cfg.threads,
        batch_size=cfg.batch_size,
    )


def build_entailment(settings: Settings) -> EntailmentScorer | None:
    cfg = settings.grounding
    if cfg.entailment == "none":
        return None
    from rag_engine.grounding.entailment import OnnxEntailment

    return OnnxEntailment(
        cfg.model,
        onnx_file=cfg.onnx_file,
        revision=cfg.revision,
        cache_dir=cfg.cache_dir or settings.model_cache_dir,
        max_length=cfg.max_length,
        batch_size=cfg.batch_size,
        threads=cfg.threads,
        premise=cfg.premise,
        window_sentences=cfg.window_sentences,
    )


def build_generator(cfg: GenerationSettings) -> GenerationProvider | None:
    if cfg.provider == "none":
        return None
    if not cfg.model:
        raise ConfigurationError(f"generation.model is required for provider '{cfg.provider}'")
    model, timeout_s, retries = cfg.model, cfg.timeout_s, cfg.max_retries
    provider: OllamaProvider | OpenAIChatProvider | AnthropicProvider | GeminiProvider
    if cfg.provider == "ollama":
        provider = OllamaProvider(
            model=model,
            base_url=cfg.base_url or OllamaProvider.DEFAULT_URL,
            timeout_s=timeout_s,
            max_retries=retries,
            local_hosts=cfg.local_hosts,
            think=cfg.think,
        )
    elif cfg.provider == "openai":
        key = _secret(cfg.api_key_env, "OPENAI_API_KEY", required=True, what="The OpenAI provider")
        provider = OpenAIChatProvider(
            base_url=cfg.base_url or OpenAIChatProvider.DEFAULT_URL,
            headers={"Authorization": f"Bearer {key}"},
            model=model,
            timeout_s=timeout_s,
            max_retries=retries,
            local_hosts=cfg.local_hosts,
        )
    elif cfg.provider == "openai_compatible":
        if not cfg.base_url:
            raise ConfigurationError("generation.base_url is required for 'openai_compatible'")
        key = _secret(cfg.api_key_env, None, required=False, what="The OpenAI-compatible provider")
        provider = OpenAIChatProvider(
            compatible=True,
            base_url=cfg.base_url,
            headers={"Authorization": f"Bearer {key}"} if key else {},
            model=model,
            timeout_s=timeout_s,
            max_retries=retries,
            local_hosts=cfg.local_hosts,
        )
    elif cfg.provider in ("vllm", "llamacpp"):
        local_cls = VLLMProvider if cfg.provider == "vllm" else LlamaCppProvider
        key = _secret(cfg.api_key_env, None, required=False, what=f"The {cfg.provider} provider")
        provider = local_cls(
            base_url=cfg.base_url or local_cls.DEFAULT_URL,
            headers={"Authorization": f"Bearer {key}"} if key else {},
            model=model,
            timeout_s=timeout_s,
            max_retries=retries,
            local_hosts=cfg.local_hosts,
        )
    elif cfg.provider == "gemini":
        key = _secret(cfg.api_key_env, "GEMINI_API_KEY", required=True, what="The Gemini provider")
        provider = GeminiProvider(
            base_url=cfg.base_url or GeminiProvider.DEFAULT_URL,
            headers={"x-goog-api-key": key or ""},
            model=model,
            timeout_s=timeout_s,
            max_retries=retries,
            local_hosts=cfg.local_hosts,
        )
    else:
        key = _secret(
            cfg.api_key_env, "ANTHROPIC_API_KEY", required=True, what="The Anthropic provider"
        )
        provider = AnthropicProvider(
            base_url=cfg.base_url or AnthropicProvider.DEFAULT_URL,
            headers={"x-api-key": key or "", "anthropic-version": AnthropicProvider.API_VERSION},
            model=model,
            timeout_s=timeout_s,
            max_retries=retries,
            local_hosts=cfg.local_hosts,
        )
    if provider.is_remote:
        if not cfg.allow_remote:
            provider.close()
            raise ConfigurationError(
                f"generation provider '{cfg.provider}' at {provider.base_url} is not on this "
                "machine. Prompts include retrieved document text. Set "
                "generation.allow_remote = true to allow it, or list the host in "
                "generation.local_hosts if it runs on this machine (e.g. a Compose service)."
            )
        logger.warning(
            "generation provider '%s' sends prompts, including retrieved document text, to %s",
            cfg.provider,
            provider.base_url,
        )
    return provider
