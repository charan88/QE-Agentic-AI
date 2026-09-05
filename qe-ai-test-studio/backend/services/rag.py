from __future__ import annotations

import math
import struct
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Chunk, Document
from .ingestion import deterministic_embedding


def cosine_similarity(left: list[float], right: list[float]) -> float:
    """Return deterministic cosine similarity for embedding vectors."""
    if not left or not right:
        return 0.0
    size = min(len(left), len(right))
    dot = sum(left[i] * right[i] for i in range(size))
    a = math.sqrt(sum(value * value for value in left[:size]))
    b = math.sqrt(sum(value * value for value in right[:size]))
    return dot / (a * b) if a and b else 0.0


# Keep the short internal spelling available to the retrieval implementation.
_cosine = cosine_similarity
cosine = cosine_similarity


def _matches(metadata: dict[str, Any], filters: dict[str, Any]) -> bool:
    return all(metadata.get(key) == value for key, value in filters.items())


def retrieve(
    db: Session,
    project_id: str,
    query: str,
    *,
    limit: int = 5,
    metadata_filter: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Retrieve project-local chunks using deterministic cosine similarity."""
    if not query.strip() or limit <= 0:
        return []
    query_vector = deterministic_embedding(query)
    rows = db.scalars(
        select(Chunk)
        .join(Document, Chunk.document_id == Document.id)
        .where(Document.project_id == project_id)
    ).all()
    filters = metadata_filter or {}
    ranked: list[tuple[float, Chunk]] = []
    for chunk in rows:
        metadata = dict(chunk.metadata_json or {})
        if not _matches(metadata, filters):
            continue
        embedding = getattr(chunk, "embedding", None)
        if embedding is None or not embedding.vector:
            continue
        try:
            vector = list(struct.unpack("<%df" % embedding.dimensions, embedding.vector))
        except (struct.error, TypeError, ValueError):
            continue
        ranked.append((cosine_similarity(query_vector, vector), chunk))
    ranked.sort(key=lambda item: (-item[0], item[1].ordinal, item[1].id))
    return [
        {
            "chunk_id": chunk.id,
            "document_id": chunk.document_id,
            "content": chunk.content,
            "score": round(score, 8),
            "metadata": dict(chunk.metadata_json or {}),
        }
        for score, chunk in ranked[:limit]
    ]


def search(
    db: Session,
    project_id: str,
    query: str,
    limit: int = 5,
    metadata_filter: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    return retrieve(
        db,
        project_id,
        query,
        limit=limit,
        metadata_filter=metadata_filter,
    )