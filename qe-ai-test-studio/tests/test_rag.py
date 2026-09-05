from __future__ import annotations

from pathlib import Path

import pytest

from backend.services import ingestion, rag


def _find_callable(module, names):
    for name in names:
        candidate = getattr(module, name, None)
        if callable(candidate):
            return candidate
    return None


def test_hash_embeddings_are_deterministic() -> None:
    embed = _find_callable(rag, ("hash_embedding", "embed_text", "deterministic_embedding"))
    if embed is None:
        pytest.fail("rag service must expose a deterministic embedding function")
    assert embed("checkout users") == embed("checkout users")
    assert len(embed("checkout users")) > 0


def test_cosine_ranking_prefers_matching_text() -> None:
    embed = _find_callable(rag, ("hash_embedding", "embed_text", "deterministic_embedding"))
    cosine = _find_callable(rag, ("cosine_similarity", "cosine"))
    if embed is None or cosine is None:
        pytest.fail("rag service must expose embedding and cosine helpers")
    query = embed("payment card checkout")
    close = embed("checkout payment card accepted")
    distant = embed("employee vacation calendar")
    assert cosine(query, close) >= cosine(query, distant)


def test_supported_formats_and_chunk_metadata(tmp_path: Path) -> None:
    supported = getattr(ingestion, "SUPPORTED_EXTENSIONS", {".txt", ".md", ".json", ".yaml", ".yml"})
    assert {".txt", ".md", ".json", ".yaml"}.issubset(set(supported))

    source = tmp_path / "spec.md"
    source.write_text("# Checkout\nThe customer can pay by card.", encoding="utf-8")
    parser = _find_callable(ingestion, ("chunk_document", "chunk_text", "ingest_text", "extract_and_chunk"))
    if parser is None:
        pytest.fail("ingestion service must expose a chunking helper")

    try:
        chunks = parser(source.read_text(encoding="utf-8"), source_name=source.name)
    except TypeError:
        try:
            chunks = parser(source.read_text(encoding="utf-8"), source.name)
        except TypeError:
            chunks = parser(source.read_text(encoding="utf-8"))
    assert chunks
    first = chunks[0] if isinstance(chunks, list) else chunks
    if isinstance(first, dict):
        metadata = first.get("metadata", first)
        assert any(key in metadata for key in ("source", "filename", "chunk_index", "index"))


def test_project_scoped_retrieval(client, project_id: str, second_project_id: str) -> None:
    first = client.post(
        "/api/knowledge/ingest",
        params={"project_id": project_id},
        files={"file": ("first.txt", b"private alpha requirement", "text/plain")},
    )
    second = client.post(
        "/api/knowledge/ingest",
        params={"project_id": second_project_id},
        files={"file": ("second.txt", b"private beta requirement", "text/plain")},
    )
    assert first.status_code in (200, 201)
    assert second.status_code in (200, 201)

    endpoints = ("/api/knowledge/search", "/api/knowledge/retrieve", "/api/rag/search")
    response = None
    for endpoint in endpoints:
        candidate = client.get(endpoint, params={"project_id": project_id, "q": "alpha"})
        if candidate.status_code != 404:
            response = candidate
            break
    if response is None:
        pytest.fail("a project-scoped knowledge retrieval endpoint is required")
    assert response.status_code == 200
    assert "beta" not in response.text.lower()