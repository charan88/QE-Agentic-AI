from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..models import Project
from ..schemas import ProjectCreate, ProjectResponse, ProjectUpdate

router = APIRouter(prefix="/api/projects", tags=["projects"])


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _project_dict(project: Project) -> dict[str, Any]:
    return {
        "id": project.id,
        "name": project.name,
        "description": project.description,
        "environment": getattr(project, "environment", "offline") or "offline",
        "status": project.status,
        "metadata": getattr(project, "metadata_json", {}) or {},
        "created_at": project.created_at,
        "updated_at": project.updated_at,
    }


def _get_project(db: Session, project_id: str) -> Project:
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return project


@router.get("", response_model=list[ProjectResponse])
def list_projects(
    status_filter: str | None = None,
    db: Session = Depends(get_db),
):
    statement = select(Project).order_by(Project.created_at.desc())
    if status_filter:
        statement = statement.where(Project.status == status_filter)
    return [_project_dict(project) for project in db.scalars(statement).all()]


@router.post("", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED)
def create_project(payload: ProjectCreate, db: Session = Depends(get_db)):
    project = Project(
        name=payload.name,
        description=payload.description,
        environment=payload.environment,
        metadata_json=payload.metadata,
    )
    db.add(project)
    db.commit()
    db.refresh(project)
    return _project_dict(project)


@router.get("/{project_id}", response_model=ProjectResponse)
def get_project(
    project_id: str,
    db: Session = Depends(get_db),
    requested_project_id: str | None = Header(default=None, alias="X-Project-ID"),
):
    if requested_project_id is not None and requested_project_id != project_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Project boundary violation")
    return _project_dict(_get_project(db, project_id))


@router.patch("/{project_id}", response_model=ProjectResponse)
def update_project(
    project_id: str,
    payload: ProjectUpdate,
    db: Session = Depends(get_db),
):
    project = _get_project(db, project_id)
    values = payload.model_dump(exclude_unset=True)
    if "metadata" in values:
        project.metadata_json = values.pop("metadata")
    for key, value in values.items():
        setattr(project, key, value)
    db.commit()
    db.refresh(project)
    return _project_dict(project)


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
def archive_project(project_id: str, db: Session = Depends(get_db)):
    project = _get_project(db, project_id)
    project.status = "archived"
    db.commit()


@router.get("/{project_id}/metadata")
def project_metadata(project_id: str, db: Session = Depends(get_db)):
    project = _get_project(db, project_id)
    counts: dict[str, int] = {}
    for relationship_name in ("requirements", "documents", "scenarios", "test_cases"):
        relationship = getattr(project, relationship_name, None)
        if relationship is not None:
            counts[relationship_name] = len(relationship)
    return {
        "project_id": project.id,
        "name": project.name,
        "environment": getattr(project, "environment", "offline") or "offline",
        "status": project.status,
        "metadata": getattr(project, "metadata_json", {}) or {},
        "counts": counts,
    }


@router.get("/{project_id}/health")
def project_health(project_id: str, db: Session = Depends(get_db)):
    project = _get_project(db, project_id)
    return {
        "project_id": project.id,
        "status": "healthy",
        "mode": "offline-demo",
        "database": "sqlite",
    }