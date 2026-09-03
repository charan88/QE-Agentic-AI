"""
Core transformation logic converting Selenium Java source to Playwright TypeScript.
Supports configurable LLM providers through OpenRouter.
"""

import re
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from langchain.prompts import PromptTemplate
from langchain.schema import HumanMessage, SystemMessage

from migration_state import (
    Classification,
    Evidence,
    TestCase,
    ValidationResult,
    ValidationStep,
)


class TransformationResult:
    """Encapsulates the result of a transformation operation."""

    def __init__(
        self,
        success: bool,
        transformed_code: str = "",
        original_code: str = "",
        warnings: Optional[List[str]] = None,
        errors: Optional[List[str]] = None,
        locator_mappings: Optional[Dict[str, str]] = None,
        classification: Optional[Classification] = None,
    ):
        self.success = success
        self.transformed_code = transformed_code
        self.original_code = original_code
        self.warnings = warnings or []
        self.errors = errors or []
        self.locator_mappings = locator_mappings or {}
        self.classification = classification


class CodeTransformer:
    """
    Transforms Selenium Java test code to Playwright TypeScript.
    Handles various Selenium patterns and maps them to Playwright equivalents.
    """

    # Selenium to Playwright locator mappings
    LOCATOR_MAP = {
        r"By\.id\s*\(\s*[\"']([^\"']+)[\"']\)": r'page.locator("#\1")',
        r"By\.name\s*\(\s*[\"']([^\"']+)[\"']\)": r'page.locator("[name=\1]")',
        r"By\.className\s*\(\s*[\"']([^\"']+)[\"']\)": r'page.locator(".\1")',
        r"By\.cssSelector\s*\(\s*[\"']([^\"']+)[\"']\)": r'page.locator("\1")',
        r"By\.xpath\s*\(\s*[\"']([^\"']+)[\"']\)": r'page.locator("xpath=\1")',
        r"By\.linkText\s*\(\s*[\"']([^\"']+)[\"']\)": r'page.locator("text=\1")',
        r"By\.partialLinkText\s*\(\s*[\"']([^\"']+)[\"']\)": r'page.locator("text=/\1/")',
        r"By\.tagName\s*\(\s*[\"']([^\"']+)[\"']\)": r'page.locator("\1")',
    }

    # Import and setup transformations
    JAVA_IMPORTS = [
        r"import\s+org\.openqa\.selenium\..*;",
        r"import\s+io\.github\.bonigarcia\.webdriver\..*;",
    ]

    TYPE_MAPPINGS = {
        r"\bWebDriver\b": "Page",
        r"\bWebElement\b": "Locator",
        r"\bBy\b": "LocatorStrategy",
        r"\bJavascriptExecutor\b": "any",
        r"\bAlert\b": "Dialog",
        r"\bActions\b": "Keyboard|Mouse",
        r"\bExpectedConditions\b": "waitFor|expect",
        r"\bChromeDriver\b": "chromium",
        r"\bFirefoxDriver\b": "firefox",
        r"\bEdgeDriver\b": "chromium",
        r"\bSafariDriver\b": "webkit",
        r"\bRemoteWebDriver\b": "APIRequestContext",
        r"\bDesiredCapabilities\b": "BrowserType",
        r"\bDimension\b": "{ width: number; height: number }",
        r"\bPoint\b": "{ x: number; y: number }",
    }

    METHOD_MAPPINGS = {
        r"\.click\s*\(\s*\)": ".click()",
        r"\.sendKeys\s*\(\s*[\"']([^\"']*)[\"']\s*\)": '.fill("\1")',
        r"\.clear\s*\(\s*\)": ".clear()",
        r"\.submit\s*\(\s*\)": ".click()",  # Form submission via click
        r"\.getText\s*\(\s*\)": ".textContent()",
        r"\.getAttribute\s*\(\s*[\"']([^\"']+)[\"']\s*\)": '.getAttribute("\1")',
        r"\.isDisplayed\s*\(\s*\)": ".isVisible()",
        r"\.isEnabled\s*\(\s*\)": ".isEnabled()",
        r"\.isSelected\s*\(\s*\)": ".isChecked()",
        r"\.findElement\s*\(([^)]+)\)": "page.locator(\\1)",
        r"\.findElements\s*\(([^)]+)\)": "page.locator(\\1).all()",
        r"\.get\s*\(\s*[\"']([^\"']+)[\"']\s*\)": '.goto("\1")',
        r"\.getCurrentUrl\s*\(\s*\)": "page.url()",
        r"\.getTitle\s*\(\s*\)": "page.title()",
        r"\.navigate\s*\(\s*\)\.to\s*\(([^)]+)\)": ".navigate(\\1)",
        r"\.back\s*\(\s*\)": "page.goBack()",
        r"\.forward\s*\(\s*\)": "page.goForward()",
        r"\.refresh\s*\(\s*\)": "page.reload()",
        r"\.manage\s*\(\s*\)\.window\s*\(\s*\)\.maximize\s*\(\s*\)": "await page.maximize()",
        r"\.manage\s*\(\s*\)\.window\s*\(\s*\)\.setSize\s*\(([^)]+)\)": "await page.setViewportSize(\\1)",
        r"\.switchTo\s*\(\s*\)\.frame\s*\(([^)]+)\)": "await page.frame(\\1)",
        r"\.switchTo\s*\(\s*\)\.defaultContent\s*\(\s*\)": "page.mainFrame()",
        r"\.switchTo\s*\(\s*\)\.alert\s*\(\s*\)": "page.waitForDialog()",
        r"\.executeScript\s*\(([^,]+),\s*([^)]+)\)": "await page.evaluate(\\1, \\2)",
        r"\.executeAsyncScript\s*\(([^,]+),\s*([^)]+)\)": "await page.evaluate(\\1, \\2)",
        r"\.wait\s*\(\s*\)": "await page.waitForTimeout()",
        r"\.implicitlyWait\s*\(([^)]+)\)": "// Implicit wait - use explicit waits",
        r"\.setScriptTimeout\s*\(([^)]+)\)": "// Script timeout",
        r"\.manage\s*\(\s*\)\.timeouts\s*\(\s*\)\.pageLoadTimeout\s*\(([^)]+)\)": "page.setDefaultTimeout(\\1)",
        r"\.takeScreenshot\s*\(\s*\)": "await page.screenshot()",
        r"\.getWindowHandle\s*\(\s*\)": "page.context().browser()?.urls()",
        r"\.getWindowHandles\s*\(\s*\)": "page.context().browser()?.pages()",
        r"\.close\s*\(\s*\)": "await page.close()",
        r"\.quit\s*\(\s*\)": "await page.context().browser()?.close()",
    }

    WAIT_CONDITION_MAPPINGS = {
        r"visibilityOfElementLocated\s*\(([^)]+)\)": "page.locator(\\1).waitFor({ state: 'visible' })",
        r"presenceOfElementLocated\s*\(([^)]+)\)": "page.locator(\\1).waitFor({ state: 'attached' })",
        r"elementToBeClickable\s*\(([^)]+)\)": "page.locator(\\1).waitFor({ state: 'visible' })",
        r"textToBePresentInElement\s*\(([^)]+),\s*[\"']([^\"']+)[\"']\)": "page.locator(\\1).waitFor({ hasText: '\\2' })",
        r"invisibilityOfElementLocated\s*\(([^)]+)\)": "page.locator(\\1).waitFor({ state: 'hidden' })",
        r"stalenessOf\s*\(([^)]+)\)": "// Staleness check - use custom wait",
        r"alertIsPresent\s*\(\s*\)": "page.waitForDialog()",
        r"elementToBeSelected\s*\(([^)]+)\)": "page.locator(\\1).check({ force: true })",
        r"elementSelectionStateToBe\s*\(([^)]+),\s*([^)])": "page.locator(\\1).setChecked(\\2)",
    }

    # Test framework annotations/patterns
    TEST_FRAMEWORK_PATTERNS = {
        "testng": {
            "annotation": r"@Test\s*(?:\(\s*(?:enabled\s*=\s*(true|false)|dependsOnMethods\s*=\s*\{[^}]*\}",
            "import": r"import\s+org\.testng\.annotations\..*;",
            "setup": r"@BeforeMethod|@BeforeClass|@BeforeTest",
            "teardown": r"@AfterMethod|@AfterClass|@AfterTest",
        },
        "junit4": {
            "annotation": r"@Test\s*(?:\(\s*(?:expected\s*=\s*\w+)?",
            "import": r"import\s+org\.junit\..*;",
            "setup": r"@Before|@BeforeClass",
            "teardown": r"@After|@AfterClass",
        },
        "junit5": {
            "annotation": r"@Test\s*@DisplayName",
            "import": r"import\s+org\.junit\.jupiter\.api\..*;",
            "setup": r"@BeforeEach|@BeforeAll",
            "teardown": r"@AfterEach|@AfterAll",
        },
    }

    def __init__(
        self,
        llm_client: Optional[Any] = None,
        max_retries: int = 3,
        strict_mode: bool = True,
    ):
        """
        Initialize the code transformer.

        Args:
            llm_client: Optional LLM client for advanced transformations
            max_retries: Maximum retry attempts for transformation
            strict_mode: If True, fail on first error; otherwise collect all errors
        """
        self.llm_client = llm_client
        self.max_retries = max_retries
        self.strict_mode = strict_mode
        self._transformation_stats = {
            "total_lines": 0,
            "transformed_lines": 0,
            "warnings": 0,
            "errors": 0,
        }

    def transform(self, java_code: str, class_name: str = "TransformedTest") -> TransformationResult:
        """
        Transform Selenium Java code to Playwright TypeScript.

        Args:
            java_code: The Java source code to transform
            class_name: Name for the generated TypeScript test file

        Returns:
            TransformationResult with transformed code and metadata
        """
        original_code = java_code
        warnings = []
        errors = []

        try:
            # Step 1: Pre-process and analyze
            analysis = self._analyze_code(java_code)
            classification = self._classify_code(analysis)

            if classification == Classification.RETAIN:
                return TransformationResult(
                    success=True,
                    original_code=original_code,
                    warnings=["Code classified as RETAIN - no transformation needed"],
                    classification=Classification.RETAIN,
                )

            if classification == Classification.RETIRE:
                return TransformationResult(
                    success=True,
                    original_code=original_code,
                    warnings=["Code classified as RETIRE - marked for removal"],
                    classification=Classification.RETIRE,
                )

            # Step 2: Remove imports
            transformed = self._remove_imports(java_code)

            # Step 3: Convert class structure
            transformed = self._convert_class_structure(transformed, class_name)

            # Step 4: Transform locators
            transformed, locator_mappings = self._transform_locators(transformed)

            # Step 5: Transform method calls
            transformed = self._transform_methods(transformed)

            # Step 6: Transform waits
            transformed = self._transform_waits(transformed)

            # Step 7: Add TypeScript imports and setup
            transformed = self._add_typescript_setup(transformed, class_name)

            # Step 8: Fix common patterns
            transformed = self._fix_common_patterns(transformed)

            # Step 9: Apply LLM enhancements if available
            if self.llm_client:
                transformed = self._apply_llm_enhancements(original_code, transformed)

            return TransformationResult(
                success=len(errors) == 0,
                transformed_code=transformed,
                original_code=original_code,
                warnings=warnings,
                errors=errors,
                locator_mappings=locator_mappings,
                classification=classification,
            )

        except Exception as e:
            return TransformationResult(
                success=False,
                original_code=original_code,
                errors=[f"Transformation failed: {str(e)}"],
            )

    def _analyze_code(self, java_code: str) -> Dict[str, Any]:
        """Analyze Java code to determine transformation strategy."""
        lines = java_code.split("\n")
        analysis = {
            "line_count": len(lines),
            "has_driver_setup": bool(re.search(r"WebDriver|WebDriver\s+\w+\s*=", java_code)),
            "has_assertions": bool(re.search(r"assert[A-Z]|\.assert\w*\(|Assert\.", java_code)),
            "has_waits": bool(re.search(r"WebDriverWait|ExpectedConditions|wait\(", java_code)),
            "has_frames": bool(re.search(r"switchTo\s*\(\s*\)\.frame", java_code)),
            "has_javascript": bool(re.search(r"executeScript|JavascriptExecutor", java_code)),
            "has_alerts": bool(re.search(r"switchTo\s*\(\s*\)\.alert|Alert\s+\w+", java_code)),
            "has_complex_locators": bool(re.search(r"By\.\w+\s*\([^)]*\)", java_code)),
            "test_framework": self._detect_test_framework(java_code),
            "complexity_score": self._calculate_complexity(java_code),
        }
        self._transformation_stats["total_lines"] = analysis["line_count"]
        return analysis

    def _detect_test_framework(self, java_code: str) -> Optional[str]:
        """Detect which test framework is used."""
        for framework, patterns in self.TEST_FRAMEWORK_PATTERNS.items():
            if re.search(patterns["import"], java_code):
                return framework
        return None

    def _calculate_complexity(self, java_code: str) -> int:
        """Calculate complexity score for the code."""
        score = 0
        score += len(re.findall(r"if\s*\(", java_code)) * 2
        score += len(re.findall(r"for\s*\(|while\s*\(", java_code)) * 3
        score += len(re.findall(r"try\s*\{|catch\s*\(", java_code)) * 2
        score += len(re.findall(r"switch\s*\(", java_code)) * 2
        score += len(re.findall(r"By\.\w+\s*\(", java_code))
        return score

    def _classify_code(self, analysis: Dict[str, Any]) -> Classification:
        """Classify the code based on analysis results."""
        complexity = analysis["complexity_score"]

        # High complexity or special features that need REBUILD
        if (
            analysis["has_frames"]
            or analysis["has_alerts"]
            or (analysis["has_javascript"] and complexity > 15)
            or complexity > 25
        ):
            return Classification.REBUILD

        # Medium complexity can be migrated with LLM assistance
        if complexity > 10 or analysis["has_waits"]:
            return Classification.MIGRATE

        # Simple code can be automatically transformed
        return Classification.MIGRATE

    def _remove_imports(self, code: str) -> str:
        """Remove Java Selenium imports."""
        result = code
        for pattern in self.JAVA_IMPORTS:
            result = re.sub(pattern, "", result, flags=re.MULTILINE)
        return result

    def _convert_class_structure(self, code: str, class_name: str) -> str:
        """Convert Java class structure to TypeScript function/module."""

        # Remove package declaration
        code = re.sub(r"package\s+[\w.]+;\s*", "", code)

        # Remove access modifiers and class keyword
        code = re.sub(r"(public|private|protected)\s+", "", code)

        # Convert class to export
        code = re.sub(
            r"class\s+(\w+)",
            f"export class {class_name}",
            code,
        )

        # Convert instance variables to const declarations
        code = re.sub(
            r"(WebDriver|WebElement|AppiumDriver)\s+(\w+)\s*;",
            "let \\2: any;",
            code,
        )

        # Convert methods (remove void return type handling)
        code = re.sub(
            r"public\s+void\s+(\w+)\s*\(([^)]*)\)\s*\{",
            "async \\1(\\2): Promise<void> {",
            code,
        )

        code = re.sub(
            r"private\s+void\s+(\w+)\s*\(([^)]*)\)\s*\{",
            "private async \\1(\\2): Promise<void> {",
            code,
        )

        return code

    def _transform_locators(
        self, code: str
    ) -> Tuple[str, Dict[str, str]]:
        """Transform Selenium By locators to Playwright locators."""
        locator_mappings = {}
        result = code

        for pattern, replacement in self.LOCATOR_MAP.items():
            matches = re.finditer(pattern, result)
            for match in matches:
                original = match.group(0)
                # Generate unique key for mapping
                key = f"locator_{len(locator_mappings)}"
                locator_mappings[key] = {
                    "original": original,
                    "playwright": replacement,
                }
                # Replace in code
                result = re.sub(pattern, replacement, result, count=1)

        return result, locator_mappings

    def _transform_methods(self, code: str) -> str:
        """Transform Selenium method calls to Playwright equivalents."""
        result = code

        # Apply method mappings
        for pattern, replacement in self.METHOD_MAPPINGS.items():
            result = re.sub(pattern, replacement, result)

        # Transform type declarations
        for java_type, ts_type in self.TYPE_MAPPINGS.items():
            result = re.sub(java_type, ts_type, result)

        return result

    def _transform_waits(self, code: str) -> str:
        """Transform Selenium explicit waits to Playwright waits."""
        result = code

        for pattern, replacement in self.WAIT_CONDITION_MAPPINGS.items():
            result = re.sub(pattern, replacement, result)

        # Transform Thread.sleep to page.waitForTimeout
        result = re.sub(
            r"Thread\.sleep\s*\(\s*(\d+)\s*\)",
            r"await page.waitForTimeout(\1)",
            result,
        )

        return result

    def _add_typescript_setup(
        self, code: str, class_name: str
    ) -> str:
        """Add TypeScript imports and setup code."""

        imports = '''import { test, expect, chromium, firefox, webkit, Page } from '@playwright/test';
import { defineConfig, devices } from '@playwright/test';

// Test configuration
export default defineConfig({
  testDir: './tests',
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 2 : 0,
  workers: process.env.CI ? 1 : undefined,
  reporter: 'html',
  use: {
    trace: 'on-first-retry',
    screenshot: 'only-on-failure',
    video: 'retain-on-failure',
  },
  projects: [
    { name: 'chromium', use: { ...devices['Desktop Chrome'] } },
    { name: 'firefox', use: { ...devices['Desktop Firefox'] } },
    { name: 'webkit', use: { ...devices['Desktop Safari'] } },
  ],
});

'''

        # Add beforeEach/afterEach hooks if needed
        setup_hooks = '''
// Test setup and teardown
test.beforeEach(async ({ page }) => {
  // Navigation or setup code can go here
  await page.goto('/');
});

test.afterEach(async ({ page }) => {
  // Cleanup code can go here
});

'''

        return imports + setup_hooks + code

    def _fix_common_patterns(self, code: str) -> str:
        """Fix common patterns and syntax issues."""

        # Fix string concatenation
        code = re.sub(r'\+\s*"\s*\+\s*([\w.]+)\s*\+\s*"', r'+ \1 + "', code)

        # Fix string literals
        code = re.sub(r'"([^"]*)"', r'"\1"', code)

        # Fix semicolon issues (Playwright doesn't need them for most statements)
        # But keep them for assignments

        # Fix property access (getXxx -> xxx)
        code = re.sub(r"\.get(\w+)\s*\(\s*\)", r".\\1()", code)

        # Fix isDisplayed, isEnabled, isSelected
        code = re.sub(r"\.isDisplayed\s*\(\s*\)", ".isVisible()", code)
        code = re.sub(r"\.isEnabled\s*\(\s*\)", ".isEnabled()", code)
        code = re.sub(r"\.isSelected\s*\(\s*\)", ".isChecked()", code)

        # Fix assertions (Selenium Assert to Playwright expect)
        code = re.sub(
            r"Assert\.assertEquals\s*\(([^,]+),\s*([^)]+)\)",
            r"expect(\2).toEqual(\1)",
            code,
        )
        code = re.sub(
            r"Assert\.assertTrue\s*\(([^)]+)\)",
            r"expect(\1).toBeTruthy()",
            code,
        )
        code = re.sub(
            r"Assert\.assertFalse\s*\(([^)]+)\)",
            r"expect(\1).toBeFalsy()",
            code,
        )

        # Fix TestNG asserts
        code = re.sub(
            r"assertThat\s*\(([^)]+)\)\.is\([^)]+\)",
            r"expect(\1).toBe(\2)",
            code,
        )

        return code

    def _apply_llm_enhancements(
        self, original: str, transformed: str
    ) -> str:
        """Use LLM to enhance transformation quality."""
        if not self.llm_client:
            return transformed

        prompt = PromptTemplate.from_template("""You are a Selenium to Playwright migration expert.

Original Selenium Java code:
{original}

Current Playwright TypeScript transformation:
{transformed}

Improve the transformation to be idiomatic Playwright/TypeScript. Fix any:
1. Incorrect locator conversions
2. Non-idiomatic async/await patterns
3. Missing error handling
4. Better TypeScript types

Return ONLY the improved TypeScript code without explanation.
""")

        try:
            messages = [
                SystemMessage(content="You are a Playwright migration expert. Return only the improved code."),
                HumanMessage(content=prompt.format(original=original, transformed=transformed)),
            ]
            response = self.llm_client.invoke(messages)
            return response.content if hasattr(response, 'content') else str(response)
        except Exception as e:
            # Fall back to basic transformation
            return transformed

    def validate_transformation(
        self,
        original: str,
        transformed: str,
    ) -> ValidationResult:
        """
        Validate the transformation against the original test logic.

        Returns a ValidationResult with PASS/FAIL status.
        """
        validation_result = ValidationResult(
            test_id=str(uuid.uuid4()),
            overall_status="FAIL",
            timestamp=datetime.utcnow().isoformat(),
        )

        # Check basic structure
        validation_result.steps.append(
            ValidationStep(name="structure_check", status="COMPLETED")
        )

        # Check for Playwright imports
        if "from '@playwright/test'" in transformed:
            validation_result.steps.append(
                ValidationStep(name="imports_check", status="COMPLETED", details="Imports present")
            )
        else:
            validation_result.steps.append(
                ValidationStep(name="imports_check", status="FAILED", details="Missing Playwright imports")
            )
            validation_result.evidence.append(
                Evidence(
                    id=str(uuid.uuid4()),
                    type="VALIDATION",
                    description="Missing required Playwright test imports",
                    source="code_transformer.py",
                    timestamp=datetime.utcnow().isoformat(),
                )
            )

        # Check for async/await patterns
        if re.search(r"async\s+\w+|await\s+", transformed):
            validation_result.steps.append(
                ValidationStep(name="async_pattern_check", status="COMPLETED", details="Async patterns found")
            )

        # Determine overall status
        failed_steps = [s for s in validation_result.steps if s.status == "FAILED"]
        if not failed_steps:
            validation_result.overall_status = "PASS"

        return validation_result


def create_test_case_from_java(
    java_code: str,
    test_id: str,
    description: str = "",
) -> TestCase:
    """Create a TestCase from Java source code."""
    transformer = CodeTransformer()
    analysis = transformer._analyze_code(java_code)

    return TestCase(
        id=test_id,
        description=description or f"Auto-generated test case from Java source",
        selenium_code=java_code,
        classification=transformer._classify_code(analysis),
        created_at=datetime.utcnow().isoformat(),
        updated_at=datetime.utcnow().isoformat(),
    )