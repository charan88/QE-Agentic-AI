from __future__ import annotations

import hashlib
import json
import math
import re
import struct
from pathlib import Path
from typing import Any

from mimetypes import guess_type

SUPPORTED_EXTENSIONS = {".txt", ".md", ".markdown", ".json", ".yaml", ".yml", ".pdf", ".docx"}

from sqlalchemy.orm import Session

from ..config import settings
from ..models import Chunk, Document
from ..security import safe_project_path, validate_upload_name


def deterministic_embedding(text: str, dimensions: int = 128) -> list[float]:
    """Create a stable, dependency-free signed feature vector from text."""
    vector = [0.0] * dimensions
    tokens = re.findall(r"\w+", text.lower(), flags=re.UNICODE)
    for token in tokens:
        digest = hashlib.sha256(token.encode("utf-8")).digest()
        index = int.from_bytes(digest[:4], "big") % dimensions
        sign = 1.0 if digest[4] & 1 else -1.0
        vector[index] += sign * (1.0 + (digest[5] / 255.0))
    norm = math.sqrt(sum(value * value for value in vector))
    return [value / norm for value in vector] if norm else vector


def _decode_document(data: bytes, suffix: str) -> str:
    suffix = suffix.lower()
    if suffix in {".txt", ".md", ".markdown"}:
        return data.decode("utf-8-sig", errors="replace")
    if suffix == ".json":
        value = json.loads(data.decode("utf-8-sig"))
        return json.dumps(value, ensure_ascii=False, indent=2)
    if suffix in {".yaml", ".yml"}:
        try:
            import yaml  # type: ignore
        except ImportError:
            # YAML's common indentation is still useful offline when PyYAML is absent.
            return data.decode("utf-8-sig", errors="replace")
        value = yaml.safe_load(data.decode("utf-8-sig"))
        return yaml.safe_dump(value, allow_unicode=True, sort_keys=False)
    if suffix == ".pdf":
        try:
            from pypdf import PdfReader  # type: ignore
        except ImportError as exc:
            raise ValueError("PDF ingestion requires the optional pypdf package") from exc
        import io
        return "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages)
    if suffix == ".docx":
        try:
            from docx import Document as WordDocument  # type: ignore
        except ImportError as exc:
            raise ValueError("DOCX ingestion requires the optional python-docx package") from exc
        import io
        document = WordDocument(io.BytesIO(data))
        return "\n".join(paragraph.text for paragraph in document.paragraphs)
    raise ValueError(f"Unsupported document extension: {suffix}")


def chunk_text(text: str, *, chunk_size: int = 900, overlap: int = 120) -> list[tuple[str, dict[str, Any]]]:
    if chunk_size <= 0 or overlap < 0 or overlap >= chunk_size:
        raise ValueError("Invalid chunk configuration")
    cleaned = text.replace("\r\n", "\n").strip()
    if not cleaned:
        return []
    chunks: list[tuple[str, dict[str, Any]]] = []
    start = 0
    index = 0
    while start < len(cleaned):
        end = min(len(cleaned), start + chunk_size)
        if end < len(cleaned):
            boundary = max(cleaned.rfind("\n", start, end), cleaned.rfind(" ", start, end))
            if boundary > start + chunk_size // 2:
                end = boundary
        part = cleaned[start:end].strip()
        if part:
            chunks.append((part, {"start": start, "end": end, "chunk_index": index}))
            index += 1
        if end >= len(cleaned):
            break
        start = max(start + 1, end - overlap)
    return chunks


def ingest_document(
    db: Session,
    project_id: str,
    filename: str,
    data: bytes,
    *,
    metadata: dict[str, Any] | None = None,
    persist_file: bool = True,
) -> Document:
    filename = validate_upload_name(filename)
    suffix = Path(filename).suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"Unsupported document extension: {suffix}")
    text = _decode_document(data, suffix)
    document = Document(
        project_id=project_id,
        filename=filename,
        media_type=guess_type(filename)[0] or "application/octet-stream",
        content_hash=hashlib.sha256(data).hexdigest(),
        ingestion_status="completed",
        metadata_json=metadata or {},
    )
    db.add(document)
    db.flush()

    for content, chunk_meta in chunk_text(
        text,
        chunk_size=int(getattr(settings, "chunk_size", 900)),
        overlap=int(getattr(settings, "chunk_overlap", 120)),
    ):
        vector = deterministic_embedding(content)
        chunk = Chunk(
            document_id=document.id,
            content=content,
            ordinal=chunk_meta["chunk_index"],
            token_count=len(re.findall(r"\w+", content, flags=re.UNICODE)),
            metadata_json={**chunk_meta, "source_name": filename},
        )
        db.add(chunk)
        db.flush()
        from ..models import Embedding
        db.add(Embedding(
            chunk_id=chunk.id,
            model="deterministic-sha256",
            dimensions=len(vector),
            vector=struct.pack("<%df" % len(vector), *vector),
        ))
    if persist_file:
        path = safe_project_path(project_id, filename, create_parent=True)
        path.write_bytes(data)
    db.commit()
    db.refresh(document)
    return document