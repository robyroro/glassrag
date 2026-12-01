"""Exception hierarchy.

Every error raised deliberately by the engine derives from :class:`RagEngineError` and carries a
stable machine-readable ``code``. The API layer maps codes to HTTP statuses; messages are written
so they are safe to show to clients (no secrets, paths of other users, or stack traces).
"""

from __future__ import annotations


class RagEngineError(Exception):
    code = "internal_error"
    details: list[dict[str, object]] | None = None
    """Structured information for clients, such as every problem found in an upload."""


class ConfigurationError(RagEngineError):
    code = "configuration_error"


class DependencyMissingError(ConfigurationError):
    """An optional dependency required by the configured component is not installed."""

    code = "dependency_missing"

    def __init__(self, package: str, extra: str) -> None:
        super().__init__(
            f"The optional dependency '{package}' is not installed. "
            f"Install it with: pip install 'rag-engine[{extra}]'"
        )
        self.package = package
        self.extra = extra


class InvalidInputError(RagEngineError):
    code = "invalid_input"


class UnsupportedFormatError(InvalidInputError):
    code = "unsupported_format"


class DocumentRejectedError(InvalidInputError):
    """The document is malformed, too large, or violates an ingestion safety limit."""

    code = "document_rejected"


class EvalSetRejectedError(InvalidInputError):
    """An uploaded evaluation set failed validation; ``details`` lists every problem."""

    code = "eval_set_rejected"

    def __init__(self, problems: list[dict[str, object]]) -> None:
        count = len(problems)
        super().__init__(
            f"the evaluation set was rejected: {count} problem{'s' if count != 1 else ''}; "
            "see details"
        )
        self.details = problems


class NotFoundError(RagEngineError):
    code = "not_found"


class CollectionNotFoundError(NotFoundError):
    code = "collection_not_found"

    def __init__(self, name: str) -> None:
        super().__init__(f"Collection '{name}' does not exist.")
        self.name = name


class DocumentNotFoundError(NotFoundError):
    code = "document_not_found"

    def __init__(self, document_id: str) -> None:
        super().__init__(f"Document '{document_id}' does not exist in this collection.")
        self.document_id = document_id


class ConflictError(RagEngineError):
    code = "conflict"


class EvaluationBusyError(ConflictError):
    code = "evaluation_busy"

    def __init__(self) -> None:
        super().__init__(
            "another evaluation run is in progress; wait for it to finish or cancel it"
        )


class PayloadTooLargeError(RagEngineError):
    code = "payload_too_large"


class AccessDeniedError(RagEngineError):
    code = "forbidden"


class ProviderError(RagEngineError):
    """A failure in an external or pluggable component (model, vector store, LLM API)."""

    code = "provider_error"

    def __init__(self, provider: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(f"{provider}: {message}")
        self.provider = provider
        self.retryable = retryable


class EmbeddingError(ProviderError):
    code = "embedding_error"


class VectorStoreError(ProviderError):
    code = "vector_store_error"


class RerankerError(ProviderError):
    code = "reranker_error"


class GenerationError(ProviderError):
    """Normalized generation failure.

    ``kind`` is one of: ``auth``, ``rate_limit``, ``timeout``, ``unavailable``,
    ``bad_request``, ``server``, ``protocol``, ``cancelled``.
    """

    code = "generation_error"

    def __init__(
        self,
        provider: str,
        kind: str,
        message: str,
        *,
        status_code: int | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(provider, message, retryable=retryable)
        self.kind = kind
        self.status_code = status_code
