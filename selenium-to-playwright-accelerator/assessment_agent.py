"""
Assessment Agent for Selenium-to-Playwright Migration Accelerator.

Analyzes Selenium test health, dependencies, locator strategies, and migration readiness.
Classifies tests and generates detailed assessment reports.
"""

import re
import hashlib
from datetime import datetime
from typing import Dict, List, Optional, Tuple, Any
from dataclasses import dataclass, field

from langchain.prompts import PromptTemplate
from langchain.output_parsers import PydanticOutputParser
from pydantic import BaseModel, Field

from migration_state import (
    Classification,
    Evidence,
    TestCase,
    MigrationPlan,
    ValidationResult,
    ValidationStep,
)


# Analysis Result Models
class LocatorAnalysis(BaseModel):
    """Analysis of locator strategies used in Selenium tests."""
    type: str = Field(description="Type of locator (ID, CSS, XPATH, NAME, etc.)")
    pattern: str = Field(description="The locator pattern/selector")
    reliability_score: float = Field(description="Score 0.0-1.0 indicating reliability")
    migratable: bool = Field(description="Whether this locator can be directly migrated")
    recommendation: str = Field(description="Suggested Playwright equivalent")


class DependencyAnalysis(BaseModel):
    """Analysis of test dependencies."""
    external_dependencies: List[str] = Field(default_factory=list)
    internal_dependencies: List[str] = Field(default_factory=list)
    shared_resources: List[str] = Field(default_factory=list)
    missing_dependencies: List[str] = Field(default_factory=list)
    version_conflicts: List[str] = Field(default_factory=list)


class ComplexityMetrics(BaseModel):
    """Metrics for test complexity assessment."""
    lines_of_code: int = Field(description="Total lines of code")
    cyclomatic_complexity: int = Field(description="Cyclomatic complexity score")
    page_object_usage: bool = Field(description="Whether Page Object pattern is used")
    data_driven_elements: int = Field(description="Number of data-driven test elements")
    waits_and_delays: int = Field(description="Number of explicit waits/delays")
    assertion_count: int = Field(description="Total assertions in test")
    conditional_logic_count: int = Field(description="Number of if/switch/ternary operators")


class ReadinessScore(BaseModel):
    """Overall migration readiness score."""
    total_score: float = Field(ge=0.0, le=100.0)
    locator_score: float = Field(ge=0.0, le=100.0)
    dependency_score: float = Field(ge=0.0, le=100.0)
    complexity_score: float = Field(ge=0.0, le=100.0)
    framework_score: float = Field(ge=0.0, le=100.0)


class AssessmentReport(BaseModel):
    """Complete assessment report for a Selenium test."""
    test_id: str
    classification: Classification
    readiness_score: ReadinessScore
    locator_analysis: List[LocatorAnalysis]
    dependency_analysis: DependencyAnalysis
    complexity_metrics: ComplexityMetrics
    recommendations: List[str]
    blockers: List[str]
    estimated_effort_hours: float
    confidence_level: str  # HIGH, MEDIUM, LOW


@dataclass
class AssessmentConfig:
    """Configuration for assessment agent."""
    min_reliability_threshold: float = 0.7
    max_complexity_threshold: int = 15
    require_page_objects: bool = False
    analyze_wait_strategies: bool = True
    check_async_patterns: bool = True


class AssessmentAgent:
    """
    Agent responsible for assessing Selenium tests for migration readiness.
    
    Capabilities:
    - Analyzes test health and quality metrics
    - Evaluates locator strategies for Playwright compatibility
    - Assesses dependencies and their migration complexity
    - Determines appropriate classification (RETAIN/MIGRATE/REBUILD/RETIRE)
    - Generates comprehensive assessment reports
    """

    def __init__(self, config: Optional[AssessmentConfig] = None, llm=None):
        """
        Initialize the Assessment Agent.
        
        Args:
            config: Assessment configuration options
            llm: Language model for analysis (optional)
        """
        self.config = config or AssessmentConfig()
        self.llm = llm

    def assess_test(
        self,
        test_case: TestCase,
        source_content: str,
    ) -> AssessmentReport:
        """
        Perform comprehensive assessment of a Selenium test.
        
        Args:
            test_case: Test case metadata
            source_content: Full Selenium source code
            
        Returns:
            AssessmentReport with complete analysis
        """
        # Step 1: Extract locator patterns
        locators = self._extract_locators(source_content)
        
        # Step 2: Analyze locator strategies
        locator_analysis = self._analyze_locators(locators)
        
        # Step 3: Analyze dependencies
        dependency_analysis = self._analyze_dependencies(source_content)
        
        # Step 4: Calculate complexity metrics
        complexity = self._calculate_complexity(source_content)
        
        # Step 5: Calculate readiness scores
        readiness = self._calculate_readiness_score(
            locator_analysis, dependency_analysis, complexity
        )
        
        # Step 6: Determine classification
        classification = self._determine_classification(
            readiness, dependency_analysis, complexity
        )
        
        # Step 7: Generate recommendations
        recommendations = self._generate_recommendations(
            locator_analysis, dependency_analysis, complexity
        )
        
        # Step 8: Identify blockers
        blockers = self._identify_blockers(
            locator_analysis, dependency_analysis, complexity
        )
        
        # Step 9: Estimate effort
        effort = self._estimate_effort(
            complexity, dependency_analysis, locator_analysis
        )
        
        # Step 10: Determine confidence
        confidence = self._determine_confidence(
            readiness, dependency_analysis, locator_analysis
        )
        
        return AssessmentReport(
            test_id=test_case.id,
            classification=classification,
            readiness_score=readiness,
            locator_analysis=locator_analysis,
            dependency_analysis=dependency_analysis,
            complexity_metrics=complexity,
            recommendations=recommendations,
            blockers=blockers,
            estimated_effort_hours=effort,
            confidence_level=confidence,
        )

    def _extract_locators(self, source: str) -> List[Dict[str, str]]:
        """Extract all locator patterns from Selenium source code."""
        locators = []
        
        # Pattern: By.id("..."), By.cssSelector("..."), etc.
        by_pattern = r'By\.(id|cssSelector|xpath|name|className|tagName|linkText|partialLinkText)\s*\(\s*["\']([^"\']+)["\']\s*\)'
        for match in re.finditer(by_pattern, source):
            locators.append({
                "type": match.group(1),
                "pattern": match.group(2),
                "line": source[:match.start()].count('\n') + 1,
            })
        
        # Pattern: driver.findElement(By...)
        find_pattern = r'findElement\s*\(\s*By\.(id|cssSelector|xpath|name|className|tagName|linkText|partialLinkText)\s*\(\s*["\']([^"\']+)["\']\s*\)\s*\)'
        for match in re.finditer(find_pattern, source):
            locators.append({
                "type": match.group(1),
                "pattern": match.group(2),
                "line": source[:match.start()].count('\n') + 1,
            })
        
        # Pattern: @FindBy annotation
        findby_pattern = r'@FindBy\s*\(\s*(?:how\s*=\s*How\.(\w+)[,\s]+)?(?:using\s*=\s*["\']([^"\']+)["\']\s*\)|([\w\s=]+))\)'
        for match in re.finditer(findby_pattern, source):
            loc_type = match.group(1) or "css"
            loc_pattern = match.group(2) or match.group(3) or ""
            if loc_pattern:
                locators.append({
                    "type": loc_type,
                    "pattern": loc_pattern.strip(),
                    "line": source[:match.start()].count('\n') + 1,
                })
        
        return locators

    def _analyze_locators(self, locators: List[Dict[str, str]]) -> List[LocatorAnalysis]:
        """Analyze extracted locators for Playwright compatibility."""
        analysis = []
        
        for locator in locators:
            loc_type = locator["type"].lower()
            pattern = locator["pattern"]
            
            # Determine reliability and migratability
            reliability, migratable, recommendation = self._evaluate_locator(
                loc_type, pattern
            )
            
            analysis.append(LocatorAnalysis(
                type=loc_type,
                pattern=pattern,
                reliability_score=reliability,
                migratable=migratable,
                recommendation=recommendation,
            ))
        
        return analysis

    def _evaluate_locator(
        self, loc_type: str, pattern: str
    ) -> Tuple[float, bool, str]:
        """Evaluate a single locator for reliability and migratability."""
        
        # ID locators - most reliable
        if loc_type == "id":
            if pattern.startswith("id=") or re.match(r'^[a-zA-Z][\w-]*$', pattern):
                return 0.95, True, f'locator("{pattern}") or #{"#" + pattern if not pattern.startswith("#") else pattern}'
            return 0.8, True, f'locator("#{pattern}")'
        
        # CSS selectors
        if loc_type == "cssselector" or loc_type == "css":
            reliability = 0.85 if self._is_stable_css(pattern) else 0.6
            return reliability, True, f'locator("{pattern}")'
        
        # XPath patterns
        if loc_type == "xpath":
            reliability = self._evaluate_xpath_reliability(pattern)
            migratable = True
            recommendation = f'locator(`{pattern}`)' if "`" not in pattern else f'locator("{pattern}")'
            
            # Warn about fragile xpaths
            if "//*[contains(" in pattern or "//*[position()" in pattern:
                migratable = False
                recommendation = "MIGRATE_WITH_REVIEW: Complex XPath - manual review required"
            
            return reliability, migratable, recommendation
        
        # Name locators
        if loc_type == "name":
            reliability = 0.8 if pattern else 0.5
            return reliability, True, f'locator(`[name="{pattern}"]`)'
        
        # Class name
        if loc_type == "classname":
            classes = pattern.split()
            reliability = 0.7 if len(classes) == 1 else 0.4
            return reliability, True, f'locator(".{classes[0]}")'
        
        # Link text
        if loc_type == "linktext":
            return 0.9, True, f'locator("text={pattern}")'
        
        # Partial link text
        if loc_type == " Partiallinktext":
            return 0.75, True, f'locator(`text={pattern}`)'
        
        # Tag name
        if loc_type == "tagname":
            return 0.5, False, f'locator("{pattern}") - Tag-only locators need context'
        
        return 0.3, False, "REVIEW_REQUIRED"

    def _is_stable_css(self, pattern: str) -> bool:
        """Check if CSS selector uses stable attributes."""
        stable_attrs = ['data-testid', 'data-test', 'data-qa', 'id', 'aria-label']
        unstable_patterns = [':nth-', ':eq(', '@class', 'contains(']
        
        for attr in stable_attrs:
            if attr in pattern:
                return True
        
        for unstable in unstable_patterns:
            if unstable in pattern:
                return False
        
        return len(pattern) < 100

    def _evaluate_xpath_reliability(self, pattern: str) -> float:
        """Evaluate XPath reliability based on pattern characteristics."""
        score = 0.7  # Base score
        
        # Preferable patterns
        if 'data-testid' in pattern or 'data-test' in pattern:
            score += 0.2
        if 'id=' in pattern or "[@id=" in pattern:
            score += 0.15
        if pattern.count('/') <= 4:  # Not too deep
            score += 0.1
        
        # Problematic patterns
        if '//*[contains(' in pattern or '//*[@class=' in pattern:
            score -= 0.2
        if '//div[' in pattern and pattern.count('//div') > 3:
            score -= 0.15
        if re.search(r'\[\d+\]', pattern):  # Indexed positions
            score -= 0.25
        
        return max(0.1, min(0.95, score))

    def _analyze_dependencies(self, source: str) -> DependencyAnalysis:
        """Analyze test dependencies."""
        analysis = DependencyAnalysis()
        
        # Import statements
        import_pattern = r'import\s+([\w.]+);?'
        for match in re.finditer(import_pattern, source):
            imp = match.group(1)
            
            if imp.startswith('org.openqa.selenium'):
                analysis.internal_dependencies.append(imp)
            elif imp.startswith('java.') or imp.startswith('javax.'):
                pass  # Standard library
            else:
                analysis.external_dependencies.append(imp)
        
        # Page Factory usage
        if 'PageFactory' in source:
            analysis.shared_resources.append("Selenium Page Factory")
        
        # TestNG/JUnit annotations
        if '@Test' in source:
            if 'org.testng' in source:
                analysis.external_dependencies.append("TestNG")
            elif 'org.junit' in source:
                analysis.external_dependencies.append("JUnit")
        
        # WebDriver types
        webdriver_pattern = r'WebDriver\s+(\w+)'
        for match in re.finditer(webdriver_pattern, source):
            analysis.internal_dependencies.append(f"WebDriver: {match.group(1)}")
        
        # External service calls
        if 'HttpClient' in source or 'RestTemplate' in source or 'okhttp' in source:
            analysis.external_dependencies.append("HTTP Client")
        
        # Database connections
        if 'Connection' in source and 'java.sql' in source:
            analysis.external_dependencies.append("JDBC")
        
        # File operations
        if re.search(r'FileInputStream|FileReader|Paths\.get', source):
            analysis.external_dependencies.append("File System Access")
        
        # Thread/Concurrency
        if re.search(r'Thread\.|ExecutorService|Semaphore', source):
            analysis.external_dependencies.append("Concurrency Utilities")
        
        return analysis

    def _calculate_complexity(self, source: str) -> ComplexityMetrics:
        """Calculate complexity metrics for the test."""
        lines = source.split('\n')
        
        return ComplexityMetrics(
            lines_of_code=len([l for l in lines if l.strip()]),
            cyclomatic_complexity=self._calculate_cyclomatic_complexity(source),
            page_object_usage=bool(re.search(r'PageFactory|@FindBy', source)),
            data_driven_elements=len(re.findall(r'@DataProvider|@Parameters', source)),
            waits_and_delays=len(re.findall(r'thread\.sleep|TimeUnit\.\w+\.sleep|driver\.manage\(\)\.timeouts\(\)|explicitWait', source, re.IGNORECASE)),
            assertion_count=len(re.findall(r'assert\w*|Assert\.|verify\w*|expect\.', source, re.IGNORECASE)),
            conditional_logic_count=len(re.findall(r'\bif\s*\(|\bswitch\s*\(|\bfor\s*\(|\bwhile\s*\(|\?\s*[^:]+:', source)),
        )

    def _calculate_cyclomatic_complexity(self, source: str) -> int:
        """Calculate basic cyclomatic complexity."""
        complexity = 1  # Base complexity
        
        # Decision points
        complexity += len(re.findall(r'\bif\s*\(', source))
        complexity += len(re.findall(r'\belse\s+if\s*\(', source))
        complexity += len(re.findall(r'\bwhile\s*\(', source))
        complexity += len(re.findall(r'\bfor\s*\(', source))
        complexity += len(re.findall(r'\bcase\s+\w+:', source))
        complexity += len(re.findall(r'\bcatch\s*\(', source))
        complexity += len(re.findall(r'\&\&|\|\|', source))
        complexity += len(re.findall(r'\?\s*\w+:', source))  # Ternary
        
        return complexity

    def _calculate_readiness_score(
        self,
        locators: List[LocatorAnalysis],
        deps: DependencyAnalysis,
        complexity: ComplexityMetrics,
    ) -> ReadinessScore:
        """Calculate overall migration readiness scores."""
        
        # Locator score
        if locators:
            avg_reliability = sum(l.reliability_score for l in locators) / len(locators)
            migratable_count = sum(1 for l in locators if l.migratable)
            migratable_ratio = migratable_count / len(locators)
            locator_score = (avg_reliability * 0.5 + migratable_ratio * 0.5) * 100
        else:
            locator_score = 50.0
        
        # Dependency score
        dep_score = 100.0
        dep_score -= len(deps.missing_dependencies) * 15
        dep_score -= len(deps.version_conflicts) * 20
        dep_score -= len(deps.external_dependencies) * 3
        dep_score = max(0.0, dep_score)
        
        # Complexity score (inverse - lower complexity is better)
        complexity_score = 100.0
        complexity_score -= (complexity.cyclomatic_complexity - 1) * 5
        complexity_score -= complexity.waits_and_delays * 5
        complexity_score -= complexity.conditional_logic_count * 3
        complexity_score += 20 if complexity.page_object_usage else 0
        complexity_score = max(0.0, min(100.0, complexity_score))
        
        # Framework score
        framework_score = 70.0
        if complexity.page_object_usage:
            framework_score += 15
        if complexity.data_driven_elements > 0:
            framework_score += 10
        if complexity.lines_of_code < 200:
            framework_score += 10
        framework_score = min(100.0, framework_score)
        
        # Total weighted score
        total = (
            locator_score * 0.35 +
            dep_score * 0.25 +
            complexity_score * 0.25 +
            framework_score * 0.15
        )
        
        return ReadinessScore(
            total_score=total,
            locator_score=locator_score,
            dependency_score=dep_score,
            complexity_score=complexity_score,
            framework_score=framework_score,
        )

    def _determine_classification(
        self,
        readiness: ReadinessScore,
        deps: DependencyAnalysis,
        complexity: ComplexityMetrics,
    ) -> Classification:
        """Determine the appropriate classification for the test."""
        
        # RETAIN: Test is not worth migrating (very low score, many blockers)
        if readiness.total_score < 20:
            return Classification.RETAIN
        
        # RETIRE: Test has too many issues or is obsolete
        if len(deps.missing_dependencies) > 3 or complexity.cyclomatic_complexity > 30:
            return Classification.RETIRE
        
        # REBUILD: Complex test that needs complete rewrite
        if (
            readiness.total_score < 50 or
            complexity.cyclomatic_complexity > 20 or
            (not complexity.page_object_usage and complexity.lines_of_code > 300)
        ):
            return Classification.REBUILD
        
        # RETAIN: Good test but doesn't need migration yet
        if readiness.total_score >= 80 and len(deps.external_dependencies) == 0:
            return Classification.RETAIN
        
        # MIGRATE: Standard migration candidate
        return Classification.MIGRATE

    def _generate_recommendations(
        self,
        locators: List[LocatorAnalysis],
        deps: DependencyAnalysis,
        complexity: ComplexityMetrics,
    ) -> List[str]:
        """Generate migration recommendations."""
        recommendations = []
        
        # Locator recommendations
        non_migratable = [l for l in locators if not l.migratable]
        if non_migratable:
            recommendations.append(
                f"Review {len(non_migratable)} non-migratable locators for manual conversion"
            )
        
        fragile_locators = [l for l in locators if l.reliability_score < 0.6]
        if fragile_locators:
            recommendations.append(
                f"Strengthen {len(fragile_locators)} fragile locators with data-testid attributes"
            )
        
        # Complexity recommendations
        if complexity.cyclomatic_complexity > 10:
            recommendations.append(
                "Consider refactoring complex conditional logic before migration"
            )
        
        if complexity.waits_and_delays > 5:
            recommendations.append(
                "Replace explicit waits with Playwright's auto-waiting and explicit expectations"
            )
        
        # Framework recommendations
        if not complexity.page_object_usage:
            recommendations.append(
                "Implement Page Object pattern in Playwright for better maintainability"
            )
        
        # Dependency recommendations
        if len(deps.external_dependencies) > 5:
            recommendations.append(
                "Audit external dependencies for Playwright equivalents"
            )
        
        return recommendations

    def _identify_blockers(
        self,
        locators: List[LocatorAnalysis],
        deps: DependencyAnalysis,
        complexity: ComplexityMetrics,
    ) -> List[str]:
        """Identify migration blockers."""
        blockers = []
        
        # Critical locator issues
        for locator in locators:
            if not locator.migratable:
                blockers.append(f"Non-migratable locator: {locator.type}={locator.pattern}")
        
        # Missing dependencies
        for missing in deps.missing_dependencies:
            blockers.append(f"Missing dependency: {missing}")
        
        # Version conflicts
        for conflict in deps.version_conflicts:
            blockers.append(f"Version conflict: {conflict}")
        
        # Extreme complexity
        if complexity.cyclomatic_complexity > 25:
            blockers.append(
                f"Extreme complexity (CC={complexity.cyclomatic_complexity}) requires rebuild"
            )
        
        return blockers

    def _estimate_effort(
        self,
        complexity: ComplexityMetrics,
        deps: DependencyAnalysis,
        locators: List[LocatorAnalysis],
    ) -> float:
        """Estimate migration effort in hours."""
        base_hours = 0.5  # Base effort
        
        # Complexity factor
        base_hours += complexity.cyclomatic_complexity * 0.1
        base_hours += complexity.lines_of_code * 0.01
        
        # Wait/delays conversion
        base_hours += complexity.waits_and_delays * 0.25
        
        # Locator review
        review_needed = sum(1 for l in locators if l.reliability_score < 0.7)
        base_hours += review_needed * 0.15
        
        # Dependency migration
        base_hours += len(deps.external_dependencies) * 0.2
        
        return round(base_hours, 1)

    def _determine_confidence(
        self,
        readiness: ReadinessScore,
        deps: DependencyAnalysis,
        locators: List[LocatorAnalysis],
    ) -> str:
        """Determine assessment confidence level."""
        factors = 0
        total = 4
        
        # High confidence indicators
        if readiness.total_score >= 70:
            factors += 1
        if len(deps.missing_dependencies) == 0:
            factors += 1
        if all(l.reliability_score >= 0.7 for l in locators):
            factors += 1
        if locators:  # Locators were found and analyzed
            factors += 1
        
        ratio = factors / total
        
        if ratio >= 0.75:
            return "HIGH"
        elif ratio >= 0.5:
            return "MEDIUM"
        else:
            return "LOW"

    def create_test_case_from_source(
        self,
        source_code: str,
        file_path: str,
        description: Optional[str] = None,
    ) -> TestCase:
        """Create a TestCase model from raw source code."""
        test_id = self._generate_test_id(source_code, file_path)
        
        return TestCase(
            id=test_id,
            description=description or self._extract_test_description(source_code),
            selenium_code=source_code,
            classification=Classification.MIGRATE,  # Default, will be updated by assessment
            created_at=datetime.utcnow().isoformat() + "Z",
            updated_at=datetime.utcnow().isoformat() + "Z",
        )

    def _generate_test_id(self, source: str, file_path: str) -> str:
        """Generate unique test ID from content hash and file path."""
        content_hash = hashlib.md5(source.encode()).hexdigest()[:8]
        filename = file_path.split('/')[-1].replace('.java', '')
        return f"TEST-{filename}-{content_hash}"

    def _extract_test_description(self, source: str) -> str:
        """Extract test description from JavaDoc or method name."""
        # Try JavaDoc first
        javadoc_match = re.search(r'/\*\*\s*\n\s*\*\s*(.+?)\n', source, re.DOTALL)
        if javadoc_match:
            return javadoc_match.group(1).strip()
        
        # Try TestNG/JUnit annotation
        test_match = re.search(r'@(?:Test|DataProvider)\s*\([^)]*description\s*=\s*["\']([^"\']+)["\']', source)
        if test_match:
            return test_match.group(1)
        
        # Fall back to method name
        method_match = re.search(r'public\s+(?:void|Test)\s+(\w+)\s*\(', source)
        if method_match:
            method_name = method_match.group(1)
            return method_name.replace('_', ' ').replace('test', '').strip()
        
        return "Unnamed test"


def create_assessment_agent(config: Optional[AssessmentConfig] = None) -> AssessmentAgent:
    """Factory function to create a configured Assessment Agent."""
    return AssessmentAgent(config=config)
</textarea>