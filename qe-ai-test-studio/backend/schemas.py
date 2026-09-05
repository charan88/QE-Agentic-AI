from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class APIModel(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")


class ProjectCreate(APIModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=10_000)
    environment: str = Field(default="offline", min_length=1, max_length=64)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("environment")
    @classmethod
    def clean_environment(cls, value: str) -> str:
        return value.strip()


    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        return " ".join(value.split())


class ProjectUpdate(APIModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=10_000)
    environment: str | None = Field(default=None, min_length=1, max_length=64)
    status: Literal["active", "archived"] | None = None
    metadata: dict[str, Any] | None = None


class ProjectResponse(APIModel):
    id: str
    name: str
    description: str
    environment: str = "offline"
    status: str
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime


class RequirementCreate(APIModel):
    title: str = Field(min_length=1, max_length=300)
    description: str = Field(min_length=1, max_length=50_000)
    acceptance_criteria: list[str] = Field(default_factory=list, max_length=100)
    priority: str = Field(default="medium", max_length=32)
    status: str = Field(default="draft", max_length=32)
    external_id: str | None = Field(default=None, max_length=200)
    # Kept for compatibility with the flat /api/requirements client contract.
    source: str | None = Field(default=None, max_length=500)
    metadata: dict[str, Any] = Field(default_factory=dict)


class RequirementUpdate(APIModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    description: str | None = Field(default=None, min_length=1, max_length=50_000)
    acceptance_criteria: list[str] | None = Field(default=None, max_length=100)
    priority: str | None = Field(default=None, max_length=32)
    status: str | None = Field(default=None, max_length=32)
    external_id: str | None = Field(default=None, max_length=200)
    metadata: dict[str, Any] | None = None


class RequirementResponse(APIModel):
    id: str
    project_id: str
    title: str
    description: str
    acceptance_criteria: list[str] = Field(default_factory=list)
    priority: str
    status: str
    external_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime


class QualityFinding(APIModel):
    category: Literal[
        "completeness", "ambiguity", "testability", "acceptance_criteria", "traceability"
    ]
    severity: Literal["info", "warning", "error"]
    message: str
    suggestion: str | None = None


class QualityValidationResponse(APIModel):
    requirement_id: str
    score: float = Field(ge=0, le=100)
    passed: bool
    findings: list[QualityFinding] = Field(default_factory=list)


class DocumentResponse(APIModel):
    id: str
    project_id: str
    name: str
    source_type: str
    chunk_count: int = 0
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class ChunkMetadata(APIModel):
    document_id: str
    project_id: str
    chunk_index: int
    source_name: str | None = None
    page: int | None = None
    section: str | None = None
    extra: dict[str, Any] = Field(default_factory=dict)


class RetrievalResult(APIModel):
    chunk_id: str
    document_id: str
    content: str
    score: float = Field(ge=-1, le=1)
    metadata: dict[str, Any] = Field(default_factory=dict)


class RetrievalRequest(APIModel):
    query: str = Field(min_length=1, max_length=10_000)
    limit: int = Field(default=5, ge=1, le=50)
    metadata_filter: dict[str, Any] = Field(default_factory=dict)


class WorkflowCommand(APIModel):
    command: Literal["start", "pause", "resume", "approve", "reject", "cancel"]
    entity_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)


class WorkflowEventPayload(APIModel):
    event_id: str
    project_id: str
    event_type: str
    status: str
    message: str
    data: dict[str, Any] = Field(default_factory=dict)
    timestamp: datetime


class AutomationStatus(APIModel):
    status: Literal["not_configured", "ready", "running", "passed", "failed", "simulated", "unavailable"]
    mode: Literal["real", "simulated", "unavailable"] = "unavailable"
    artifact_path: str | None = None
    browser: str | None = None
    message: str = ""
    details: dict[str, Any] = Field(default_factory=dict)


class EvaluationMetric(APIModel):
    name: str
    value: float = Field(ge=0)
    maximum: float = Field(default=1.0, gt=0)
    passed: bool
    details: dict[str, Any] = Field(default_factory=dict)


class EvaluationResponse(APIModel):
    project_id: str
    score: float = Field(ge=0, le=100)
    metrics: list[EvaluationMetric] = Field(default_factory=list)
    deterministic: bool = True
    mode: Literal["offline", "provider"] = "offline"


class ErrorResponse(APIModel):
    detail: str