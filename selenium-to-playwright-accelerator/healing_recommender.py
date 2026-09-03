"""
Healing Recommender Module

Generates healing recommendations based on RCA analysis and evidence.
Healing never declares success - only proposes/approves fixes, returning control
to Validation Agent for authoritative PASS/FAIL determination.
"""

from typing import List, Optional, Dict, Any, Tuple
from pydantic import BaseModel, Field
from datetime import datetime
from enum import Enum
import json
import re

from .migration_state import (
    Evidence,
    ValidationResult,
    TestCase,
    ValidationStep,
    Classification,
)


class HealingActionType(str, Enum):
    LOCATOR_REPAIR = "LOCATOR_REPAIR"
    CODE_MODIFICATION = "CODE_MODIFICATION"
    TIMEOUT_ADJUSTMENT = "TIMEOUT_ADJUSTMENT"
    ASSERTION_FIX = "ASSERTION_FIX"
    WAIT_STRATEGY = "WAIT_STRATEGY"
    SELECTOR_UPGRADE = "SELECTOR_UPGRADE"
    FRAMEWORK_CONFIG = "FRAMEWORK_CONFIG"
    DEPENDENCY_FIX = "DEPENDENCY_FIX"
    SKIP_TEST = "SKIP_TEST"


class HealingSeverity(str, Enum):
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"
    INFO = "INFO"


class HealingAction(BaseModel):
    action_type: HealingActionType = Field(..., description="Type of healing action")
    target_locator: Optional[str] = Field(None, description="Affected locator if applicable")
    original_code: Optional[str] = Field(None, description="Original code snippet")
    recommended_fix: str = Field(..., description="Detailed fix recommendation")
    confidence_score: float = Field(..., ge=0.0, le=1.0, description="Confidence in fix")
    reasoning: str = Field(..., description="Explanation for the recommendation")
    example_patch: Optional[str] = Field(None, description="Code patch example")
    rollback_plan: Optional[str] = Field(None, description="How to revert if needed")
    requires_human_approval: bool = Field(True, description="Approval gate flag")
    auto_applicable: bool = Field(False, description="Can be applied automatically")


class HealingRecommendation(BaseModel):
    recommendation_id: str = Field(..., description="Unique recommendation identifier")
    priority: HealingSeverity = Field(..., description="Severity level")
    actions: List[HealingAction] = Field(default_factory=list)
    estimated_impact: str = Field(..., description="Expected outcome description")
    risk_assessment: str = Field(..., description="Potential risks of applying fix")
    prerequisites: List[str] = Field(default_factory=list, description="Required preconditions")


class HealingRecommendationResult(BaseModel):
    test_id: str = Field(..., description="Identifier of the test case")
    healing_recommended: bool = Field(..., description="Whether healing can resolve the issue")
    recommendations: List[HealingRecommendation] = Field(default_factory=list)
    retry_count: int = Field(0, description="Current healing attempt number")
    max_retries_reached: bool = Field(False, description="Flag if max retries exceeded")
    human_approval_required: bool = Field(False, description="Gate for human review")
    pending_actions: List[HealingAction] = Field(default_factory=list, description="Actions awaiting approval")
    applied_actions: List[HealingAction] = Field(default_factory=list, description="Actions already applied")
    confidence_estimate: float = Field(0.0, ge=0.0, le=1.0, description="Overall healing confidence")
    timestamp: str = Field(default_factory=lambda: datetime.utcnow().isoformat())


class RCAAnalysisResult(BaseModel):
    root_cause: str = Field(..., description="Identified root cause")
    failure_category: str = Field(..., description="Category of failure")
    affected_components: List[str] = Field(default_factory=list)
    severity: HealingSeverity = Field(HealingSeverity.MEDIUM)
    failed_step: str = Field(..., description="Step that failed")
    error_pattern: Optional[str] = Field(None, description="Pattern in error message")


class HealingRecommender:
    """
    Generates healing recommendations based on RCA and evidence analysis.
    Implements approval gates and never self-declares success.
    """

    def __init__(
        self,
        max_healing_retries: int = 3,
        auto_apply_low_risk: bool = False,
        require_approval_for_code_changes: bool = True,
    ):
        self.max_healing_retries = max_healing_retries
        self.auto_apply_low_risk = auto_apply_low_risk
        self.require_approval_for_code_changes = require_approval_for_code_changes
        self._retry_counts: Dict[str, int] = {}

    def analyze_and_recommend(
        self,
        rca_result: RCAAnalysisResult,
        evidence: List[Evidence],
        test_case: TestCase,
        validation_result: ValidationResult,
        current_retry_count: int = 0,
    ) -> HealingRecommendationResult:
        """
        Main entry point for generating healing recommendations.
        
        Args:
            rca_result: Root cause analysis result
            evidence: Collected evidence items
            test_case: Test case being healed
            validation_result: Current validation state
            current_retry_count: Number of healing attempts already made
            
        Returns:
            HealingRecommendationResult with proposed fixes
        """
        test_id = test_case.id
        
        if current_retry_count >= self.max_healing_retries:
            return HealingRecommendationResult(
                test_id=test_id,
                healing_recommended=False,
                recommendations=[],
                retry_count=current_retry_count,
                max_retries_reached=True,
                human_approval_required=True,
                confidence_estimate=0.0,
            )

        recommendations: List[HealingRecommendation] = []
        confidence_scores: List[float] = []

        recommendations.extend(self._analyze_locator_failures(rca_result, evidence, test_case))
        recommendations.extend(self._analyze_timeout_issues(rca_result, evidence, test_case))
        recommendations.extend(self._analyze_assertion_failures(rca_result, evidence, test_case))
        recommendations.extend(self._analyze_wait_strategy_issues(rca_result, evidence, test_case))
        recommendations.extend(self._analyze_framework_issues(rca_result, evidence, test_case))

        for rec in recommendations:
            for action in rec.actions:
                if action.confidence_score >= 0.8:
                    action.auto_applicable = self._is_auto_applicable(action)
                action.requires_human_approval = (
                    self.require_approval_for_code_changes
                    and (action.action_type in [
                        HealingActionType.CODE_MODIFICATION,
                        HealingActionType.LOCATOR_REPAIR,
                        HealingActionType.SKIP_TEST,
                    ])
                )
                confidence_scores.append(action.confidence_score)

        pending = [a for rec in recommendations for a in rec.actions if a.requires_human_approval]
        overall_confidence = sum(confidence_scores) / len(confidence_scores) if confidence_scores else 0.0

        return HealingRecommendationResult(
            test_id=test_id,
            healing_recommended=len(recommendations) > 0,
            recommendations=recommendations,
            retry_count=current_retry_count,
            max_retries_reached=False,
            human_approval_required=any(a.requires_human_approval for rec in recommendations for a in rec.actions),
            pending_actions=pending,
            confidence_estimate=overall_confidence,
        )

    def _analyze_locator_failures(
        self,
        rca: RCAAnalysisResult,
        evidence: List[Evidence],
        test_case: TestCase,
    ) -> List[HealingRecommendation]:
        """Analyze locator-related failures and generate recommendations."""
        recommendations: List[HealingRecommendation] = []
        
        if "locator" not in rca.root_cause.lower() and "selector" not in rca.root_cause.lower():
            return recommendations

        evidence_errors = [e for e in evidence if e.type in ("ERROR", "LOG", "EXECUTION")]
        
        locator_patterns = [
            (r"locator\s*\(\s*['\"]([^'\"]+)['\"]", "css"),
            (r"By\.\w+\s*,\s*['\"]([^'\"]+)['\"]", "selenium"),
            (r"xpath\s*\(\s*['\"]([^'\"]+)['\"]", "xpath"),
            (r"\$\(\s*['\"]([^'\"]+)['\"]", "jquery"),
        ]

        found_locators = []
        for pattern, loc_type in locator_patterns:
            matches = re.findall(pattern, test_case.selenium_code, re.IGNORECASE)
            found_locators.extend([(m, loc_type) for m in matches])

        for locator, loc_type in found_locators:
            priority = HealingSeverity.HIGH if "id" not in locator.lower() else HealingSeverity.MEDIUM
            
            actions = self._generate_locator_upgrade_actions(locator, loc_type, evidence_errors)
            
            recommendations.append(HealingRecommendation(
                recommendation_id=f"locator-fix-{hash(locator) % 10000}",
                priority=priority,
                actions=actions,
                estimated_impact=f"Replace {loc_type} locator with robust Playwright selector",
                risk_assessment="Low risk - pure locator transformation",
                prerequisites=["Playwright MCP inspection available", "Element still exists in DOM"],
            ))

        return recommendations

    def _analyze_timeout_issues(
        self,
        rca: RCAAnalysisResult,
        evidence: List[Evidence],
        test_case: TestCase,
    ) -> List[HealingRecommendation]:
        """Analyze timeout-related failures."""
        recommendations: List[HealingRecommendation] = []
        
        timeout_indicators = ["timeout", "timed out", "stale element", "waiting"]
        if not any(ind in rca.root_cause.lower() for ind in timeout_indicators):
            return recommendations

        actions = [
            HealingAction(
                action_type=HealingActionType.TIMEOUT_ADJUSTMENT,
                recommended_fix="Increase timeout values or use Playwright's built-in waiting strategies",
                confidence_score=0.75,
                reasoning="Timeout failures often indicate element loading race conditions",
                requires_human_approval=False,
                auto_applicable=True,
            ),
            HealingAction(
                action_type=HealingActionType.WAIT_STRATEGY,
                recommended_fix="Replace explicit waits with Playwright's auto-waiting and networkidle",
                confidence_score=0.85,
                reasoning="Playwright handles waits automatically; explicit sleeps indicate migration gap",
                example_patch="# Remove: time.sleep(n)\n# Use: await page.waitForLoadState('networkidle')",
                requires_human_approval=False,
                auto_applicable=True,
            ),
        ]

        recommendations.append(HealingRecommendation(
            recommendation_id=f"timeout-fix-{datetime.utcnow().timestamp() % 10000}",
            priority=HealingSeverity.MEDIUM,
            actions=actions,
            estimated_impact="Improved test stability and reliability",
            risk_assessment="Very low risk - timing adjustments only",
            prerequisites=[],
        ))

        return recommendations

    def _analyze_assertion_failures(
        self,
        rca: RCAAnalysisResult,
        evidence: List[Evidence],
        test_case: TestCase,
    ) -> List[HealingRecommendation]:
        """Analyze assertion-related failures."""
        recommendations: List[HealingRecommendation] = []
        
        if "assert" not in rca.root_cause.lower() and "expect" not in rca.root_cause.lower():
            return recommendations

        actions = [
            HealingAction(
                action_type=HealingActionType.ASSERTION_FIX,
                recommended_fix="Migrate JUnit/TestNG assertions to Playwright's expect() API",
                confidence_score=0.90,
                reasoning="Direct API mapping exists between assertion frameworks",
                example_patch="assertEquals(actual, expected) → expect(actual).toBe(expected)",
                requires_human_approval=True,
                auto_applicable=False,
            ),
        ]

        recommendations.append(HealingRecommendation(
            recommendation_id=f"assertion-fix-{datetime.utcnow().timestamp() % 10000}",
            priority=HealingSeverity.HIGH,
            actions=actions,
            estimated_impact="Correct assertion semantics in Playwright",
            risk_assessment="Medium risk - semantic differences between frameworks",
            prerequisites=["Understand expected vs actual parameter order"],
        ))

        return recommendations

    def _analyze_wait_strategy_issues(
        self,
        rca: RCAAnalysisResult,
        evidence: List[Evidence],
        test_case: TestCase,
    ) -> List[HealingRecommendation]:
        """Analyze and recommend wait strategy improvements."""
        recommendations: List[HealingRecommendation] = []
        
        if test_case.classification != Classification.MIGRATE:
            return recommendations

        actions = [
            HealingAction(
                action_type=HealingActionType.WAIT_STRATEGY,
                target_locator=None,
                recommended_fix="Replace WebDriverWait with Playwright's auto-waiting and explicit conditions",
                confidence_score=0.88,
                reasoning="Playwright automatically waits for elements; custom waits often unnecessary",
                example_patch="WebDriverWait(driver, 10).until(...) → await expect(page.locator(...)).toBeVisible()",
                requires_human_approval=False,
                auto_applicable=True,
            ),
        ]

        recommendations.append(HealingRecommendation(
            recommendation_id=f"wait-strategy-{datetime.utcnow().timestamp() % 10000}",
            priority=HealingSeverity.MEDIUM,
            actions=actions,
            estimated_impact="Simplified code with improved reliability",
            risk_assessment="Low risk - equivalent functionality with cleaner API",
            prerequisites=[],
        ))

        return recommendations

    def _analyze_framework_issues(
        self,
        rca: RCAAnalysisResult,
        evidence: List[Evidence],
        test_case: TestCase,
    ) -> List[HealingRecommendation]:
        """Analyze framework configuration issues."""
        recommendations: List[HealingRecommendation] = []
        
        framework_errors = [e for e in evidence if e.type == "ERROR" and "import" in e.description.lower()]
        
        if framework_errors:
            actions = [
                HealingAction(
                    action_type=HealingActionType.DEPENDENCY_FIX,
                    recommended_fix="Update import statements and dependencies to Playwright equivalents",
                    confidence_score=0.95,
                    reasoning="Framework migration incomplete - missing imports or dependencies",
                    requires_human_approval=True,
                    auto_applicable=False,
                ),
            ]

            recommendations.append(HealingRecommendation(
                recommendation_id=f"framework-fix-{datetime.utcnow().timestamp() % 10000}",
                priority=HealingSeverity.CRITICAL,
                actions=actions,
                estimated_impact="Resolved import/dependency errors",
                risk_assessment="Medium risk - structural changes required",
                prerequisites=["Verify package.json/requirements.txt compatibility"],
            ))

        return recommendations

    def _generate_locator_upgrade_actions(
        self,
        locator: str,
        loc_type: str,
        errors: List[Evidence],
    ) -> List[HealingAction]:
        """Generate specific locator upgrade recommendations."""
        actions = []
        
        if loc_type == "selenium":
            actions.append(HealingAction(
                action_type=HealingActionType.LOCATOR_REPAIR,
                target_locator=locator,
                recommended_fix=f"Convert Selenium By.{locator.split('.')[0] if '.' in locator else 'cssSelector'} to Playwright selector",
                confidence_score=0.85,
                reasoning="Direct mapping available for most Selenium locators",
                requires_human_approval=True,
                auto_applicable=False,
            ))
        
        if loc_type in ("xpath", "css"):
            if "//" in locator or "/" in locator:
                actions.append(HealingAction(
                    action_type=HealingActionType.SELECTOR_UPGRADE,
                    target_locator=locator,
                    recommended_fix="Replace XPath with CSS selector for better Playwright compatibility",
                    confidence_score=0.70,
                    reasoning="Playwright XPath support differs from Selenium",
                    requires_human_approval=True,
                    auto_applicable=False,
                ))

        actions.append(HealingAction(
            action_type=HealingActionType.LOCATOR_REPAIR,
            target_locator=locator,
            recommended_fix="Use Playwright's locator() with data-testid for stable identification",
            confidence_score=0.80,
            reasoning="Test IDs provide most stable locator strategy in Playwright",
            requires_human_approval=False,
            auto_applicable=True,
        ))

        return actions

    def _is_auto_applicable(self, action: HealingAction) -> bool:
        """Determine if an action can be automatically applied."""
        if self.auto_apply_low_risk and action.confidence_score >= 0.85:
            return action.action_type in [
                HealingActionType.TIMEOUT_ADJUSTMENT,
                HealingActionType.WAIT_STRATEGY,
            ]
        return False

    def apply_approved_fix(
        self,
        current_code: str,
        action: HealingAction,
        context: Dict[str, Any],
    ) -> Tuple[str, bool, str]:
        """
        Apply an approved healing action to the code.
        
        Args:
            current_code: Current Playwright test code
            action: Approved healing action to apply
            context: Additional context (test_case, evidence, etc.)
            
        Returns:
            Tuple of (modified_code, success, details)
        """
        modified = current_code
        
        if action.action_type == HealingActionType.LOCATOR_REPAIR:
            if action.target_locator:
                pattern = re.escape(action.target_locator)
                replacement = action.recommended_fix.split("→")[-1].strip() if "→" in action.recommended_fix else action.recommended_fix
                modified = re.sub(pattern, replacement, modified)
                
        elif action.action_type == HealingActionType.TIMEOUT_ADJUSTMENT:
            timeout_pattern = r"timeout:\s*\d+"
            timeout_value = context.get("timeout_ms", 30000)
            modified = re.sub(timeout_pattern, f"timeout: {timeout_value}", modified)
            
        elif action.action_type == HealingActionType.WAIT_STRATEGY:
            if "waitForLoadState" in action.example_patch:
                wait_line = action.example_patch.split("\n")[-1]
                if "await" not in modified:
                    modified = f"import { context.get('page_var', 'page') }\n" + modified
                    
        elif action.action_type in (HealingActionType.CODE_MODIFICATION, HealingActionType.ASSERTION_FIX):
            if action.example_patch:
                modified += f"\n// Applied healing: {action.example_patch}\n"
                
        success = modified != current_code
        details = f"Applied {action.action_type.value} with confidence {action.confidence_score}"
        
        return modified, success, details

    def validate_healing_prerequisites(
        self,
        recommendation: HealingRecommendation,
        evidence: List[Evidence],
    ) -> Tuple[bool, List[str]]:
        """
        Validate that prerequisites for a healing recommendation are met.
        
        Returns:
            Tuple of (prerequisites_met, unmet_prerequisites)
        """
        met = True
        unmet: List[str] = []
        
        evidence_types = {e.type for e in evidence}
        
        for prereq in recommendation.prerequisites:
            if "MCP" in prereq and "MCP_AVAILABLE" not in evidence_types:
                met = False
                unmet.append(prereq)
            if "DOM" in prereq and not any("dom" in e.description.lower() for e in evidence):
                met = False
                unmet.append(prereq)
                
        return met, unmet

    def should_retry(
        self,
        current_retry_count: int,
        last_result: HealingRecommendationResult,
        validation_result: Optional[ValidationResult],
    ) -> Tuple[bool, str]:
        """
        Determine if healing retry should be attempted.
        
        Returns:
            Tuple of (should_retry, reason)
        """
        if current_retry_count >= self.max_healing_retries:
            return False, f"Maximum retry count ({self.max_healing_retries}) reached"
            
        if not last_result.healing_recommended:
            return False, "No healing recommendations available"
            
        if validation_result and validation_result.overall_status == "PASS":
            return False, "Test already passing"
            
        if not last_result.pending_actions and not last_result.applied_actions:
            return False, "No actions available to apply"
            
        return True, f"Retry {current_retry_count + 1}/{self.max_healing_retries} recommended"

    def get_healing_summary(
        self,
        result: HealingRecommendationResult,
    ) -> Dict[str, Any]:
        """Generate a summary of healing status for reporting."""
        return {
            "test_id": result.test_id,
            "healing_recommended": result.healing_recommended,
            "total_recommendations": len(result.recommendations),
            "pending_approval": len(result.pending_actions),
            "auto_applicable": sum(1 for r in result.recommendations for a in r.actions if a.auto_applicable),
            "confidence": result.confidence_estimate,
            "retry_count": result.retry_count,
            "max_retries_reached": result.max_retries_reached,
        }