from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from typing import Any, AsyncIterator

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..models import Project
from ..services import automation, skills
from ..workflow import event_stream, persist_event

compatibility_router = APIRouter(prefix="/api/workflows", tags=["workflows"])


# The workflow module owns the in-process subscriber registry and SSE lifecycle.
# Routes consume that abstraction rather than maintaining a second event bus.

router = APIRouter(prefix="/api/projects/{project_id}", tags=["workflows"])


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


def _model(name: str):
    from .. import models
    return getattr(models, name, None)


def _serialize(item: Any) -> dict[str, Any]:
    return {column.name: getattr(item, column.name) for column in item.__table__.columns}


def _collection(name: str, project_id: str, db: Session):
    model = _model(name)
    if model is None:
        return []
    return [
        _serialize(item)
        for item in db.scalars(
            select(model).where(model.project_id == project_id).order_by(model.created_at.desc())
        ).all()
    ]


@router.get("/scenarios")
def list_scenarios(project_id: str, db: Session = Depends(get_db)):
    _project(db, project_id)
    return _collection("Scenario", project_id, db)


@router.post("/scenarios")
def create_scenario(project_id: str, payload: dict[str, Any], db: Session = Depends(get_db)):
    _project(db, project_id)
    model = _model("Scenario")
    if model is None:
        raise HTTPException(501, "Scenario persistence is unavailable")
    values = {key: value for key, value in payload.items() if key in model.__table__.columns}
    values["project_id"] = project_id
    item = model(**values)
    db.add(item)
    db.commit()
    db.refresh(item)
    return _serialize(item)


@router.get("/test-cases")
def list_test_cases(project_id: str, db: Session = Depends(get_db)):
    _project(db, project_id)
    return _collection("TestCase", project_id, db)


@router.post("/test-cases")
def create_test_case(project_id: str, payload: dict[str, Any], db: Session = Depends(get_db)):
    _project(db, project_id)
    model = _model("TestCase")
    if model is None:
        raise HTTPException(501, "Test-case persistence is unavailable")
    values = {key: value for key, value in payload.items() if key in model.__table__.columns}
    values["project_id"] = project_id
    item = model(**values)
    db.add(item)
    db.commit()
    db.refresh(item)
    return _serialize(item)


@router.post("/automation/generate")
def generate_automation(project_id: str, payload: dict[str, Any], db: Session = Depends(get_db)):
    _project(db, project_id)
    generator = getattr(automation, "generate_artifact", None)
    if not callable(generator):
        generator = getattr(automation, "generate_playwright", None)
    if not callable(generator):
        return {"status": "simulated", "mode": "offline-demo", "artifact": "// Playwright artifact placeholder"}
    return generator(db=db, project_id=project_id, payload=payload)


@router.post("/automation/validate")
def validate_automation(project_id: str, payload: dict[str, Any], db: Session = Depends(get_db)):
    _project(db, project_id)
    validator = getattr(automation, "validate_artifact", None)
    if callable(validator):
        return validator(payload.get("code", ""), project_id=project_id)
    code = str(payload.get("code", ""))
    return {"valid": bool(code.strip()), "status": "simulated", "issues": [] if code.strip() else ["Artifact is empty"]}


@router.post("/executions")
def execute_automation(project_id: str, payload: dict[str, Any], db: Session = Depends(get_db)):
    _project(db, project_id)
    runner = getattr(automation, "execute_artifact", None)
    if callable(runner):
        return runner(db=db, project_id=project_id, payload=payload)
    return {"status": "simulated", "mode": "offline-demo", "message": "Execution adapter is not configured."}


@router.post("/healing")
def propose_healing_compatibility(project_id: str, payload: dict[str, Any], db: Session = Depends(get_db)):
    _project(db, project_id)
    return {
        "project_id": project_id,
        "status": "pending",
        "approved": False,
        "requires_approval": True,
        "diagnosis": payload.get("failure", "Unclassified failure"),
        "proposal": payload.get("proposal", "Review the failure evidence before applying a repair."),
    }


@router.post("/healing/{failure_id}/propose")
def propose_healing(project_id: str, failure_id: str, payload: dict[str, Any], db: Session = Depends(get_db)):
    _project(db, project_id)
    return {
        "failure_id": failure_id,
        "status": "awaiting_approval",
        "proposal": payload.get("proposal", "Review locator, timing, and assertion evidence."),
        "requires_approval": True,
    }


@router.post("/healing/{failure_id}/approve")
def approve_healing(project_id: str, failure_id: str, payload: dict[str, Any], db: Session = Depends(get_db)):
    _project(db, project_id)
    if payload.get("approved") is not True:
        raise HTTPException(400, "Explicit approved=true is required")
    return {"failure_id": failure_id, "status": "approved", "applied": False, "mode": "offline-demo"}


@router.post("/workflow/transition")
def transition(project_id: str, payload: dict[str, Any], db: Session = Depends(get_db)):
    _project(db, project_id)
    current = payload.get("current_state", "draft")
    target = payload.get("target_state")
    allowed = {
        "draft": {"ready", "cancelled"},
        "ready": {"running", "cancelled"},
        "running": {"passed", "failed"},
        "failed": {"healing"},
        "healing": {"ready"},
        "passed": set(),
        "cancelled": set(),
    }
    if target not in allowed.get(current, set()):
        raise HTTPException(409, f"Invalid transition: {current} -> {target}")
    return {"current_state": current, "state": target}


@router.post("/workflow")
def run_project_workflow(project_id: str, payload: dict[str, Any], db: Session = Depends(get_db)):
    _project(db, project_id)
    event = persist_event(db, project_id, "workflow.audit", {
        "action": payload.get("action", "run"),
        "input": payload.get("input", ""),
    })
    return {"project_id": project_id, "status": "accepted", "audit": event, "mode": "offline"}


@router.get("/events")
def project_events(project_id: str, db: Session = Depends(get_db)):
    _project(db, project_id)
    model = _model("AuditEvent")
    return _collection("AuditEvent", project_id, db) if model is not None else []


@router.get("/audit-events")
def audit_events(project_id: str, db: Session = Depends(get_db)):
    _project(db, project_id)
    model = _model("AuditEvent")
    if model is None:
        return []
    return _collection("AuditEvent", project_id, db)


@router.get("/activity/stream")
async def activity_stream(project_id: str, db: Session = Depends(get_db)):
    _project(db, project_id)

    async def events() -> AsyncIterator[str]:
        yield f"event: ready\ndata: {json.dumps({'project_id': project_id, 'mode': 'offline-demo'})}\n\n"
        stream = event_stream(project_id)
        try:
            async for event in stream:
                # event_stream yields JSON payloads; wrap each payload as SSE data.
                yield f"event: activity\ndata: {event}\n\n"
                # Keep the compatibility endpoint finite while still using the
                # workflow-owned subscription lifecycle.
                break
        finally:
            await stream.aclose()

    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@router.get("/skills")
def list_skills(project_id: str, db: Session = Depends(get_db)):
    _project(db, project_id)
    registry = getattr(skills, "registry", None)
    if registry is not None and hasattr(registry, "list"):
        return registry.list()
    return [
        {"name": "requirement-analysis", "available": True},
        {"name": "playwright", "available": True},
    ]

@compatibility_router.post("/run")
def run_workflow_compatibility(project_id: str, payload: dict[str, Any], db: Session = Depends(get_db)):
    _project(db, project_id)
    event = persist_event(db, project_id, "workflow.started", {"goal": payload.get("goal", "")})
    return {"run_id": event.get("id"), "project_id": project_id, "status": "accepted", "audit": event}


@compatibility_router.get("/events")
def workflow_events_compatibility(project_id: str, db: Session = Depends(get_db)):
    _project(db, project_id)
    model = _model("AuditEvent")
    rows = _collection("AuditEvent", project_id, db) if model is not None else []

    async def events() -> AsyncIterator[str]:
        yield f"event: ready\ndata: {json.dumps({'project_id': project_id})}\n\n"
        for row in rows:
            yield f"event: activity\ndata: {json.dumps(row, default=str)}\n\n"

    return StreamingResponse(events(), media_type="text/event-stream")
