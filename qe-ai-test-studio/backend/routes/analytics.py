from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..models import Project
from ..services import analytics, evaluation

router = APIRouter(prefix="/api/projects/{project_id}", tags=["analytics"])
compatibility_router = APIRouter(prefix="/api", tags=["analytics"])


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _project(db: Session, project_id: str) -> Project:
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(404, "Project not found")
    return project


@router.get("/evaluation")
def evaluation_metrics(project_id: str, db: Session = Depends(get_db)):
    _project(db, project_id)
    calculate = getattr(evaluation, "project_metrics", None)
    if not callable(calculate):
        calculate = getattr(evaluation, "evaluate_project", None)
    if callable(calculate):
        return calculate(db, project_id)
    return {
        "project_id": project_id,
        "mode": "offline-demo",
        "metrics": {
            "requirements_quality": 0.0,
            "scenario_coverage": 0.0,
            "automation_validity": 0.0,
            "execution_pass_rate": 0.0,
        },
    }


@router.post("/evaluation")
def run_evaluation(project_id: str, payload: dict[str, Any] | None = None, db: Session = Depends(get_db)):
    _project(db, project_id)
    runner = getattr(evaluation, "run_evaluation", None)
    if callable(runner):
        return runner(db, project_id, payload or {})
    return evaluation_metrics(project_id, db)


@router.get("/analytics")
def project_analytics(project_id: str, db: Session = Depends(get_db)):
    _project(db, project_id)
    calculate = getattr(analytics, "project_analytics", None)
    if not callable(calculate):
        calculate = getattr(analytics, "get_project_analytics", None)
    if callable(calculate):
        return calculate(db, project_id)
    return {
        "project_id": project_id,
        "mode": "offline-demo",
        "counts": {
            "requirements": 0,
            "documents": 0,
            "scenarios": 0,
            "test_cases": 0,
            "executions": 0,
        },
        "trends": [],
    }


@router.get("/analytics/summary")
def analytics_summary(project_id: str, db: Session = Depends(get_db)):
    result = project_analytics(project_id, db)
    return {"project_id": project_id, "summary": result}


@compatibility_router.get("/analytics")
def compatibility_analytics(project_id: str, db: Session = Depends(get_db)):
    return project_analytics(project_id, db)