"""Independent deterministic evaluation metrics for project quality."""

from __future__ import annotations

import hashlib
import math
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import models


def _cls(name: str) -> Any | None:
    return getattr(models, name, None)


def _rows(db: Session, name: str, project_id: str) -> list[Any]:
    cls = _cls(name)
    if cls is None:
        return []
    column = getattr(cls, "project_id", None)
    if column is None:
        return list(db.scalars(select(cls)).all())
    return list(db.scalars(select(cls).where(column == project_id)).all())


def _text(row: Any, *names: str) -> str:
    for name in names:
        value = getattr(row, name, None)
        if value:
            return str(value)
    return ""


def _ratio(numerator: float, denominator: float) -> float:
    return round(min(1.0, numerator / denominator), 4) if denominator else 0.0


def calculate_project_metrics(db: Session, project_id: str) -> dict[str, Any]:
    requirements = _rows(db, "Requirement", project_id)
    scenarios = _rows(db, "Scenario", project_id)
    test_cases = _rows(db, "TestCase", project_id)
    executions = _rows(db, "Execution", project_id)
    documents = _rows(db, "Document", project_id)
    chunks = _rows(db, "Chunk", project_id)

    quality_values = []
    for requirement in requirements:
        text = _text(requirement, "title", "name") + " " + _text(requirement, "description", "text", "content")
        words = len(text.split())
        has_acceptance = bool(_text(requirement, "acceptance_criteria", "criteria"))
        quality_values.append(min(1.0, (0.4 if words >= 5 else 0.0) + (0.3 if has_acceptance else 0.0) + (0.3 if text.strip() else 0.0)))

    linked = 0
    for scenario in scenarios:
        if getattr(scenario, "requirement_id", None):
            linked += 1
    coverage = _ratio(linked, len(requirements)) if requirements else 0.0

    retrieval = _ratio(len(chunks), len(documents)) if documents else 0.0
    automation = _ratio(len(test_cases), len(scenarios)) if scenarios else 0.0

    completed = 0
    for execution in executions:
        status = _text(execution, "status", "result").lower()
        if status in {"passed", "success", "completed", "simulated"}:
            completed += 1
    execution_rate = _ratio(completed, len(executions))

    metrics = {
        "quality": round(sum(quality_values) / len(quality_values), 4) if quality_values else 0.0,
        "coverage": round(coverage, 4),
        "retrieval": round(retrieval, 4),
        "automation": round(automation, 4),
        "execution": round(execution_rate, 4),
        "counts": {
            "requirements": len(requirements),
            "scenarios": len(scenarios),
            "test_cases": len(test_cases),
            "executions": len(executions),
            "documents": len(documents),
            "chunks": len(chunks),
        },
        "offline_deterministic": True,
    }
    metrics["overall"] = round(
        sum(metrics[key] for key in ("quality", "coverage", "retrieval", "automation", "execution")) / 5,
        4,
    )
    return metrics


def save_evaluation(db: Session, project_id: str) -> dict[str, Any]:
    metrics = calculate_project_metrics(db, project_id)
    evaluation_cls = _cls("Evaluation")
    if evaluation_cls is None:
        return {"project_id": project_id, "metrics": metrics}
    allowed = {column.key for column in evaluation_cls.__table__.columns}
    values = {
        "project_id": project_id,
        "score": metrics["overall"],
        "metrics_json": metrics,
        "result_json": metrics,
        "status": "completed",
    }
    record = evaluation_cls(**{key: value for key, value in values.items() if key in allowed})
    db.add(record)
    db.commit()
    db.refresh(record)
    return {"id": getattr(record, "id", None), "project_id": project_id, "metrics": metrics}


def deterministic_fingerprint(metrics: dict[str, Any]) -> str:
    return hashlib.sha256(repr(sorted(metrics.items())).encode("utf-8")).hexdigest()