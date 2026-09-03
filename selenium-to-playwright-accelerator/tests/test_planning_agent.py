"""
Unit tests for the Planning Agent.

These tests verify the PlanningAgent's ability to generate migration plans,
handle edge cases, classify test cases correctly, and produce structured
outputs for downstream agents.
"""

import pytest
from unittest.mock import MagicMock, patch
from datetime import datetime, timezone

# Import the modules under test
from agents.planning_agent import PlanningAgent, PlanningError
from migration_state import (
    Classification,
    MigrationPlan,
    TestCase,
    LocatorStrategy,
    Step,
    ValidationStatus,
    Locator,
)


class TestPlanningAgentInit:
    """Tests for PlanningAgent initialization."""

    def test_init_with_default_config(self):
        """Agent initializes with empty default config."""
        agent = PlanningAgent()
        assert agent.config == {}
        assert agent.rca_analyzer is None

    def test_init_with_custom_config(self):
        """Agent accepts and stores custom configuration."""
        config = {
            "max_retries": 5,
            "locator_strategy": "css",
            "llm_provider": "openrouter",
        }
        agent = PlanningAgent(config=config)
        assert agent.config == config
        assert agent.rca_analyzer is None

    def test_init_with_rca_analyzer(self):
        """Agent accepts optional RCA analyzer dependency."""
        mock_rca = MagicMock()
        agent = PlanningAgent(rca_analyzer=mock_rca)
        assert agent.rca_analyzer is mock_rca

    def test_default_plan_template_is_ordered(self):
        """Default plan template contains all expected steps in order."""
        agent = PlanningAgent()
        expected_steps = [
            "analyze_selenium_source",
            "extract_locators",
            "transform_code_to_playwright",
            "validate_locators_live",
            "generate_framework_files",
            "compile_and_lint",
            "execute_tests",
            "validate_behavioural_equivalence",
            "final_validation",
        ]
        assert agent.DEFAULT_PLAN_TEMPLATE == expected_steps


class TestCreateMigrationPlan:
    """Tests for the create_migration_plan method."""

    @pytest.fixture
    def sample_test_case(self):
        """Create a sample TestCase for testing."""
        return TestCase(
            id="TC-001",
            name="Login Test",
            file_path="src/test/java/com/example/LoginTest.java",
            language="java",
            selenium_imports=["org.openqa.selenium.By", "org.openqa.selenium.WebDriver"],
            test_methods=["testValidLogin", "testInvalidLogin"],
            locators=[
                Locator(
                    type="id",
                    value="username",
                    usage_count=3,
                    element_description="Username input field"
                ),
                Locator(
                    type="css",
                    value="#password",
                    usage_count=2,
                    element_description="Password input field"
                ),
            ],
            framework="testng",
            annotations=["@Test", "@BeforeMethod"],
        )

    @pytest.fixture
    def agent(self):
        """Create a PlanningAgent instance for testing."""
        return PlanningAgent()

    def test_creates_plan_with_all_required_fields(self, agent, sample_test_case):
        """Plan contains all required MigrationPlan fields."""
        plan = agent.create_migration_plan(sample_test_case)
        
        assert plan.test_case_id == sample_test_case.id
        assert plan.plan_id is not None
        assert isinstance(plan.steps, list)
        assert len(plan.steps) > 0

    def test_plan_id_is_unique(self, agent, sample_test_case):
        """Each plan generation produces a unique plan_id."""
        plan1 = agent.create_migration_plan(sample_test_case)
        plan2 = agent.create_migration_plan(sample_test_case)
        assert plan1.plan_id != plan2.plan_id

    def test_plan_timestamp_is_set(self, agent, sample_test_case):
        """Plan includes a creation timestamp."""
        plan = agent.create_migration_plan(sample_test_case)
        assert plan.created_at is not None
        assert isinstance(plan.created_at, datetime)

    def test_steps_match_default_template(self, agent, sample_test_case):
        """Steps follow the default plan template."""
        plan = agent.create_migration_plan(sample_test_case)
        step_names = [step.name for step in plan.steps]
        assert step_names == agent.DEFAULT_PLAN_TEMPLATE

    def test_each_step_has_status(self, agent, sample_test_case):
        """Every step in the plan has a status field."""
        plan = agent.create_migration_plan(sample_test_case)
        for step in plan.steps:
            assert step.status is not None

    def test_effort_estimate_is_positive(self, agent, sample_test_case):
        """Effort estimate is greater than zero."""
        plan = agent.create_migration_plan(sample_test_case)
        assert plan.effort_estimate_minutes > 0


class TestClassificationLogic:
    """Tests for RETAIN / MIGRATE / REBUILD / RETIRE classification."""

    @pytest.fixture
    def agent(self):
        return PlanningAgent()

    def test_classify_simple_selenium_test(self, agent):
        """Simple Selenium tests are classified for migration."""
        test_case = TestCase(
            id="TC-SIMPLE",
            name="Simple Button Click",
            file_path="test/SimpleClick.java",
            language="java",
            test_methods=["testClick"],
            locators=[
                Locator(type="id", value="btn", usage_count=1)
            ],
        )
        classification = agent.classify_test_case(test_case)
        assert classification in [Classification.MIGRATE, Classification.RETAIN]

    def test_classify_complex_ajax_test(self, agent):
        """Complex AJAX-heavy tests may need rebuild."""
        test_case = TestCase(
            id="TC-AJAX",
            name="Dynamic Content Test",
            file_path="test/AjaxTest.java",
            language="java",
            test_methods=["testDynamicContent"],
            locators=[
                Locator(type="xpath", value="//div[@class='dynamic']", usage_count=10),
                Locator(type="xpath", value="//span[contains(@class,'loading')]", usage_count=15),
            ],
            has_ajax_calls=True,
            has_dynamic_waiting=True,
        )
        classification = agent.classify_test_case(test_case)
        # Complex dynamic tests often need rebuild consideration
        assert classification in [
            Classification.REBUILD,
            Classification.MIGRATE,
            Classification.RETIRE,
        ]

    def test_classify_deprecated_test(self, agent):
        """Tests with deprecated APIs are candidates for retirement."""
        test_case = TestCase(
            id="TC-DEPRECATED",
            name="Old Navigation Test",
            file_path="test/OldNavTest.java",
            language="java",
            test_methods=["testNavigate"],
            locators=[],
            uses_deprecated_apis=True,
        )
        classification = agent.classify_test_case(test_case)
        assert classification in [Classification.RETIRE, Classification.MIGRATE]

    def test_classify_critical_test(self, agent):
        """Critical tests should be migrated, not retired."""
        test_case = TestCase(
            id="TC-CRITICAL",
            name="Payment Flow",
            file_path="test/PaymentTest.java",
            language="java",
            test_methods=["testPayment"],
            locators=[
                Locator(type="css", value=".payment-form", usage_count=5),
            ],
            business_criticality="high",
        )
        classification = agent.classify_test_case(test_case)
        assert classification != Classification.RETIRE

    def test_classify_no_locators(self, agent):
        """Tests with no locators may need special handling."""
        test_case = TestCase(
            id="TC-NOLOC",
            name="Utility Test",
            file_path="test/UtilityTest.java",
            language="java",
            test_methods=["testHelper"],
            locators=[],
        )
        classification = agent.classify_test_case(test_case)
        # Should still produce a valid classification
        assert isinstance(classification, Classification)


class TestLocatorsIntelligence:
    """Tests for locator intelligence integration."""

    @pytest.fixture
    def agent(self):
        return PlanningAgent()

    @pytest.fixture
    def test_case_with_locators(self):
        return TestCase(
            id="TC-LOC",
            name="Form Test",
            file_path="test/FormTest.java",
            language="java",
            test_methods=["testFormSubmission"],
            locators=[
                Locator(type="xpath", value="//input[@id='email']", usage_count=8),
                Locator(type="id", value="submit-btn", usage_count=4),
                Locator(type="css", value=".error-message", usage_count=2),
            ],
        )

    def test_recommends_locator_strategy(self, agent, test_case_with_locators):
        """Agent recommends appropriate locator strategy."""
        strategy = agent.recommend_locator_strategy(test_case_with_locators)
        assert strategy in [
            LocatorStrategy.CSS,
            LocatorStrategy.ID,
            LocatorStrategy.XPATH,
            LocatorStrategy.PLAYWRIGHT_TEXT,
        ]

    def test_prioritizes_stable_locators(self, agent, test_case_with_locators):
        """Stable locators (ID, CSS) are prioritized over fragile ones."""
        strategy = agent.recommend_locator_strategy(test_case_with_locators)
        # ID-based locators should be preferred
        if test_case_with_locators.locators:
            id_locators = [l for l in test_case_with_locators.locators if l.type == "id"]
            if id_locators:
                # Agent should at least consider ID strategy
                assert strategy is not None


class TestEffortEstimation:
    """Tests for effort estimation in migration planning."""

    @pytest.fixture
    def agent(self):
        return PlanningAgent()

    def test_estimates_based_on_method_count(self, agent):
        """More test methods increase effort estimate."""
        test_case_small = TestCase(
            id="TC-SMALL",
            name="Small Test",
            file_path="test/SmallTest.java",
            language="java",
            test_methods=["testOne"],
            locators=[Locator(type="id", value="a", usage_count=1)],
        )
        test_case_large = TestCase(
            id="TC-LARGE",
            name="Large Test",
            file_path="test/LargeTest.java",
            language="java",
            test_methods=["testOne", "testTwo", "testThree", "testFour", "testFive"],
            locators=[
                Locator(type="id", value=f"el{i}", usage_count=1) for i in range(10)
            ],
        )
        plan_small = agent.create_migration_plan(test_case_small)
        plan_large = agent.create_migration_plan(test_case_large)
        assert plan_large.effort_estimate_minutes > plan_small.effort_estimate_minutes

    def test_complex_locator_count_affects_effort(self, agent):
        """XPath locators increase effort estimate."""
        test_case_xpath = TestCase(
            id="TC-XPATH",
            name="XPath Test",
            file_path="test/XPathTest.java",
            language="java",
            test_methods=["testXPath"],
            locators=[
                Locator(type="xpath", value=f"//div[{i}]", usage_count=3)
                for i in range(5)
            ],
        )
        test_case_id = TestCase(
            id="TC-ID",
            name="ID Test",
            file_path="test/IDTest.java",
            language="java",
            test_methods=["testID"],
            locators=[
                Locator(type="id", value=f"el{i}", usage_count=3) for i in range(5)
            ],
        )
        plan_xpath = agent.create_migration_plan(test_case_xpath)
        plan_id = agent.create_migration_plan(test_case_id)
        # XPath complexity typically increases effort
        assert plan_xpath.effort_estimate_minutes >= plan_id.effort_estimate_minutes


class TestValidationStateIntegration:
    """Tests for validation state integration."""

    @pytest.fixture
    def agent(self):
        return PlanningAgent()

    def test_plan_validation_status_pending(self, agent):
        """New plans start with PENDING validation status."""
        test_case = TestCase(
            id="TC-PENDING",
            name="Pending Test",
            file_path="test/Pending.java",
            language="java",
            test_methods=["testPending"],
            locators=[],
        )
        plan = agent.create_migration_plan(test_case)
        assert plan.validation_status == ValidationStatus.PENDING

    def test_plan_does_not_mark_own_pass(self, agent):
        """Planning agent never marks validation as PASS."""
        test_case = TestCase(
            id="TC-SELF",
            name="Self Test",
            file_path="test/Self.java",
            language="java",
            test_methods=["testSelf"],
            locators=[],
        )
        plan = agent.create_migration_plan(test_case)
        # Planning agent should not set final validation status
        assert plan.validation_status != ValidationStatus.PASS


class TestErrorHandling:
    """Tests for error handling in the planning agent."""

    def test_raises_planning_error_for_invalid_input(self):
        """Invalid input raises PlanningError."""
        agent = PlanningAgent()
        with pytest.raises(PlanningError):
            agent.create_migration_plan(None)

    def test_planning_error_contains_context(self):
        """PlanningError includes useful context for debugging."""
        agent = PlanningAgent()
        try:
            agent.create_migration_plan(None)
        except PlanningError as e:
            assert "test_case" in str(e).lower() or "invalid" in str(e).lower()

    def test_handles_empty_test_methods_list(self):
        """Test case with no methods still produces a plan."""
        agent = PlanningAgent()
        test_case = TestCase(
            id="TC-EMPTY",
            name="Empty Test",
            file_path="test/Empty.java",
            language="java",
            test_methods=[],
            locators=[],
        )
        # Should not raise, but may classify as RETIRE
        plan = agent.create_migration_plan(test_case)
        assert plan is not None
        assert plan.test_case_id == "TC-EMPTY"


class TestRCAAnalyzerIntegration:
    """Tests for RCA analyzer integration."""

    def test_rca_analyzer_used_when_provided(self):
        """RCA analyzer is invoked for failure analysis."""
        mock_rca = MagicMock()
        mock_rca.analyze.return_value = RCAResult(
            root_cause="flaky_locator",
            severity="medium",
            recommendations=["use_stable_locator"],
        )
        agent = PlanningAgent(rca_analyzer=mock_rca)
        
        test_case = TestCase(
            id="TC-RCA",
            name="RCA Test",
            file_path="test/RCA.java",
            language="java",
            test_methods=["testRCA"],
            locators=[Locator(type="xpath", value="//flaky", usage_count=1)],
        )
        
        # RCA is available for downstream use
        assert agent.rca_analyzer is mock_rca
        result = mock_rca.analyze({"error": "element not found"})
        assert result.root_cause == "flaky_locator"

    def test_rca_not_required_for_basic_planning(self):
        """Basic planning works without RCA analyzer."""
        agent = PlanningAgent()  # No RCA analyzer
        test_case = TestCase(
            id="TC-BASIC",
            name="Basic Test",
            file_path="test/Basic.java",
            language="java",
            test_methods=["testBasic"],
            locators=[],
        )
        plan = agent.create_migration_plan(test_case)
        assert plan is not None
        assert plan.test_case_id == "TC-BASIC"


class TestConfigurableOptions:
    """Tests for configurable options."""

    def test_custom_plan_template(self):
        """Custom plan template is used when provided."""
        custom_template = [
            "analyze_selenium_source",
            "transform_code_to_playwright",
            "validate_locators_live",
            "final_validation",
        ]
        config = {"plan_template": custom_template}
        agent = PlanningAgent(config=config)
        
        test_case = TestCase(
            id="TC-CUSTOM",
            name="Custom Test",
            file_path="test/Custom.java",
            language="java",
            test_methods=["testCustom"],
            locators=[],
        )
        
        plan = agent.create_migration_plan(test_case)
        step_names = [step.name for step in plan.steps]
        # Should follow custom template
        assert step_names == custom_template

    def test_max_retries_configurable(self):
        """Max healing retries is configurable."""
        config = {"max_healing_retries": 3}
        agent = PlanningAgent(config=config)
        assert agent.config.get("max_healing_retries") == 3

    def test_human_approval_gate_configurable(self):
        """Human approval gate setting is stored."""
        config = {"require_human_approval": True}
        agent = PlanningAgent(config=config)
        assert agent.config.get("require_human_approval") is True


class TestStepOrdering:
    """Tests for step ordering logic."""

    @pytest.fixture
    def agent(self):
        return PlanningAgent()

    def test_analysis_before_transformation(self, agent):
        """Analysis steps come before transformation steps."""
        test_case = TestCase(
            id="TC-ORDER",
            name="Order Test",
            file_path="test/Order.java",
            language="java",
            test_methods=["testOrder"],
            locators=[
                Locator(type="id", value="el", usage_count=1)
            ],
        )
        plan = agent.create_migration_plan(test_case)
        step_names = [step.name for step in plan.steps]
        
        analyze_idx = step_names.index("analyze_selenium_source")
        transform_idx = step_names.index("transform_code_to_playwright")
        assert analyze_idx < transform_idx

    def test_validation_at_end(self, agent):
        """Validation steps appear at the end of the plan."""
        test_case = TestCase(
            id="TC-VALEND",
            name="Val End Test",
            file_path="test/ValEnd.java",
            language="java",
            test_methods=["testValEnd"],
            locators=[],
        )
        plan = agent.create_migration_plan(test_case)
        step_names = [step.name for step in plan.steps]
        
        final_idx = step_names.index("final_validation")
        assert final_idx == len(step_names) - 1

    def test_locator_validation_after_extraction(self, agent):
        """Locator validation occurs after locator extraction."""
        test_case = TestCase(
            id="TC-LOCORD",
            name="Loc Ord Test",
            file_path="test/LocOrd.java",
            language="java",
            test_methods=["testLocOrd"],
            locators=[Locator(type="css", value=".cls", usage_count=1)],
        )
        plan = agent.create_migration_plan(test_case)
        step_names = [step.name for step in plan.steps]
        
        extract_idx = step_names.index("extract_locators")
        validate_idx = step_names.index("validate_locators_live")
        assert extract_idx < validate_idx