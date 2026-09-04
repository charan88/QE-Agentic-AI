"""Small, dependency-light orchestration entry point.

The migration agents remain independently callable; this module provides a stable
pipeline shell without importing an unavailable LLM or browser at module import time.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from migration_state import Classification, TestCase, ValidationResult, ValidationStep


@dataclass
class OrchestratorState:
    test_case: TestCase
    context: dict[str, Any] = field(default_factory=dict)
    validation_result: ValidationResult | None = None


def build_migration_graph() -> list[str]:
    """Return the ordered migration stages used by the CLI and integrations."""
    return ["discovery", "assessment", "planning", "transformation", "framework_generation", "validation"]


def run_orchestration_pipeline(test_case: TestCase) -> OrchestratorState:
    """Create a pipeline state without performing network/browser work."""
    state = OrchestratorState(test_case=test_case)
    state.context["stages"] = build_migration_graph()
    return state


def migrate_test(test_case_id: str) -> ValidationResult:
    case = TestCase(id=test_case_id, description="Migration test", selenium_code="", classification=Classification.MIGRATE)
    state = run_orchestration_pipeline(case)
    state.validation_result = ValidationResult(
        test_id=test_case_id,
        overall_status="PENDING",
        steps=[ValidationStep(name=stage, status="PENDING") for stage in build_migration_graph()],
    )
    return state.validation_result
