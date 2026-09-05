from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Requirement
from ..schemas import RequirementCreate, RequirementUpdate


def _metadata(value: Any) -> dict[str, Any]:
    return dict(value or {})


def create_requirement(db: Session, project_id: str, payload: RequirementCreate) -> Requirement:
    requirement = Requirement(
        project_id=project_id,
        title=payload.title.strip(),
        description=payload.description.strip(),
        acceptance_criteria=[item.strip() for item in payload.acceptance_criteria if item.strip()],
        priority=payload.priority,
        status=payload.status,
        external_key=payload.external_id,
        metadata_json={**payload.metadata, **({"source": payload.source} if payload.source is not None else {})},
    )
    db.add(requirement)
    db.commit()
    db.refresh(requirement)
    return requirement


def list_requirements(db: Session, project_id: str) -> list[Requirement]:
    return list(
        db.scalars(
            select(Requirement)
            .where(Requirement.project_id == project_id)
            .order_by(Requirement.created_at.desc())
        ).all()
    )


def get_requirement(db: Session, project_id: str, requirement_id: str) -> Requirement | None:
    return db.scalar(
        select(Requirement).where(
            Requirement.id == requirement_id,
            Requirement.project_id == project_id,
        )
    )


def update_requirement(
    db: Session,
    requirement: Requirement,
    payload: RequirementUpdate,
) -> Requirement:
    values = payload.model_dump(exclude_unset=True)
    if "metadata" in values:
        values["metadata_json"] = values.pop("metadata")
    if "external_id" in values:
        values["external_key"] = values.pop("external_id")
    for key, value in values.items():
        if isinstance(value, str):
            value = value.strip()
        setattr(requirement, key, value)
    db.commit()
    db.refresh(requirement)
    return requirement


def delete_requirement(db: Session, requirement: Requirement) -> None:
    db.delete(requirement)
    db.commit()


def validate_quality(requirement: Requirement) -> dict[str, Any]:
    title = requirement.title.strip()
    description = requirement.description.strip()
    criteria = [str(item).strip() for item in (requirement.acceptance_criteria or []) if str(item).strip()]
    findings: list[dict[str, str]] = []

    def add(category: str, severity: str, message: str, suggestion: str | None = None) -> None:
        item = {"category": category, "severity": severity, "message": message}
        if suggestion:
            item["suggestion"] = suggestion
        findings.append(item)

    if len(title) < 8:
        add("completeness", "warning", "Title is too short to identify the requested capability.",
            "Use a concise actor and outcome.")
    if len(description) < 30:
        add("completeness", "error", "Description does not contain enough implementation context.",
            "Describe the actor, behavior, and expected outcome.")
    vague = re.findall(r"\b(etc|soon|fast|easy|user[- ]friendly|appropriate|reasonable|as needed)\b", description.lower())
    if vague:
        add("ambiguity", "warning", f"Vague wording detected: {', '.join(sorted(set(vague)))}.",
            "Replace subjective terms with measurable conditions.")
    if not re.search(r"\b(must|shall|should|when|given|if|then|can|allow)\b", description.lower()):
        add("testability", "warning", "No explicit behavior or condition was detected.",
            "State the trigger and observable system response.")
    if not criteria:
        add("acceptance_criteria", "error", "No acceptance criteria supplied.",
            "Add Given/When/Then or another observable pass condition.")
    else:
        for index, criterion in enumerate(criteria, 1):
            if len(criterion) < 10:
                add("acceptance_criteria", "warning", f"Acceptance criterion {index} is too brief.")
    external_id = getattr(requirement, "external_key", None)
    metadata = _metadata(getattr(requirement, "metadata_json", None))
    if not external_id and not metadata.get("source") and not metadata.get("trace_id"):
        add("traceability", "info", "No source or external trace identifier is recorded.",
            "Link the requirement to a ticket, document, or stakeholder source.")

    deductions = {"error": 25, "warning": 10, "info": 3}
    score = max(0.0, min(100.0, 100.0 - sum(deductions[item["severity"]] for item in findings)))
    return {
        "requirement_id": requirement.id,
        "score": round(score, 2),
        "passed": score >= 70 and not any(item["severity"] == "error" for item in findings),
        "findings": findings,
    }