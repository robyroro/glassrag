"""Foundations the SDK relies on: QueryEvent in the core models, lenient parsing."""

from __future__ import annotations

from datetime import UTC, datetime

from rag_engine.core.models import CollectionInfo, QueryEvent


def test_query_event_lives_in_the_core_models() -> None:
    from rag_engine.engine import QueryEvent as FromEngine

    assert FromEngine is QueryEvent
    event = QueryEvent("delta", "text")
    assert (event.type, event.data) == ("delta", "text")


def test_unknown_fields_are_ignored_on_request() -> None:
    data = {
        "name": "h",
        "embedding_provider": "hashing",
        "embedding_model": "m",
        "dimension": 3,
        "metric": "cosine",
        "created_at": datetime(2026, 12, 2, tzinfo=UTC).isoformat(),
        "added_by_a_newer_server": True,
    }
    assert CollectionInfo.model_validate(data, extra="ignore").name == "h"
