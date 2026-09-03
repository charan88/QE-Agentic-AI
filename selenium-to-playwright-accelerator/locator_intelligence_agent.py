"""
Locator Intelligence Agent for Selenium-to-Playwright Migration Accelerator.

This agent is responsible for:
- Analyzing Selenium locator strategies from legacy code
- Mapping Selenium locators to Playwright-compatible strategies
- Validating locators against live browser using Playwright MCP
- Generating optimized, resilient locators for Playwright tests
- Proposing healing recommendations for failed locator validations
"""

from typing import Any, Dict, List, Optional, Tuple
from dataclasses import dataclass, field
from enum import Enum
import json
import logging
import re
from datetime import datetime

from .migration_state import Evidence, ValidationStep, ValidationResult
from .mcp_client import PlaywrightMCPClient
from .locator_utils import (
    parse_selenium_locator,
    convert_locator_to_playwright,
    generate_locator_variants,
    calculate_locator_confidence
)

logger = logging.getLogger(__name__)


class LocatorType(str, Enum):
    """Supported locator strategy types across Selenium and Playwright."""
    ID = "id"
    NAME = "name"
    CSS = "css"
    XPATH = "xpath"
    LINK_TEXT = "link_text"
    PARTIAL_LINK_TEXT = "partial_link_text"
    CLASS_NAME = "class_name"
    TAG_NAME = "tag_name"
    PLAYWRIGHT_GET_BY = "playwright_get_by"
    PLAYWRIGHT_LOCATOR = "playwright_locator"


class LocatorConfidence(str, Enum):
    """Confidence level for locator analysis."""
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    UNKNOWN = "unknown"


@dataclass
class LocatorAnalysis:
    """Analysis result for a single locator."""
    original_locator: str
    locator_type: LocatorType
    target_value: str
    playwright_locator: str
    confidence_score: float
    confidence_level: LocatorConfidence
    is_valid: bool
    validation_error: Optional[str]
    validation_method: str  # 'mcp', 'static', 'none'
    recommendations: List[str] = field(default_factory=list)
    alternative_locators: List[str] = field(default_factory=list)


@dataclass
class LocatorIntelligenceResult:
    """Result of locator intelligence analysis for a test case."""
    test_id: str
    analysis_timestamp: str
    total_locators: int
    valid_locators: int
    invalid_locators: int
    locators: List[LocatorAnalysis]
    summary: Dict[str, Any]
    healing_recommendations: List[Dict[str, Any]]
    evidence: List[Evidence] = field(default_factory=list)


class LocatorIntelligenceAgent:
    """
    Agent responsible for locator intelligence and validation.
    
    Analyzes Selenium locators, maps them to Playwright strategies,
    validates against live browser, and generates optimized locators.
    Implements confidence scoring and healing recommendations.
    """

    def __init__(
        self,
        mcp_client: Optional[PlaywrightMCPClient] = None,
        max_recommendations: int = 5,
        validation_timeout_ms: int = 10000,
        enable_mcp_fallback: bool = True
    ):
        """
        Initialize the Locator Intelligence Agent.
        
        Args:
            mcp_client: Playwright MCP client for live browser validation
            max_recommendations: Maximum number of healing recommendations to generate
            validation_timeout_ms: Timeout for MCP validation requests
            enable_mcp_fallback: Fall back to static analysis if MCP unavailable
        """
        self.mcp_client = mcp_client
        self.max_recommendations = max_recommendations
        self.validation_timeout_ms = validation_timeout_ms
        self.enable_mcp_fallback = enable_mcp_fallback

    def analyze_locator(self, selenium_locator: str) -> LocatorAnalysis:
        """
        Analyze a single Selenium locator and convert to Playwright strategy.
        
        Args:
            selenium_locator: The original Selenium locator string (e.g., "By.id(\"foo\")")
            
        Returns:
            LocatorAnalysis with conversion results and recommendations
        """
        parsed = parse_selenium_locator(selenium_locator)
        
        if not parsed:
            return LocatorAnalysis(
                original_locator=selenium_locator,
                locator_type=LocatorType.CSS,
                target_value=selenium_locator,
                playwright_locator="",
                confidence_score=0.0,
                confidence_level=LocatorConfidence.UNKNOWN,
                is_valid=False,
                validation_error="Unable to parse locator",
                validation_method="none",
                recommendations=["Review and manually specify locator"]
            )
        
        locator_type = self._map_locator_type(parsed.get("type", "css"))
        target_value = parsed.get("value", "")
        playwright_locator = convert_locator_to_playwright(parsed)
        confidence_score = calculate_locator_confidence(parsed)
        confidence_level = self._score_to_level(confidence_score)
        
        recommendations = self._generate_locator_recommendations(
            locator_type, confidence_level, target_value
        )
        
        return LocatorAnalysis(
            original_locator=selenium_locator,
            locator_type=locator_type,
            target_value=target_value,
            playwright_locator=playwright_locator,
            confidence_score=confidence_score,
            confidence_level=confidence_level,
            is_valid=True,
            validation_error=None,
            validation_method="static",
            recommendations=recommendations
        )

    def validate_locator_live(
        self,
        locator: str,
        page_url: str,
        timeout_ms: Optional[int] = None
    ) -> Tuple[bool, Optional[str], Optional[Dict[str, Any]]]:
        """
        Validate a locator against the live browser using Playwright MCP.
        
        Args:
            locator: The Playwright locator to validate
            page_url: Target page URL
            timeout_ms: Maximum wait time in milliseconds
            
        Returns:
            Tuple of (is_valid, error_message, metadata)
        """
        if not self.mcp_client:
            logger.warning("MCP client not available for live validation")
            return False, "MCP client not configured", None
        
        if not self.mcp_client.is_available():
            logger.warning("MCP client is not available")
            return False, "MCP server unavailable", None
        
        timeout = timeout_ms or self.validation_timeout_ms
        
        try:
            result = self.mcp_client.validate_locator(
                locator=locator,
                page_url=page_url,
                timeout=timeout
            )
            
            found = result.get("found", False)
            error = result.get("error")
            metadata = {
                "matched_count": result.get("matched_count", 0),
                "element_info": result.get("element_info"),
                "page_title": result.get("page_title"),
                "validation_method": "mcp_live"
            }
            
            return found, error, metadata
            
        except Exception as e:
            logger.error(f"Locator validation failed: {e}")
            return False, str(e), None

    def generate_optimized_locator(
        self,
        element_info: Dict[str, Any],
        preferred_strategies: Optional[List[LocatorType]] = None
    ) -> str:
        """
        Generate an optimized Playwright locator based on element information.
        
        Args:
            element_info: Element attributes (role, label, placeholder, text, id, etc.)
            preferred_strategies: Ordered list of preferred locator types
            
        Returns:
            Optimized Playwright locator string
        """
        if preferred_strategies is None:
            preferred_strategies = [
                LocatorType.PLAYWRIGHT_GET_BY,
                LocatorType.ID,
                LocatorType.CSS,
                LocatorType.XPATH
            ]
        
        for strategy in preferred_strategies:
            locator = self._build_locator_for_strategy(element_info, strategy)
            if locator:
                return locator
        
        return ""

    def generate_locator_alternatives(
        self,
        original_locator: str,
        element_info: Optional[Dict[str, Any]] = None,
        max_alternatives: int = 3
    ) -> List[str]:
        """
        Generate alternative Playwright locators for a given Selenium locator.
        
        Args:
            original_locator: The original Selenium locator
            element_info: Optional element information for additional strategies
            max_alternatives: Maximum number of alternatives to generate
            
        Returns:
            List of alternative Playwright locator strings
        """
        alternatives = []
        
        parsed = parse_selenium_locator(original_locator)
        if not parsed:
            return alternatives
        
        base_locator = convert_locator_to_playwright(parsed)
        if base_locator:
            alternatives.append(base_locator)
        
        from .locator_utils import generate_locator_variants
        variants = generate_locator_variants(original_locator)
        
        for variant in variants[:max_alternatives - len(alternatives)]:
            if variant not in alternatives:
                alternatives.append(variant)
        
        if element_info:
            optimized = self.generate_optimized_locator(element_info)
            if optimized and optimized not in alternatives:
                alternatives.append(optimized)
        
        return alternatives[:max_alternatives]

    def analyze_test_case_locators(
        self,
        test_id: str,
        selenium_code: str,
        page_url: Optional[str] = None,
        run_live_validation: bool = True
    ) -> LocatorIntelligenceResult:
        """
        Analyze all locators in a Selenium test case.
        
        Args:
            test_id: Test case identifier
            selenium_code: Selenium test source code
            page_url: Target page URL for live validation
            run_live_validation: Whether to attempt MCP live validation
            
        Returns:
            LocatorIntelligenceResult with all locator analyses
        """
        locators = self._extract_locators_from_code(selenium_code)
        analyses = []
        evidence_items = []
        timestamp = datetime.utcnow().isoformat()
        
        for locator_str in locators:
            analysis = self.analyze_locator(locator_str)
            
            validation_method = "none"
            if run_live_validation and page_url and self.mcp_client:
                is_valid, error, metadata = self.validate_locator_live(
                    analysis.playwright_locator,
                    page_url
                )
                analysis.is_valid = is_valid
                analysis.validation_error = error
                validation_method = "mcp"
                
                evidence_items.append(Evidence(
                    id=f"locator_validation_{test_id}_{len(evidence_items)}",
                    type="LOCATOR_VALIDATION",
                    description=f"Live validation of '{locator_str}' -> '{analysis.playwright_locator}': {'PASS' if is_valid else 'FAIL'}",
                    source="playwright_mcp",
                    timestamp=timestamp
                ))
                
                if not is_valid:
                    alternatives = self.generate_locator_alternatives(locator_str)
                    analysis.alternative_locators = alternatives
                    
                    evidence_items.append(Evidence(
                        id=f"locator_alternatives_{test_id}_{len(evidence_items)}",
                        type="LOCATOR_ALTERNATIVES",
                        description=f"Generated {len(alternatives)} alternative locators for failed locator",
                        source="locator_intelligence_agent",
                        timestamp=timestamp
                    ))
            else:
                evidence_items.append(Evidence(
                    id=f"locator_static_{test_id}_{len(evidence_items)}",
                    type="LOCATOR_ANALYSIS",
                    description=f"Static analysis of '{locator_str}' -> '{analysis.playwright_locator}' (confidence: {analysis.confidence_score:.2f})",
                    source="locator_intelligence_agent",
                    timestamp=timestamp
                ))
            
            analysis.validation_method = validation_method
            analyses.append(analysis)
        
        healing_recommendations = self._generate_healing_recommendations(analyses)
        
        summary = self._calculate_summary(analyses)
        
        return LocatorIntelligenceResult(
            test_id=test_id,
            analysis_timestamp=timestamp,
            total_locators=len(analyses),
            valid_locators=sum(1 for a in analyses if a.is_valid),
            invalid_locators=sum(1 for a in analyses if not a.is_valid),
            locators=analyses,
            summary=summary,
            healing_recommendations=healing_recommendations,
            evidence=evidence_items
        )

    def _extract_locators_from_code(self, code: str) -> List[str]:
        """
        Extract locator strings from Selenium/Java code.
        
        Handles various Selenium locator patterns:
        - By.id(), By.name(), By.cssSelector(), By.xpath()
        - By.linkText(), By.partialLinkText(), By.className(), By.tagName()
        - @FindBy annotations
        - WebDriver.findElement() calls
        """
        locators = []
        
        patterns = [
            r'By\.(id|name|cssSelector|css|xpath|linkText|partialLinkText|className|tagName)\s*\(\s*["\']([^"\']+)["\']\s*\)',
            r'By\.\w+\s*\(\s*String\s+\w+\s*\)',
            r'@FindBy\s*\([^)]*(?:how\s*=\s*How\.)?(\w+)[^)]*(?:using\s*=\s*["\']([^"\']+)["\'])?[^)]*\)',
            r'WebDriverFindBy\s*\(\s*["\']([^"\']+)["\']\s*\)',
        ]
        
        for pattern in patterns:
            matches = re.finditer(pattern, code, re.IGNORECASE | re.MULTILINE)
            for match in matches:
                if len(match.groups()) >= 2:
                    locator_type = match.group(1).lower()
                    locator_value = match.group(2)
                    full_locator = f"By.{locator_type}('{locator_value}')"
                    if full_locator not in locators:
                        locators.append(full_locator)
                elif len(match.groups()) == 1:
                    pass
        
        return locators

    def _map_locator_type(self, selenium_type: str) -> LocatorType:
        """Map Selenium locator type string to LocatorType enum."""
        type_mapping = {
            "id": LocatorType.ID,
            "name": LocatorType.NAME,
            "css": LocatorType.CSS,
            "cssselector": LocatorType.CSS,
            "xpath": LocatorType.XPATH,
            "linktext": LocatorType.LINK_TEXT,
            "partiallinktext": LocatorType.PARTIAL_LINK_TEXT,
            "classname": LocatorType.CLASS_NAME,
            "tagname": LocatorType.TAG_NAME,
        }
        return type_mapping.get(selenium_type.lower(), LocatorType.CSS)

    def _score_to_level(self, score: float) -> LocatorConfidence:
        """Convert numeric confidence score to confidence level."""
        if score >= 0.8:
            return LocatorConfidence.HIGH
        elif score >= 0.5:
            return LocatorConfidence.MEDIUM
        elif score > 0:
            return LocatorConfidence.LOW
        return LocatorConfidence.UNKNOWN

    def _build_locator_for_strategy(
        self,
        element_info: Dict[str, Any],
        strategy: LocatorType
    ) -> Optional[str]:
        """Build a Playwright locator using the specified strategy."""
        if strategy == LocatorType.PLAYWRIGHT_GET_BY:
            if element_info.get("role"):
                return f'getByRole(AriaRole.{element_info["role"].upper()})'
            if element_info.get("label"):
                return f'getByLabel("{self._escape_string(element_info["label"])}")'
            if element_info.get("placeholder"):
                return f'getByPlaceholder("{self._escape_string(element_info["placeholder"])}")'
            if element_info.get("text"):
                return f'getByText("{self._escape_string(element_info["text"])}", {{exact: true}})'
            if element_info.get("title"):
                return f'getByTitle("{self._escape_string(element_info["title"])}")'
        
        elif strategy == LocatorType.ID:
            if element_info.get("id"):
                return f'#{self._escape_locator_value(element_info["id"])}'
        
        elif strategy == LocatorType.NAME:
            if element_info.get("name"):
                return f'[name="{self._escape_locator_value(element_info["name"])}"]'
        
        elif strategy == LocatorType.CSS:
            if element_info.get("tag") and element_info.get("class"):
                tag = element_info["tag"]
                classes = element_info["class"].split()
                class_selector = ".".join(classes)
                return f"{tag}.{class_selector}"
            elif element_info.get("css"):
                return element_info["css"]
        
        elif strategy == LocatorType.XPATH:
            if element_info.get("xpath"):
                return element_info["xpath"]
            if element_info.get("tag") and element_info.get("text"):
                tag = element_info["tag"]
                text = self._escape_xpath_string(element_info["text"])
                return f"//{tag}[contains(text(),'{text}')]"
        
        return None

    def _escape_string(self, value: str) -> str:
        """Escape special characters for Playwright string locators."""
        return value.replace('"', '\\"').replace("'", "\\'")

    def _escape_locator_value(self, value: str) -> str:
        """Escape special CSS characters in locator values."""
        special_chars = ['!', '"', '#', '$', '%', '&', "'", '(', ')', '*', '+', ',', ':', ';', '<', '=', '>', '@', '[', '\\', ']', '^', '`', '{', '|', '}', '~', ' ']
        for char in special_chars:
            if char in value:
                value = value.replace(char, f'\\{char}')
        return value

    def _escape_xpath_string(self, value: str) -> str:
        """Escape special XPath characters in string literals."""
        return value.replace("'", "'")

    def _generate_locator_recommendations(
        self,
        locator_type: LocatorType,
        confidence_level: LocatorConfidence,
        target_value: str
    ) -> List[str]:
        """Generate recommendations for improving a locator."""
        recommendations = []
        
        if confidence_level == LocatorConfidence.LOW:
            recommendations.append(
                "Consider using a more stable locator strategy (data-testid, role, label)"
            )
        
        if locator_type == LocatorType.XPATH:
            recommendations.append(
                "XPath detected. Consider replacing with CSS selector for better performance"
            )
            if target_value.startswith("//"):
                recommendations.append(
                    "Absolute XPath detected. Use relative XPath for better resilience"
                )
        
        if locator_type == LocatorType.CLASS_NAME:
            recommendations.append(
                "Class-based locators can be fragile. Consider using data-testid or semantic locators"
            )
        
        if not target_value:
            recommendations.append(
                "Empty locator value detected. Manual review required"
            )
        
        return recommendations

    def _calculate_summary(self, analyses: List[LocatorAnalysis]) -> Dict[str, Any]:
        """Calculate summary statistics from locator analyses."""
        confidence_counts = {level: 0 for level in LocatorConfidence}
        type_counts = {ltype.value: 0 for ltype in LocatorType}
        
        for analysis in analyses:
            confidence_counts[analysis.confidence_level] += 1
            type_counts[analysis.locator_type.value] += 1
        
        return {
            "total": len(analyses),
            "valid": sum(1 for a in analyses if a.is_valid),
            "invalid": sum(1 for a in analyses if not a.is_valid),
            "confidence": {
                "high": confidence_counts[LocatorConfidence.HIGH],
                "medium": confidence_counts[LocatorConfidence.MEDIUM],
                "low": confidence_counts[LocatorConfidence.LOW],
                "unknown": confidence_counts[LocatorConfidence.UNKNOWN],
            },
            "by_type": type_counts,
            "average_confidence": (
                sum(a.confidence_score for a in analyses) / len(analyses)
                if analyses else 0.0
            )
        }

    def _generate_healing_recommendations(
        self,
        analyses: List[LocatorAnalysis]
    ) -> List[Dict[str, Any]]:
        """Generate healing recommendations for failed or low-confidence locators."""
        recommendations = []
        
        for analysis in analyses:
            if not analysis.is_valid or analysis.confidence_level in [
                LocatorConfidence.LOW,
                LocatorConfidence.UNKNOWN
            ]:
                alternatives = self.generate_locator_alternatives(
                    analysis.original_locator,
                    max_alternatives=self.max_recommendations
                )
                
                if alternatives:
                    recommendations.append({
                        "test_locator": analysis.original_locator,
                        "current_playwright_locator": analysis.playwright_locator,
                        "validation_status": "PASS" if analysis.is_valid else "FAIL",
                        "confidence_score": analysis.confidence_score,
                        "recommended_alternatives": alternatives,
                        "rationale": (
                            "Low confidence locator strategy"
                            if analysis.confidence_level == LocatorConfidence.LOW
                            else "Locator validation failed"
                        ),
                        "priority": (
                            "high" if not analysis.is_valid
                            else "medium" if analysis.confidence_score < 0.5
                            else "low"
                        )
                    })
        
        recommendations.sort(
            key=lambda r: (
                {"high": 0, "medium": 1, "low": 2}.get(r["priority"], 3),
                -r["confidence_score"]
            )
        )
        
        return recommendations[:self.max_recommendations]

    def get_framework_locator_code(
        self,
        playwright_locator: str,
        framework_style: str = "page_object"
    ) -> str:
        """
        Generate framework-appropriate locator code.
        
        Args:
            playwright_locator: The Playwright locator string
            framework_style: Style of framework ('page_object', 'standalone', 'fixtures')
            
        Returns:
            Formatted locator code for the target framework
        """
        if framework_style == "page_object":
            return f'locator("{playwright_locator}")'
        elif framework_style == "standalone":
            return f'page.locator("{playwright_locator}")'
        elif framework_style == "fixtures":
            return f'this.{playwright_locator}'
        else:
            return f'locator("{playwright_locator}")'
</parameter>