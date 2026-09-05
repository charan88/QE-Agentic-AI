"""Project-scoped analytics assembled from persisted records."""

from __future__ import annotations

from collections import Counter
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models
from .evaluation import calculate_project_metrics


def _records(db: Session, model_name: str, project_id: str) -> list[Any]:
    cls = getattr(models, model_name, None)
    if cls is None:
        return []
    column = getattr(cls, "project_id", None)
    statement = select(cls).where(column == project_id) if column is not None else select(cls)
    return list(db.scalars(statement).all())


def _status_counts(rows: list[Any]) -> dict[str, int]:
    return dict(Counter(str(getattr(row, "status", "unknown")) for row in rows))


def project_analytics(db: Session, project_id: str) -> dict[str, Any]:
    groups = {
        "requirements": _records(db, "Requirement", project_id),
        "scenarios": _records(db, "Scenario", project_id),
        "executions": _records(db, "Execution", project_id),
        "healing": _records(db, "HealingProposal", project_id),
        "evaluations": _records(db, "Evaluation", project_id),
        "workflow_events": _records(db, "WorkflowEvent", project_id) or _records(db, "AuditEvent", project_id),
        "test_cases": _records(db, "TestCase", project_id),
    }
    result: dict[str, Any] = {
        "project_id": project_id,
        "metrics": calculate_project_metrics(db, project_id),
        "counts": {name: len(rows) for name, rows in groups.items()},
        "statuses": {
            name: _status_counts(rows)
            for name, rows in groups.items()
            if name in {"executions", "healing", "requirements", "evaluations"}
        },
        "workflow": {
            "events": len(groups["workflow_events"]),
            "transitions": Counter(
                str(getattr(row, "event_type", getattr(row, "type", "unknown")))
                for row in groups["workflow_events"]
            ),
        },
    }
    failures = 0
    for execution in groups["executions"]:
        status = str(getattr(execution, "status", "")).lower()
        if status in {"failed", "error", "rejected"}:
            failures += 1
    result["failures"] = failures
    result["healing_pending_approval"] = sum(
        1 for row in groups["healing"] if getattr(row, "status", "") == "pending_approval"
    )
    return result


def get_project_analytics(db: Session, project_id: str) -> dict[str, Any]:
    return project_analytics(db, project_id)