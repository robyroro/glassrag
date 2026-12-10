"""Python client for the glassrag REST API.

    from glassrag.client import Client

    with Client("http://127.0.0.1:8000") as rag:
        answer = rag.query("Is PUT idempotent?", collection="handbook")

See docs/guides/python-sdk.md.
"""

from glassrag.client._async import AsyncClient, AsyncQueryStream
from glassrag.client._sync import Client, QueryStream
from glassrag.client.errors import (
    ApiError,
    ClientError,
    StreamError,
    TransportError,
    WaitTimeoutError,
)
from glassrag.client.models import (
    DeletedDocument,
    EmbeddingModel,
    GenerationModel,
    Health,
    IngestionJob,
    ModelInfo,
    Page,
    Readiness,
    RerankerModel,
    ResultPage,
    Usage,
    UsageLimits,
)

__all__ = [
    "ApiError",
    "AsyncClient",
    "AsyncQueryStream",
    "Client",
    "ClientError",
    "DeletedDocument",
    "EmbeddingModel",
    "GenerationModel",
    "Health",
    "IngestionJob",
    "ModelInfo",
    "Page",
    "QueryStream",
    "Readiness",
    "RerankerModel",
    "ResultPage",
    "StreamError",
    "TransportError",
    "Usage",
    "UsageLimits",
    "WaitTimeoutError",
]
