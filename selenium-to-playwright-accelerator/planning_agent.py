"""
Planning Agent for the Selenium-to-Playwright migration accelerator.

This module is responsible for creating a detailed migration plan for a given
test case. The plan describes the ordered set of transformation steps,
resource allocation (LLM provider/model, locator strategy), and an effort
estimate. The planning agent produces structured outputs that downstream
agents (transformation, locator intelligence, framework generation) consume.

It uses the shared Pydantic-based migration state to remain consistent with
the rest of the LangGraph workflow.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from pydantic import ValidationError

from migration_state import (
    Classification,
    MigrationPlan,
    TestCase,
)
from rca_analyzer import RCAAnalyzer, RCAResult


logger = logging.getLogger(__name__)


class PlanningError(Exception):
    """Raised when the planning agent cannot produce a valid migration plan."""


class PlanningAgent:
    """
    Generates a migration plan for a single TestCase.

    The agent does not mutate the TestCase. It returns a MigrationPlan that
    downstream agents can act upon. Planning is deterministic for a given
    input and configuration; it does not rely on an LLM for the structural
    plan (only optional LLM-based heuristics could be plugged in later).
    """

    #: Default ordered steps used when no explicit configuration is provided.
    DEFAULT_PLAN_TEMPLATE: List[str] = [
        "analyze_selenium_source",
        "extract_locators",
        "transform_code_to_playwright",
        "validate_locators_live",
        "generate_framework_files",
        "compile_and_lint",
        "execute_tests",
        "validate_behavioural_equivalence",
        "final_validation",
    ]

    def __init__(
        self,
        config: Optional[Dict[str, Any]] = None,
        rca_analyzer: Optional[RCAAnalyzer] = None,
    ) -> None:
        """
        Initialize the planning agent.

        Parameters
        ----------
        config:
            Optional configuration dictionary. Recognised keys:
              - ``target_framework`` (str, default "playwright-typescript")
              - ``plan_steps`` (List[str]) override the default step template
              - ``locator_strategy`` (str) default locator strategy
              - ``effort_estimate_per_step`` (int) default minutes per step
              - ``max_healing_retries`` (int) propagated to the plan
              - ``human_approval_required`` (bool) propagated to the plan
        rca_analyzer:
            Optional RCA analyzer used to flag historically problematic tests.
        """
        self.config = config or {}
        self.rca_analyzer = rca_analyzer or RCAAnalyzer()

        self.target_framework: str = self.config.get(
            "target_framework", "playwright-typescript"
        )
        self.plan_steps: List[str] = self.config.get(
            "plan_steps", list(self.DEFAULT_PLAN_TEMPLATE)
        )
        self.locator_strategy: str = self.config.get(
            "locator_strategy", "role-first"
        )
        self.effort_per_step: int = int(
            self.config.get("effort_estimate_per_step", 15)
        )
        self.max_healing_retries: int = int(
            self.config.get("max_healing_retries", 3)
        )
        self.human_approval_required: bool = bool(
            self.config.get("human_approval_required", True)
        )

        logger.debug(
            "PlanningAgent initialised: target=%s, steps=%d, locator=%s",
            self.target_framework,
            len(self.plan_steps),
            self.locator_strategy,
        )

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def create_plan(self, test_case: TestCase) -> MigrationPlan:
        """
        Build a MigrationPlan for the provided TestCase.

        Parameters
        ----------
        test_case:
            The test case to migrate. Must already be classified.

        Returns
        -------
        MigrationPlan
            A validated Pydantic model describing the migration plan.

        Raises
        ------
        PlanningError
            If a valid plan cannot be produced.
        """
        if not isinstance(test_case, TestCase):
            raise PlanningError(
                f"create_plan expected TestCase, got {type(test_case).__name__}"
            )

        classification = test_case.classification
        plan_steps = self._build_steps_for_classification(classification)
        resource_allocation = self._build_resource_allocation(classification)
        effort_estimate = self._estimate_effort(plan_steps, classification)

        rca_flag: Optional[RCAResult] = None
        try:
            rca_flag = self.rca_analyzer.preflight(test_case)
        except Exception as exc:  # pragma: no cover - defensive logging
            logger.warning(
                "RCA preflight failed for test %s: %s", test_case.id, exc
            )

        if rca_flag is not None and rca_flag.high_risk:
            plan_steps = self._inject_risk_mitigation(plan_steps, rca_flag)

        plan = MigrationPlan(
            test_id=test_case.id,
            target_framework=self.target_framework,
            plan_steps=plan_steps,
            resource_allocation=resource_allocation,
            effort_estimate_minutes=effort_estimate,
            locator_strategy=self.locator_strategy,
            max_healing_retries=self.max_healing_retries,
            human_approval_required=self.human_approval_required,
            classification_at_plan_time=classification,
            created_at=datetime.now(timezone.utc).isoformat(),
            notes=self._build_notes(test_case, rca_flag),
        )

        try:
            # Ensures schema validation runs and surfaces any structural
            # problems immediately.
            return MigrationPlan.model_validate(plan.model_dump())
        except ValidationError as exc:
            logger.error(
                "Generated MigrationPlan failed validation for test %s: %s",
                test_case.id,
                exc,
            )
            raise PlanningError(str(exc)) from exc

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------
    def _build_steps_for_classification(
        self, classification: Classification
    ) -> List[str]:
        """
        Produce the ordered list of plan steps, taking classification into
        account. RETAIN/RETIRE cases are short-circuited.
        """
        if classification == Classification.RETAIN:
            return ["record_retention_decision"]
        if classification == Classification.RETIRE:
            return ["record_retirement_decision"]

        steps: List[str] = list(self.plan_steps)
        if classification == Classification.REBUILD:
            # For REBUILD we explicitly drop the legacy-equivalence step and
            # emphasise fresh framework generation.
            if "validate_behavioural_equivalence" in steps:
                steps.remove("validate_behavioural_equivalence")
            if "generate_framework_files" not in steps:
                steps.append("generate_framework_files")
        elif classification == Classification.MIGRATE:
            # For MIGRATE we want behavioural equivalence as a hard gate.
            if "validate_behavioural_equivalence" not in steps:
                steps.append("validate_behavioural_equivalence")
        return steps

    def _build_resource_allocation(
        self, classification: Classification
    ) -> Dict[str, Any]:
        """
        Describe which agents/resources are involved in the plan.

        Returned structure is intentionally simple (no LLM-coupled assumptions)
        so it remains deterministic and easy to assert on in tests.
        """
        allocation: Dict[str, Any] = {
            "discovery_agent": False,
            "assessment_agent": False,
            "transformation_agent": False,
            "locator_intelligence_agent": False,
            "framework_generation_agent": False,
            "validation_agent": False,
            "healing_agent": False,
            "behavioural_equivalence_agent": False,
            "llm_provider": self.config.get("llm_provider", "openrouter"),
            "llm_model": self.config.get("llm_model"),
        }

        if classification == Classification.RETAIN:
            allocation["assessment_agent"] = True
            return allocation
        if classification == Classification.RETIRE:
            allocation["assessment_agent"] = True
            return allocation

        allocation.update(
            {
                "transformation_agent": True,
                "locator_intelligence_agent": True,
                "framework_generation_agent": True,
                "validation_agent": True,
                "behavioural_equivalence_agent": True,
            }
        )
        if self.human_approval_required:
            allocation["healing_agent"] = True
        return allocation

    def _estimate_effort(
        self,
        plan_steps: List[str],
        classification: Classification,
    ) -> int:
        """
        Produce a coarse effort estimate in minutes.

        The estimate is derived deterministically from the number of plan
        steps and the configured per-step baseline, scaled by classification.
        """
        base = len(plan_steps) * max(self.effort_per_step, 1)
        multiplier = {
            Classification.RETAIN: 0.1,
            Classification.RETIRE: 0.1,
            Classification.MIGRATE: 1.0,
            Classification.REBUILD: 1.3,
        }.get(classification, 1.0)
        return int(round(base * multiplier))

    def _inject_risk_mitigation(
        self,
        plan_steps: List[str],
        rca_flag: RCAResult,
    ) -> List[str]:
        """
        Prepend risk mitigation when historical data flags the test as risky.
        """
        mitigation = "collect_preflight_evidence"
        if mitigation not in plan_steps:
            plan_steps = [mitigation] + plan_steps
        if rca_flag.max_healing_retries is not None:
            # Honour the historical recommendation but never exceed configured
            # ceiling.
            self.max_healing_retries = min(
                max(self.max_healing_retries, 0),
                max(rca_flag.max_healing_retries, 0),
            )
        return plan_steps

    def _build_notes(
        self,
        test_case: TestCase,
        rca_flag: Optional[RCAResult],
    ) -> str:
        """
        Produce human-readable planning notes. Kept concise and structured.
        """
        notes: List[str] = [
            f"Classification: {test_case.classification.value}",
            f"Target framework: {self.target_framework}",
            f"Locator strategy: {self.locator_strategy}",
        ]
        if rca_flag is not None and rca_flag.high_risk:
            notes.append(f"RCA preflight: HIGH RISK - {rca_flag.reason}")
        return " | ".join(notes)


__all__ = ["PlanningAgent", "PlanningError"]