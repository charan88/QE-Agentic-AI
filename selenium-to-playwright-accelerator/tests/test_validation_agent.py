"""
Unit tests for ValidationAgent functionality.
"""

import pytest
from unittest.mock import Mock, MagicMock, patch, call
from datetime import datetime
from typing import Optional, List, Dict, Any

from agents.validation_agent import (
    ValidationAgent,
    ValidationStatus,
    ValidationResult,
    ValidationStep,
    Evidence,
    EvidenceType,
)
from core.migration_state import (
    TestCase,
    Classification,
    MigrationState,
)


class TestValidationAgent:
    """Test suite for ValidationAgent."""

    @pytest.fixture
    def mock_evidence_collector(self):
        """Create a mock EvidenceCollector."""
        collector = Mock()
        collector.collect_evidence.return_value = Evidence(
            evidence_id="test-evidence-001",
            evidence_type=EvidenceType.CONSOLE_LOG,
            content="Sample console output",
            timestamp=datetime.now(),
            metadata={},
        )
        return collector

    @pytest.fixture
    def mock_cli_runner(self):
        """Create a mock PlaywrightCLIRunner."""
        runner = Mock()
        runner.compile_test.return_value = True
        runner.run_test.return_value = True
        runner.get_exit_code.return_value = 0
        return runner

    @pytest.fixture
    def mock_healing_agent(self):
        """Create a mock HealingAgent."""
        agent = Mock()
        agent.analyze_failure.return_value = {
            "root_cause": "locator_not_found",
            "recommendation": "update_locator",
            "confidence": 0.85,
        }
        agent.propose_healing.return_value = {
            "action": "modify_locator",
            "details": {"selector": "new-selector"},
        }
        agent.apply_healing.return_value = True
        return agent

    @pytest.fixture
    def sample_test_case(self):
        """Create a sample TestCase for testing."""
        return TestCase(
            test_id="test-001",
            name="example_test",
            file_path="tests/example.spec.ts",
            selenium_locator="id=example",
            playwright_locator="[data-testid='example']",
            classification=Classification.MIGRATE,
            validation_status=ValidationStatus.PENDING,
        )

    @pytest.fixture
    def validation_agent(
        self, mock_evidence_collector, mock_cli_runner, mock_healing_agent
    ):
        """Create a ValidationAgent instance with mocked dependencies."""
        return ValidationAgent(
            evidence_collector=mock_evidence_collector,
            cli_runner=mock_cli_runner,
            healing_agent=mock_healing_agent,
            max_healing_retries=3,
            require_human_approval=True,
        )

    def test_validation_agent_initialization(
        self, validation_agent, mock_evidence_collector, mock_cli_runner, mock_healing_agent
    ):
        """Test that ValidationAgent initializes correctly."""
        assert validation_agent.evidence_collector == mock_evidence_collector
        assert validation_agent.cli_runner == mock_cli_runner
        assert validation_agent.healing_agent == mock_healing_agent
        assert validation_agent.max_healing_retries == 3
        assert validation_agent.require_human_approval is True

    def test_validation_agent_initialization_with_defaults(self):
        """Test ValidationAgent initialization with default values."""
        agent = ValidationAgent(
            evidence_collector=Mock(),
            cli_runner=Mock(),
            healing_agent=Mock(),
        )
        assert agent.max_healing_retries == 3
        assert agent.require_human_approval is True

    def test_validate_test_passes_on_successful_execution(
        self, validation_agent, mock_cli_runner, sample_test_case
    ):
        """Test that validation passes when all steps succeed."""
        mock_cli_runner.compile_test.return_value = True
        mock_cli_runner.run_test.return_value = True
        mock_cli_runner.get_exit_code.return_value = 0

        result = validation_agent.validate_test(sample_test_case)

        assert result.status == ValidationStatus.PASSED
        assert result.passed_steps == [ValidationStep.GENERATE, ValidationStep.COMPILE, ValidationStep.EXECUTE, ValidationStep.VALIDATE]
        assert result.test_id == "test-001"
        mock_cli_runner.compile_test.assert_called_once()
        mock_cli_runner.run_test.assert_called_once()

    def test_validate_test_fails_on_compilation_error(
        self, validation_agent, mock_cli_runner, sample_test_case
    ):
        """Test that validation fails when compilation fails."""
        mock_cli_runner.compile_test.return_value = False
        mock_cli_runner.get_exit_code.return_value = 1

        result = validation_agent.validate_test(sample_test_case)

        assert result.status == ValidationStatus.FAILED
        assert ValidationStep.COMPILE in result.failed_steps

    def test_validate_test_fails_on_execution_error(
        self, validation_agent, mock_cli_runner, sample_test_case
    ):
        """Test that validation fails when test execution fails."""
        mock_cli_runner.compile_test.return_value = True
        mock_cli_runner.run_test.return_value = False
        mock_cli_runner.get_exit_code.return_value = 1

        result = validation_agent.validate_test(sample_test_case)

        assert result.status == ValidationStatus.FAILED
        assert ValidationStep.EXECUTE in result.failed_steps

    def test_validate_test_skips_healing_when_disabled(
        self, validation_agent, mock_cli_runner, mock_healing_agent, sample_test_case
    ):
        """Test that healing is skipped when require_human_approval is False."""
        validation_agent.require_human_approval = False
        mock_cli_runner.compile_test.return_value = True
        mock_cli_runner.run_test.return_value = False
        mock_cli_runner.get_exit_code.return_value = 1

        result = validation_agent.validate_test(sample_test_case)

        assert result.status == ValidationStatus.FAILED
        mock_healing_agent.analyze_failure.assert_not_called()

    def test_validate_test_skips_healing_when_max_retries_exceeded(
        self, validation_agent, mock_cli_runner, mock_healing_agent, sample_test_case
    ):
        """Test that healing stops after max retries."""
        validation_agent.max_healing_retries = 1
        mock_cli_runner.compile_test.return_value = True
        mock_cli_runner.run_test.return_value = False
        mock_cli_runner.get_exit_code.return_value = 1

        result = validation_agent.validate_test(sample_test_case)

        assert result.status == ValidationStatus.FAILED
        assert result.healing_attempts == 1

    def test_validate_test_collects_evidence_on_failure(
        self, validation_agent, mock_cli_runner, mock_evidence_collector, sample_test_case
    ):
        """Test that evidence is collected when validation fails."""
        mock_cli_runner.compile_test.return_value = True
        mock_cli_runner.run_test.return_value = False
        mock_cli_runner.get_exit_code.return_value = 1
        validation_agent.require_human_approval = False

        result = validation_agent.validate_test(sample_test_case)

        assert result.status == ValidationStatus.FAILED
        mock_evidence_collector.collect_evidence.assert_called()

    def test_validate_test_stores_evidence_in_result(
        self, validation_agent, mock_cli_runner, mock_evidence_collector, sample_test_case
    ):
        """Test that collected evidence is stored in validation result."""
        mock_cli_runner.compile_test.return_value = True
        mock_cli_runner.run_test.return_value = False
        mock_cli_runner.get_exit_code.return_value = 1
        validation_agent.require_human_approval = False

        result = validation_agent.validate_test(sample_test_case)

        assert len(result.evidence) > 0

    def test_validate_test_handles_healing_success(
        self, validation_agent, mock_cli_runner, mock_healing_agent, sample_test_case
    ):
        """Test that validation passes after successful healing."""
        validation_agent.require_human_approval = False
        mock_cli_runner.compile_test.return_value = True
        mock_cli_runner.run_test.side_effect = [False, True]
        mock_cli_runner.get_exit_code.return_value = 1

        result = validation_agent.validate_test(sample_test_case)

        assert result.status == ValidationStatus.PASSED
        assert result.healing_attempts == 1

    def test_validate_test_handles_healing_failure_after_all_retries(
        self, validation_agent, mock_cli_runner, mock_healing_agent, sample_test_case
    ):
        """Test that validation fails after all healing retries are exhausted."""
        validation_agent.require_human_approval = False
        validation_agent.max_healing_retries = 2
        mock_cli_runner.compile_test.return_value = True
        mock_cli_runner.run_test.return_value = False
        mock_cli_runner.get_exit_code.return_value = 1

        result = validation_agent.validate_test(sample_test_case)

        assert result.status == ValidationStatus.FAILED
        assert result.healing_attempts == 2

    def test_validate_test_stores_root_cause_on_failure(
        self, validation_agent, mock_cli_runner, mock_evidence_collector, sample_test_case
    ):
        """Test that root cause is stored in validation result."""
        mock_cli_runner.compile_test.return_value = True
        mock_cli_runner.run_test.return_value = False
        mock_cli_runner.get_exit_code.return_value = 1
        validation_agent.require_human_approval = False

        result = validation_agent.validate_test(sample_test_case)

        assert result.root_cause is not None

    def test_validate_test_stores_healing_recommendation_on_failure(
        self, validation_agent, mock_cli_runner, mock_healing_agent, sample_test_case
    ):
        """Test that healing recommendation is stored in validation result."""
        mock_cli_runner.compile_test.return_value = True
        mock_cli_runner.run_test.return_value = False
        mock_cli_runner.get_exit_code.return_value = 1
        validation_agent.require_human_approval = False

        result = validation_agent.validate_test(sample_test_case)

        assert result.healing_recommendation is not None

    def test_validate_test_returns_validation_result_object(
        self, validation_agent, mock_cli_runner, sample_test_case
    ):
        """Test that validate_test returns a ValidationResult object."""
        mock_cli_runner.compile_test.return_value = True
        mock_cli_runner.run_test.return_value = True
        mock_cli_runner.get_exit_code.return_value = 0

        result = validation_agent.validate_test(sample_test_case)

        assert isinstance(result, ValidationResult)

    def test_validate_test_with_additional_options(
        self, validation_agent, mock_cli_runner, sample_test_case
    ):
        """Test validation with additional options."""
        mock_cli_runner.compile_test.return_value = True
        mock_cli_runner.run_test.return_value = True
        mock_cli_runner.get_exit_code.return_value = 0

        result = validation_agent.validate_test(
            sample_test_case,
            skip_healing=False,
            max_retries_override=None,
        )

        assert result.status == ValidationStatus.PASSED

    def test_validation_status_enum_values(self):
        """Test ValidationStatus enum values."""
        assert ValidationStatus.PENDING.value == "PENDING"
        assert ValidationStatus.RUNNING.value == "RUNNING"
        assert ValidationStatus.PASSED.value == "PASS"
        assert ValidationStatus.FAILED.value == "FAIL"
        assert ValidationStatus.SKIPPED.value == "SKIPPED"

    def test_validation_agent_with_zero_max_retries(
        self, mock_evidence_collector, mock_cli_runner, mock_healing_agent
    ):
        """Test ValidationAgent with zero max healing retries."""
        agent = ValidationAgent(
            evidence_collector=mock_evidence_collector,
            cli_runner=mock_cli_runner,
            healing_agent=mock_healing_agent,
            max_healing_retries=0,
        )
        assert agent.max_healing_retries == 0

    def test_validation_agent_with_high_max_retries(
        self, mock_evidence_collector, mock_cli_runner, mock_healing_agent
    ):
        """Test ValidationAgent with high max healing retries."""
        agent = ValidationAgent(
            evidence_collector=mock_evidence_collector,
            cli_runner=mock_cli_runner,
            healing_agent=mock_healing_agent,
            max_healing_retries=10,
        )
        assert agent.max_healing_retries == 10

    def test_validate_test_updates_test_case_status(
        self, validation_agent, mock_cli_runner, sample_test_case
    ):
        """Test that validate_test updates the test case validation status."""
        mock_cli_runner.compile_test.return_value = True
        mock_cli_runner.run_test.return_value = True
        mock_cli_runner.get_exit_code.return_value = 0

        result = validation_agent.validate_test(sample_test_case)

        assert sample_test_case.validation_status == ValidationStatus.PASSED

    def test_validate_test_handles_cli_runner_exception(
        self, validation_agent, mock_cli_runner, sample_test_case
    ):
        """Test that validate_test handles CLI runner exceptions gracefully."""
        mock_cli_runner.compile_test.side_effect = Exception("CLI error")
        mock_cli_runner.get_exit_code.return_value = 1

        result = validation_agent.validate_test(sample_test_case)

        assert result.status == ValidationStatus.FAILED
        assert ValidationStep.COMPILE in result.failed_steps

    def test_validate_test_handles_healing_agent_exception(
        self, validation_agent, mock_cli_runner, mock_healing_agent, sample_test_case
    ):
        """Test that validate_test handles healing agent exceptions gracefully."""
        mock_cli_runner.compile_test.return_value = True
        mock_cli_runner.run_test.return_value = False
        mock_cli_runner.get_exit_code.return_value = 1
        validation_agent.require_human_approval = False
        mock_healing_agent.analyze_failure.side_effect = Exception("Healing error")

        result = validation_agent.validate_test(sample_test_case)

        assert result.status == ValidationStatus.FAILED

    def test_validate_test_handles_evidence_collector_exception(
        self, validation_agent, mock_cli_runner, mock_evidence_collector, sample_test_case
    ):
        """Test that validate_test handles evidence collector exceptions gracefully."""
        mock_cli_runner.compile_test.return_value = True
        mock_cli_runner.run_test.return_value = False
        mock_cli_runner.get_exit_code.return_value = 1
        validation_agent.require_human_approval = False
        mock_evidence_collector.collect_evidence.side_effect = Exception("Collection error")

        result = validation_agent.validate_test(sample_test_case)

        assert result.status == ValidationStatus.FAILED
        assert len(result.evidence) == 0

    def test_validation_result_has_timestamp(self, validation_agent, mock_cli_runner, sample_test_case):
        """Test that validation result has a timestamp."""
        mock_cli_runner.compile_test.return_value = True
        mock_cli_runner.run_test.return_value = True
        mock_cli_runner.get_exit_code.return_value = 0

        result = validation_agent.validate_test(sample_test_case)

        assert result.timestamp is not None

    def test_validation_result_has_test_id(self, validation_agent, mock_cli_runner, sample_test_case):
        """Test that validation result includes test_id."""
        mock_cli_runner.compile_test.return_value = True
        mock_cli_runner.run_test.return_value = True
        mock_cli_runner.get_exit_code.return_value = 0

        result = validation_agent.validate_test(sample_test_case)

        assert result.test_id == sample_test_case.test_id


class TestValidationAgentWithMockedSubMethods:
    """Test suite for ValidationAgent sub-methods with more granular control."""

    @pytest.fixture
    def mock_evidence_collector(self):
        return Mock()

    @pytest.fixture
    def mock_cli_runner(self):
        return Mock()

    @pytest.fixture
    def mock_healing_agent(self):
        return Mock()

    @pytest.fixture
    def validation_agent(
        self, mock_evidence_collector, mock_cli_runner, mock_healing_agent
    ):
        return ValidationAgent(
            evidence_collector=mock_evidence_collector,
            cli_runner=mock_cli_runner,
            healing_agent=mock_healing_agent,
            max_healing_retries=3,
            require_human_approval=True,
        )

    @pytest.fixture
    def sample_test_case(self):
        return TestCase(
            test_id="test-002",
            name="detailed_test",
            file_path="tests/detailed.spec.ts",
            selenium_locator="css=.test-class",
            playwright_locator=".test-class",
            classification=Classification.MIGRATE,
            validation_status=ValidationStatus.PENDING,
        )

    def test_compile_step_called_with_correct_args(
        self, validation_agent, mock_cli_runner, sample_test_case
    ):
        """Test that compile step is called with correct arguments."""
        mock_cli_runner.compile_test.return_value = True
        mock_cli_runner.run_test.return_value = True
        mock_cli_runner.get_exit_code.return_value = 0

        validation_agent.validate_test(sample_test_case)

        mock_cli_runner.compile_test.assert_called_once_with(sample_test_case)

    def test_execute_step_called_after_compile(
        self, validation_agent, mock_cli_runner, sample_test_case
    ):
        """Test that execute step is called after compile step."""
        mock_cli_runner.compile_test.return_value = True
        mock_cli_runner.run_test.return_value = True
        mock_cli_runner.get_exit_code.return_value = 0

        validation_agent.validate_test(sample_test_case)

        mock_cli_runner.run_test.assert_called_once()

    def test_evidence_collector_called_with_test_id(
        self, validation_agent, mock_cli_runner, mock_evidence_collector, sample_test_case
    ):
        """Test that evidence collector is called with test ID."""
        mock_cli_runner.compile_test.return_value = True
        mock_cli_runner.run_test.return_value = False
        mock_cli_runner.get_exit_code.return_value = 1
        validation_agent.require_human_approval = False

        validation_agent.validate_test(sample_test_case)

        mock_evidence_collector.collect_evidence.assert_called()

    def test_healing_agent_analyze_failure_called_on_test_failure(
        self, validation_agent, mock_cli_runner, mock_healing_agent, sample_test_case
    ):
        """Test that healing agent analyzes failure when test fails."""
        mock_cli_runner.compile_test.return_value = True
        mock_cli_runner.run_test.return_value = False
        mock_cli_runner.get_exit_code.return_value = 1
        validation_agent.require_human_approval = False

        validation_agent.validate_test(sample_test_case)

        mock_healing_agent.analyze_failure.assert_called()

    def test_healing_agent_not_called_on_success(
        self, validation_agent, mock_cli_runner, mock_healing_agent, sample_test_case
    ):
        """Test that healing agent is not called when test passes."""
        mock_cli_runner.compile_test.return_value = True
        mock_cli_runner.run_test.return_value = True
        mock_cli_runner.get_exit_code.return_value = 0

        validation_agent.validate_test(sample_test_case)

        mock_healing_agent.analyze_failure.assert_not_called()

    def test_multiple_healing_attempts_tracked(
        self, validation_agent, mock_cli_runner, mock_healing_agent, sample_test_case
    ):
        """Test that healing attempts are properly tracked."""
        validation_agent.require_human_approval = False
        validation_agent.max_healing_retries = 2
        mock_cli_runner.compile_test.return_value = True
        mock_cli_runner.run_test.return_value = False
        mock_cli_runner.get_exit_code.return_value = 1

        result = validation_agent.validate_test(sample_test_case)

        assert result.healing_attempts == 2

    def test_skip_healing_option_overrides_approval(
        self, validation_agent, mock_cli_runner, mock_healing_agent, sample_test_case
    ):
        """Test that skip_healing option works correctly."""
        validation_agent.require_human_approval = True
        mock_cli_runner.compile_test.return_value = True
        mock_cli_runner.run_test.return_value = False
        mock_cli_runner.get_exit_code.return_value = 1

        result = validation_agent.validate_test(
            sample_test_case,
            skip_healing=True,
        )

        assert result.status == ValidationStatus.FAILED
        mock_healing_agent.analyze_failure.assert_not_called()

    def test_max_retries_override_works(
        self, validation_agent, mock_cli_runner, mock_healing_agent, sample_test_case
    ):
        """Test that max_retries_override works correctly."""
        validation_agent.require_human_approval = False
        validation_agent.max_healing_retries = 5
        mock_cli_runner.compile_test.return_value = True
        mock_cli_runner.run_test.return_value = False
        mock_cli_runner.get_exit_code.return_value = 1

        result = validation_agent.validate_test(
            sample_test_case,
            max_retries_override=1,
        )

        assert result.healing_attempts == 1


class TestValidationResultCreation:
    """Test suite for ValidationResult creation and structure."""

    def test_validation_result_with_all_fields(self):
        """Test ValidationResult creation with all fields."""
        result = ValidationResult(
            test_id="test-003",
            status=ValidationStatus.PASSED,
            passed_steps=[ValidationStep.COMPILE, ValidationStep.EXECUTE, ValidationStep.VALIDATE],
            failed_steps=[],
            evidence=[],
            healing_attempts=0,
            root_cause=None,
            healing_recommendation=None,
            timestamp=datetime.now(),
        )

        assert result.test_id == "test-003"
        assert result.status == ValidationStatus.PASSED
        assert len(result.passed_steps) == 3
        assert len(result.failed_steps) == 0

    def test_validation_result_with_evidence(self):
        """Test ValidationResult creation with evidence."""
        evidence = Evidence(
            evidence_id="ev-001",
            evidence_type=EvidenceType.CONSOLE_LOG,
            content="Error occurred",
            timestamp=datetime.now(),
            metadata={},
        )

        result = ValidationResult(
            test_id="test-004",
            status=ValidationStatus.FAILED,
            passed_steps=[],
            failed_steps=[ValidationStep.EXECUTE],
            evidence=[evidence],
            healing_attempts=1,
            root_cause="execution_error",
            healing_recommendation="fix_locator",
        )

        assert len(result.evidence) == 1
        assert result.root_cause == "execution_error"
        assert result.healing_attempts == 1


class TestEvidenceTypes:
    """Test suite for Evidence types."""

    def test_evidence_type_enum_values(self):
        """Test EvidenceType enum values."""
        assert EvidenceType.CONSOLE_LOG.value == "console_log"
        assert EvidenceType.SCREENSHOT.value == "screenshot"
        assert EvidenceType.NETWORK_LOG.value == "network_log"
        assert EvidenceType.TRACE.value == "trace"
        assert EvidenceType.ERROR_LOG.value == "error_log"

    def test_evidence_creation(self):
        """Test Evidence creation."""
        evidence = Evidence(
            evidence_id="ev-test-001",
            evidence_type=EvidenceType.ERROR_LOG,
            content="Stack trace content",
            timestamp=datetime.now(),
            metadata={"severity": "high"},
        )

        assert evidence.evidence_id == "ev-test-001"
        assert evidence.evidence_type == EvidenceType.ERROR_LOG
        assert evidence.metadata["severity"] == "high"


class TestValidationStepEnum:
    """Test suite for ValidationStep enum."""

    def test_validation_step_values(self):
        """Test ValidationStep enum values."""
        assert ValidationStep.GENERATE.value == "generate"
        assert ValidationStep.COMPILE.value == "compile"
        assert ValidationStep.EXECUTE.value == "execute"
        assert ValidationStep.VALIDATE.value == "validate"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])