"""Deterministic identifiers.

Identifiers are UUIDv5 values so that re-processing identical input yields identical IDs, and so
that they are accepted as point IDs by vector databases such as Qdrant.
"""

from __future__ import annotations

import hashlib
import uuid

# Fixed namespace for this project. Changing it would change every generated identifier.
_NAMESPACE = uuid.UUID("6f1c2b9e-4d0a-5b7e-9c3f-2a8d1e5b7c40")


def fingerprint(data: bytes) -> str:
    """Content fingerprint used for deduplication and change detection."""
    return hashlib.sha256(data).hexdigest()


def document_id(collection: str, source_key: str) -> str:
    """Stable across versions: the same source in the same collection keeps its ID."""
    return str(uuid.uuid5(_NAMESPACE, f"document\x00{collection}\x00{source_key}"))


def chunk_id(document_id: str, version: int, ordinal: int, text: str) -> str:
    text_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return str(
        uuid.uuid5(_NAMESPACE, f"chunk\x00{document_id}\x00{version}\x00{ordinal}\x00{text_hash}")
    )


def section_id(document_id: str, version: int, heading_path: tuple[str, ...]) -> str:
    """Identifier of a logical document section, used as the parent of the chunks inside it."""
    path = "\x1f".join(heading_path)
    return str(uuid.uuid5(_NAMESPACE, f"section\x00{document_id}\x00{version}\x00{path}"))
