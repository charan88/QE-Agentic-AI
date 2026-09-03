"""
Behavioural Equivalence Agent

Compares legacy Selenium behaviour with generated Playwright behaviour for equivalence.
Reports unverified gaps explicitly. Does not rely solely on LLM comparison.
Uses structured intent/action/assertion comparison and execution observations when available.
"""

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional, Set, Tuple, Union

from langchain.prompts import PromptTemplate
from langchain_core.language_models import BaseChatModel

from migration_state import (
    Classification,
    Evidence,
    ValidationResult,
    ValidationStep,
    TestCase,
)


# =============================================================================
# Selenium Action/Assertion Pattern Definitions
# =============================================================================

SELENIUM_ACTION_PATTERNS: Dict[str, List[str]] = {
    "click": [
        r"\.click\(\s*\)",
        r"findElement\([^)]+\)\.click\(\s*\)",
        r"\.findElement\([^)]+\)\.click\(\s*\)",
    ],
    "send_keys": [
        r"\.sendKeys\(",
        r"findElement\([^)]+\)\.sendKeys\(",
        r"\.findElement\([^)]+\)\.sendKeys\(",
    ],
    "clear": [
        r"\.clear\(\s*\)",
        r"\.findElement\([^)]+\)\.clear\(\s*\)",
    ],
    "get_text": [
        r"\.getText\(\s*\)",
        r"\.findElement\([^)]+\)\.getText\(\s*\)",
    ],
    "get_attribute": [
        r"\.getAttribute\(",
        r"\.findElement\([^)]+\)\.getAttribute\(",
    ],
    "is_displayed": [
        r"\.isDisplayed\(\s*\)",
        r"\.findElement\([^)]+\)\.isDisplayed\(\s*\)",
    ],
    "is_enabled": [
        r"\.isEnabled\(\s*\)",
        r"\.findElement\([^)]+\)\.isEnabled\(\s*\)",
    ],
    "is_selected": [
        r"\.isSelected\(\s*\)",
        r"\.findElement\([^)]+\)\.isSelected\(\s*\)",
    ],
    "submit": [
        r"\.submit\(\s*\)",
        r"\.findElement\([^)]+\)\.submit\(\s*\)",
    ],
    "navigate": [
        r"\.get\(\s*[\"']",
        r"driver\.navigate\(\)\.to\(",
        r"\.navigate\(\)\.to\(",
    ],
    "navigate_back": [
        r"\.navigate\(\)\.back\(",
    ],
    "navigate_forward": [
        r"\.navigate\(\)\.forward\(",
    ],
    "refresh": [
        r"\.navigate\(\)\.refresh\(",
    ],
    "switch_to_frame": [
        r"\.switchTo\(\)\.frame\(",
        r"driver\.switchTo\(\)\.frame\(",
    ],
    "switch_to_default": [
        r"\.switchTo\(\)\.defaultContent\(\)",
        r"driver\.switchTo\(\)\.defaultContent\(\)",
    ],
    "switch_to_alert": [
        r"\.switchTo\(\)\.alert\(\)",
    ],
    "accept_alert": [
        r"\.switchTo\(\)\.alert\(\)\.accept\(",
    ],
    "dismiss_alert": [
        r"\.switchTo\(\)\.alert\(\)\.dismiss\(",
    ],
    "execute_script": [
        r"\.executeScript\(",
        r"((JavascriptExecutor|WebDriver)driver)\.executeScript\(",
    ],
    "take_screenshot": [
        r"\.getScreenshotAs\(",
        r"\.takeScreenshot\(",
    ],
}

SELENIUM_ASSERTION_PATTERNS: Dict[str, List[str]] = {
    "assert_equals": [
        r"assertEquals\s*\(",
        r"Assert\.assertEquals\s*\(",
        r"assertEqual\s*\(",
        r"Assert\.assertEqual\s*\(",
        r"Assertions\.assertEquals\s*\(",
    ],
    "assert_true": [
        r"assertTrue\s*\(",
        r"Assert\.assertTrue\s*\(",
        r"Assertions\.assertTrue\s*\(",
    ],
    "assert_false": [
        r"assertFalse\s*\(",
        r"Assert\.assertFalse\s*\(",
        r"Assertions\.assertFalse\s*\(",
    ],
    "assert_same": [
        r"assertSame\s*\(",
        r"Assert\.assertSame\s*\(",
    ],
    "assert_not_same": [
        r"assertNotSame\s*\(",
        r"Assert\.assertNotSame\s*\(",
    ],
    "assert_null": [
        r"assertNull\s*\(",
        r"Assert\.assertNull\s*\(",
    ],
    "assert_not_null": [
        r"assertNotNull\s*\(",
        r"Assert\.assertNotNull\s*\(",
    ],
    "assert_match": [
        r"assertThat\s*\([^)]+\)\.matches\(",
        r"Assert\.assertThat\s*\([^)]+\)\.matches\(",
    ],
    "assert_contains": [
        r"assertThat\s*\([^)]+\)\.contains\(",
        r"Assert\.assertThat\s*\([^)]+\)\.contains\(",
    ],
}

SELENIUM_BY_STRATEGY_PATTERN = r"By\.(\w+)\s*\(\s*[\"']([^\"']+)[\"']\s*\)"


# =============================================================================
# Playwright Action/Assertion Pattern Definitions
# =============================================================================

PLAYWRIGHT_ACTION_PATTERNS: Dict[str, List[str]] = {
    "click": [
        r"\.click\s*\(",
    ],
    "dblclick": [
        r"\.dblclick\s*\(",
    ],
    "right_click": [
        r"\.click\s*\(\s*\{[^}]*button:\s*['\"]right['\"]",
    ],
    "fill": [
        r"\.fill\s*\(",
    ],
    "type": [
        r"\.type\s*\(",
    ],
    "press": [
        r"\.press\s*\(",
    ],
    "clear": [
        r"\.clear\s*\(",
    ],
    "text_content": [
        r"\.textContent\s*\(",
    ],
    "inner_text": [
        r"\.innerText\s*\(",
    ],
    "get_attribute": [
        r"\.getAttribute\s*\(",
    ],
    "evaluate": [
        r"\.evaluate\s*\(",
    ],
    "is_disabled": [
        r"\.isDisabled\s*\(",
    ],
    "is_editable": [
        r"\.isEditable\s*\(",
    ],
    "is_hidden": [
        r"\.isHidden\s*\(",
    ],
    "is_visible": [
        r"\.isVisible\s*\(",
    ],
    "wait_for_load_state": [
        r"\.waitForLoadState\s*\(",
    ],
    "wait_for_url": [
        r"\.waitForURL\s*\(",
    ],
    "wait_for_selector": [
        r"\.waitForSelector\s*\(",
    ],
    "goto": [
        r"(?:await\s+)?page\.goto\s*\(",
    ],
    "go_back": [
        r"\.goBack\s*\(",
    ],
    "go_forward": [
        r"\.goForward\s*\(",
    ],
    "reload": [
        r"\.reload\s*\(",
    ],
    "frame_locator": [
        r"\.frameLocator\s*\(",
    ],
    "content_frame": [
        r"\.content\(\)\.frame\(",
    ],
    "screenshot": [
        r"\.screenshot\s*\(",
    ],
}

PLAYWRIGHT_ASSERTION_PATTERNS: Dict[str, List[str]] = {
    "to_be": [
        r"expect\s*\([^)]+\)\.toBe\s*\(",
    ],
    "to_equal": [
        r"expect\s*\([^)]+\)\.toEqual\s*\(",
    ],
    "to_contain": [
        r"expect\s*\([^)]+\)\.toContain\s*\(",
    ],
    "to_have_text": [
        r"expect\s*\([^)]+\)\.toHaveText\s*\(",
    ],
    "to_have_value": [
        r"expect\s*\([^)]+\)\.toHaveValue\s*\(",
    ],
    "to_be_visible": [
        r"expect\s*\([^)]+\)\.toBeVisible\s*\(",
    ],
    "to_be_hidden": [
        r"expect\s*\([^)]+\)\.toBeHidden\s*\(",
    ],
    "to_be_enabled": [
        r"expect\s*\([^)]+\)\.toBeEnabled\s*\(",
    ],
    "to_be_disabled": [
        r"expect\s*\([^)]+\)\.toBeDisabled\s*\(",
    ],
    "to_be_checked": [
        r"expect\s*\([^)]+\)\.toBeChecked\s*\(",
    ],
    "to_have_url": [
        r"expect\s*\([^)]+\)\.toHaveURL\s*\(",
    ],
    "to_have_title": [
        r"expect\s*\([^)]+\)\.toHaveTitle\s*\(",
    ],
    "to_match": [
        r"expect\s*\([^)]+\)\.toMatch\s*\(",
    ],
}


# =============================================================================
# Equivalence Mapping
# =============================================================================

ACTION_EQUIVALENCE_MAP: Dict[str, str] = {
    "click": "click",
    "send_keys": "fill",
    "clear": "clear",
    "get_text": "text_content",
    "get_attribute": "get_attribute",
    "is_displayed": "is_visible",
    "is_enabled": "is_disabled",  # negated
    "is_selected": "to_be_checked",
    "submit": "click",  # with Enter key or submit button
    "navigate": "goto",
    "navigate_back": "go_back",
    "navigate_forward": "go_forward",
    "refresh": "reload",
    "switch_to_frame": "frame_locator",
    "switch_to_default": "frame_locator",  # back to main
    "switch_to_alert": "dialog",  # special handling
    "accept_alert": "dialog",  # special handling
    "dismiss_alert": "dialog",  # special handling
    "execute_script": "evaluate",
    "take_screenshot": "screenshot",
}

ASSERTION_EQUIVALENCE_MAP: Dict[str, str] = {
    "assert_equals": "to_equal",
    "assert_true": "to_be",
    "assert_false": "to_be",
    "assert_same": "to_be",
    "assert_not_same": "to_be",
    "assert_null": "to_be",
    "assert_not_null": "to_be",
    "assert_match": "to_match",
    "assert_contains": "to_contain",
}


# =============================================================================
# Data Classes for Extracted Elements
# =============================================================================

@dataclass
class ExtractedLocator:
    """Represents a locator from test code."""
    raw_locator: str
    strategy: str
    line_number: int


@dataclass
class ExtractedAction:
    """Represents an extracted action from code."""
    action_type: str
    target_locator: Optional[ExtractedLocator] = None
    parameters: List[str] = field(default_factory=list)
    line_number: int = 0
    raw_code: str = ""
    is_dynamic: bool = False
    element_reference: Optional[str] = None


@dataclass
class ExtractedAssertion:
    """Represents an extracted assertion from code."""
    assertion_type: str
    actual: Optional[str] = None
    expected: Optional[str] = None
    line_number: int = 0
    raw_code: str = ""
    is_negated: bool = False


@dataclass
class Intent:
    """Represents the intended behaviour of a code segment."""
    description: str
    action_type: str
    target: Optional[str] = None
    parameters: Dict[str, Any] = field(default_factory=dict)
    is_critical: bool = True


@dataclass
class EquivalenceFinding:
    """Represents a single equivalence finding."""
    legacy_intent: Intent
    generated_intent: Optional[Intent]
    equivalence_type: str  # "action" or "assertion"
    is_equivalent: bool
    confidence: float
    verified: bool = False
    execution_based: bool = False
    gap_description: Optional[str] = None


@dataclass
class BehaviouralEquivalenceResult:
    """Complete behavioural equivalence assessment result."""
    test_id: str
    timestamp: str = field(default_factory=lambda: datetime.utcnow().isoformat() + "Z")
    
    # Summary metrics
    overall_equivalent: bool = False
    equivalence_score: float = 0.0
    verified_equivalences: int = 0
    total_intents: int = 0
    
    # Detailed findings
    action_findings: List[EquivalenceFinding] = field(default_factory=list)
    assertion_findings: List[EquivalenceFinding] = field(default_factory=list)
    
    # Gap tracking
    unverified_gaps: List[str] = field(default_factory=list)
    critical_gaps: List[str] = field(default_factory=list)
    
    # Evidence tracking
    execution_evidence_used: bool = False
    execution_evidence_sources: List[str] = field(default_factory=list)
    
    # Intent summary
    legacy_intent_summary: str = ""
    generated_intent_summary: str = ""
    
    # Metadata
    comparison_methodology: str = "structural_comparison_with_execution_verification"
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert result to dictionary for serialization."""
        return {
            "test_id": self.test_id,
            "timestamp": self.timestamp,
            "overall_equivalent": self.overall_equivalent,
            "equivalence_score": self.equivalence_score,
            "verified_equivalences": self.verified_equivalences,
            "total_intents": self.total_intents,
            "unverified_gaps": self.unverified_gaps,
            "critical_gaps": self.critical_gaps,
            "execution_evidence_used": self.execution_evidence_used,
            "legacy_intent_summary": self.legacy_intent_summary,
            "generated_intent_summary": self.generated_intent_summary,
            "comparison_methodology": self.comparison_methodology,
        }


# =============================================================================
# Behavioural Equivalence Agent
# =============================================================================

class BehaviouralEquivalenceAgent:
    """
    Compares legacy Selenium behaviour with generated Playwright behaviour
    for equivalence. Reports unverified gaps explicitly.
    
    This agent does NOT determine equivalence solely by LLM comparison.
    It uses structured intent/action/assertion extraction and comparison,
    enhanced with execution observations when available.
    """
    
    def __init__(
        self,
        llm: Optional[BaseChatModel] = None,
        verification_confidence_threshold: float = 0.75,
        critical_action_types: Optional[List[str]] = None,
    ):
        """
        Initialize the Behavioural Equivalence Agent.
        
        Args:
            llm: Optional LLM for advanced semantic analysis assistance
            verification_confidence_threshold: Minimum confidence for verified equivalence
            critical_action_types: Action types considered critical for equivalence
        """
        self.llm = llm
        self.verification_confidence_threshold = verification_confidence_threshold
        self.critical_action_types = critical_action_types or [
            "click", "send_keys", "navigate", "assert_equals", 
            "assert_true", "assert_false", "submit"
        ]
        
        # Prompt templates for LLM-assisted analysis (when available)
        self._intent_extraction_prompt = PromptTemplate.from_string("""
Extract the intent of each action/assertion in this code. Format as JSON array:
[
  {{"line": 1, "intent": "description of what this does", "type": "action|assertion", "critical": true|false}}
]

Code:
{code}
""")
        
        self._equivalence_analysis_prompt = PromptTemplate.from_string("""
Analyze equivalence between legacy and migrated code. Consider:
1. Action semantics (click, type, navigate, etc.)
2. Assertion semantics (equality, truthiness, containments)
3. Target elements and locators
4. Parameter values

Legacy code:
{legacy_code}

Migrated code:
{migrated_code}

Return JSON with equivalence assessment:
{{
  "equivalent": true|false,
  "confidence": 0.0-1.0,
  "reasoning": "explanation",
  "gaps": ["list of any gaps"]
}}
""")
    
    def analyze_equivalence(
        self,
        test_case: TestCase,
        playwright_code: str,
        execution_evidence: Optional[List[Evidence]] = None,
    ) -> BehaviouralEquivalenceResult:
        """
        Analyze behavioural equivalence between Selenium and Playwright code.
        
        Args:
            test_case: Original Selenium test case with classification
            playwright_code: Generated Playwright test code
            execution_evidence: Optional execution evidence from test runs
            
        Returns:
            BehaviouralEquivalenceResult with comprehensive equivalence assessment
        """
        result = BehaviouralEquivalenceResult(test_id=test_case.id)
        
        # Extract structured intents from both codebases
        legacy_intents = self._extract_legacy_intents(test_case.selenium_code)
        generated_intents = self._extract_generated_intents(playwright_code)
        
        # Compare intents for equivalence
        action_findings = self._compare_action_intents(
            legacy_intents["actions"],
            generated_intents["actions"]
        )
        assertion_findings = self._compare_assertion_intents(
            legacy_intents["assertions"],
            generated_intents["assertions"]
        )
        
        result.action_findings = action_findings
        result.assertion_findings = assertion_findings
        
        # Enhance with execution evidence if available
        if execution_evidence:
            result.execution_evidence_used = True
            result.execution_evidence_sources = [e.id for e in execution_evidence]
            self._enhance_with_execution_evidence(action_findings, execution_evidence)
            self._enhance_with_execution_evidence(assertion_findings, execution_evidence)
        
        # Calculate metrics
        all_findings = action_findings + assertion_findings
        result.total_intents = len(all_findings)
        result.verified_equivalences = sum(1 for f in all_findings if f.verified)
        result.unverified_gaps = [
            f"{f.equivalence_type} gap: {f.gap_description}" 
            for f in all_findings 
            if not f.verified and f.gap_description
        ]
        result.critical_gaps = [
            f"CRITICAL - {f.equivalence_type} gap: {f.gap_description}"
            for f in all_findings
            if not f.verified and f.gap_description and f.legacy_intent.is_critical
        ]
        
        # Calculate equivalence score
        if all_findings:
            verified_score = result.verified_equivalences / len(all_findings)
            confidence_score = sum(f.confidence for f in all_findings) / len(all_findings)
            result.equivalence_score = (verified_score * 0.6) + (confidence_score * 0.4)
        
        # Determine overall equivalence
        result.overall_equivalent = (
            result.equivalence_score >= self.verification_confidence_threshold
            and len(result.critical_gaps) == 0
        )
        
        # Generate intent summaries
        result.legacy_intent_summary = self._summarize_intents(legacy_intents)
        result.generated_intent_summary = self._summarize_intents(generated_intents)
        
        return result
    
    def _extract_legacy_intents(
        self, 
        code: str
    ) -> Dict[str, List[Intent]]:
        """Extract structured intents from Selenium Java code."""
        intents: Dict[str, List[Intent]] = {"actions": [], "assertions": []}
        
        actions = self._extract_selenium_actions(code)
        assertions = self._extract_selenium_assertions(code)
        
        for action in actions:
            intent = Intent(
                description=f"{action.action_type} on {action.target_locator.raw_locator if action.target_locator else 'element'}",
                action_type=action.action_type,
                target=action.target_locator.raw_locator if action.target_locator else None,
                parameters={"locator": action.target_locator.strategy if action.target_locator else None}
            )
            intent.is_critical = action.action_type in self.critical_action_types
            intents["actions"].append(intent)
        
        for assertion in assertions:
            intent = Intent(
                description=f"{assertion.assertion_type}: {assertion.expected} vs {assertion.actual}",
                action_type=assertion.assertion_type,
                parameters={
                    "expected": assertion.expected,
                    "actual": assertion.actual,
                    "negated": assertion.is_negated
                }
            )
            intent.is_critical = assertion.assertion_type in self.critical_action_types
            intents["assertions"].append(intent)
        
        return intents
    
    def _extract_generated_intents(
        self, 
        code: str
    ) -> Dict[str, List[Intent]]:
        """Extract structured intents from Playwright TypeScript code."""
        intents: Dict[str, List[Intent]] = {"actions": [], "assertions": []}
        
        actions = self._extract_playwright_actions(code)
        assertions = self._extract_playwright_assertions(code)
        
        for action in actions:
            intent = Intent(
                description=f"{action.action_type} on {action.target_locator.raw_locator if action.target_locator else 'element'}",
                action_type=action.action_type,
                target=action.target_locator.raw_locator if action.target_locator else None,
                parameters={"locator": action.target_locator.strategy if action.target_locator else None}
            )
            intent.is_critical = action.action_type in self.critical_action_types
            intents["actions"].append(intent)
        
        for assertion in assertions:
            intent = Intent(
                description=f"{assertion.assertion_type}: {assertion.expected} vs {assertion.actual}",
                action_type=assertion.assertion_type,
                parameters={
                    "expected": assertion.expected,
                    "actual": assertion.actual,
                    "negated": assertion.is_negated
                }
            )
            intent.is_critical = assertion.assertion_type in self.critical_action_types
            intents["assertions"].append(intent)
        
        return intents
    
    def _extract_selenium_actions(self, code: str) -> List[ExtractedAction]:
        """Extract actions from Selenium Java code with locators."""
        actions: List[ExtractedAction] = []
        lines = code.split("\n")
        
        for line_num, line in enumerate(lines, start=1):
            line = line.strip()
            if not line or line.startswith("//"):
                continue
            
            for action_type, patterns in SELENIUM_ACTION_PATTERNS.items():
                for pattern in patterns:
                    if re.search(pattern, line, re.IGNORECASE):
                        action = ExtractedAction(
                            action_type=action_type,
                            line_number=line_num,
                            raw_code=line,
                        )
                        
                        # Extract locator if present
                        locator_match = re.search(SELENIUM_BY_STRATEGY_PATTERN, line)
                        if locator_match:
                            action.target_locator = ExtractedLocator(
                                raw_locator=locator_match.group(2),
                                strategy=locator_match.group(1).lower(),
                                line_number=line_num,
                            )
                        
                        # Check for dynamic elements
                        if any(x in line.lower() for x in ["javascript", "jscript", "execute"]):
                            action.is_dynamic = True
                        
                        # Extract parameters
                        param_match = re.findall(r'"([^"]*)"', line)
                        param_match.extend(re.findall(r"'([^']*)'", line))
                        action.parameters = param_match
                        
                        actions.append(action)
                        break
        
        return actions
    
    def _extract_selenium_assertions(self, code: str) -> List[ExtractedAssertion]:
        """Extract assertions from Selenium Java code."""
        assertions: List[ExtractedAssertion] = []
        
        for assertion_type, patterns in SELENIUM_ASSERTION_PATTERNS.items():
            for pattern in patterns:
                matches = re.finditer(pattern, code, re.IGNORECASE)
                for match in matches:
                    assertion = ExtractedAssertion(
                        assertion_type=assertion_type,
                        line_number=code[:match.start()].count("\n") + 1,
                        raw_code=match.group(0),
                    )
                    
                    # Check for negation
                    if "!" in match.group(0)[:20] or "not" in match.group(0).lower()[:20]:
                        assertion.is_negated = True
                    
                    # Extract expected/actual values from assertEquals(a, b) format
                    values_match = re.search(
                        r"\(\s*([^,)]+)\s*,\s*([^)]+)\s*\)",
                        match.group(0)
                    )
                    if values_match:
                        assertion.actual = values_match.group(1).strip()
                        assertion.expected = values_match.group(2).strip()
                    
                    assertions.append(assertion)
        
        return assertions
    
    def _extract_playwright_actions(self, code: str) -> List[ExtractedAction]:
        """Extract actions from Playwright TypeScript code."""
        actions: List[ExtractedAction] = []
        lines = code.split("\n")
        
        for line_num, line in enumerate(lines, start=1):
            line = line.strip()
            if not line or line.startswith("//") or line.startswith("*"):
                continue
            
            for action_type, patterns in PLAYWRIGHT_ACTION_PATTERNS.items():
                for pattern in patterns:
                    if re.search(pattern, line, re.IGNORECASE):
                        action = ExtractedAction(
                            action_type=action_type,
                            line_number=line_num,
                            raw_code=line,
                        )
                        
                        # Extract locator from common patterns
                        locator_match = re.search(r'["\']([^"\']+)["\']', line)
                        if locator_match:
                            locator_str = locator_match.group(1)
                            
                            # Determine strategy based on pattern
                            if locator_str.startswith("//") or locator_str.startswith("(//"):
                                strategy = "xpath"
                            elif locator_str.startswith("role=") or locator_str.startswith("text="):
                                strategy = "playwright"
                            elif ":" in locator_str:
                                strategy = locator_str.split(":")[0].lower()
                            else:
                                strategy = "css"
                            
                            action.target_locator = ExtractedLocator(
                                raw_locator=locator_str,
                                strategy=strategy,
                                line_number=line_num,
                            )
                        
                        # Check for dynamic elements
                        if any(x in line.lower() for x in ["evaluate", "javascript"]):
                            action.is_dynamic = True
                        
                        # Extract parameters
                        param_matches = re.findall(r'["\']([^"\']*)["\']', line)
                        action.parameters = param_matches
                        
                        actions.append(action)
                        break
        
        return actions
    
    def _extract_playwright_assertions(self, code: str) -> List[ExtractedAssertion]:
        """Extract assertions from Playwright TypeScript code."""
        assertions: List[ExtractedAssertion] = []
        
        for assertion_type, patterns in PLAYWRIGHT_ASSERTION_PATTERNS.items():
            for pattern in patterns:
                matches = re.finditer(pattern, code, re.IGNORECASE)
                for match in matches:
                    assertion = ExtractedAssertion(
                        assertion_type=assertion_type,
                        line_number=code[:match.start()].count("\n") + 1,
                        raw_code=match.group(0),
                    )
                    
                    # Extract expect value and assertion value
                    full_match = match.group(0)
                    values_match = re.search(
                        r"expect\s*\(\s*([^)]+)\s*\)\.\w+\s*\(\s*([^)]*)\s*\)",
                        full_match
                    )
                    if values_match:
                        assertion.actual = values_match.group(1).strip()
                        assertion.expected = values_match.group(2).strip()
                    
                    # Check for negation (toBeFalsy, toBeHidden, etc.)
                    negated_patterns = ["tofalsy", "tobefalsy", "tobehidden", "tobedisabled"]
                    if any(neg in full_match.lower() for neg in negated_patterns):
                        assertion.is_negated = True
                    
                    assertions.append(assertion)
        
        return assertions
    
    def _compare_action_intents(
        self,
        legacy_intents: List[Intent],
        generated_intents: List[Intent]
    ) -> List[EquivalenceFinding]:
        """Compare legacy and generated action intents for equivalence."""
        findings: List[EquivalenceFinding] = []
        used_generated: Set[int] = set()
        
        for legacy in legacy_intents:
            finding = self._find_action_equivalence(legacy, generated_intents, used_generated)
            findings.append(finding)
        
        # Check for extra actions in generated code (possible bloat)
        for i, gen in enumerate(generated_intents):
            if i not in used_generated:
                findings.append(EquivalenceFinding(
                    legacy_intent=Intent(description="No corresponding legacy action", action_type="unknown"),
                    generated_intent=gen,
                    equivalence_type="action",
                    is_equivalent=False,
                    confidence=0.0,
                    verified=False,
                    gap_description=f"Extra generated action: {gen.action_type}"
                ))
        
        return findings
    
    def _compare_assertion_intents(
        self,
        legacy_intents: List[Intent],
        generated_intents: List[Intent]
    ) -> List[EquivalenceFinding]:
        """Compare legacy and generated assertion intents for equivalence."""
        findings: List[EquivalenceFinding] = []
        used_generated: Set[int] = set()
        
        for legacy in legacy_intents:
            finding = self._find_assertion_equivalence(legacy, generated_intents, used_generated)
            findings.append(finding)
        
        # Check for extra assertions in generated code
        for i, gen in enumerate(generated_intents):
            if i not in used_generated:
                findings.append(EquivalenceFinding(
                    legacy_intent=Intent(description="No corresponding legacy assertion", action_type="unknown"),
                    generated_intent=gen,
                    equivalence_type="assertion",
                    is_equivalent=False,
                    confidence=0.0,
                    verified=False,
                    gap_description=f"Extra generated assertion: {gen.action_type}"
                ))
        
        return findings
    
    def _find_action_equivalence(
        self,
        legacy: Intent,
        generated: List[Intent],
        used_indices: Set[int]
    ) -> EquivalenceFinding:
        """Find the best matching generated action for a legacy action."""
        best_match: Optional[Intent] = None
        best_confidence: float = 0.0
        best_index: int = -1
        
        expected_type = ACTION_EQUIVALENCE_MAP.get(legacy.action_type)
        
        for i, gen in enumerate(generated):
            if i in used_indices:
                continue
            
            # Calculate confidence based on multiple factors
            confidence = 0.0
            
            # Type equivalence
            if gen.action_type == expected_type:
                confidence += 0.4
            elif gen.action_type == legacy.action_type:
                confidence += 0.2
            
            # Target/locator similarity (if both have targets)
            if legacy.target and gen.target:
                if legacy.target == gen.target:
                    confidence += 0.3
                elif self._locators_similar(legacy.target, gen.target):
                    confidence += 0.2
            
            # Critical action bonus
            if legacy.is_critical and confidence > 0.5:
                confidence = min(confidence + 0.1, 1.0)
            
            if confidence > best_confidence:
                best_confidence = confidence
                best_match = gen
                best_index = i
        
        if best_index >= 0:
            used_indices.add(best_index)
        
        gap_description = None
        if not best_match:
            gap_description = f"No equivalent Playwright action found for Selenium {legacy.action_type}"
        elif best_confidence < 0.5:
            gap_description = f"Low confidence ({best_confidence:.2f}) for {legacy.action_type} equivalence"
        
        is_equivalent = best_match is not None and best_confidence >= 0.5
        
        return EquivalenceFinding(
            legacy_intent=legacy,
            generated_intent=best_match,
            equivalence_type="action",
            is_equivalent=is_equivalent,
            confidence=best_confidence,
            verified=False,
            gap_description=gap_description,
        )
    
    def _find_assertion_equivalence(
        self,
        legacy: Intent,
        generated: List[Intent],
        used_indices: Set[int]
    ) -> EquivalenceFinding:
        """Find the best matching generated assertion for a legacy assertion."""
        best_match: Optional[Intent] = None
        best_confidence: float = 0.0
        best_index: int = -1
        
        expected_type = ASSERTION_EQUIVALENCE_MAP.get(legacy.action_type)
        
        for i, gen in enumerate(generated):
            if i in used_indices:
                continue
            
            confidence = 0.0
            
            # Type equivalence
            if gen.action_type == expected_type:
                confidence += 0.35
            elif gen.action_type == legacy.action_type:
                confidence += 0.2
            
            # Negation consistency
            legacy_negated = legacy.parameters.get("negated", False)
            gen_negated = gen.parameters.get("negated", False)
            if legacy_negated == gen_negated:
                confidence += 0.15
            elif legacy_negated and not gen_negated:
                confidence += 0.05  # Partial match
            
            # Value comparison
            legacy_expected = legacy.parameters.get("expected", "")
            gen_expected = gen.parameters.get("expected", "")
            if legacy_expected and gen_expected:
                if legacy_expected == gen_expected:
                    confidence += 0.25
                elif self._values_similar(legacy_expected, gen_expected):
                    confidence += 0.15
            
            # Critical assertion bonus
            if legacy.is_critical and confidence > 0.5:
                confidence = min(confidence + 0.1, 1.0)
            
            if confidence > best_confidence:
                best_confidence = confidence
                best_match = gen
                best_index = i
        
        if best_index >= 0:
            used_indices.add(best_index)
        
        gap_description = None
        if not best_match:
            gap_description = f"No equivalent Playwright assertion found for Selenium {legacy.action_type}"
        elif best_confidence < 0.5:
            gap_description = f"Low confidence ({best_confidence:.2f}) for {legacy.action_type} equivalence"
        
        is_equivalent = best_match is not None and best_confidence >= 0.5
        
        return EquivalenceFinding(
            legacy_intent=legacy,
            generated_intent=best_match,
            equivalence_type="assertion",
            is_equivalent=is_equivalent,
            confidence=best_confidence,
            verified=False,
            gap_description=gap_description,
        )
    
    def _locators_similar(self, loc1: str, loc2: str) -> bool:
        """Check if two locators are semantically similar."""
        # Normalize and compare
        norm1 = loc1.lower().strip()
        norm2 = loc2.lower().strip()
        
        if norm1 == norm2:
            return True
        
        # Check if one is a simplified version of the other
        if norm1 in norm2 or norm2 in norm1:
            return True
        
        # Check for CSS to XPath equivalence (basic)
        if norm1.startswith("//") and not norm2.startswith("//"):
            # XPath to CSS conversion attempt
            if self._xpath_to_css_similar(norm1, norm2):
                return True
        
        return False
    
    def _xpath_to_css_similar(self, xpath: str, css: str) -> bool:
        """Basic XPath to CSS similarity check."""
        # Simple ID/class extraction
        id_match1 = re.search(r"@id=['\"]([^'\"]+)['\"]", xpath)
        id_match2 = re.search(r"#([^\s\[:]+)", css)
        
        if id_match1 and id_match2 and id_match1.group(1) == id_match2.group(1):
            return True
        
        class_match1 = re.search(r"@class=['\"]([^'\"]+)['\"]", xpath)
        class_match2 = re.search(r"\.([^\s\[#.:]+)", css)
        
        if class_match1 and class_match2 and class_match1.group(1) == class_match2.group(1):
            return True
        
        return False
    
    def _values_similar(self, val1: str, val2: str) -> bool:
        """Check if two values are semantically similar."""
        # Remove quotes and whitespace
        norm1 = val1.strip().strip("'\"").lower()
        norm2 = val2.strip().strip("'\"").lower()
        
        if norm1 == norm2:
            return True
        
        # Check for variable name equivalence
        if self._is_variable_name(norm1) and self._is_variable_name(norm2):
            # Both are variable names - can't determine without execution
            return False
        
        return False
    
    def _is_variable_name(self, val: str) -> bool:
        """Check if a value looks like a variable name."""
        return bool(re.match(r"^[a-z_][a-z0-9_]*$", val))
    
    def _enhance_with_execution_evidence(
        self,
        findings: List[EquivalenceFinding],
        evidence: List[Evidence]
    ) -> None:
        """Enhance equivalence findings with execution evidence."""
        for finding in findings:
            for ev in evidence:
                if self._evidence_verifies_finding(finding, ev):
                    finding.verified = True
                    finding.execution_based = True
                    break
    
    def _evidence_verifies_finding(
        self,
        finding: EquivalenceFinding,
        evidence: Evidence
    ) -> bool:
        """Check if execution evidence verifies a finding."""
        # Evidence must be from execution type
        if evidence.type != "EXECUTION" and evidence.type != "LOG":
            return False
        
        desc = evidence.description.lower() if evidence.description else ""
        source = evidence.source.lower() if evidence.source else ""
        
        if finding.equivalence_type == "action":
            action_type = finding.generated_intent.action_type if finding.generated_intent else ""
            return action_type.lower() in desc or action_type.lower() in source
        
        if finding.equivalence_type == "assertion":
            assertion_type = finding.generated_intent.action_type if finding.generated_intent else ""
            return assertion_type.lower() in desc or assertion_type.lower() in source
        
        return False
    
    def _summarize_intents(self, intents: Dict[str, List[Intent]]) -> str:
        """Generate a human-readable summary of intents."""
        action_count = len(intents.get("actions", []))
        assertion_count = len(intents.get("assertions", []))
        
        action_types = {}
        for intent in intents.get("actions", []):
            action_types[intent.action_type] = action_types.get(intent.action_type, 0) + 1
        
        assertion_types = {}
        for intent in intents.get("assertions", []):
            assertion_types[intent.action_type] = assertion_types.get(intent.action_type, 0) + 1
        
        summary_parts = [
            f"{action_count} action(s): {', '.join(f'{k}({v})' for k, v in action_types.items())}",
            f"{assertion_count} assertion(s): {', '.join(f'{k}({v})' for k, v in assertion_types.items())}",
        ]
        
        return " | ".join(summary_parts)
    
    def generate_report(self, result: BehaviouralEquivalenceResult) -> str:
        """Generate a comprehensive human-readable report."""
        lines = [
            "=" * 70,
            "BEHAVIOURAL EQUIVALENCE REPORT",
            "=" * 70,
            f"Test ID: {result.test_id}",
            f"Timestamp: {result.timestamp}",
            f"Overall Equivalent: {'✓ YES' if result.overall_equivalent else '✗ NO'}",
            f"Equivalence Score: {result.equivalence_score:.2%}",
            f"Verified Equivalences: {result.verified_equivalences}/{result.total_intents}",
            f"Execution Evidence Used: {'Yes' if result.execution_evidence_used else 'No'}",
            "",
            "-" * 70,
            "LEGACY INTENT SUMMARY",
            "-" * 70,
            result.legacy_intent_summary or "No legacy intent extracted",
            "",
            "-" * 70,
            "GENERATED INTENT SUMMARY",
            "-" * 70,
            result.generated_intent_summary or "No generated intent extracted",
            "",
        ]
        
        if result.action_findings:
            lines.extend([
                "-" * 70,
                "ACTION EQUIVALENCES",
                "-" * 70,
            ])
            for f in result.action_findings:
                status = "✓" if f.verified else ("⚠" if f.is_equivalent else "✗")
                gen_type = f.generated_intent.action_type if f.generated_intent else "N/A"
                critical_marker = " [CRITICAL]" if f.legacy_intent.is_critical else ""
                lines.append(
                    f"  {status} {f.legacy_intent.action_type}{critical_marker} -> {gen_type} "
                    f"(confidence: {f.confidence:.2f}, verified: {f.verified})"
                )
                if f.gap_description:
                    lines.append(f"      Gap: {f.gap_description}")
        
        if result.assertion_findings:
            lines.extend([
                "",
                "-" * 70,
                "ASSERTION EQUIVALENCES",
                "-" * 70,
            ])
            for f in result.assertion_findings:
                status = "✓" if f.verified else ("⚠" if f.is_equivalent else "✗")
                gen_type = f.generated_intent.action_type if f.generated_intent else "N/A"
                critical_marker = " [CRITICAL]" if f.legacy_intent.is_critical else ""
                lines.append(
                    f"  {status} {f.legacy_intent.action_type}{critical_marker} -> {gen_type} "
                    f"(confidence: {f.confidence:.2f}, verified: {f.verified})"
                )
                if f.gap_description:
                    lines.append(f"      Gap: {f.gap_description}")
        
        if result.unverified_gaps:
            lines.extend([
                "",
                "-" * 70,
                "UNVERIFIED GAPS (REQUIRE ATTENTION)",
                "-" * 70,
            ])
            for gap in result.unverified_gaps:
                lines.append(f"  ⚠ {gap}")
        
        if result.critical_gaps:
            lines.extend([
                "",
                "-" * 70,
                "CRITICAL GAPS (MUST RESOLVE)",
                "-" * 70,
            ])
            for gap in result.critical_gaps:
                lines.append(f"  ✗ {gap}")
        
        lines.extend([
            "",
            "=" * 70,
            f"Comparison Methodology: {result.comparison_methodology}",
            "=" * 70,
        ])
        
        return "\n".join(lines)
    
    async def analyze_with_llm_assistance(
        self,
        test_case: TestCase,
        playwright_code: str,
        execution_evidence: Optional[List[Evidence]] = None,
    ) -> BehaviouralEquivalenceResult:
        """
        Analyze equivalence with optional LLM assistance for semantic analysis.
        
        This method first performs structured analysis, then uses LLM to validate
        and enhance findings where structural comparison is insufficient.
        """
        if not self.llm:
            return self.analyze_equivalence(test_case, playwright_code, execution_evidence)
        
        # First do structured analysis
        result = self.analyze_equivalence(test_case, playwright_code, execution_evidence)
        
        # Use LLM to validate unverified findings
        for finding in result.action_findings + result.assertion_findings:
            if not finding.verified and finding.confidence > 0.3:
                try:
                    llm_validation = await self._validate_with_llm(finding, test_case, playwright_code)
                    if llm_validation:
                        finding.confidence = max(finding.confidence, llm_validation.get("confidence", 0))
                        if llm_validation.get("equivalent"):
                            finding.verified = True
                except Exception:
                    # LLM validation failed, keep original findings
                    pass
        
        # Recalculate overall equivalence
        all_findings = result.action_findings + result.assertion_findings
        result.verified_equivalences = sum(1 for f in all_findings if f.verified)
        
        return result
    
    async def _validate_with_llm(
        self,
        finding: EquivalenceFinding,
        test_case: TestCase,
        playwright_code: str,
    ) -> Optional[Dict[str, Any]]:
        """Use LLM to validate an equivalence finding."""
        if not self.llm:
            return None
        
        prompt = f"""
Validate equivalence between legacy and generated code.

Legacy (Selenium):
{test_case.selenium_code}

Generated (Playwright):
{playwright_code}

Legacy Intent: {finding.legacy_intent.description}
Legacy Type: {finding.legacy_intent.action_type}
Generated Type: {finding.generated_intent.action_type if finding.generated_intent else 'None'}

Are these semantically equivalent for test automation purposes?
Consider:
1. Action semantics (what the operation does)
2. Element targeting (how the element is selected)
3. Parameter handling
4. Timing/waiting behavior

Return JSON: {{"equivalent": bool, "confidence": float 0-1, "reasoning": "string"}}
"""
        
        try:
            response = await self.llm.ainvoke(prompt)
            content = response.content if hasattr(response, 'content') else str(response)
            
            # Try to parse JSON from response
            json_match = re.search(r'\{[^}]+\}', content, re.DOTALL)
            if json_match:
                return json.loads(json_match.group(0))
        except Exception:
            pass
        
        return None


# =============================================================================
# Factory Function
# =============================================================================

def create_behavioural_equivalence_agent(
    llm: Optional[BaseChatModel] = None,
    verification_confidence_threshold: float = 0.75,
    critical_action_types: Optional[List[str]] = None,
) -> BehaviouralEquivalenceAgent:
    """
    Factory function to create a configured BehaviouralEquivalenceAgent.
    
    Args:
        llm: Optional LLM for semantic analysis assistance
        verification_confidence_threshold: Minimum score for verified equivalence
        critical_action_types: Actions considered critical for equivalence
        
    Returns:
        Configured BehaviouralEquivalenceAgent instance
    """
    return BehaviouralEquivalenceAgent(
        llm=llm,
        verification_confidence_threshold=verification_confidence_threshold,
        critical_action_types=critical_action_types,
    )