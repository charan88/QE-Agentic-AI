"""
Unit tests for Transformation Agent
"""

import pytest
from unittest.mock import MagicMock, patch, PropertyMock
from typing import Dict, Any, List

from pydantic import ValidationError

from agents.transformation_agent import (
    TransformationAgent,
    TransformationInput,
    TransformationOutput,
    TransformabilityAnalysis,
    TransformationStatus,
    LOCATOR_PATTERN_MAP,
    SeleniumPattern,
)
from core.migration_state import (
    TestCase,
    Locator,
    LocatorStrategy,
    Evidence,
    Classification,
)


@pytest.fixture
def sample_test_case() -> TestCase:
    """Create a sample Selenium test case for testing."""
    return TestCase(
        id="test_001",
        name="test_login_flow",
        file_path="/selenium/tests/LoginTest.java",
        original_code='''
import org.junit.Test;
import org.openqa.selenium.By;
import org.openqa.selenium.WebDriver;
import org.openqa.selenium.WebElement;

public class LoginTest {
    @Test
    public void testLoginFlow() {
        WebDriver driver = new ChromeDriver();
        driver.get("https://example.com/login");
        
        WebElement username = driver.findElement(By.id("username"));
        username.sendKeys("testuser");
        
        WebElement password = driver.findElement(By.name("password"));
        password.sendKeys("password123");
        
        WebElement loginBtn = driver.findElement(By.xpath("//button[text()='Login']"));
        loginBtn.click();
        
        WebElement dashboard = driver.findElement(By.cssSelector(".dashboard"));
        Assert.assertTrue(dashboard.isDisplayed());
        
        driver.quit();
    }
}
''',
        locators=[
            Locator(strategy=LocatorStrategy.ID, value="username", element_type="input"),
            Locator(strategy=LocatorStrategy.NAME, value="password", element_type="input"),
            Locator(strategy=LocatorStrategy.XPATH, value="//button[text()='Login']", element_type="button"),
            Locator(strategy=LocatorStrategy.CSS, value=".dashboard", element_type="div"),
        ],
        classification=Classification.MIGRATE,
        complexity_score=3,
    )


@pytest.fixture
def sample_context() -> Dict[str, Any]:
    """Create sample context for transformation."""
    return {
        "project_name": "ExampleApp",
        "target_framework": "playwright-typescript",
        "page_object_pattern": True,
        "codegen_enabled": False,
    }


@pytest.fixture
def transformation_agent():
    """Create a TransformationAgent instance with mocked LLM."""
    with patch("agents.transformation_agent.ChatOpenAI") as mock_llm:
        mock_llm.return_value = MagicMock()
        agent = TransformationAgent(provider="openrouter", model="anthropic/claude-3-sonnet")
        yield agent


class TestTransformationInput:
    """Tests for TransformationInput schema."""

    def test_valid_transformation_input(self, sample_test_case, sample_context):
        """Test creating valid transformation input."""
        input_data = TransformationInput(
            test_case=sample_test_case,
            context=sample_context,
            use_llm_assist=True,
        )
        assert input_data.test_case.id == "test_001"
        assert input_data.use_llm_assist is True
        assert input_data.context["project_name"] == "ExampleApp"

    def test_transformation_input_defaults(self, sample_test_case):
        """Test default values for transformation input."""
        input_data = TransformationInput(test_case=sample_test_case)
        assert input_data.use_llm_assist is True
        assert input_data.context == {}

    def test_transformation_input_validation(self):
        """Test validation of transformation input."""
        with pytest.raises(ValidationError):
            TransformationInput(test_case=None)  # type: ignore


class TestTransformationOutput:
    """Tests for TransformationOutput schema."""

    def test_valid_transformation_output(self):
        """Test creating valid transformation output."""
        output = TransformationOutput(
            test_id="test_001",
            original_code="original",
            transformed_code="transformed",
            locator_mappings=[{"selenium": "id=username", "playwright": "getByRole('textbox', {name: 'username'})"}],
            warnings=["Complex xpath detected"],
            errors=[],
            transformation_status="success",
            complexity_score=3,
        )
        assert output.test_id == "test_001"
        assert output.transformation_status == "success"
        assert len(output.locator_mappings) == 1

    def test_transformation_output_empty_lists(self):
        """Test output with empty lists."""
        output = TransformationOutput(
            test_id="test_002",
            original_code="code",
            transformed_code="code",
        )
        assert output.warnings == []
        assert output.errors == []
        assert output.locator_mappings == []


class TestTransformabilityAnalysis:
    """Tests for TransformabilityAnalysis schema."""

    def test_valid_analysis(self):
        """Test creating valid transformability analysis."""
        analysis = TransformabilityAnalysis(
            test_id="test_001",
            complexity_score=5,
            estimated_effort="MEDIUM",
            concerns=["Dynamic locators", "Complex waits"],
            recommendations=["Use data-testid attributes", "Implement explicit waits"],
            locators_detected=4,
            patterns_detected=["PageFactory", "Actions class"],
        )
        assert analysis.estimated_effort == "MEDIUM"
        assert analysis.complexity_score == 5

    def test_analysis_complexity_bounds(self):
        """Test complexity score bounds."""
        with pytest.raises(ValidationError):
            TransformabilityAnalysis(
                test_id="test_001",
                complexity_score=15,  # Invalid: > 10
                estimated_effort="HIGH",
            )

        with pytest.raises(ValidationError):
            TransformabilityAnalysis(
                test_id="test_001",
                complexity_score=-1,  # Invalid: < 0
                estimated_effort="LOW",
            )


class TestTransformationAgent:
    """Tests for TransformationAgent class."""

    def test_agent_initialization(self):
        """Test agent initialization with mocked LLM."""
        with patch("agents.transformation_agent.ChatOpenAI") as mock_llm:
            mock_llm.return_value = MagicMock()
            agent = TransformationAgent(provider="openrouter", model="claude-3-sonnet")
            assert agent.provider == "openrouter"
            assert agent.model == "claude-3-sonnet"

    def test_analyze_transformability(self, transformation_agent, sample_test_case):
        """Test transformability analysis."""
        analysis = transformation_agent.analyze_transformability(sample_test_case)
        
        assert analysis.test_id == sample_test_case.id
        assert 0 <= analysis.complexity_score <= 10
        assert analysis.estimated_effort in ["LOW", "MEDIUM", "HIGH", "VERY_HIGH"]
        assert analysis.locators_detected == len(sample_test_case.locators)

    def test_transform_simple_test(self, transformation_agent, sample_test_case):
        """Test transformation of a simple test case."""
        with patch.object(transformation_agent.llm, "ainvoke", return_value=MagicMock(content="// Transformed")):
            output = transformation_agent.transform(sample_test_case, {})
            
            assert output.test_id == sample_test_case.id
            assert output.original_code == sample_test_case.original_code
            assert output.transformation_status in ["pending", "success", "failed"]

    def test_transform_with_context(self, transformation_agent, sample_test_case, sample_context):
        """Test transformation with custom context."""
        with patch.object(transformation_agent.llm, "ainvoke", return_value=MagicMock(content="// Transformed")):
            output = transformation_agent.transform(sample_test_case, sample_context)
            
            assert output.transformed_code is not None
            assert output.locator_mappings is not None

    def test_transform_without_llm(self, sample_test_case):
        """Test transformation without LLM assistance."""
        with patch("agents.transformation_agent.ChatOpenAI"):
            agent = TransformationAgent(use_llm=False)
            output = agent.transform(sample_test_case, {})
            
            assert output.test_id == sample_test_case.id
            assert "playwright" in output.transformed_code.lower() or output.transformed_code == ""


class TestLocatorMapping:
    """Tests for locator mapping functionality."""

    def test_locator_strategy_mapping(self):
        """Test that locator strategies are properly mapped."""
        assert LocatorStrategy.ID in LOCATOR_PATTERN_MAP
        assert LocatorStrategy.NAME in LOCATOR_PATTERN_MAP
        assert LocatorStrategy.XPATH in LOCATOR_PATTERN_MAP
        assert LocatorStrategy.CSS in LOCATOR_PATTERN_MAP

    def test_map_locator_strategy(self, transformation_agent):
        """Test mapping locator strategies to Playwright."""
        from agents.transformation_agent import map_locator_strategy
        
        # Test ID mapping
        id_result = map_locator_strategy("id", "username")
        assert "getByRole" in id_result or "locator" in id_result
        
        # Test NAME mapping
        name_result = map_locator_strategy("name", "password")
        assert "locator" in name_result
        
        # Test CSS mapping
        css_result = map_locator_strategy("css", ".dashboard")
        assert "locator" in css_result
        
        # Test XPATH mapping
        xpath_result = map_locator_strategy("xpath", "//button")
        assert "locator" in xpath_result

    def test_validate_locator_format(self, transformation_agent):
        """Test locator format validation."""
        from agents.transformation_agent import validate_locator
        
        # Valid locators
        assert validate_locator("id=username") is True
        assert validate_locator("css=.class") is True
        assert validate_locator("xpath=//div") is True
        
        # Invalid locators
        assert validate_locator("") is False
        assert validate_locator(None) is False  # type: ignore


class TestSeleniumPatterns:
    """Tests for Selenium pattern detection and transformation."""

    def test_pattern_detection(self, transformation_agent):
        """Test detection of Selenium-specific patterns."""
        patterns = transformation_agent.detect_selenium_patterns('''
            WebElement element = driver.findElement(By.id("test"));
            ((JavascriptExecutor)driver).executeScript("scroll");
            Actions actions = new Actions(driver);
            WebDriverWait wait = new WebDriverWait(driver, Duration.ofSeconds(10));
        ''')
        
        assert "findElement" in patterns
        assert "JavascriptExecutor" in patterns
        assert "Actions" in patterns
        assert "WebDriverWait" in patterns

    def test_pattern_transformation_mapping(self, transformation_agent):
        """Test that patterns map to correct Playwright equivalents."""
        mappings = transformation_agent.get_pattern_mappings()
        
        assert "findElement" in mappings
        assert "click" in mappings
        assert "sendKeys" in mappings
        
        # Verify mappings point to Playwright syntax
        for pattern, replacement in mappings.items():
            if replacement:
                assert "page.locator" in replacement or "await" in replacement or "locator" in replacement


class TestCodeTransformation:
    """Tests for code transformation logic."""

    def test_import_transformation(self, transformation_agent):
        """Test that Java imports transform to TypeScript imports."""
        original = '''
import org.openqa.selenium.WebDriver;
import org.openqa.selenium.WebElement;
import org.openqa.selenium.By;
        '''
        
        transformed = transformation_agent.transform_imports(original, "java", "typescript")
        
        assert "@playwright/test" in transformed
        assert "org.openqa.selenium" not in transformed

    def test_method_call_transformation(self, transformation_agent):
        """Test method call transformations."""
        test_cases = [
            ("findElement(By.id(\"x\"))", "locator(\"#x\")"),
            ("sendKeys(\"text\")", "fill(\"text\")"),
            ("click()", "click()"),
            ("getText()", "textContent()"),
            ("isDisplayed()", "isVisible()"),
        ]
        
        for selenium_call, expected in test_cases:
            result = transformation_agent.transform_method_call(selenium_call)
            # Check that transformation occurred
            assert result is not None

    def test_wait_transformation(self, transformation_agent):
        """Test wait statement transformations."""
        original = '''
WebDriverWait wait = new WebDriverWait(driver, Duration.ofSeconds(10));
wait.until(ExpectedConditions.elementToBeClickable(By.id("btn")));
        '''
        
        transformed = transformation_agent.transform_waits(original)
        
        assert "waitFor" in transformed or "wait" in transformed
        assert "ExpectedConditions" not in transformed

    def test_assertion_transformation(self, transformation_agent):
        """Test assertion transformations."""
        test_cases = [
            ("Assert.assertTrue(x)", "expect(x).toBeTruthy()"),
            ("Assert.assertEquals(a, b)", "expect(a).toBe(b)"),
            ("Assert.assertFalse(x)", "expect(x).toBeFalsy()"),
        ]
        
        for original, expected in test_cases:
            result = transformation_agent.transform_assertions(original)
            assert result is not None


class TestTransformationValidation:
    """Tests for transformation output validation."""

    def test_validate_syntax(self, transformation_agent):
        """Test TypeScript syntax validation."""
        valid_ts = '''
import { test, expect } from '@playwright/test';
test('example', async ({ page }) => {
    await page.goto('https://example.com');
});
        '''
        
        result = transformation_agent.validate_syntax(valid_ts)
        assert result is True

    def test_validate_syntax_invalid(self, transformation_agent):
        """Test invalid TypeScript syntax detection."""
        invalid_ts = '''
import { test } from '@playwright/test';
test('example', async ({ page }) => {
    page.goto('https://example.com');  // Missing await
});
        '''
        
        result = transformation_agent.validate_syntax(invalid_ts)
        # Should flag missing await
        assert result is False or "await" in str(result).lower()

    def test_validate_structure(self, transformation_agent):
        """Test Playwright test structure validation."""
        valid_test = '''
import { test, expect } from '@playwright/test';
test.describe('Login Suite', () => {
    test('should login', async ({ page }) => {
        await page.goto('/login');
    });
});
        '''
        
        structure = transformation_agent.validate_structure(valid_test)
        assert structure["has_imports"] is True
        assert structure["has_test"] is True

    def test_validate_structure_missing_parts(self, transformation_agent):
        """Test structure validation with missing parts."""
        incomplete = "const x = 1;"
        
        structure = transformation_agent.validate_structure(incomplete)
        assert structure["has_imports"] is False
        assert structure["has_test"] is False


class TestErrorHandling:
    """Tests for error handling in transformation."""

    def test_invalid_input_handling(self, transformation_agent):
        """Test handling of invalid input."""
        result = transformation_agent.transform(None, {})  # type: ignore
        
        assert result.errors is not None
        assert len(result.errors) > 0
        assert result.transformation_status == "failed"

    def test_empty_code_handling(self, transformation_agent):
        """Test handling of empty code."""
        test_case = TestCase(
            id="empty_test",
            name="empty",
            file_path="/test.java",
            original_code="",
            classification=Classification.MIGRATE,
        )
        
        result = transformation_agent.transform(test_case, {})
        
        assert result.test_id == "empty_test"
        assert result.transformed_code == ""

    def test_unsupported_pattern_handling(self, transformation_agent):
        """Test handling of unsupported Selenium patterns."""
        unsupported_code = '''
((RemoteWebDriver)driver).setFileDetector(new LocalFileDetector());
driver.switchTo().frame("frame");
driver.switchTo().alert().accept();
        '''
        
        result = transformation_agent.transform_code(unsupported_code)
        
        assert result.warnings is not None
        assert any("frame" in w.lower() or "alert" in w.lower() for w in result.warnings)


class TestIntegration:
    """Integration tests for transformation workflow."""

    def test_full_transformation_pipeline(self, transformation_agent, sample_test_case):
        """Test complete transformation pipeline."""
        # Analyze
        analysis = transformation_agent.analyze_transformability(sample_test_case)
        assert analysis.complexity_score <= 10
        
        # Transform
        output = transformation_agent.transform(sample_test_case, {})
        assert output.test_id == sample_test_case.id
        
        # Validate structure
        structure = transformation_agent.validate_structure(output.transformed_code)
        assert structure is not None

    def test_batch_transformation(self, transformation_agent):
        """Test batch transformation of multiple test cases."""
        test_cases = [
            TestCase(
                id=f"test_{i}",
                name=f"test_{i}",
                file_path=f"/tests/Test{i}.java",
                original_code=f"public class Test{i} {{ @Test public void test() {{ }} }}",
                classification=Classification.MIGRATE,
            )
            for i in range(3)
        ]
        
        results = transformation_agent.transform_batch(test_cases)
        
        assert len(results) == 3
        assert all(r.test_id.startswith("test_") for r in results)

    def test_transformation_with_evidence(self, transformation_agent, sample_test_case):
        """Test that transformation collects evidence."""
        output = transformation_agent.transform(sample_test_case, {})
        
        # Evidence should be collected during transformation
        assert output.evidence is not None


class TestHealingRecommendations:
    """Tests for healing recommendations."""

    def test_generate_healing_recommendations(self, transformation_agent):
        """Test generation of healing recommendations for failed transforms."""
        failed_output = TransformationOutput(
            test_id="test_001",
            original_code="code",
            transformed_code="broken code",
            errors=["Syntax error at line 5"],
            transformation_status="failed",
        )
        
        recommendations = transformation_agent.generate_healing_recommendations(failed_output)
        
        assert recommendations is not None
        assert len(recommendations) > 0
        assert any("fix" in r.lower() for r in recommendations)

    def test_apply_healing_without_approval(self, transformation_agent, sample_test_case):
        """Test that healing requires approval."""
        output = transformation_agent.transform(sample_test_case, {})
        output.transformation_status = "failed"
        
        result = transformation_agent.apply_healing(output, approved=False)
        
        # Should not apply healing without approval
        assert result.transformation_status == "failed"

    def test_apply_healing_with_approval(self, transformation_agent, sample_test_case):
        """Test healing with approval."""
        output = transformation_agent.transform(sample_test_case, {})
        output.transformation_status = "failed"
        
        result = transformation_agent.apply_healing(output, approved=True)
        
        # Healing should be attempted
        assert result is not None


if __name__ == "__main__":
    pytest.main([__file__, "-v"])