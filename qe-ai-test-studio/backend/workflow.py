"""Bounded requirement-to-test workflow with audit persistence and SSE events."""

from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, AsyncIterator

from sqlalchemy.orm import Session

from . import models
from .services.automation import generate_playwright_artifact
from .services.skills import run_skill

_STEPS = ("draft", "analyzed", "scenario_generated", "test_generated", "completed")
_ALLOWED = {
    "draft": {"analyzed"},
    "analyzed": {"scenario_generated"},
    "scenario_generated": {"test_generated"},
    "test_generated": {"completed"},
    "completed": set(),
}
_subscribers: dict[str, set[asyncio.Queue[str]]] = defaultdict(set)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _model(name: str) -> Any | None:
    return getattr(models, name, None)


def _create(cls: Any, values: dict[str, Any]) -> Any:
    allowed = {column.key for column in cls.__table__.columns}
    return cls(**{key: value for key, value in values.items() if key in allowed})


def _event_dict(project_id: str, event_type: str, payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "project_id": project_id,
        "event_type": event_type,
        "payload": payload,
        "timestamp": _now().isoformat(),
    }


async def publish_event(project_id: str, event_type: str, payload: dict[str, Any]) -> dict[str, Any]:
    event = _event_dict(project_id, event_type, payload)
    encoded = json.dumps(event, default=str)
    for queue in list(_subscribers.get(project_id, set())):
        await queue.put(encoded)
    return event


def persist_event(db: Session, project_id: str, event_type: str, payload: dict[str, Any]) -> dict[str, Any]:
    event = _event_dict(project_id, event_type, payload)
    # AuditEvent is the canonical persistence model. Keep the lookup
    # defensive so deployments with an older schema still degrade to the
    # returned in-memory audit envelope instead of failing the workflow.
    cls = _model("AuditEvent") or _model("WorkflowEvent")
    if cls is not None:
        record = _create(cls, {
            "project_id": project_id,
            "event_type": event_type,
            "type": event_type,
            "payload": payload,
            "payload_json": payload,
            "data_json": payload,
            "created_at": _now(),
        })
        db.add(record)
        db.commit()
        event["id"] = getattr(record, "id", None)
    return event


async def event_stream(project_id: str) -> AsyncIterator[str]:
    queue: asyncio.Queue[str] = asyncio.Queue()
    _subscribers[project_id].add(queue)
    try:
        yield json.dumps({"event": "connected", "project_id": project_id})
        while True:
            try:
                item = await asyncio.wait_for(queue.get(), timeout=15)
                yield item
            except asyncio.TimeoutError:
                yield json.dumps({"event": "keepalive", "project_id": project_id})
    finally:
        _subscribers[project_id].discard(queue)
        if not _subscribers[project_id]:
            _subscribers.pop(project_id, None)


def transition(current: str, target: str) -> bool:
    return target in _ALLOWED.get(current, set())


def bounded_states() -> tuple[str, ...]:
    return _STEPS


async def run_requirement_workflow(
    db: Session,
    *,
    project_id: str,
    requirement: dict[str, Any],
) -> dict[str, Any]:
    current = str(requirement.get("status", "draft"))
    outputs: dict[str, Any] = {}
    for target in _STEPS[1:]:
        if not transition(current, target):
            break
        if target == "analyzed":
            outputs["analysis"] = run_skill("requirement-analysis", requirement)
        elif target == "scenario_generated":
            outputs["scenario"] = {
                "title": requirement.get("title", "Generated scenario"),
                "steps": [{"action": "comment", "value": "Review generated scenario"}],
            }
        elif target == "test_generated":
            outputs["artifact"] = generate_playwright_artifact(
                requirement.get("title", "Generated test"),
                outputs["scenario"]["steps"],
                project_id=project_id,
            )
        elif target == "completed":
            outputs["status"] = "offline-complete"
        persist_event(db, project_id, "workflow.transition", {"from": current, "to": target})
        await publish_event(project_id, "workflow.transition", {"from": current, "to": target})
        current = target
    return {"project_id": project_id, "state": current, "outputs": outputs, "bounded": True}


def optional_graph_adapter() -> dict[str, Any]:
    try:
        import langgraph  # type: ignore  # noqa: F401
        return {"available": True, "provider": "langgraph"}
    except ImportError:
        return {"available": False, "provider": "offline", "message": "LangGraph is optional."}


def tracing_status() -> dict[str, Any]:
    configured = bool(getattr(__import__("backend.config", fromlist=["settings"]), "settings", None) and
                       getattr(getattr(__import__("backend.config", fromlist=["settings"]), "settings"), "langsmith_api_key", None))
    return {"configured": configured, "enabled": configured}