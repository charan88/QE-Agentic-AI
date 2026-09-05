from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..models import Project, Requirement
from ..schemas import RequirementCreate, RequirementUpdate
from ..services import requirements as requirement_service

router = APIRouter(prefix="/api/projects/{project_id}/requirements", tags=["requirements"])
# The UI and the original public API use project_id as a query parameter.
compatibility_router = APIRouter(prefix="/api/requirements", tags=["requirements"])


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


def _requirement(db: Session, project_id: str, requirement_id: str) -> Requirement:
    _project(db, project_id)
    item = db.get(Requirement, requirement_id)
    if item is None or item.project_id != project_id:
        raise HTTPException(status_code=404, detail="Requirement not found")
    return item


def _serialize(item: Requirement) -> dict[str, Any]:
    result = {column.name: getattr(item, column.name) for column in item.__table__.columns}
    result["metadata"] = result.pop("metadata_json", {}) or {}
    if "external_key" in result:
        result["external_id"] = result["external_key"]
    return result


def _quality(title: str, description: str, criteria: list[str]) -> dict[str, Any]:
    issues: list[dict[str, str]] = []
    if len(title.strip()) < 5:
        issues.append({"code": "short_title", "message": "Use a descriptive title."})
    if len(description.strip()) < 20:
        issues.append({"code": "short_description", "message": "Description should be at least 20 characters."})
    if not criteria:
        issues.append({"code": "missing_acceptance_criteria", "message": "Add at least one acceptance criterion."})
    empty = [index + 1 for index, criterion in enumerate(criteria) if not criterion.strip()]
    if empty:
        issues.append({"code": "empty_acceptance_criterion", "message": f"Criteria {empty} are empty."})
    score = max(0, 100 - len(issues) * 25)
    return {"score": score, "valid": not issues, "issues": issues}


def _apply_quality(item: Requirement) -> dict[str, Any]:
    criteria = getattr(item, "acceptance_criteria", None) or []
    result = _quality(item.title, item.description, criteria)
    if hasattr(item, "quality_score"):
        item.quality_score = result["score"]
    if hasattr(item, "quality_issues"):
        item.quality_issues = result["issues"]
    return result


@router.get("")
def list_requirements(project_id: str, db: Session = Depends(get_db)):
    _project(db, project_id)
    items = db.scalars(
        select(Requirement)
        .where(Requirement.project_id == project_id)
        .order_by(Requirement.created_at.desc())
    ).all()
    return [_serialize(item) for item in items]


@router.post("", status_code=status.HTTP_201_CREATED)
def create_requirement(
    project_id: str,
    payload: RequirementCreate,
    db: Session = Depends(get_db),
):
    _project(db, project_id)
    values = payload.model_dump()
    values["project_id"] = project_id
    metadata = values.pop("metadata", {})
    source = values.pop("source", None)
    if source is not None:
        metadata["source"] = source
    values["metadata_json"] = metadata
    values["external_key"] = values.pop("external_id", None)
    item = Requirement(**values)
    db.add(item)
    db.flush()
    quality = _apply_quality(item)
    db.commit()
    db.refresh(item)
    result = _serialize(item)
    result["quality"] = quality
    return result


@router.get("/{requirement_id}")
def get_requirement(project_id: str, requirement_id: str, db: Session = Depends(get_db)):
    return _serialize(_requirement(db, project_id, requirement_id))


@router.patch("/{requirement_id}")
def update_requirement(
    project_id: str,
    requirement_id: str,
    payload: RequirementUpdate,
    db: Session = Depends(get_db),
):
    item = _requirement(db, project_id, requirement_id)
    values = payload.model_dump(exclude_unset=True)
    if "metadata" in values:
        item.metadata_json = values.pop("metadata") or {}
    if "external_id" in values:
        item.external_key = values.pop("external_id")
    for key, value in values.items():
        setattr(item, key, value.strip() if isinstance(value, str) else value)
    db.flush()
    quality = _apply_quality(item)
    db.commit()
    db.refresh(item)
    result = _serialize(item)
    result["quality"] = quality
    return result


@router.delete("/{requirement_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_requirement(project_id: str, requirement_id: str, db: Session = Depends(get_db)):
    item = _requirement(db, project_id, requirement_id)
    db.delete(item)
    db.commit()


@router.post("/{requirement_id}/validate")
def validate_requirement(project_id: str, requirement_id: str, db: Session = Depends(get_db)):
    item = _requirement(db, project_id, requirement_id)
    quality = _apply_quality(item)
    db.commit()
    return {"requirement_id": item.id, **quality}


@router.post("/{requirement_id}/analyze")
def analyze_requirement(project_id: str, requirement_id: str, db: Session = Depends(get_db)):
    item = _requirement(db, project_id, requirement_id)
    quality = _quality(item.title, item.description, getattr(item, "acceptance_criteria", []) or [])
    analyzer = getattr(requirement_service, "analyze_requirement", None)
    analysis = analyzer(item) if callable(analyzer) else {
        "summary": item.description.strip(),
        "risks": [issue["message"] for issue in quality["issues"]],
        "suggested_scenarios": ["happy path"] if quality["valid"] else [],
        "mode": "offline-demo",
    }
    return {"requirement_id": item.id, "quality": quality, "analysis": analysis}


# Compatibility endpoints retain project scoping while accepting the flat
# /api/requirements?project_id=... contract used by the UI.
@compatibility_router.get("")
def compatibility_list(project_id: str, db: Session = Depends(get_db)):
    return list_requirements(project_id, db)


@compatibility_router.post("", status_code=status.HTTP_201_CREATED)
def compatibility_create(project_id: str, payload: RequirementCreate, db: Session = Depends(get_db)):
    return create_requirement(project_id, payload, db)


@compatibility_router.post("/validate")
def compatibility_validate(project_id: str, payload: dict[str, Any], db: Session = Depends(get_db)):
    _project(db, project_id)
    return _quality(
        str(payload.get("title", "")),
        str(payload.get("description", "")),
        [str(item) for item in payload.get("acceptance_criteria", [])],
    )


@compatibility_router.get("/{requirement_id}")
def compatibility_get(project_id: str, requirement_id: str, db: Session = Depends(get_db)):
    return get_requirement(project_id, requirement_id, db)


@compatibility_router.put("/{requirement_id}")
def compatibility_update(project_id: str, requirement_id: str, payload: RequirementUpdate, db: Session = Depends(get_db)):
    return update_requirement(project_id, requirement_id, payload, db)


@compatibility_router.delete("/{requirement_id}", status_code=status.HTTP_204_NO_CONTENT)
def compatibility_delete(project_id: str, requirement_id: str, db: Session = Depends(get_db)):
    return delete_requirement(project_id, requirement_id, db)