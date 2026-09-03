"""
Root Cause Analysis (RCA) Analyzer for the Selenium-to-Playwright Migration Accelerator.

Responsibilities:
- Analyze validation failures and evidence collected during test execution.
- Determine probable root causes (e.g., selector drift, timing issues, framework gaps).
- Produce structured diagnostic reports that downstream Healing Agents can act upon.

Design notes:
- Read-only with respect to the source Selenium repository.
- All recommendations are advisory; the Healing Agent must obtain human approval
  before applying any modification to generated Playwright code.
- Does NOT set final PASS/FAIL status. Only the Validation Agent is authoritative.
"""

from __future__ import annotations

import re
import time
import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from evidence_collector import EvidenceCollector, EvidenceItem
from migration_state import ValidationResult, TestCase


# ---------------------------------------------------------------------------
# Enumerations and Pydantic models
# ---------------------------------------------------------------------------


class RCACategory(str, Enum):
    """High-level categories used to classify a failure's root cause."""

    SELECTOR_DRIFT = "SELECTOR_DRIFT"
    TIMING = "TIMING"
    NAVIGATION = "NAVIGATION"
    ASSERTION = "ASSERTION"
    FRAMEWORK_GAP = "FRAMEWORK_GAP"
    DATA = "DATA"
    ENVIRONMENT = "ENVIRONMENT"
    UNKNOWN = "UNKNOWN"


class RCAConfidence(str, Enum):
    """Confidence level for a root-cause hypothesis."""

    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class RCARecommendation(BaseModel):
    """A single, actionable recommendation produced by the analyzer."""

    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    category: RCACategory
    summary: str
    rationale: str
    suggested_locator: Optional[str] = None
    suggested_strategy: Optional[str] = None
    requires_human_approval: bool = True
    risk_level: str = "MEDIUM"  # LOW, MEDIUM, HIGH


class RCAReport(BaseModel):
    """Structured output of a root-cause analysis pass."""

    test_id: str
    summary: str
    categories: List[RCACategory] = Field(default_factory=list)
    confidence: RCAConfidence = RCAConfidence.MEDIUM
    recommendations: List[RCARecommendation] = Field(default_factory=list)
    supporting_evidence_ids: List[str] = Field(default_factory=list)
    analyzed_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )

    def to_dict(self) -> Dict[str, Any]:
        return self.model_dump()


# ---------------------------------------------------------------------------
# Heuristics
# ---------------------------------------------------------------------------


_SELECTOR_FAILURE_TOKENS = (
    "no such element",
    "elementnotfound",
    "locator not found",
    "timeout exceeded while waiting for",
    "unable to locate",
    "failed to find element",
)

_TIMING_FAILURE_TOKENS = (
    "timeout",
    "timed out",
    "waitfor",
    "race condition",
    "element is not visible",
    "element is not interactable",
    "stale element reference",
    "element handle is detached",
)

_NAVIGATION_FAILURE_TOKENS = (
    "navigation failed",
    "net::err_",
    "page.goto",
    "expected url",
    "url did not match",
)

_ASSERTION_FAILURE_TOKENS = (
    "expect ",
    "assertion",
    "expected",
    "to have text",
    "to be visible",
    "to equal",
)

_FRAMEWORK_GAP_TOKENS = (
    "playwright does not support",
    "not implemented in playwright",
    "missing method",
    "attributeerror",
    "no api for",
)

_DATA_FAILURE_TOKENS = (
    "no such row",
    "sql",
    "database",
    "fixture",
    "test data",
    "json decode",
)

_ENVIRONMENT_TOKENS = (
    "enoent",
    "permission denied",
    "econnrefused",
    "econnreset",
    "browser not installed",
    "playwright install",
    "missing dependency",
)


_SELECTOR_LOCATOR_PATTERN = re.compile(
    r"(?P<kind>css|xpath|id|test[-_ ]?id|data[-_]?(?:test|cqa))"
    r"\s*[:=]\s*['\"](?P<value>[^'\"]+)['\"]",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Analyzer implementation
# ---------------------------------------------------------------------------


class RCAAnalyzer:
    """Perform root-cause analysis on a failed validation result.

    The analyzer consumes:
    - A :class:`TestCase` (the migrated test under inspection).
    - A :class:`ValidationResult` (typically with overall_status == "FAIL").
    - An :class:`EvidenceCollector` (logs, screenshots, traces, etc.).

    It produces a :class:`RCAReport` that the Healing Agent can act upon.
    """

    def __init__(self, evidence_collector: Optional[EvidenceCollector] = None) -> None:
        self.evidence_collector = evidence_collector or EvidenceCollector()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def analyze(
        self,
        test_case: TestCase,
        validation_result: ValidationResult,
    ) -> RCAReport:
        """Run root-cause analysis for a single failing validation result."""

        if validation_result.overall_status != "FAIL":
            return RCAReport(
                test_id=test_case.id,
                summary=(
                    "No analysis required: validation did not fail "
                    f"(status={validation_result.overall_status})."
                ),
                confidence=RCAConfidence.HIGH,
                categories=[],
                recommendations=[],
                supporting_evidence_ids=[
                    e.id for e in validation_result.evidence
                ],
            )

        evidence_items: List[EvidenceItem] = list(validation_result.evidence)
        log_text = self._collect_log_text(evidence_items)
        failed_step_names = [
            step.name for step in validation_result.steps if step.status == "FAILED"
        ]

        categories = self._classify(log_text, failed_step_names)
        confidence = self._estimate_confidence(categories, log_text)
        supporting_ids = [e.id for e in evidence_items]

        recommendations: List[RCARecommendation] = []
        if RCACategory.SELECTOR_DRIFT in categories:
            recommendations.extend(self._recommend_locator_fixes(log_text))
        if RCACategory.TIMING in categories:
            recommendations.append(
                RCARecommendation(
                    category=RCACategory.TIMING,
                    summary="Introduce explicit waits and stabilise sync points.",
                    rationale=(
                        "Failure logs indicate a timing/synchronisation issue. "
                        "Replace fixed sleeps with Playwright's auto-waiting "
                        "expect/auto-wait locators."
                    ),
                    suggested_strategy=(
                        "Use page.locator(...).waitFor({state:'visible'}) and "
                        "Playwright web-first assertions."
                    ),
                    risk_level="LOW",
                )
            )
        if RCACategory.NAVIGATION in categories:
            recommendations.append(
                RCARecommendation(
                    category=RCACategory.NAVIGATION,
                    summary="Tighten navigation expectations and route handling.",
                    rationale=(
                        "Logs suggest the page did not reach the expected URL or "
                        "encountered a network error."
                    ),
                    suggested_strategy=(
                        "Use page.waitForURL(...) and assert network idle before "
                        "continuing."
                    ),
                    risk_level="MEDIUM",
                )
            )
        if RCACategory.ASSERTION in categories:
            recommendations.append(
                RCARecommendation(
                    category=RCACategory.ASSERTION,
                    summary="Revisit assertions to align with Playwright web-first "
                    "expect semantics.",
                    rationale=(
                        "Assertion mismatches typically indicate that the migrated "
                        "test asserted against stale or differently-rendered data."
                    ),
                    suggested_strategy=(
                        "Use expect(locator).toHaveText/toBeVisible and revalidate "
                        "against live DOM via Playwright MCP."
                    ),
                    risk_level="LOW",
                )
            )
        if RCACategory.FRAMEWORK_GAP in categories:
            recommendations.append(
                RCARecommendation(
                    category=RCACategory.FRAMEWORK_GAP,
                    summary="Add a Playwright shim for unsupported Selenium APIs.",
                    rationale=(
                        "The original Selenium API used has no direct Playwright "
                        "equivalent; a helper shim or behavioural approximation "
                        "is required."
                    ),
                    suggested_strategy=(
                        "Encapsulate the missing behaviour in a util module and "
                        "cover it with a dedicated unit test."
                    ),
                    risk_level="HIGH",
                )
            )
        if RCACategory.DATA in categories:
            recommendations.append(
                RCARecommendation(
                    category=RCACategory.DATA,
                    summary="Stabilise test data and fixtures.",
                    rationale=(
                        "Failures correlate with data/fixture issues rather than "
                        "interaction logic."
                    ),
                    suggested_strategy=(
                        "Seed deterministic fixtures and isolate data per test."
                    ),
                    risk_level="MEDIUM",
                )
            )
        if RCACategory.ENVIRONMENT in categories:
            recommendations.append(
                RCARecommendation(
                    category=RCACategory.ENVIRONMENT,
                    summary="Verify and repair the test execution environment.",
                    rationale=(
                        "Environment-level errors prevent the test from executing "
                        "reliably."
                    ),
                    suggested_strategy=(
                        "Re-run 'playwright install', confirm browser binaries, "
                        "and validate network reachability."
                    ),
                    risk_level="MEDIUM",
                )
            )
        if not recommendations:
            recommendations.append(
                RCARecommendation(
                    category=RCACategory.UNKNOWN,
                    summary="Re-run with verbose tracing and capture additional "
                    "evidence.",
                    rationale=(
                        "Insufficient signal in current evidence to propose a "
                        "targeted fix."
                    ),
                    suggested_strategy=(
                        "Enable Playwright trace viewer and rerun the test to "
                        "collect DOM snapshots and network logs."
                    ),
                    risk_level="LOW",
                )
            )

        summary = self._build_summary(categories, failed_step_names)
        return RCAReport(
            test_id=test_case.id,
            summary=summary,
            categories=categories,
            confidence=confidence,
            recommendations=recommendations,
            supporting_evidence_ids=supporting_ids,
        )

    # ------------------------------------------------------------------
    # Heuristics helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _collect_log_text(evidence_items: List[EvidenceItem]) -> str:
        chunks: List[str] = []
        for item in evidence_items:
            if item.type.upper() in {"LOG", "EXECUTION", "STDOUT", "STDERR"}:
                chunks.append(item.content or "")
            if item.metadata:
                joined_meta = " ".join(
                    f"{k}={v}" for k, v in item.metadata.items()
                )
                chunks.append(joined_meta)
        return "\n".join(chunks).lower()

    def _classify(
        self, log_text: str, failed_step_names: List[str]
    ) -> List[RCACategory]:
        categories: List[RCACategory] = []
        step_blob = " ".join(failed_step_names).lower()

        def _matches(tokens: tuple) -> bool:
            return any(token in log_text or token in step_blob for token in tokens)

        if _matches(_SELECTOR_FAILURE_TOKENS):
            categories.append(RCACategory.SELECTOR_DRIFT)
        if _matches(_TIMING_FAILURE_TOKENS):
            categories.append(RCACategory.TIMING)
        if _matches(_NAVIGATION_FAILURE_TOKENS):
            categories.append(RCACategory.NAVIGATION)
        if _matches(_ASSERTION_FAILURE_TOKENS):
            categories.append(RCACategory.ASSERTION)
        if _matches(_FRAMEWORK_GAP_TOKENS):
            categories.append(RCACategory.FRAMEWORK_GAP)
        if _matches(_DATA_FAILURE_TOKENS):
            categories.append(RCACategory.DATA)
        if _matches(_ENVIRONMENT_TOKENS):
            categories.append(RCACategory.ENVIRONMENT)

        if not categories:
            categories.append(RCACategory.UNKNOWN)
        return categories

    @staticmethod
    def _estimate_confidence(
        categories: List[RCACategory], log_text: str
    ) -> RCAConfidence:
        if not categories or categories == [RCACategory.UNKNOWN]:
            return RCAConfidence.LOW
        if len(categories) == 1 and log_text:
            return RCAConfidence.HIGH
        if len(categories) <= 2:
            return RCAConfidence.MEDIUM
        return RCAConfidence.LOW

    @staticmethod
    def _recommend_locator_fixes(log_text: str) -> List[RCARecommendation]:
        """Suggest specific locator replacements when selector drift is suspected."""
        recommendations: List[RCARecommendation] = []
        seen: set = set()
        for match in _SELECTOR_LOCATOR_PATTERN.finditer(log_text):
            kind = match.group("kind").lower()
            value = match.group("value")
            key = (kind, value)
            if key in seen:
                continue
            seen.add(key)
            suggested = f"[data-testid='{value}']" if kind in {"id", "test-id", "testid"} else value
            recommendations.append(
                RCARecommendation(
                    category=RCACategory.SELECTOR_DRIFT,
                    summary=f"Replace brittle {kind} selector with a stable alternative.",
                    rationale=(
                        f"Detected use of a {kind!r} selector that may have drifted "
                        "or be non-resilient to UI changes."
                    ),
                    suggested_locator=suggested,
                    suggested_strategy=(
                        "Validate the replacement via Playwright MCP before "
                        "committing the change."
                    ),
                    risk_level="MEDIUM",
                )
            )
        if not recommendations:
            recommendations.append(
                RCARecommendation(
                    category=RCACategory.SELECTOR_DRIFT,
                    summary="Audit all locators and validate with Playwright MCP.",
                    rationale=(
                        "Failure pattern indicates selector drift; perform a full "
                        "locator audit."
                    ),
                    suggested_strategy=(
                        "Re-resolve each locator against the live DOM and prefer "
                        "data-testid / role-based selectors."
                    ),
                    risk_level="MEDIUM",
                )
            )
        return recommendations

    @staticmethod
    def _build_summary(
        categories: List[RCACategory], failed_step_names: List[str]
    ) -> str:
        cat_str = ", ".join(c.value for c in categories) or "UNKNOWN"
        if failed_step_names:
            return (
                f"Failure likely due to: {cat_str}. "
                f"Failed steps: {', '.join(failed_step_names)}."
            )
        return f"Failure likely due to: {cat_str}."


# ---------------------------------------------------------------------------
# Convenience wrapper
# ---------------------------------------------------------------------------


def run_rca(
    test_case: TestCase,
    validation_result: ValidationResult,
    evidence_collector: Optional[EvidenceCollector] = None,
) -> RCAReport:
    """Functional entry point mirroring ``RCAAnalyzer.analyze``."""
    analyzer = RCAAnalyzer(evidence_collector=evidence_collector)
    return analyzer.analyze(test_case, validation_result)


__all__ = [
    "RCACategory",
    "RCAConfidence",
    "RCARecommendation",
    "RCAReport",
    "RCAAnalyzer",
    "run_rca",
]