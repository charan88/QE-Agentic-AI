from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..models import Chunk, Document, Project
from ..security import safe_project_path
from ..services import ingestion, rag

router = APIRouter(prefix="/api/projects/{project_id}/knowledge", tags=["knowledge"])
# Compatibility endpoints used by the flat public API and the Studio UI.
compatibility_router = APIRouter(prefix="/api/knowledge", tags=["knowledge"])


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _project(db: Session, project_id: str) -> Project:
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


def _serialize(model: Any) -> dict[str, Any]:
    return {
        column.name: getattr(model, column.name)
        for column in model.__table__.columns
    }


def _read_text(filename: str, content: bytes) -> str:
    suffix = Path(filename).suffix.lower()
    if suffix in {".txt", ".md", ".markdown", ".yaml", ".yml"}:
        return content.decode("utf-8", errors="replace")
    if suffix == ".json":
        try:
            return json.dumps(json.loads(content.decode("utf-8")), indent=2)
        except (ValueError, UnicodeDecodeError):
            return content.decode("utf-8", errors="replace")
    if suffix == ".pdf":
        try:
            from pypdf import PdfReader
            import io
            return "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(content)).pages)
        except ImportError as exc:
            raise HTTPException(415, "PDF support is not installed") from exc
    if suffix == ".docx":
        try:
            from docx import Document as DOCXDocument
            import io
            document = DOCXDocument(io.BytesIO(content))
            return "\n".join(paragraph.text for paragraph in document.paragraphs)
        except ImportError as exc:
            raise HTTPException(415, "DOCX support is not installed") from exc
    raise HTTPException(415, "Supported formats: TXT, MD, JSON, YAML, PDF, DOCX")


@router.get("/documents")
def list_documents(project_id: str, db: Session = Depends(get_db)):
    _project(db, project_id)
    documents = db.scalars(
        select(Document).where(Document.project_id == project_id).order_by(Document.created_at.desc())
    ).all()
    return [_serialize(document) for document in documents]


@router.post("/documents", status_code=201)
async def upload_document(
    project_id: str,
    file: UploadFile = File(...),
    source: str | None = Form(default=None),
    db: Session = Depends(get_db),
):
    _project(db, project_id)
    content = await file.read()
    if len(content) > 25 * 1024 * 1024:
        raise HTTPException(413, "Document exceeds the 25 MB limit")
    filename = file.filename or "document.txt"
    try:
        document = ingestion.ingest_document(
            db, project_id, filename, content,
            metadata={"content_type": file.content_type or "text/plain", "source": source or "upload"},
        )
    except ValueError as exc:
        raise HTTPException(415, str(exc)) from exc
    return _serialize(document)


@router.get("/documents/{document_id}/chunks")
def list_chunks(project_id: str, document_id: str, db: Session = Depends(get_db)):
    _project(db, project_id)
    document = db.get(Document, document_id)
    if document is None or document.project_id != project_id:
        raise HTTPException(404, "Document not found")
    chunks = db.scalars(select(Chunk).where(Chunk.document_id == document_id)).all()
    return [_serialize(chunk) for chunk in chunks]


@router.post("/search")
def semantic_search(project_id: str, payload: dict[str, Any], db: Session = Depends(get_db)):
    _project(db, project_id)
    query = str(payload.get("query", "")).strip()
    if not query:
        raise HTTPException(422, "query is required")
    limit = max(1, min(int(payload.get("limit", 5)), 20))
    search = getattr(rag, "search", None)
    if callable(search):
        return search(db, project_id, query, limit=limit)
    chunks = db.scalars(
        select(Chunk).join(Document).where(Document.project_id == project_id)
    ).all()
    terms = set(query.lower().split())
    ranked = []
    for chunk in chunks:
        text = getattr(chunk, "content", getattr(chunk, "text", "")) or ""
        score = sum(term in text.lower() for term in terms) / max(len(terms), 1)
        if score:
            ranked.append((score, chunk))
    ranked.sort(key=lambda pair: pair[0], reverse=True)
    return [{"score": score, **_serialize(chunk)} for score, chunk in ranked[:limit]]


@compatibility_router.post("/ingest", status_code=201)
async def ingest_compatibility(
    project_id: str,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    """Ingest a document through the flat, project-scoped API contract."""
    _project(db, project_id)
    content = await file.read()
    if len(content) > 25 * 1024 * 1024:
        raise HTTPException(413, "Document exceeds the 25 MB limit")
    filename = file.filename or "document.txt"
    try:
        document = ingestion.ingest_document(
            db,
            project_id,
            filename,
            content,
            metadata={"content_type": file.content_type or "application/octet-stream"},
        )
    except ValueError as exc:
        raise HTTPException(415, str(exc)) from exc
    chunks = db.scalars(select(Chunk).where(Chunk.document_id == document.id)).all()
    return {
        "project_id": project_id,
        "document_id": document.id,
        "filename": document.filename,
        "chunks": len(chunks),
    }


@compatibility_router.get("")
def list_compatibility(project_id: str, db: Session = Depends(get_db)):
    _project(db, project_id)
    documents = db.scalars(
        select(Document).where(Document.project_id == project_id).order_by(Document.created_at.desc())
    ).all()
    return [
        {
            "id": document.id,
            "project_id": document.project_id,
            "filename": document.filename,
            "content_type": document.media_type,
            "created_at": document.created_at,
        }
        for document in documents
    ]


@compatibility_router.get("/search")
def search_compatibility(project_id: str, q: str = "", db: Session = Depends(get_db)):
    _project(db, project_id)
    return rag.retrieve(db, project_id, q)
