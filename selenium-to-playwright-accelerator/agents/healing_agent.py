"""
Healing Agent for the Selenium-to-Playwright Migration Accelerator.

Responsibilities:
- Receive failure context from the Validation Agent.
- Coordinate Evidence Collection and RCA Analysis.
- Request a Healing Recommendation.
- Respect the configured maximum healing retry count.
- Enforce the human approval gate before modifying generated Playwright code.
- Apply an approved repair or skip when approval is withheld.
- ALWAYS return control to the Validation Agent for the authoritative PASS/FAIL.
  The Healing Agent must NEVER declare success itself.

Read-only operations (evidence collection, RCA, recommendation generation)
do NOT require human approval.
"""

from __future__ import annotations

import logging
import os
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from pydantic import BaseModel, Field

from migration_state import (
    Evidence,
    TestCase,
    ValidationResult,
)
from healing_recommender import HealingRecommender, HealingRecommendation
from evidence_collector import EvidenceCollector
from rca_analyzer import RCAAnalyzer, RCAResult

logger = logging.getLogger(__name__)


class HealingAttempt(BaseModel):
    """Record of a single healing attempt for traceability."""
    id: str = Field(..., description="Unique identifier for this healing attempt")
    attempt_number: int = Field(..., description="1-based attempt number")
    timestamp: str = Field(..., description="ISO-8601 timestamp")
    approved: bool = Field(..., description="Whether human approval was granted")
    applied: bool = Field(..., description="Whether the recommendation was applied")
    skipped_reason: Optional[str] = Field(
        None, description="Reason skipped (e.g., approval denied, retry limit)"
    )
    summary: str = Field(..., description="Short summary of what was done")


class HealingResult(BaseModel):
    """Outcome returned by the Healing Agent to the orchestrator.

    CRITICAL: The Healing Agent must NOT set a final PASS verdict. Only the
    Validation Agent may mark a test as passed after revalidation.
    """
    test_id: str
    attempts: List[HealingAttempt] = Field(default_factory=list)
    current_code: Optional[str] = Field(
        None, description="Current generated Playwright code (may be repaired)"
    )
    recommendation: Optional[HealingRecommendation] = Field(
        None, description="Latest recommendation produced"
    )
    rca: Optional[RCAResult] = Field(None, description="Latest RCA produced")
    evidence: List[Evidence] = Field(default_factory=list)
    exhausted_retries: bool = Field(
        False, description="True if max healing retries reached"
    )
    requires_revalidation: bool = Field(
        True,
        description=(
            "Always True when a repair was applied. Control MUST return to "
            "the Validation Agent for authoritative PASS/FAIL."
        ),
    )
    notes: Optional[str] = Field(
        None, description="Free-form notes for the orchestrator/validator"
    )


# A simple approval callback signature:
#   Approver = Callable[[HealingRecommendation, int], bool]
# Returning True grants approval for the proposed repair.
Approver = Callable[[HealingRecommendation, int], bool]


class HealingAgent:
    """Coordinates evidence collection, RCA, recommendation, and controlled repair."""

    DEFAULT_MAX_RETRIES = 3

    def __init__(
        self,
        evidence_collector: EvidenceCollector,
        rca_analyzer: RCAAnalyzer,
        recommender: HealingRecommender,
        max_retries: Optional[int] = None,
        approver: Optional[Approver] = None,
        code_writer: Optional[Callable[[str, str], None]] = None,
        require_human_approval: Optional[bool] = None,
    ) -> None:
        self.evidence_collector = evidence_collector
        self.rca_analyzer = rca_analyzer
        self.recommender = recommender

        configured_max = max_retries
        if configured_max is None:
            try:
                configured_max = int(os.getenv("HEALING_MAX_RETRIES", str(self.DEFAULT_MAX_RETRIES)))
            except (TypeError, ValueError):
                configured_max = self.DEFAULT_MAX_RETRIES
        self.max_retries = max(0, configured_max)

        if require_human_approval is None:
            gate_env = os.getenv("HEALING_REQUIRE_HUMAN_APPROVAL", "true").strip().lower()
            self.require_human_approval = gate_env not in {"0", "no", "false", "off"}
        else:
            self.require_human_approval = bool(require_human_approval)

        self.approver = approver
        # code_writer: Callable(target_file_path, new_contents) -> None
        # Provided by the orchestrator so healing remains decoupled from FS layout.
        self.code_writer = code_writer

        logger.info(
            "HealingAgent initialized: max_retries=%s, require_human_approval=%s",
            self.max_retries,
            self.require_human_approval,
        )

    # ------------------------------------------------------------------ public

    def handle_failure(
        self,
        test_case: TestCase,
        validation_result: ValidationResult,
        current_generated_code: str,
        target_file_path: Optional[str] = None,
        prior_attempts: Optional[List[HealingAttempt]] = None,
    ) -> HealingResult:
        """Entry point invoked by the orchestrator after a failed validation.

        The agent will never declare PASS. It returns a HealingResult and the
        orchestrator must route the result back to the Validation Agent.
        """
        prior_attempts = prior_attempts or []
        attempt_number = len(prior_attempts) + 1

        logger.info(
            "Healing invoked for test_id=%s attempt=%s/%s",
            test_case.id,
            attempt_number,
            self.max_retries,
        )

        result = HealingResult(
            test_id=test_case.id,
            current_code=current_generated_code,
            attempts=list(prior_attempts),
        )

        # 1. Read-only: collect evidence. No approval needed.
        try:
            evidence = self.evidence_collector.collect(
                test_case=test_case,
                validation_result=validation_result,
            )
        except Exception as exc:  # pragma: no cover - defensive
            logger.exception("Evidence collection failed for %s", test_case.id)
            evidence = [
                Evidence(
                    id=str(uuid.uuid4()),
                    type="ERROR",
                    description=f"Evidence collection error: {exc}",
                    timestamp=datetime.now(timezone.utc).isoformat(),
                )
            ]
        result.evidence = evidence

        # 2. Read-only: RCA. No approval needed.
        try:
            rca = self.rca_analyzer.analyze(
                test_case=test_case,
                validation_result=validation_result,
                evidence=evidence,
            )
        except Exception as exc:  # pragma: no cover
            logger.exception("RCA failed for %s", test_case.id)
            rca = None
            result.notes = f"RCA analyzer error: {exc}"
        result.rca = rca

        # 3. Read-only: generate recommendation. No approval needed.
        try:
            recommendation = self.recommender.recommend(
                test_case=test_case,
                current_code=current_generated_code,
                rca=rca,
                evidence=evidence,
            )
        except Exception as exc:  # pragma: no cover
            logger.exception("Healing recommendation failed for %s", test_case.id)
            recommendation = None
            result.notes = (result.notes or "") + f"; recommender error: {exc}"
        result.recommendation = recommendation

        # 4. Enforce retry cap.
        if attempt_number > self.max_retries:
            logger.warning(
                "Healing retry limit reached for %s (attempts=%s, max=%s)",
                test_case.id,
                attempt_number,
                self.max_retries,
            )
            result.exhausted_retries = True
            result.requires_revalidation = False
            result.attempts.append(
                HealingAttempt(
                    id=str(uuid.uuid4()),
                    attempt_number=attempt_number,
                    timestamp=datetime.now(timezone.utc).isoformat(),
                    approved=False,
                    applied=False,
                    skipped_reason="Retry limit exceeded",
                    summary="Healing skipped because retry limit reached.",
                )
            )
            return result

        if recommendation is None:
            result.attempts.append(
                HealingAttempt(
                    id=str(uuid.uuid4()),
                    attempt_number=attempt_number,
                    timestamp=datetime.now(timezone.utc).isoformat(),
                    approved=False,
                    applied=False,
                    skipped_reason="No recommendation produced",
                    summary="No repair recommendation was produced.",
                )
            )
            result.requires_revalidation = False
            return result

        # 5. Human approval gate (only for write actions).
        approved = True
        if self.require_human_approval:
            approved = self._request_approval(recommendation, attempt_number)

        if not approved:
            logger.info(
                "Human approval withheld for repair of %s (attempt=%s)",
                test_case.id,
                attempt_number,
            )
            result.attempts.append(
                HealingAttempt(
                    id=str(uuid.uuid4()),
                    attempt_number=attempt_number,
                    timestamp=datetime.now(timezone.utc).isoformat(),
                    approved=False,
                    applied=False,
                    skipped_reason="Human approval denied",
                    summary="Repair proposed but not approved by human.",
                )
            )
            # Read-only recommendations remain visible via result.recommendation,
            # but no code was changed, so no revalidation is forced.
            result.requires_revalidation = False
            return result

        # 6. Apply approved repair.
        applied = False
        if target_file_path and self.code_writer is not None:
            try:
                self.code_writer(target_file_path, recommendation.proposed_code)
                applied = True
                result.current_code = recommendation.proposed_code
                logger.info(
                    "Applied healing repair to %s for test %s",
                    target_file_path,
                    test_case.id,
                )
            except Exception as exc:  # pragma: no cover
                logger.exception(
                    "Failed to write repaired code for %s", test_case.id
                )
                result.notes = (result.notes or "") + f"; write error: {exc}"
        else:
            # No file path or writer supplied: we still record the recommendation
            # so downstream stages (or humans) can apply it manually.
            result.notes = (
                (result.notes or "")
                + "; approved but no code_writer/target_file_path supplied "
                  "- repair not applied automatically."
            )

        result.attempts.append(
            HealingAttempt(
                id=str(uuid.uuid4()),
                attempt_number=attempt_number,
                timestamp=datetime.now(timezone.utc).isoformat(),
                approved=True,
                applied=applied,
                skipped_reason=None if applied else "Writer unavailable",
                summary=(
                    "Repair applied; awaiting Validation Agent revalidation."
                    if applied
                    else "Repair approved but not applied."
                ),
            )
        )

        # CRITICAL: we never set final PASS here. The orchestrator must hand
        # control back to the Validation Agent.
        result.requires_revalidation = applied
        return result

    # ----------------------------------------------------------------- helpers

    def _request_approval(
        self, recommendation: HealingRecommendation, attempt_number: int
    ) -> bool:
        """Resolve human approval for a write action.

        Resolution priority:
        1) Programmatic approver callback (if provided).
        2) Environment-driven auto-deny flag (HEALING_AUTO_DENY=true).
        3) Conservative default: deny (so non-interactive runs do not silently
           mutate generated code).
        """
        if self.approver is not None:
            try:
                decision = bool(
                    self.approver(recommendation, attempt_number)
                )
                return decision
            except Exception:  # pragma: no cover
                logger.exception("Approver callback raised; defaulting to deny")

        auto_deny = os.getenv("HEALING_AUTO_DENY", "false").strip().lower()
        if auto_deny in {"1", "true", "yes"}:
            return False

        # Conservative default: require explicit approval.
        return False


__all__ = ["HealingAgent", "HealingAttempt", "HealingResult", "Approver"]