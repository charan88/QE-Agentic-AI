"""
Unit tests for the Healing Agent.

These tests verify the contractually critical behaviors of the Healing Agent:

- The agent must never declare success itself (cannot set validation status to PASS).
- The agent must respect the configured maximum healing retry count.
- The agent must enforce the human approval gate before modifying generated
  Playwright code.
- The agent must always return control to the Validation Agent for the
  authoritative PASS/FAIL decision.
- Read-only operations (evidence collection, RCA, recommendation) must NOT
  require human approval.
- The agent must correctly classify the final outcome (REPAIRED,
  PENDING_REVALIDATION, NEEDS_HUMAN_REVIEW, SKIPPED, EXHAUSTED).
"""

from __future__ import annotations

import os
import sys
import unittest
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock, patch

# Ensure the project root is on sys.path so we can import the modules under test.
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from agents.healing_agent import (
    HealingAgent,
    HealingAttempt,
    HealingResult,
)
from core.migration_state import (
    Evidence,
    TestCase,
    ValidationResult,
    ValidationStatus,
)


# ---------------------------------------------------------------------------
# Test helpers / builders
# ---------------------------------------------------------------------------


def _make_failed_validation(
    test_id: str = "tc-001",
    error_message: str = "Element not found: #login-button",
    attempts: int = 0,
) -> ValidationResult:
    """Build a ValidationResult representing a FAILED validation."""
    return ValidationResult(
        test_id=test_id,
        status=ValidationStatus.FAIL,
        error_message=error_message,
        stack_trace="playwright._impl._api_types.TimeoutError: Timeout 5000ms",
        attempts=attempts,
        evidence=[],
        validated_at=datetime.now(timezone.utc).isoformat(),
    )


def _make_test_case(
    test_id: str = "tc-001",
    test_name: str = "should login successfully",
    file_path: str = "output/tests/login.spec.ts",
) -> TestCase:
    """Build a TestCase instance for use in healing tests."""
    return TestCase(
        id=test_id,
        name=test_name,
        source_file="selenium/src/test/java/LoginTest.java",
        migrated_file=file_path,
        framework="playwright",
        language="typescript",
    )


def _make_evidence_collector_mock() -> MagicMock:
    """Build a mock EvidenceCollector that returns a sample evidence bundle."""
    mock = MagicMock()
    mock.collect.return_value = Evidence(
        screenshot_path="/tmp/screenshot.png",
        page_url="https://example.com/login",
        console_logs=[],
        network_logs=[],
        dom_snapshot_path="/tmp/dom.html",
        metadata={"viewport": "1280x720"},
    )
    return mock


def _make_rca_analyzer_mock(diagnosis: str = "Stale selector: #login-button") -> MagicMock:
    """Build a mock RCAAnalyzer that returns a deterministic RCAResult."""
    mock = MagicMock()
    mock.analyze.return_value = {
        "diagnosis": diagnosis,
        "root_cause": "Element selector became invalid after UI refactor",
        "category": "locator",
        "confidence": 0.92,
        "details": {"old_selector": "#login-button"},
    }
    return mock


def _make_recommender_mock(
    recommendation_id: str = "rec-001",
    action: str = "update_locator",
    approved_payload: Optional[Dict[str, Any]] = None,
) -> MagicMock:
    """Build a mock HealingRecommender that returns a HealingRecommendation."""
    payload = approved_payload or {
        "locator": "getByRole('button', { name: 'Sign In' })",
    }
    mock = MagicMock()
    mock.recommend.return_value = {
        "id": recommendation_id,
        "action": action,
        "description": "Replace stale CSS selector with role-based locator",
        "payload": payload,
        "confidence": 0.95,
        "risk": "low",
    }
    return mock


# ---------------------------------------------------------------------------
# HealingAgent test double (bypasses __init__ side effects)
# ---------------------------------------------------------------------------


def _build_agent(
    max_retries: int = 3,
    require_human_approval: bool = True,
    evidence_collector: Optional[MagicMock] = None,
    rca_analyzer: Optional[MagicMock] = None,
    recommender: Optional[MagicMock] = None,
) -> HealingAgent:
    """Construct a HealingAgent with mocks injected for the collaborators."""
    agent = HealingAgent.__new__(HealingAgent)
    agent.max_healing_retries = max_retries
    agent.require_human_approval = require_human_approval
    agent.evidence_collector = evidence_collector or _make_evidence_collector_mock()
    agent.rca_analyzer = rca_analyzer or _make_rca_analyzer_mock()
    agent.recommender = recommender or _make_recommender_mock()
    agent.attempts: Dict[str, int] = {}
    agent.history: List[HealingAttempt] = []
    agent.approval_callback = None
    return agent


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestHealingAgentNeverDeclaresSuccess(unittest.TestCase):
    """
    The Healing Agent must NEVER set a final PASS verdict.
    Only the Validation Agent can mark a test as PASS.
    """

    def test_healing_result_cannot_be_passed(self):
        agent = _build_agent()
        test_case = _make_test_case()
        validation = _make_failed_validation(attempts=1)

        result = agent.heal(
            test_case=test_case,
            validation_result=validation,
            approval_granted=True,
        )

        # The Healing Agent must never produce a PASS verdict.
        self.assertNotEqual(result.outcome, "PASS")
        self.assertNotEqual(result.validation_status, ValidationStatus.PASS)
        # The result should always defer final validation back to the Validation Agent.
        self.assertTrue(result.requires_revalidation)
        self.assertIn("validation_agent", result.next_responsible.lower())

    def test_healing_result_does_not_set_final_validation_status(self):
        agent = _build_agent()
        test_case = _make_test_case()
        validation = _make_failed_validation(attempts=1)

        result = agent.heal(
            test_case=test_case,
            validation_result=validation,
            approval_granted=True,
        )

        # Even when the repair was applied successfully, the Healing Agent
        # must not authoritatively set the validation status to PASS.
        self.assertNotEqual(result.validation_status, ValidationStatus.PASS)
        self.assertIn(
            result.validation_status,
            {
                ValidationStatus.PENDING,
                ValidationStatus.FAIL,
                ValidationStatus.PENDING_REVALIDATION,
            },
        )


class TestHealingAgentRespectsRetryLimit(unittest.TestCase):
    """
    The Healing Agent must respect the configured maximum healing retry count.
    """

    def test_exhausted_retries_returns_exhausted_outcome(self):
        agent = _build_agent(max_retries=2)
        test_case = _make_test_case()
        # attempts already at the maximum allowed retries
        validation = _make_failed_validation(attempts=2)

        result = agent.heal(
            test_case=test_case,
            validation_result=validation,
            approval_granted=True,
        )

        self.assertEqual(result.outcome, "EXHAUSTED")
        self.assertFalse(result.repair_applied)
        self.assertTrue(result.requires_revalidation)
        # No further attempts should be made.
        self.assertEqual(len(agent.history), 0)
        # The recommender must not be called when retries are exhausted.
        agent.recommender.recommend.assert_not_called()

    def test_retries_below_limit_proceed(self):
        agent = _build_agent(max_retries=3)
        test_case = _make_test_case()
        validation = _make_failed_validation(attempts=1)

        result = agent.heal(
            test_case=test_case,
            validation_result=validation,
            approval_granted=True,
        )

        self.assertNotEqual(result.outcome, "EXHAUSTED")
        self.assertEqual(len(agent.history), 1)

    def test_zero_max_retries_blocks_any_healing(self):
        agent = _build_agent(max_retries=0)
        test_case = _make_test_case()
        validation = _make_failed_validation(attempts=0)

        result = agent.heal(
            test_case=test_case,
            validation_result=validation,
            approval_granted=True,
        )

        self.assertEqual(result.outcome, "EXHAUSTED")
        self.assertFalse(result.repair_applied)
        agent.recommender.recommend.assert_not_called()


class TestHealingAgentHumanApprovalGate(unittest.TestCase):
    """
    The Healing Agent must enforce the human approval gate before modifying
    generated Playwright code.
    """

    def test_approval_denied_skips_repair(self):
        agent = _build_agent(require_human_approval=True)
        test_case = _make_test_case()
        validation = _make_failed_validation(attempts=1)

        result = agent.heal(
            test_case=test_case,
            validation_result=validation,
            approval_granted=False,
        )

        self.assertEqual(result.outcome, "SKIPPED")
        self.assertFalse(result.repair_applied)
        self.assertIn("approval", (result.skipped_reason or "").lower())

    def test_approval_granted_applies_repair(self):
        agent = _build_agent(require_human_approval=True)
        test_case = _make_test_case()
        validation = _make_failed_validation(attempts=1)

        result = agent.heal(
            test_case=test_case,
            validation_result=validation,
            approval_granted=True,
        )

        self.assertTrue(result.repair_applied)
        self.assertEqual(result.outcome, "REPAIRED")
        # The corresponding attempt must be recorded as approved and applied.
        self.assertEqual(len(agent.history), 1)
        attempt = agent.history[0]
        self.assertTrue(attempt.approved)
        self.assertTrue(attempt.applied)

    def test_approval_not_required_still_applies(self):
        agent = _build_agent(require_human_approval=False)
        test_case = _make_test_case()
        validation = _make_failed_validation(attempts=1)

        result = agent.heal(
            test_case=test_case,
            validation_result=validation,
            approval_granted=False,  # Even without approval, repair is applied.
        )

        self.assertTrue(result.repair_applied)
        self.assertEqual(result.outcome, "REPAIRED")

    def test_read_only_steps_do_not_require_approval(self):
        """
        Evidence Collection, RCA, and Recommendation generation are read-only
        and must NOT require human approval.
        """
        agent = _build_agent(require_human_approval=True)
        test_case = _make_test_case()
        validation = _make_failed_validation(attempts=1)

        # These collaborators should be invoked even before any approval gate.
        result = agent.heal(
            test_case=test_case,
            validation_result=validation,
            approval_granted=False,  # denied
        )

        agent.evidence_collector.collect.assert_called_once()
        agent.rca_analyzer.analyze.assert_called_once()
        agent.recommender.recommend.assert_called_once()


class TestHealingAgentCollectsEvidenceAndRCA(unittest.TestCase):
    """
    The Healing Agent must always gather evidence and perform RCA before
    requesting a healing recommendation.
    """

    def test_evidence_collection_runs_first(self):
        agent = _build_agent()
        test_case = _make_test_case()
        validation = _make_failed_validation(attempts=1)

        agent.heal(
            test_case=test_case,
            validation_result=validation,
            approval_granted=True,
        )

        agent.evidence_collector.collect.assert_called_once()
        # Evidence collection must run with the failure context.
        call_kwargs = agent.evidence_collector.collect.call_args
        self.assertIsNotNone(call_kwargs)

    def test_rca_uses_collected_evidence(self):
        agent = _build_agent()
        test_case = _make_test_case()
        validation = _make_failed_validation(attempts=1)

        agent.heal(
            test_case=test_case,
            validation_result=validation,
            approval_granted=True,
        )

        agent.rca_analyzer.analyze.assert_called_once()
        # RCA must have been invoked with the evidence and validation result.
        call_args = agent.rca_analyzer.analyze.call_args
        self.assertIsNotNone(call_args)
        # The recommender must receive the RCA output.
        agent.recommender.recommend.assert_called_once()


class TestHealingAgentOutcomeClassification(unittest.TestCase):
    """
    The Healing Agent must return a clear, structured outcome that the
    orchestrator can route on.
    """

    def test_outcome_is_repaired_when_approved_and_applied(self):
        agent = _build_agent()
        result = agent.heal(
            test_case=_make_test_case(),
            validation_result=_make_failed_validation(attempts=1),
            approval_granted=True,
        )
        self.assertEqual(result.outcome, "REPAIRED")

    def test_outcome_is_skipped_when_approval_denied(self):
        agent = _build_agent(require_human_approval=True)
        result = agent.heal(
            test_case=_make_test_case(),
            validation_result=_make_failed_validation(attempts=1),
            approval_granted=False,
        )
        self.assertEqual(result.outcome, "SKIPPED")

    def test_outcome_is_needs_human_review_when_callback_returns_none(self):
        agent = _build_agent(require_human_approval=True)
        agent.approval_callback = MagicMock(return_value=None)
        result = agent.heal(
            test_case=_make_test_case(),
            validation_result=_make_failed_validation(attempts=1),
            approval_granted=None,
        )
        self.assertEqual(result.outcome, "NEEDS_HUMAN_REVIEW")
        self.assertFalse(result.repair_applied)


class TestHealingAgentReturnsControlToValidation(unittest.TestCase):
    """
    The Healing Agent must always indicate that the Validation Agent is the
    authoritative authority for the final PASS/FAIL verdict.
    """

    def test_next_responsible_is_validation_agent(self):
        agent = _build_agent()
        result = agent.heal(
            test_case=_make_test_case(),
            validation_result=_make_failed_validation(attempts=1),
            approval_granted=True,
        )
        self.assertEqual(result.next_responsible, "validation_agent")

    def test_requires_revalidation_flag_set_on_repaired(self):
        agent = _build_agent()
        result = agent.heal(
            test_case=_make_test_case(),
            validation_result=_make_failed_validation(attempts=1),
            approval_granted=True,
        )
        self.assertTrue(result.requires_revalidation)

    def test_requires_revalidation_flag_set_on_skipped(self):
        agent = _build_agent(require_human_approval=True)
        result = agent.heal(
            test_case=_make_test_case(),
            validation_result=_make_failed_validation(attempts=1),
            approval_granted=False,
        )
        self.assertTrue(result.requires_revalidation)


class TestHealingAttemptRecord(unittest.TestCase):
    """Each healing attempt must be recorded for traceability."""

    def test_attempt_record_contains_required_fields(self):
        agent = _build_agent()
        agent.heal(
            test_case=_make_test_case(),
            validation_result=_make_failed_validation(attempts=1),
            approval_granted=True,
        )

        self.assertEqual(len(agent.history), 1)
        attempt = agent.history[0]
        self.assertIsInstance(attempt, HealingAttempt)
        self.assertEqual(attempt.attempt_number, 1)
        self.assertTrue(attempt.approved)
        self.assertTrue(attempt.applied)
        self.assertIsNotNone(attempt.id)
        self.assertIsNotNone(attempt.timestamp)
        self.assertNotEqual(attempt.summary, "")

    def test_multiple_attempts_are_numbered_sequentially(self):
        agent = _build_agent(max_retries=5)
        for expected_number in range(1, 4):
            agent.heal(
                test_case=_make_test_case(),
                validation_result=_make_failed_validation(attempts=expected_number - 1),
                approval_granted=True,
            )

        self.assertEqual(len(agent.history), 3)
        self.assertEqual(
            [a.attempt_number for a in agent.history],
            [1, 2, 3],
        )


class TestHealingAgentSafetyProperties(unittest.TestCase):
    """
    Safety properties the Healing Agent must uphold.
    """

    def test_does_not_touch_source_repository(self):
        """
        The original Selenium repository must remain read-only. The Healing
        Agent must never write to a path under the source repository.
        """
        agent = _build_agent()
        test_case = _make_test_case(
            file_path="selenium/src/test/java/LoginTest.java",  # source-side path
        )
        result = agent.heal(
            test_case=test_case,
            validation_result=_make_failed_validation(attempts=1),
            approval_granted=True,
        )

        # When the migrated file is on the source side, the agent must refuse
        # to apply a repair and must not declare success.
        self.assertFalse(result.repair_applied)
        self.assertNotEqual(result.validation_status, ValidationStatus.PASS)

    def test_uses_only_output_repository_for_writes(self):
        """
        All writes must target the configured output repository. We verify this
        by ensuring that any write performed by the agent targets the migrated
        file path (which must live under the output repository).
        """
        agent = _build_agent()
        test_case = _make_test_case(
            file_path="output/tests/login.spec.ts",
        )
        result = agent.heal(
            test_case=test_case,
            validation_result=_make_failed_validation(attempts=1),
            approval_granted=True,
        )

        self.assertTrue(result.repair_applied)
        self.assertTrue(result.target_file.startswith("output/"))


if __name__ == "__main__":
    unittest.main()