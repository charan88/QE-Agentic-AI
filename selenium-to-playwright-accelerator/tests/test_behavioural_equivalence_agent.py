"""
Unit tests for Behavioural Equivalence Agent functionality.

Tests cover:
- Extraction of legacy Selenium actions/assertions from Java code
- Extraction of target Playwright actions/assertions from TypeScript code
- Structured intent/action/assertion comparison logic
- Handling execution evidence and reporting unverified gaps explicitly
- Behavioural Equivalence assessment status (EQUIVALENT, NON_EQUIVALENT, PARTIALLY_EQUIVALENT, UNVERIFIED)
- Integration with migration state models (TestCase, Evidence, ValidationResult)
"""

import sys
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import MagicMock, patch

import pytest

# Ensure root is in python path for module imports
ROOT_DIR = Path(__file__).parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.migration_state import (
    Classification,
    Evidence,
    TestCase,
    ValidationResult,
    ValidationStep,
)
from agents.behavioural_equivalence_agent import (
    SELENIUM_ACTION_PATTERNS,
    BehaviouralEquivalenceAgent,
    EquivalenceStatus,
    EquivalenceReport,
    ActionMatch,
    AssertionMatch,
    extract_selenium_actions_and_assertions,
    extract_playwright_actions_and_assertions,
)


# =============================================================================
# Test Data Fixtures
# =============================================================================

@pytest.fixture
def sample_java_selenium_code() -> str:
    return """
    package com.example.tests;

    import org.junit.Test;
    import org.openqa.selenium.By;
    import org.openqa.selenium.WebDriver;
    import org.openqa.selenium.WebElement;
    import static org.junit.Assert.assertEquals;
    import static org.junit.Assert.assertTrue;

    public class LoginTest {
        private WebDriver driver;

        @Test
        public void testLoginSuccess() {
            driver.get("https://app.example.com/login");
            driver.findElement(By.id("username")).sendKeys("testuser");
            driver.findElement(By.id("password")).clear();
            driver.findElement(By.id("password")).sendKeys("Secret123!");
            driver.findElement(By.xpath("//button[@type='submit']")).click();

            WebElement welcomeMsg = driver.findElement(By.cssSelector(".welcome-message"));
            assertTrue(welcomeMsg.isDisplayed());
            assertEquals("Welcome, testuser!", welcomeMsg.getText());
        }
    }
    """


@pytest.fixture
def sample_playwright_ts_code_equivalent() -> str:
    return """
    import { test, expect } from '@playwright/test';

    test('testLoginSuccess', async ({ page }) => {
        await page.goto('https://app.example.com/login');
        await page.locator('#username').fill('testuser');
        await page.locator('#password').clear();
        await page.locator('#password').fill('Secret123!');
        await page.locator('xpath=//button[@type="submit"]').click();

        const welcomeMsg = page.locator('.welcome-message');
        await expect(welcomeMsg).toBeVisible();
        await expect(welcomeMsg).toHaveText('Welcome, testuser!');
    });
    """


@pytest.fixture
def sample_playwright_ts_code_missing_assertion() -> str:
    return """
    import { test, expect } from '@playwright/test';

    test('testLoginSuccess', async ({ page }) => {
        await page.goto('https://app.example.com/login');
        await page.locator('#username').fill('testuser');
        await page.locator('#password').fill('Secret123!');
        await page.locator('xpath=//button[@type="submit"]').click();

        // Missing toBeVisible and text comparison assertion
    });
    """


@pytest.fixture
def sample_test_case(sample_java_selenium_code: str, sample_playwright_ts_code_equivalent: str) -> TestCase:
    return TestCase(
        id="TC-001",
        name="testLoginSuccess",
        source_path="src/test/java/com/example/tests/LoginTest.java",
        source_code=sample_java_selenium_code,
        classification=Classification.MIGRATE,
        target_code=sample_playwright_ts_code_equivalent,
        target_path="tests/login.spec.ts"
    )


@pytest.fixture
def mock_llm():
    mock = MagicMock()
    mock.invoke.return_value.content = json_response = """
    {
        "overall_status": "EQUIVALENT",
        "semantic_equivalence_score": 0.95,
        "unverified_gaps": [],
        "reasoning": "The Playwright script mirrors all navigation, input fields, button clicks, and assertions from the original Selenium test."
    }
    """
    return mock


# =============================================================================
# Extraction Unit Tests
# =============================================================================

class TestCodeExtraction:

    def test_extract_selenium_actions(self, sample_java_selenium_code: str):
        actions, assertions = extract_selenium_actions_and_assertions(sample_java_selenium_code)

        action_types = [a["action_type"] for a in actions]
        assert "navigate" in action_types
        assert "send_keys" in action_types
        assert "clear" in action_types
        assert "click" in action_types

        # Check assertion extraction
        assert len(assertions) >= 2
        assertion_types = [a["assertion_type"] for a in assertions]
        assert any("assertTrue" in at or "isDisplayed" in at for at in assertion_types)
        assert any("assertEquals" in at or "getText" in at for at in assertion_types)

    def test_extract_playwright_actions(self, sample_playwright_ts_code_equivalent: str):
        actions, assertions = extract_playwright_actions_and_assertions(sample_playwright_ts_code_equivalent)

        action_types = [a["action_type"] for a in actions]
        assert "goto" in action_types or "navigate" in action_types
        assert "fill" in action_types or "type" in action_types
        assert "click" in action_types

        assert len(assertions) >= 2
        assertion_exprs = [a["expression"] for a in assertions]
        assert any("toBeVisible" in expr for expr in assertion_exprs)
        assert any("toHaveText" in expr for expr in assertion_exprs)

    def test_extract_empty_code(self):
        actions, assertions = extract_selenium_actions_and_assertions("")
        assert actions == []
        assert assertions == []

        pw_actions, pw_assertions = extract_playwright_actions_and_assertions("")
        assert pw_actions == []
        assert pw_assertions == []


# =============================================================================
# Action and Assertion Comparison Tests
# =============================================================================

class TestBehaviouralComparisonLogic:

    def test_compare_equivalent_test_cases(
        self,
        sample_java_selenium_code: str,
        sample_playwright_ts_code_equivalent: str
    ):
        agent = BehaviouralEquivalenceAgent()

        report = agent.compare_behavior(
            source_code=sample_java_selenium_code,
            target_code=sample_playwright_ts_code_equivalent,
            test_id="TC-001"
        )

        assert report is not None
        assert report.test_id == "TC-001"
        assert report.status in (EquivalenceStatus.EQUIVALENT, EquivalenceStatus.PARTIALLY_EQUIVALENT)
        assert report.action_coverage >= 0.8
        assert report.assertion_coverage >= 0.8
        assert len(report.unverified_gaps) == 0 or all("execution" in gap.lower() for gap in report.unverified_gaps)

    def test_compare_test_case_with_missing_assertions(
        self,
        sample_java_selenium_code: str,
        sample_playwright_ts_code_missing_assertion: str
    ):
        agent = BehaviouralEquivalenceAgent()

        report = agent.compare_behavior(
            source_code=sample_java_selenium_code,
            target_code=sample_playwright_ts_code_missing_assertion,
            test_id="TC-002"
        )

        assert report.status in (EquivalenceStatus.NON_EQUIVALENT, EquivalenceStatus.PARTIALLY_EQUIVALENT)
        assert report.assertion_coverage < 1.0
        assert len(report.missing_assertions) > 0
        assert any("welcome-message" in gap or "assertion" in gap.lower() for gap in report.unverified_gaps)

    def test_unverified_status_when_no_target_code(self, sample_java_selenium_code: str):
        agent = BehaviouralEquivalenceAgent()

        report = agent.compare_behavior(
            source_code=sample_java_selenium_code,
            target_code="",
            test_id="TC-003"
        )

        assert report.status == EquivalenceStatus.UNVERIFIED
        assert "Missing target Playwright code" in report.unverified_gaps[0]


# =============================================================================
# Execution Evidence Integration Tests
# =============================================================================

class TestExecutionEvidenceVerification:

    def test_equivalence_with_execution_evidence_success(
        self,
        sample_java_selenium_code: str,
        sample_playwright_ts_code_equivalent: str
    ):
        agent = BehaviouralEquivalenceAgent()

        evidence = Evidence(
            execution_logs="1 test passed\nplaywright test login.spec.ts passed (2.3s)",
            exit_code=0,
            stdout="[PASS] testLoginSuccess",
            stderr=""
        )

        report = agent.compare_behavior(
            source_code=sample_java_selenium_code,
            target_code=sample_playwright_ts_code_equivalent,
            evidence=evidence,
            test_id="TC-001"
        )

        assert report.execution_verified is True
        assert report.status == EquivalenceStatus.EQUIVALENT
        assert not any("execution evidence" in gap.lower() for gap in report.unverified_gaps)

    def test_equivalence_with_failed_execution_evidence(
        self,
        sample_java_selenium_code: str,
        sample_playwright_ts_code_equivalent: str
    ):
        agent = BehaviouralEquivalenceAgent()

        evidence = Evidence(
            execution_logs="Error: expect(received).toBeVisible()\nReceived: false",
            exit_code=1,
            stdout="[FAIL] testLoginSuccess",
            stderr="TimeoutError: waiting for locator('.welcome-message')"
        )

        report = agent.compare_behavior(
            source_code=sample_java_selenium_code,
            target_code=sample_playwright_ts_code_equivalent,
            evidence=evidence,
            test_id="TC-001"
        )

        assert report.execution_verified is False
        assert report.status == EquivalenceStatus.NON_EQUIVALENT
        assert any("failed execution" in gap.lower() or "exit code 1" in gap.lower() for gap in report.unverified_gaps)


# =============================================================================
# Migration State Workflow Integration Tests
# =============================================================================

class TestAgentStateWorkflow:

    def test_process_test_case_node(self, sample_test_case: TestCase, mock_llm):
        agent = BehaviouralEquivalenceAgent(llm=mock_llm)

        state = {
            "test_cases": [sample_test_case.model_dump()],
            "current_test_id": sample_test_case.id,
            "equivalence_reports": {}
        }

        updated_state = agent.evaluate_equivalence_node(state)

        assert "equivalence_reports" in updated_state
        assert sample_test_case.id in updated_state["equivalence_reports"]

        report_dict = updated_state["equivalence_reports"][sample_test_case.id]
        assert "status" in report_dict
        assert "unverified_gaps" in report_dict

    def test_report_unverified_equivalence_explicitly(self):
        agent = BehaviouralEquivalenceAgent()

        source_code = "public void testMethod() { driver.get('http://test.com'); }"
        target_code = "test('testMethod', async ({ page }) => { await page.goto('http://test.com'); });"

        # Without execution evidence, unverified execution gap must be explicitly reported
        report = agent.compare_behavior(source_code, target_code, test_id="TC-UNVERIFIED")

        assert any("execution evidence" in gap.lower() for gap in report.unverified_gaps)
        assert report.has_unverified_gaps is True

    def test_no_llm_sole_reliance(self):
        """
        Verify that structural analysis runs and provides deterministically structured reports
        even when LLM is None or raises an error.
        """
        agent = BehaviouralEquivalenceAgent(llm=None)

        java_code = "driver.findElement(By.id('btn')).click();"
        ts_code = "await page.locator('#btn').click();"

        report = agent.compare_behavior(java_code, ts_code, test_id="TC-NO-LLM")

        assert report is not None
        assert report.action_coverage == 1.0
        assert report.status in (EquivalenceStatus.EQUIVALENT, EquivalenceStatus.PARTIALLY_EQUIVALENT)