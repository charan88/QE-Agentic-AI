"""
Transformation Agent - Selenium/Java to Playwright/TypeScript Migration

This agent orchestrates the transformation of Selenium test code to Playwright
test code, including locator mapping and code structure conversion.
"""

import logging
import re
from enum import Enum
from typing import Any, Dict, List, Optional, Union

from langchain.prompts import ChatPromptTemplate
from langchain.schema import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from .migration_state import (
    Classification,
    Evidence,
    TestCase,
    TransformationStatus,
    ValidationResult,
    ValidationStep,
)
from .code_transformer import CodeTransformer
from .locator_utils import (
    extract_locators,
    map_locator_strategy,
    validate_locator,
    LOCATOR_PATTERN_MAP,
)

logger = logging.getLogger(__name__)


class TransformationInput(BaseModel):
    """Input schema for transformation tasks."""
    test_case: TestCase
    context: Dict[str, Any] = Field(default_factory=dict)
    use_llm_assist: bool = Field(default=True, description="Enable LLM assistance for complex transformations")


class TransformationOutput(BaseModel):
    """Output schema for transformation results."""
    test_id: str
    original_code: str
    transformed_code: str
    locator_mappings: List[Dict[str, str]] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)
    errors: List[str] = Field(default_factory=list)
    transformation_status: str = "pending"
    evidence: List[Evidence] = Field(default_factory=list)
    complexity_score: int = Field(default=0)
    requires_human_review: bool = Field(default=False)


class TransformabilityAnalysis(BaseModel):
    """Analysis of how transformable a Selenium test is."""
    test_id: str
    complexity_score: int = Field(ge=0, le=10)
    estimated_effort: str  # LOW, MEDIUM, HIGH, VERY_HIGH
    concerns: List[str] = Field(default_factory=list)
    recommendations: List[str] = Field(default_factory=list)
    locators_detected: int = 0
    patterns_detected: List[str] = Field(default_factory=list)
    transformable: bool = True


class TransformationAgent:
    """
    Agent responsible for transforming Selenium/Java code to Playwright/TypeScript.
    
    This agent:
    - Analyzes Selenium test complexity and transformability
    - Extracts and maps locators to Playwright equivalents
    - Transforms code structure (imports, methods, assertions)
    - Validates transformed code
    - Supports both direct and LLM-assisted transformation
    - Collects evidence for compliance and debugging
    """
    
    # Selenium patterns that require special handling
    COMPLEX_PATTERNS = [
        ("JavaScriptExecutor", "JavaScript execution requires manual review"),
        ("Actions ", "Action chains need special handling"),
        ("Thread.sleep", "Fixed delays should be replaced with dynamic waits"),
        ("Alert", "Alert handling differs between frameworks"),
        ("WebElement", "Element handling patterns differ"),
        ("ChromeDriver", "Browser-specific code needs abstraction"),
        ("FirefoxDriver", "Browser-specific code needs abstraction"),
        ("DesiredCapabilities", "Capabilities API has changed"),
        ("TakeScreenshot", "Screenshots have different API"),
    ]
    
    # Code patterns that indicate transformation difficulty
    DIFFICULTY_INDICATORS = {
        r'\.executeScript\(': 2,
        r'\.perform\(\)': 2,
        r'\.build\(\)': 1,
        r'Thread\.sleep': 1,
        r'\.switchTo\(\)': 2,
        r'ExpectedConditions': 2,
        r'By\.\w+\(': 0,  # Basic locator, easy to transform
        r'\.findElement\(': 0,  # Standard Selenium, straightforward
    }
    
    def __init__(
        self,
        llm: Optional[Any] = None,
        code_transformer: Optional[CodeTransformer] = None,
        max_locators_per_test: int = 50,
        require_human_approval: bool = False,
        config: Optional[Dict[str, Any]] = None,
    ):
        """
        Initialize the Transformation Agent.
        
        Args:
            llm: Language model for assisted transformations
            code_transformer: CodeTransformer instance for direct transformation
            max_locators_per_test: Maximum locators to process per test
            require_human_approval: Require approval before modifying code
            config: Additional configuration options
        """
        self.llm = llm
        self.code_transformer = code_transformer or CodeTransformer()
        self.max_locators_per_test = max_locators_per_test
        self.require_human_approval = require_human_approval
        self.config = config or {}
        self._setup_logging()
        
        # Transformation statistics
        self._stats = {
            "total": 0,
            "successful": 0,
            "failed": 0,
            "requires_review": 0,
        }
        
        logger.info("TransformationAgent initialized")
    
    def _setup_logging(self) -> None:
        """Configure logging for transformation operations."""
        if not logging.getLogger().handlers:
            logging.basicConfig(
                level=logging.INFO,
                format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
            )
    
    def analyze_transformability(self, test_case: TestCase) -> TransformabilityAnalysis:
        """
        Analyze the complexity and feasibility of transforming Selenium code.
        
        Args:
            test_case: TestCase to analyze
            
        Returns:
            TransformabilityAnalysis with complexity and recommendations
        """
        selenium_code = test_case.selenium_code
        complexity_score = 0
        concerns = []
        recommendations = []
        patterns_detected = []
        
        # Count lines of code
        lines = selenium_code.split("\n")
        line_count = len([l for l in lines if l.strip() and not l.strip().startswith("//")])
        
        if line_count > 300:
            complexity_score += 2
            concerns.append(f"Large test file ({line_count} lines) may require chunked transformation")
        
        # Detect complex patterns
        for pattern, concern in self.COMPLEX_PATTERNS:
            if pattern in selenium_code:
                complexity_score += 2
                concerns.append(concern)
                patterns_detected.append(pattern.strip())
        
        # Calculate complexity from difficulty indicators
        for pattern, weight in self.DIFFICULTY_INDICATORS.items():
            matches = len(re.findall(pattern, selenium_code))
            complexity_score += matches * weight
        
        # Extract and count locators
        locators = extract_locators(selenium_code)
        locator_count = len(locators)
        
        if locator_count > self.max_locators_per_test:
            complexity_score += 1
            concerns.append(f"High locator count ({locator_count})")
        
        # Determine estimated effort
        if complexity_score <= 3:
            estimated_effort = "LOW"
            recommendations.append("Direct transformation should succeed")
        elif complexity_score <= 6:
            estimated_effort = "MEDIUM"
            recommendations.append("Transformation likely with minor issues")
        elif complexity_score <= 9:
            estimated_effort = "HIGH"
            recommendations.append("Transformation may require manual review")
            if not self.require_human_approval:
                recommendations.append("Consider enabling human approval gate")
        else:
            estimated_effort = "VERY_HIGH"
            recommendations.append("Manual transformation recommended")
            concerns.append("Test may be better suited for REBUILD classification")
        
        # Check classification-based recommendations
        if test_case.classification == Classification.REBUILD:
            recommendations.append("Classification is REBUILD - manual rewrite may be more effective")
            transformable = complexity_score <= 6
        elif test_case.classification == Classification.RETIRE:
            recommendations.append("Classification is RETIRE - consider skipping transformation")
            transformable = False
        else:
            transformable = complexity_score <= 9
        
        # Check for async/await readiness
        if "Future" in selenium_code or "CompletableFuture" in selenium_code:
            patterns_detected.append("Async Java patterns")
            complexity_score += 1
        
        return TransformabilityAnalysis(
            test_id=test_case.id,
            complexity_score=min(complexity_score, 10),
            estimated_effort=estimated_effort,
            concerns=concerns,
            recommendations=recommendations,
            locators_detected=locator_count,
            patterns_detected=patterns_detected,
            transformable=transformable,
        )
    
    def _map_all_locators(
        self,
        selenium_code: str,
        context: Dict[str, Any],
    ) -> List[Dict[str, str]]:
        """
        Extract and map all locators from Selenium code to Playwright.
        
        Args:
            selenium_code: Original Selenium code
            context: Additional context for locator mapping
            
        Returns:
            List of locator mappings
        """
        locators = extract_locators(selenium_code)
        mappings = []
        
        for locator in locators[: self.max_locators_per_test]:
            mapped = map_locator_strategy(locator, context)
            validation = validate_locator(mapped)
            
            mapping = {
                "original": locator,
                "mapped": mapped,
                "strategy": validation.get("strategy", "unknown"),
                "valid": validation.get("valid", False),
            }
            mappings.append(mapping)
        
        return mappings
    
    def _validate_transformed_code(
        self,
        transformed_code: str,
        locator_mappings: List[Dict[str, str]],
    ) -> Dict[str, Any]:
        """
        Validate the transformed Playwright code for basic correctness.
        
        Args:
            transformed_code: Generated Playwright TypeScript code
            locator_mappings: Locator mappings used
            
        Returns:
            Validation result with issues list
        """
        issues = []
        warnings = []
        
        # Basic syntax checks
        if not transformed_code.strip():
            issues.append("Transformed code is empty")
            return {"valid": False, "issues": issues, "warnings": warnings}
        
        # Check for Playwright-specific imports
        has_imports = re.search(r"import\s+.*from\s+['\"]@playwright", transformed_code)
        if not has_imports:
            issues.append("Missing Playwright imports")
        
        # Check for test function
        has_test = re.search(r"(test|it)\s*\(", transformed_code)
        if not has_test:
            warnings.append("No test function detected - may be a helper file")
        
        # Check for page import/usage
        has_page = re.search(r"(page|Page)\b", transformed_code)
        if not has_page and "page." not in transformed_code.lower():
            warnings.append("No page object usage detected")
        
        # Validate locator mappings are referenced
        mapped_locators = [m["mapped"] for m in locator_mappings if m.get("mapped")]
        for mapped_locator in mapped_locators[:5]:  # Check first 5
            # Look for locator usage patterns
            if (
                not re.search(rf'locator\(["\'].*{re.escape(mapped_locator.lstrip("./#[]"))}', transformed_code)
                and not re.search(rf'getBy\w+\(["\'{mapped_locator}', transformed_code)
                and mapped_locator not in transformed_code
            ):
                warnings.append(f"Mapped locator may not be used: {mapped_locator}")
        
        return {
            "valid": len(issues) == 0,
            "issues": issues,
            "warnings": warnings,
        }
    
    def transform(self, input_data: TransformationInput) -> TransformationOutput:
        """
        Execute complete transformation pipeline on a test case.
        
        Args:
            input_data: TransformationInput containing test_case and context
            
        Returns:
            TransformationOutput with transformed code and metadata
        """
        test_case = input_data.test_case
        self._stats["total"] += 1
        
        logger.info(f"Starting transformation for test case: {test_case.id}")
        
        # Initialize output
        output = TransformationOutput(
            test_id=test_case.id,
            original_code=test_case.selenium_code,
            transformed_code="",
            transformation_status="pending",
        )
        
        # Add evidence for start
        output.evidence.append(
            Evidence(
                id=f"transform-start-{test_case.id}",
                type="TRANSFORMATION_START",
                description=f"Transformation initiated for test {test_case.id}",
                source="transformation_agent",
            )
        )
        
        try:
            # Step 1: Analyze transformability
            analysis = self.analyze_transformability(test_case)
            output.complexity_score = analysis.complexity_score
            output.warnings.extend(analysis.concerns)
            output.evidence.append(
                Evidence(
                    id=f"analysis-{test_case.id}",
                    type="TRANSFORMABILITY_ANALYSIS",
                    description=f"Complexity score: {analysis.complexity_score}, Effort: {analysis.estimated_effort}",
                    source="transformation_agent",
                )
            )
            
            # Step 2: Map locators
            locator_mappings = self._map_all_locators(
                test_case.selenium_code,
                input_data.context,
            )
            output.locator_mappings = locator_mappings
            
            # Step 3: Transform code
            if self.llm and input_data.use_llm_assist:
                # Use LLM-assisted transformation for complex cases
                transformed_code = self._transform_with_llm(
                    test_case,
                    locator_mappings,
                    input_data.context,
                )
            else:
                # Use direct transformation
                transformed_code = self.code_transformer.transform(
                    test_case.selenium_code,
                    locator_mappings,
                    test_case.description,
                )
            
            output.transformed_code = transformed_code
            
            # Step 4: Validate transformed code
            validation = self._validate_transformed_code(
                transformed_code,
                locator_mappings,
            )
            output.warnings.extend(validation["warnings"])
            
            if validation["valid"]:
                output.transformation_status = "completed"
                self._stats["successful"] += 1
            else:
                output.transformation_status = "failed"
                output.errors.extend(validation["issues"])
                self._stats["failed"] += 1
            
            # Determine if human review is required
            output.requires_human_review = (
                len(output.errors) > 0
                or analysis.complexity_score > 6
                or len(analysis.concerns) > 2
            )
            
            if output.requires_human_review:
                self._stats["requires_review"] += 1
            
            # Add completion evidence
            output.evidence.append(
                Evidence(
                    id=f"transform-complete-{test_case.id}",
                    type="TRANSFORMATION_COMPLETE",
                    description=f"Transformation status: {output.transformation_status}",
                    source="transformation_agent",
                )
            )
            
            logger.info(
                f"Transformation completed for {test_case.id}: {output.transformation_status}"
            )
            
        except Exception as e:
            logger.error(f"Transformation failed for {test_case.id}: {str(e)}")
            output.transformation_status = "error"
            output.errors.append(str(e))
            self._stats["failed"] += 1
            
            output.evidence.append(
                Evidence(
                    id=f"transform-error-{test_case.id}",
                    type="TRANSFORMATION_ERROR",
                    description=f"Transformation error: {str(e)}",
                    source="transformation_agent",
                )
            )
        
        return output
    
    def _transform_with_llm(
        self,
        test_case: TestCase,
        locator_mappings: List[Dict[str, str]],
        context: Dict[str, Any],
    ) -> str:
        """
        Use LLM to assist with transformation.
        
        Args:
            test_case: TestCase to transform
            locator_mappings: Pre-computed locator mappings
            context: Additional context
            
        Returns:
            Transformed TypeScript code
        """
        if not self.llm:
            return self.code_transformer.transform(
                test_case.selenium_code,
                locator_mappings,
                test_case.description,
            )
        
        # Build locator mapping table for the prompt
        locator_table = "\n".join(
            f"- {m['original']} -> {m['mapped']}" for m in locator_mappings[:20]
        )
        
        prompt = ChatPromptTemplate.from_messages(
            [
                SystemMessage(
                    content="""You are an expert in migrating Selenium/Java tests to Playwright/TypeScript.
                    
Transform the provided Selenium test code to Playwright TypeScript following these rules:

1. IMPORTS: Convert to Playwright imports (test, expect, locator, etc.)
2. LOCATORS: Use Playwright locators (page.locator(), getByRole, getByText, etc.)
3. WAITS: Replace explicit waits with Playwright auto-waiting or page.waitForSelector()
4. ASSERTIONS: Convert to Playwright expect() assertions
5. METHODS: Replace driver.* with page.* methods
6. SELECTORS: Convert By strategies to Playwright locator syntax
7. STRUCTURE: Use async/await and proper test() structure

Use the provided locator mappings. Return ONLY the TypeScript code, no explanations."""
                ),
                HumanMessage(
                    content=f"""Test Description: {test_case.description}

Locator Mappings:
{locator_table}

Selenium Code:
```{test_case.selenium_code}
```

Playwright TypeScript:"""
                ),
            ]
        )
        
        try:
            response = self.llm.invoke(prompt.format_messages())
            return response.content if hasattr(response, "content") else str(response)
        except Exception as e:
            logger.warning(f"LLM transformation failed, using direct transform: {e}")
            return self.code_transformer.transform(
                test_case.selenium_code,
                locator_mappings,
                test_case.description,
            )
    
    def batch_transform(
        self,
        test_cases: List[TestCase],
        use_llm: bool = True,
    ) -> List[TransformationOutput]:
        """
        Transform multiple test cases in batch.
        
        Args:
            test_cases: List of TestCase objects to transform
            use_llm: Whether to use LLM assistance
            
        Returns:
            List of TransformationOutput objects
        """
        results = []
        
        for test_case in test_cases:
            logger.info(f"Batch transforming test case: {test_case.id}")
            
            input_data = TransformationInput(
                test_case=test_case,
                context={"batch_mode": True, "batch_size": len(test_cases)},
                use_llm_assist=use_llm,
            )
            
            result = self.transform(input_data)
            results.append(result)
        
        return results
    
    def get_stats(self) -> Dict[str, int]:
        """Get transformation statistics."""
        return self._stats.copy()
    
    def reset_stats(self) -> None:
        """Reset transformation statistics."""
        self._stats = {
            "total": 0,
            "successful": 0,
            "failed": 0,
            "requires_review": 0,
        }


# ============================================================================
# LangGraph Integration
# ============================================================================


def create_transformation_state(
    test_case: TestCase,
    context: Optional[Dict[str, Any]] = None,
    use_llm: bool = True,
) -> Dict[str, Any]:
    """
    Create initial state for transformation workflow.
    
    Args:
        test_case: TestCase to transform
        context: Additional context
        use_llm: Whether to use LLM assistance
        
    Returns:
        Initial state dictionary
    """
    return {
        "current_test_case": test_case.model_dump() if hasattr(test_case, "model_dump") else test_case,
        "context": context or {},
        "use_llm": use_llm,
        "transformed_code": None,
        "locator_mappings": [],
        "transformation_status": None,
        "transformation_output": None,
        "validation_result": None,
        "evidence": [],
        "errors": [],
    }


def transformation_node(state: Dict[str, Any]) -> Dict[str, Any]:
    """
    LangGraph node function for transformation.
    
    This node:
    - Retrieves current test case from state
    - Creates TransformationInput
    - Executes transformation
    - Updates state with results
    
    Args:
        state: Current LangGraph state
        
    Returns:
        Updated state with transformation results
    """
    from .migration_state import TestCase
    
    logger.info("Executing transformation node")
    
    # Extract test case from state
    test_case_dict = state.get("current_test_case")
    if not test_case_dict:
        state["errors"] = state.get("errors", []) + ["No test case in state"]
        state["transformation_status"] = "error"
        return state
    
    try:
        test_case = TestCase(**test_case_dict)
    except Exception as e:
        state["errors"] = state.get("errors", []) + [f"Invalid test case: {e}"]
        state["transformation_status"] = "error"
        return state
    
    # Create transformation input
    input_data = TransformationInput(
        test_case=test_case,
        context=state.get("context", {}),
        use_llm_assist=state.get("use_llm", True),
    )
    
    # Execute transformation
    agent = TransformationAgent(
        llm=state.get("llm"),
        require_human_approval=state.get("require_human_approval", False),
    )
    
    output = agent.transform(input_data)
    
    # Update state
    state["transformed_code"] = output.transformed_code
    state["locator_mappings"] = output.locator_mappings
    state["transformation_output"] = output.model_dump()
    state["transformation_status"] = output.transformation_status
    state["evidence"] = state.get("evidence", []) + [e.model_dump() for e in output.evidence]
    state["errors"] = state.get("errors", []) + output.errors
    
    if output.errors:
        state["requires_healing"] = True
    
    logger.info(f"Transformation node completed: {output.transformation_status}")
    
    return state


def transformability_analysis_node(state: Dict[str, Any]) -> Dict[str, Any]:
    """
    LangGraph node for analyzing test transformability.
    
    Args:
        state: Current LangGraph state
        
    Returns:
        Updated state with analysis results
    """
    from .migration_state import TestCase
    
    logger.info("Executing transformability analysis node")
    
    test_case_dict = state.get("current_test_case")
    if not test_case_dict:
        state["errors"] = state.get("errors", []) + ["No test case for analysis"]
        return state
    
    test_case = TestCase(**test_case_dict)
    
    agent = TransformationAgent()
    analysis = agent.analyze_transformability(test_case)
    
    state["transformability_analysis"] = analysis.model_dump()
    state["complexity_score"] = analysis.complexity_score
    state["estimated_effort"] = analysis.estimated_effort
    state["recommendations"] = analysis.recommendations
    
    logger.info(
        f"Transformability analysis: score={analysis.complexity_score}, "
        f"effort={analysis.estimated_effort}, transformable={analysis.transformable}"
    )
    
    return state


def should_use_llm(state: Dict[str, Any]) -> str:
    """
    Conditional routing for LLM-assisted transformation.
    
    Args:
        state: Current LangGraph state
        
    Returns:
        Routing decision: "use_llm" or "direct_transform"
    """
    complexity = state.get("complexity_score", 0)
    use_llm = state.get("use_llm", True)
    
    # Use LLM for complex transformations or when explicitly enabled
    if use_llm and complexity >= 4:
        return "use_llm"
    
    return "direct_transform"


def llm_transformation_node(state: Dict[str, Any]) -> Dict[str, Any]:
    """
    LangGraph node for LLM-assisted transformation.
    
    Args:
        state: Current LangGraph state with 'llm' and 'current_test_case'
        
    Returns:
        Updated state with LLM-assisted transformation results
    """
    from .migration_state import TestCase
    
    logger.info("Executing LLM-assisted transformation node")
    
    llm = state.get("llm")
    test_case_dict = state.get("current_test_case")
    
    if not llm:
        logger.warning("No LLM available, falling back to direct transformation")
        return transformation_node(state)
    
    if not test_case_dict:
        state["errors"] = state.get("errors", []) + ["Missing test case"]
        return state
    
    test_case = TestCase(**test_case_dict)
    
    agent = TransformationAgent(llm=llm)
    
    input_data = TransformationInput(
        test_case=test_case,
        context=state.get("context", {}),
        use_llm_assist=True,
    )
    
    output = agent.transform(input_data)
    
    state["transformed_code"] = output.transformed_code
    state["locator_mappings"] = output.locator_mappings
    state["transformation_output"] = output.model_dump()
    state["transformation_status"] = output.transformation_status
    state["evidence"] = state.get("evidence", []) + [e.model_dump() for e in output.evidence]
    
    return state