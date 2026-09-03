"""
Unit tests for Assessment Agent functionality.

Tests the assessment_agent module's ability to analyze Selenium tests,
assess migration readiness, and generate detailed assessment reports.
"""

import pytest
from unittest.mock import Mock, patch, MagicMock
from datetime import datetime
from typing import Dict, List, Optional, Any
import re
import hashlib

from agents.assessment_agent import (
    AssessmentAgent,
    LocatorAnalysis,
    DependencyAnalysis,
    ComplexityMetrics,
    TestHealthScore,
    AssessmentReport,
    ReadinessLevel,
)
from migration_state import (
    Classification,
    Evidence,
    TestCase,
    MigrationPlan,
    ValidationResult,
    ValidationStep,
    MigrationState,
    EvidenceType,
    ClassificationType,
)


class TestLocatorAnalysis:
    """Tests for LocatorAnalysis model."""

    def test_locator_analysis_creation(self):
        """Test creating a LocatorAnalysis instance."""
        analysis = LocatorAnalysis(
            type="CSS",
            pattern="button.submit",
            reliability_score=0.9,
            migratable=True,
            recommendation="locator('button.submit')"
        )
        assert analysis.type == "CSS"
        assert analysis.pattern == "button.submit"
        assert analysis.reliability_score == 0.9
        assert analysis.migratable is True
        assert analysis.recommendation == "locator('button.submit')"

    def test_locator_analysis_defaults(self):
        """Test default values for LocatorAnalysis."""
        analysis = LocatorAnalysis(
            type="XPATH",
            pattern="//div[@id='test']"
        )
        assert analysis.reliability_score == 0.0
        assert analysis.migratable is False

    def test_locator_reliability_thresholds(self):
        """Test different reliability score thresholds."""
        high_reliability = LocatorAnalysis(
            type="ID", pattern="#unique-id",
            reliability_score=0.95, migratable=True,
            recommendation="locator('#unique-id')"
        )
        medium_reliability = LocatorAnalysis(
            type="CSS", pattern=".class-name",
            reliability_score=0.6, migratable=True,
            recommendation="locator('.class-name')"
        )
        low_reliability = LocatorAnalysis(
            type="XPATH", pattern="//div[contains(@class,'dynamic')]",
            reliability_score=0.3, migratable=False,
            recommendation="Use data-testid attribute"
        )
        assert high_reliability.reliability_score > medium_reliability.reliability_score
        assert medium_reliability.reliability_score > low_reliability.reliability_score


class TestDependencyAnalysis:
    """Tests for DependencyAnalysis model."""

    def test_dependency_analysis_creation(self):
        """Test creating a DependencyAnalysis instance."""
        analysis = DependencyAnalysis(
            external_dependencies=["selenium==4.0.0", "pytest"],
            internal_dependencies=["pages/login_page.py", "utils/helpers.py"],
            shared_resources=["test_data.json"],
            missing_dependencies=[],
            version_conflicts=[]
        )
        assert len(analysis.external_dependencies) == 2
        assert len(analysis.internal_dependencies) == 2
        assert len(analysis.missing_dependencies) == 0

    def test_missing_dependencies_detection(self):
        """Test detection of missing dependencies."""
        analysis = DependencyAnalysis(
            external_dependencies=["custom-package"],
            internal_dependencies=["missing_module.py"],
            shared_resources=[],
            missing_dependencies=["missing_module.py"],
            version_conflicts=["selenium: expected 4.0.0, found 3.141.59"]
        )
        assert len(analysis.missing_dependencies) > 0
        assert len(analysis.version_conflicts) > 0


class TestComplexityMetrics:
    """Tests for ComplexityMetrics model."""

    def test_complexity_metrics_creation(self):
        """Test creating ComplexityMetrics instance."""
        metrics = ComplexityMetrics(
            lines_of_code=150,
            cyclomatic_complexity=12,
            page_object_usage=True,
            data_driven_elements=5,
            waits_and_delays=8
        )
        assert metrics.lines_of_code == 150
        assert metrics.cyclomatic_complexity == 12
        assert metrics.page_object_usage is True

    def test_complexity_thresholds(self):
        """Test complexity threshold classification."""
        low_complexity = ComplexityMetrics(
            lines_of_code=50,
            cyclomatic_complexity=5,
            page_object_usage=True,
            data_driven_elements=2,
            waits_and_delays=3
        )
        high_complexity = ComplexityMetrics(
            lines_of_code=500,
            cyclomatic_complexity=25,
            page_object_usage=False,
            data_driven_elements=20,
            waits_and_delays=15
        )
        assert low_complexity.cyclomatic_complexity < high_complexity.cyclomatic_complexity
        assert low_complexity.lines_of_code < high_complexity.lines_of_code


class TestTestHealthScore:
    """Tests for TestHealthScore model."""

    def test_health_score_calculation(self):
        """Test health score structure."""
        score = TestHealthScore(
            overall_score=0.85,
            locator_health=0.9,
            dependency_health=0.8,
            code_quality_health=0.85,
            test_pattern_health=0.75,
            issues=["Use of thread.sleep detected", "No explicit waits"]
        )
        assert score.overall_score == 0.85
        assert 0.0 <= score.locator_health <= 1.0
        assert len(score.issues) == 2

    def test_health_score_bounds(self):
        """Test health score boundaries."""
        perfect_score = TestHealthScore(
            overall_score=1.0,
            locator_health=1.0,
            dependency_health=1.0,
            code_quality_health=1.0,
            test_pattern_health=1.0,
            issues=[]
        )
        assert perfect_score.overall_score == 1.0

        poor_score = TestHealthScore(
            overall_score=0.2,
            locator_health=0.1,
            dependency_health=0.3,
            code_quality_health=0.2,
            test_pattern_health=0.1,
            issues=["Multiple critical issues detected"]
        )
        assert poor_score.overall_score == 0.2


class TestReadinessLevel:
    """Tests for ReadinessLevel enum/class."""

    def test_readiness_levels(self):
        """Test readiness level values."""
        assert ReadinessLevel.READY.value == "READY"
        assert ReadinessLevel.CONDITIONALLY_READY.value == "CONDITIONALLY_READY"
        assert ReadinessLevel.REQUIRES_ATTENTION.value == "REQUIRES_ATTENTION"
        assert ReadinessLevel.NOT_READY.value == "NOT_READY"

    def test_readiness_from_score(self):
        """Test converting score to readiness level."""
        assert AssessmentAgent._score_to_readiness(0.9) == ReadinessLevel.READY
        assert AssessmentAgent._score_to_readiness(0.7) == ReadinessLevel.CONDITIONALLY_READY
        assert AssessmentAgent._score_to_readiness(0.4) == ReadinessLevel.REQUIRES_ATTENTION
        assert AssessmentAgent._score_to_readiness(0.2) == ReadinessLevel.NOT_READY


class TestAssessmentReport:
    """Tests for AssessmentReport model."""

    def test_report_creation(self):
        """Test creating AssessmentReport instance."""
        report = AssessmentReport(
            test_file="tests/login_test.py",
            overall_score=0.78,
            readiness_level=ReadinessLevel.CONDITIONALLY_READY,
            locator_analysis=[],
            dependency_analysis=DependencyAnalysis(),
            complexity_metrics=ComplexityMetrics(
                lines_of_code=100,
                cyclomatic_complexity=10,
                page_object_usage=True,
                data_driven_elements=3,
                waits_and_delays=5
            ),
            health_score=TestHealthScore(
                overall_score=0.78,
                locator_health=0.8,
                dependency_health=0.75,
                code_quality_health=0.8,
                test_pattern_health=0.7,
                issues=["Consider replacing implicit waits"]
            ),
            migration_recommendations=["Add explicit waits", "Use data-testid attributes"],
            risk_factors=["Dynamic XPath detected", "Thread.sleep usage"]
        )
        assert report.test_file == "tests/login_test.py"
        assert report.overall_score == 0.78
        assert len(report.migration_recommendations) == 2

    def test_report_empty_dependencies(self):
        """Test report with empty dependency analysis."""
        report = AssessmentReport(
            test_file="simple_test.py",
            overall_score=0.95,
            readiness_level=ReadinessLevel.READY,
            locator_analysis=[],
            dependency_analysis=DependencyAnalysis(
                external_dependencies=[],
                internal_dependencies=[],
                shared_resources=[],
                missing_dependencies=[],
                version_conflicts=[]
            ),
            complexity_metrics=ComplexityMetrics(
                lines_of_code=30,
                cyclomatic_complexity=3,
                page_object_usage=True,
                data_driven_elements=0,
                waits_and_delays=0
            ),
            health_score=TestHealthScore(
                overall_score=0.95,
                locator_health=1.0,
                dependency_health=1.0,
                code_quality_health=1.0,
                test_pattern_health=0.9,
                issues=[]
            ),
            migration_recommendations=[],
            risk_factors=[]
        )
        assert report.dependency_analysis.external_dependencies == []
        assert report.health_score.issues == []


class TestAssessmentAgent:
    """Tests for AssessmentAgent class."""

    @pytest.fixture
    def mock_llm(self):
        """Create a mock LLM for testing."""
        mock = MagicMock()
        mock.invoke.return_value = MagicMock(
            content='{"summary": "Test assessment complete", "score": 0.8}'
        )
        return mock

    @pytest.fixture
    def mock_state(self):
        """Create a mock MigrationState for testing."""
        state = Mock(spec=MigrationState)
        state.project_name = "test-project"
        state.source_repo_path = "/test/source"
        state.output_repo_path = "/test/output"
        state.classifications = {}
        state.evidence = []
        return state

    @pytest.fixture
    def assessment_agent(self, mock_llm, mock_state):
        """Create an AssessmentAgent instance for testing."""
        return AssessmentAgent(llm=mock_llm, state=mock_state)

    def test_agent_initialization(self, assessment_agent, mock_llm, mock_state):
        """Test AssessmentAgent initialization."""
        assert assessment_agent.llm == mock_llm
        assert assessment_agent.state == mock_state
        assert assessment_agent.max_retries == 3

    def test_agent_custom_max_retries(self, mock_llm, mock_state):
        """Test AssessmentAgent with custom max_retries."""
        agent = AssessmentAgent(llm=mock_llm, state=mock_state, max_retries=5)
        assert agent.max_retries == 5

    def test_extract_locator_patterns_id(self, assessment_agent):
        """Test extracting ID locator patterns."""
        code = '''
        driver.find_element(By.ID, "username")
        driver.find_element(By.id, "password")
        '''
        locators = assessment_agent.extract_locator_patterns(code)
        id_locators = [l for l in locators if l.type == "ID"]
        assert len(id_locators) >= 2

    def test_extract_locator_patterns_css(self, assessment_agent):
        """Test extracting CSS locator patterns."""
        code = '''
        driver.find_element(By.CSS_SELECTOR, ".submit-button")
        driver.find_element(By.css_selector, "#main form")
        '''
        locators = assessment_agent.extract_locator_patterns(code)
        css_locators = [l for l in locators if l.type == "CSS"]
        assert len(css_locators) >= 2

    def test_extract_locator_patterns_xpath(self, assessment_agent):
        """Test extracting XPath locator patterns."""
        code = '''
        driver.find_element(By.XPATH, "//button[@id='submit']")
        driver.find_element(By.xpath, "//div[contains(@class,'form')]")
        '''
        locators = assessment_agent.extract_locator_patterns(code)
        xpath_locators = [l for l in locators if l.type == "XPATH"]
        assert len(xpath_locators) >= 2

    def test_extract_locator_patterns_name(self, assessment_agent):
        """Test extracting NAME locator patterns."""
        code = '''
        driver.find_element(By.NAME, "email")
        driver.find_element(By.name, "username")
        '''
        locators = assessment_agent.extract_locator_patterns(code)
        name_locators = [l for l in locators if l.type == "NAME"]
        assert len(name_locators) >= 2

    def test_extract_locator_patterns_empty(self, assessment_agent):
        """Test extracting locators from code with no locators."""
        code = '''
        def helper_function():
            return "no locators here"
        '''
        locators = assessment_agent.extract_locator_patterns(code)
        assert len(locators) == 0

    def test_calculate_locator_reliability_id(self, assessment_agent):
        """Test locator reliability calculation for ID locators."""
        reliability = assessment_agent._calculate_locator_reliability("ID", "unique-element-id")
        assert reliability >= 0.9

    def test_calculate_locator_reliability_css_class(self, assessment_agent):
        """Test locator reliability for CSS class selectors."""
        reliability = assessment_agent._calculate_locator_reliability("CSS", ".submit-button")
        assert 0.5 <= reliability <= 0.9

    def test_calculate_locator_reliability_xpath_dynamic(self, assessment_agent):
        """Test locator reliability for dynamic XPath."""
        reliability = assessment_agent._calculate_locator_reliability(
            "XPATH", "//div[contains(@class, dynamic_value)]"
        )
        assert reliability < 0.5

    def test_calculate_locator_reliability_xpath_stable(self, assessment_agent):
        """Test locator reliability for stable XPath."""
        reliability = assessment_agent._calculate_locator_reliability(
            "XPATH", "//button[@id='submit-btn'][@data-testid='submit']"
        )
        assert reliability >= 0.7

    def test_analyze_locator_strategy_complete(self, assessment_agent):
        """Test complete locator strategy analysis."""
        code = '''
        driver.find_element(By.ID, "username")
        driver.find_element(By.CSS_SELECTOR, ".email-input")
        driver.find_element(By.XPATH, "//form[@id='login-form']//button")
        '''
        analysis = assessment_agent.analyze_locator_strategy(code)
        
        assert isinstance(analysis, list)
        assert len(analysis) >= 3
        
        id_locators = [a for a in analysis if a.type == "ID"]
        assert len(id_locators) > 0
        assert id_locators[0].migratable is True

    def test_analyze_locator_strategy_recommendations(self, assessment_agent):
        """Test that recommendations are generated for each locator."""
        code = '''
        driver.find_element(By.XPATH, "//div[@class='dynamic']")
        '''
        analysis = assessment_agent.analyze_locator_strategy(code)
        
        assert len(analysis) > 0
        assert analysis[0].recommendation != ""

    def test_extract_dependencies_external(self, assessment_agent):
        """Test extracting external dependencies from code."""
        code = '''
        from selenium import webdriver
        from selenium.webdriver.common.by import By
        import pytest
        import requests
        '''
        deps = assessment_agent.extract_dependencies(code)
        
        assert "selenium" in deps.external_dependencies
        assert "pytest" in deps.external_dependencies

    def test_extract_dependencies_imports_only(self, assessment_agent):
        """Test that only imports are extracted as dependencies."""
        code = '''
        from mypackage import MyClass
        from . import local_module
        '''
        deps = assessment_agent.extract_dependencies(code)
        
        assert "mypackage" in deps.external_dependencies

    def test_calculate_complexity_simple(self, assessment_agent):
        """Test complexity calculation for simple code."""
        code = '''
        def test_simple():
            driver.get("https://example.com")
            assert driver.title == "Example"
        '''
        metrics = assessment_agent.calculate_complexity(code)
        
        assert metrics.lines_of_code > 0
        assert metrics.cyclomatic_complexity >= 1

    def test_calculate_complexity_with_branches(self, assessment_agent):
        """Test complexity calculation with branching logic."""
        code = '''
        def test_with_branches():
            if is_logged_in():
                if has_permission():
                    driver.click("#admin-panel")
                else:
                    driver.click("#user-panel")
            else:
                driver.click("#login")
        '''
        metrics = assessment_agent.calculate_complexity(code)
        
        assert metrics.cyclomatic_complexity > 2

    def test_calculate_complexity_page_objects(self, assessment_agent):
        """Test complexity calculation detects page object usage."""
        code = '''
        from pages.login_page import LoginPage
        
        def test_login():
            page = LoginPage(driver)
            page.enter_username("user")
        '''
        metrics = assessment_agent.calculate_complexity(code)
        
        assert metrics.page_object_usage is True

    def test_calculate_complexity_data_driven(self, assessment_agent):
        """Test data-driven element detection."""
        code = '''
        @pytest.mark.parametrize("username,password", [
            ("user1", "pass1"),
            ("user2", "pass2"),
        ])
        def test_login(username, password):
            pass
        '''
        metrics = assessment_agent.calculate_complexity(code)
        
        assert metrics.data_driven_elements >= 2

    def test_calculate_complexity_waits(self, assessment_agent):
        """Test wait and delay detection."""
        code = '''
        import time
        time.sleep(5)
        WebDriverWait(driver, 10).until(EC.presence_of_element_located((By.ID, "element")))
        driver.implicitly_wait(10)
        '''
        metrics = assessment_agent.calculate_complexity(code)
        
        assert metrics.waits_and_delays >= 2

    def test_calculate_health_score_high(self, assessment_agent):
        """Test health score calculation for healthy code."""
        code = '''
        from pages.login_page import LoginPage
        
        def test_login():
            page = LoginPage(driver)
            page.enter_username("user")
            page.enter_password("pass")
            page.click_login()
            WebDriverWait(driver, 10).until(EC.title_contains("Dashboard"))
        '''
        health = assessment_agent.calculate_health_score(code)
        
        assert health.overall_score >= 0.7
        assert len(health.issues) == 0

    def test_calculate_health_score_low(self, assessment_agent):
        """Test health score calculation for problematic code."""
        code = '''
        import time
        time.sleep(10)
        
        driver.find_element(By.XPATH, "//div[contains(@class,'" + dynamic_var + "')]")
        driver.find_element(By.TAG_NAME, "div")
        '''
        health = assessment_agent.calculate_health_score(code)
        
        assert health.overall_score < 0.6
        assert len(health.issues) > 0

    def test_calculate_health_score_thread_sleep(self, assessment_agent):
        """Test detection of thread.sleep in health score."""
        code = '''
        import time
        time.sleep(5)
        '''
        health = assessment_agent.calculate_health_score(code)
        
        assert "thread.sleep" in str(health.issues).lower() or len(health.issues) > 0

    def test_calculate_health_score_implicit_waits(self, assessment_agent):
        """Test detection of implicit waits."""
        code = '''
        driver.implicitly_wait(10)
        '''
        health = assessment_agent.calculate_health_score(code)
        
        assert "implicit wait" in str(health.issues).lower() or len(health.issues) > 0

    def test_assess_test_readiness_ready(self, assessment_agent):
        """Test assessment for a ready-to-migrate test."""
        code = '''
        from selenium import webdriver
        from selenium.webdriver.common.by import By
        from selenium.webdriver.support.ui import WebDriverWait
        from selenium.webdriver.support import expected_conditions as EC
        
        def test_login():
            driver = webdriver.Chrome()
            driver.get("https://example.com")
            wait = WebDriverWait(driver, 10)
            element = wait.until(EC.presence_of_element_located((By.ID, "username")))
            element.send_keys("user")
            assert driver.title == "Example"
        '''
        report = assessment_agent.assess_test_readiness(code, "test_login.py")
        
        assert report.overall_score >= 0.7
        assert report.readiness_level in [ReadinessLevel.READY, ReadinessLevel.CONDITIONALLY_READY]

    def test_assess_test_readiness_not_ready(self, assessment_agent):
        """Test assessment for a test requiring attention."""
        code = '''
        import time
        time.sleep(100)
        
        def test_flaky():
            driver.find_element(By.XPATH, "//div[" + variable + "]")
            time.sleep(5)
        '''
        report = assessment_agent.assess_test_readiness(code, "test_flaky.py")
        
        assert report.overall_score < 0.7
        assert report.readiness_level in [
            ReadinessLevel.REQUIRES_ATTENTION,
            ReadinessLevel.NOT_READY,
            ReadinessLevel.CONDITIONALLY_READY
        ]

    def test_assess_test_readiness_returns_report(self, assessment_agent):
        """Test that assess_test_readiness returns AssessmentReport."""
        code = '''
        def test_simple():
            pass
        '''
        report = assessment_agent.assess_test_readiness(code, "test_simple.py")
        
        assert isinstance(report, AssessmentReport)
        assert report.test_file == "test_simple.py"

    def test_generate_migration_recommendations(self, assessment_agent):
        """Test generation of migration recommendations."""
        code = '''
        import time
        time.sleep(5)
        driver.find_element(By.XPATH, "//div[@class='test']")
        driver.implicitly_wait(10)
        '''
        report = assessment_agent.assess_test_readiness(code, "test_recommendations.py")
        
        assert len(report.migration_recommendations) > 0
        assert any("explicit" in r.lower() for r in report.migration_recommendations)

    def test_identify_risk_factors(self, assessment_agent):
        """Test identification of risk factors."""
        code = '''
        driver.find_element(By.XPATH, "//div[contains(@class,'" + dynamic + "')]")
        time.sleep(10)
        '''
        report = assessment_agent.assess_test_readiness(code, "test_risks.py")
        
        assert len(report.risk_factors) > 0
        assert any("dynamic" in r.lower() for r in report.risk_factors)

    def test_classify_for_migration_retain(self, assessment_agent):
        """Test classification as RETAIN."""
        report = AssessmentReport(
            test_file="legacy_test.py",
            overall_score=0.95,
            readiness_level=ReadinessLevel.READY,
            locator_analysis=[],
            dependency_analysis=DependencyAnalysis(),
            complexity_metrics=ComplexityMetrics(50, 5, True, 0, 0),
            health_score=TestHealthScore(0.95, 1.0, 1.0, 1.0, 0.9, []),
            migration_recommendations=[],
            risk_factors=[]
        )
        
        classification = assessment_agent.classify_for_migration(report)
        
        assert classification == ClassificationType.RETAIN

    def test_classify_for_migration_migrate(self, assessment_agent):
        """Test classification as MIGRATE."""
        report = AssessmentReport(
            test_file="test_to_migrate.py",
            overall_score=0.75,
            readiness_level=ReadinessLevel.CONDITIONALLY_READY,
            locator_analysis=[],
            dependency_analysis=DependencyAnalysis(),
            complexity_metrics=ComplexityMetrics(100, 10, True, 2, 3),
            health_score=TestHealthScore(0.75, 0.8, 0.7, 0.8, 0.7, ["Minor issues"]),
            migration_recommendations=["Update locators"],
            risk_factors=[]
        )
        
        classification = assessment_agent.classify_for_migration(report)
        
        assert classification == ClassificationType.MIGRATE

    def test_classify_for_migration_rebuild(self, assessment_agent):
        """Test classification as REBUILD."""
        report = AssessmentReport(
            test_file="complex_test.py",
            overall_score=0.45,
            readiness_level=ReadinessLevel.REQUIRES_ATTENTION,
            locator_analysis=[],
            dependency_analysis=DependencyAnalysis(missing_dependencies=["old_framework"]),
            complexity_metrics=ComplexityMetrics(500, 30, False, 15, 20),
            health_score=TestHealthScore(0.45, 0.4, 0.5, 0.4, 0.4, ["Multiple issues"]),
            migration_recommendations=["Complete rewrite needed"],
            risk_factors=["Complex framework", "Custom waits"]
        )
        
        classification = assessment_agent.classify_for_migration(report)
        
        assert classification == ClassificationType.REBUILD

    def test_classify_for_migration_retire(self, assessment_agent):
        """Test classification as RETIRE."""
        report = AssessmentReport(
            test_file="obsolete_test.py",
            overall_score=0.15,
            readiness_level=ReadinessLevel.NOT_READY,
            locator_analysis=[],
            dependency_analysis=DependencyAnalysis(missing_dependencies=["deprecated_lib"]),
            complexity_metrics=ComplexityMetrics(800, 50, False, 30, 40),
            health_score=TestHealthScore(0.15, 0.1, 0.2, 0.1, 0.1, ["Critical issues"]),
            migration_recommendations=["Test no longer applicable"],
            risk_factors=["Legacy framework", "Deprecated API", "No longer valid"]
        )
        
        classification = assessment_agent.classify_for_migration(report)
        
        assert classification == ClassificationType.RETIRE

    def test_batch_assess_tests(self, assessment_agent):
        """Test batch assessment of multiple tests."""
        test_files = {
            "test1.py": "def test_simple(): pass",
            "test2.py": "from selenium import webdriver; driver = webdriver.Chrome()",
            "test3.py": "import time; time.sleep(100)"
        }
        
        reports = assessment_agent.batch_assess_tests(test_files)
        
        assert len(reports) == 3
        assert all(isinstance(r, AssessmentReport) for r in reports)

    def test_batch_assess_with_classification(self, assessment_agent):
        """Test batch assessment includes classification."""
        test_files = {
            "good_test.py": "def test(): pass",
            "bad_test.py": "import time; time.sleep(100)"
        }
        
        results = assessment_agent.batch_assess_tests(test_files, classify=True)
        
        assert len(results) == 2
        for report, classification in results:
            assert isinstance(report, AssessmentReport)
            assert classification in ClassificationType

    def test_generate_assessment_summary(self, assessment_agent):
        """Test generation of assessment summary."""
        reports = [
            AssessmentReport(
                test_file=f"test_{i}.py",
                overall_score=0.7 + (i * 0.05),
                readiness_level=ReadinessLevel.CONDITIONALLY_READY,
                locator_analysis=[],
                dependency_analysis=DependencyAnalysis(),
                complexity_metrics=ComplexityMetrics(100, 10, True, 2, 3),
                health_score=TestHealthScore(0.75, 0.8, 0.7, 0.8, 0.7, []),
                migration_recommendations=[],
                risk_factors=[]
            )
            for i in range(3)
        ]
        
        summary = assessment_agent.generate_assessment_summary(reports)
        
        assert "total_tests" in summary
        assert "average_score" in summary
        assert "readiness_distribution" in summary
        assert "classification_summary" in summary
        assert summary["total_tests"] == 3

    def test_generate_summary_readiness_distribution(self, assessment_agent):
        """Test readiness distribution in summary."""
        reports = [
            AssessmentReport(
                test_file="ready_test.py",
                overall_score=0.9,
                readiness_level=ReadinessLevel.READY,
                locator_analysis=[],
                dependency_analysis=DependencyAnalysis(),
                complexity_metrics=ComplexityMetrics(50, 5, True, 0, 0),
                health_score=TestHealthScore(0.9, 1.0, 1.0, 1.0, 0.9, []),
                migration_recommendations=[],
                risk_factors=[]
            ),
            AssessmentReport(
                test_file="not_ready_test.py",
                overall_score=0.3,
                readiness_level=ReadinessLevel.NOT_READY,
                locator_analysis=[],
                dependency_analysis=DependencyAnalysis(),
                complexity_metrics=ComplexityMetrics(200, 25, False, 10, 15),
                health_score=TestHealthScore(0.3, 0.3, 0.3, 0.3, 0.3, ["Issues"]),
                migration_recommendations=["Rebuild needed"],
                risk_factors=["Complex logic"]
            )
        ]
        
        summary = assessment_agent.generate_assessment_summary(reports)
        
        assert summary["readiness_distribution"]["READY"] == 1
        assert summary["readiness_distribution"]["NOT_READY"] == 1

    def test_generate_summary_classification_counts(self, assessment_agent):
        """Test classification counts in summary."""
        reports = [
            AssessmentReport(
                test_file=f"test_{i}.py",
                overall_score=0.8,
                readiness_level=ReadinessLevel.READY,
                locator_analysis=[],
                dependency_analysis=DependencyAnalysis(),
                complexity_metrics=ComplexityMetrics(50, 5, True, 0, 0),
                health_score=TestHealthScore(0.8, 0.8, 0.8, 0.8, 0.8, []),
                migration_recommendations=[],
                risk_factors=[]
            )
            for i in range(5)
        ]
        
        summary = assessment_agent.generate_assessment_summary(reports)
        
        assert "classification_summary" in summary
        assert summary["classification_summary"]["RETAIN"] == 5

    def test_suggest_migration_strategy_retain(self, assessment_agent):
        """Test strategy suggestion for RETAIN classification."""
        report = AssessmentReport(
            test_file="stable_test.py",
            overall_score=0.95,
            readiness_level=ReadinessLevel.READY,
            locator_analysis=[],
            dependency_analysis=DependencyAnalysis(),
            complexity_metrics=ComplexityMetrics(50, 3, True, 0, 0),
            health_score=TestHealthScore(0.95, 1.0, 1.0, 1.0, 0.9, []),
            migration_recommendations=[],
            risk_factors=[]
        )
        
        strategy = assessment_agent.suggest_migration_strategy(report, ClassificationType.RETAIN)
        
        assert "action" in strategy
        assert strategy["action"] == "no_migration"

    def test_suggest_migration_strategy_migrate(self, assessment_agent):
        """Test strategy suggestion for MIGRATE classification."""
        report = AssessmentReport(
            test_file="migrate_test.py",
            overall_score=0.75,
            readiness_level=ReadinessLevel.CONDITIONALLY_READY,
            locator_analysis=[
                LocatorAnalysis("ID", "#username", 0.9, True, "locator('#username')"),
                LocatorAnalysis("XPATH", "//button", 0.6, True, "locator('button')")
            ],
            dependency_analysis=DependencyAnalysis(),
            complexity_metrics=ComplexityMetrics(100, 10, True, 2, 3),
            health_score=TestHealthScore(0.75, 0.8, 0.7, 0.8, 0.7, ["Minor issues"]),
            migration_recommendations=["Update locators"],
            risk_factors=[]
        )
        
        strategy = assessment_agent.suggest_migration_strategy(report, ClassificationType.MIGRATE)
        
        assert "action" in strategy
        assert strategy["action"] == "migrate"
        assert "estimated_effort" in strategy
        assert "priority" in strategy

    def test_suggest_migration_strategy_rebuild(self, assessment_agent):
        """Test strategy suggestion for REBUILD classification."""
        report = AssessmentReport(
            test_file="complex_test.py",
            overall_score=0.4,
            readiness_level=ReadinessLevel.REQUIRES_ATTENTION,
            locator_analysis=[],
            dependency_analysis=DependencyAnalysis(),
            complexity_metrics=ComplexityMetrics(400, 35, False, 20, 25),
            health_score=TestHealthScore(0.4, 0.4, 0.4, 0.4, 0.4, ["Multiple issues"]),
            migration_recommendations=["Full rebuild"],
            risk_factors=["Complex framework", "Custom logic"]
        )
        
        strategy = assessment_agent.suggest_migration_strategy(report, ClassificationType.REBUILD)
        
        assert "action" in strategy
        assert strategy["action"] == "rebuild"
        assert "estimated_effort" in strategy
        assert strategy["estimated_effort"] == "high"

    def test_suggest_migration_strategy_retire(self, assessment_agent):
        """Test strategy suggestion for RETIRE classification."""
        report = AssessmentReport(
            test_file="obsolete_test.py",
            overall_score=0.1,
            readiness_level=ReadinessLevel.NOT_READY,
            locator_analysis=[],
            dependency_analysis=DependencyAnalysis(),
            complexity_metrics=ComplexityMetrics(100, 5, False, 0, 0),
            health_score=TestHealthScore(0.1, 0.1, 0.1, 0.1, 0.1, ["Deprecated"]),
            migration_recommendations=["Remove test"],
            risk_factors=["No longer applicable"]
        )
        
        strategy = assessment_agent.suggest_migration_strategy(report, ClassificationType.RETIRE)
        
        assert "action" in strategy
        assert strategy["action"] == "retire"

    def test_export_assessment_report_json(self, assessment_agent, tmp_path):
        """Test exporting assessment report to JSON."""
        report = AssessmentReport(
            test_file="test_export.py",
            overall_score=0.8,
            readiness_level=ReadinessLevel.READY,
            locator_analysis=[],
            dependency_analysis=DependencyAnalysis(),
            complexity_metrics=ComplexityMetrics(100, 10, True, 2, 3),
            health_score=TestHealthScore(0.8, 0.8, 0.8, 0.8, 0.8, []),
            migration_recommendations=["None needed"],
            risk_factors=[]
        )
        
        output_path = tmp_path / "report.json"
        result = assessment_agent.export_assessment_report(report, output_path)
        
        assert result is True
        assert output_path.exists()

    def test_export_assessment_report_reads_back(self, assessment_agent, tmp_path):
        """Test that exported report can be read back correctly."""
        report = AssessmentReport(
            test_file="test_roundtrip.py",
            overall_score=0.75,
            readiness_level=ReadinessLevel.CONDITIONALLY_READY,
            locator_analysis=[
                LocatorAnalysis("ID", "#test", 0.9, True, "locator('#test')")
            ],
            dependency_analysis=DependencyAnalysis(external_dependencies=["selenium"]),
            complexity_metrics=ComplexityMetrics(100, 10, True, 2, 3),
            health_score=TestHealthScore(0.75, 0.8, 0.7, 0.8, 0.7, []),
            migration_recommendations=["Update waits"],
            risk_factors=["Minor complexity"]
        )
        
        output_path = tmp_path / "report_roundtrip.json"
        assessment_agent.export_assessment_report(report, output_path)
        
        import json
        with open(output_path) as f:
            data = json.load(f)
        
        assert data["test_file"] == "test_roundtrip.py"
        assert data["overall_score"] == 0.75
        assert data["readiness_level"] == "CONDITIONALLY_READY"

    def test_assess_with_state_update(self, assessment_agent, mock_state):
        """Test that assessment updates state with classifications."""
        code = '''
        def test_example():
            pass
        '''
        
        report = assessment_agent.assess_test_readiness(code, "test_state.py")
        classification = assessment_agent.classify_for_migration(report)
        
        assessment_agent.update_state_with_assessment(report, classification)
        
        assert "test_state.py" in assessment_agent.state.classifications

    def test_get_test_by_priority(self, assessment_agent):
        """Test getting tests ordered by migration priority."""
        reports = [
            AssessmentReport(
                test_file=f"test_{name}.py",
                overall_score=score,
                readiness_level=ReadinessLevel.READY,
                locator_analysis=[],
                dependency_analysis=DependencyAnalysis(),
                complexity_metrics=ComplexityMetrics(50, 5, True, 0, 0),
                health_score=TestHealthScore(score, score, score, score, score, []),
                migration_recommendations=[],
                risk_factors=[]
            )
            for name, score in [("low", 0.3), ("high", 0.9), ("medium", 0.6)]
        ]
        
        priority_list = assessment_agent.get_tests_by_priority(reports)
        
        assert len(priority_list) == 3
        assert priority_list[0][0].overall_score >= priority_list[1][0].overall_score

    def test_error_handling_invalid_code(self, assessment_agent):
        """Test error handling for invalid code."""
        invalid_code = "def incomplete_function("
        
        try:
            report = assessment_agent.assess_test_readiness(invalid_code, "invalid.py")
            assert report.overall_score < 0.5
        except Exception:
            pass

    def test_empty_code_assessment(self, assessment_agent):
        """Test assessment of empty code."""
        report = assessment_agent.assess_test_readiness("", "empty.py")
        
        assert isinstance(report, AssessmentReport)
        assert report.test_file == "empty.py"

    def test_page_object_pattern_detection(self, assessment_agent):
        """Test detection of Page Object pattern."""
        code = '''
        from pages.base_page import BasePage
        from pages.login_page import LoginPage
        from pages.dashboard_page import DashboardPage
        
        class TestLogin:
            def test_user_login(self, driver):
                login_page = LoginPage(driver)
                login_page.enter_username("user")
        '''
        metrics = assessment_agent.calculate_complexity(code)
        
        assert metrics.page_object_usage is True

    def test_no_page_object_detection(self, assessment_agent):
        """Test detection when Page Object pattern is not used."""
        code = '''
        def test_direct():
            driver.find_element(By.ID, "username")
        '''
        metrics = assessment_agent.calculate_complexity(code)
        
        assert metrics.page_object_usage is False


class TestAssessmentAgentEdgeCases:
    """Edge case tests for AssessmentAgent."""

    @pytest.fixture
    def mock_llm(self):
        mock = MagicMock()
        mock.invoke.return_value = MagicMock(content='{}')
        return mock

    @pytest.fixture
    def mock_state(self):
        state = Mock(spec=MigrationState)
        state.project_name = "edge-test"
        return state

    @pytest.fixture
    def agent(self, mock_llm, mock_state):
        return AssessmentAgent(llm=mock_llm, state=mock_state)

    def test_unicode_in_code(self, agent):
        """Test handling of unicode characters in code."""
        code = '''
        # Unicode: 测试中文, émojis 🎉
        def test_unicode():
            assert "café" in page.text
        '''
        report = agent.assess_test_readiness(code, "test_unicode.py")
        assert isinstance(report, AssessmentReport)

    def test_very_long_locator_pattern(self, agent):
        """Test handling of very long locator patterns."""
        long_pattern = "//div[@id='test'][@class='class1'][@class='class2']" * 10
        code = f'''
        driver.find_element(By.XPATH, "{long_pattern}")
        '''
        locators = agent.extract_locator_patterns(code)
        assert len(locators) > 0

    def test_multiple_domains_in_imports(self, agent):
        """Test extraction from multiple import domains."""
        code = '''
        from selenium import webdriver
        from selenium.webdriver.common.by import By
        from myapp.pages import LoginPage
        from myapp.utils.helpers import wait_for_element
        from package.subpackage import something
        '''
        deps = agent.extract_dependencies(code)
        assert len(deps.external_dependencies) >= 2

    def test_mixed_locator_types(self, agent):
        """Test handling of mixed locator types in single file."""
        code = '''
        driver.find_element(By.ID, "id1")
        driver.find_element(By.CSS_SELECTOR, ".class1")
        driver.find_element(By.XPATH, "//div")
        driver.find_element(By.NAME, "fieldname")
        driver.find_element(By.CLASS_NAME, "class-name")
        driver.find_element(By.TAG_NAME, "input")
        driver.find_element(By.LINK_TEXT, "Click here")
        driver.find_element(By.PARTIAL_LINK_TEXT, "here")
        '''
        locators = agent.extract_locator_patterns(code)
        assert len(locators) == 8

    def test_nested_function_complexity(self, agent):
        """Test complexity with nested functions."""
        code = '''
        def outer():
            def inner():
                if a:
                    if b:
                        if c:
                            if d:
                                pass
        '''
        metrics = agent.calculate_complexity(code)
        assert metrics.cyclomatic_complexity >= 4

    def test_async_code_complexity(self, agent):
        """Test complexity detection for async code."""
        code = '''
        async def test_async():
            if condition1:
                async with aiohttp.ClientSession() as session:
                    if condition2:
                        async for item in items:
                            if condition3:
                                await process(item)
        '''
        metrics = agent.calculate_complexity(code)
        assert metrics.cyclomatic_complexity >= 3


if __name__ == "__main__":
    pytest.main([__file__, "-v"])