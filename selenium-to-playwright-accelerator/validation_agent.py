"""
Validation Agent for Selenium-to-Playwright Migration Accelerator.

Executes the validation flow: Generate → Compile/Lint → Execute → Validate → PASS/FAIL.
Only this agent may set final validation status to PASS.
"""

import logging
from datetime import datetime
from typing import Optional, List, Dict, Any
from enum import Enum

from .migration_state import (
    ValidationResult,
    ValidationStep,
    Evidence,
    TestCase,
    Classification,
)
from .evidence_collector import EvidenceCollector
from .playwright_cli_runner import PlaywrightCLIRunner
from .healing_agent import HealingAgent

logger = logging.getLogger(__name__)


class ValidationStatus(str, Enum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    PASSED = "PASS"
    FAILED = "FAIL"
    SKIPPED = "SKIPPED"


class ValidationAgent:
    """
    Orchestrates the complete validation flow for migrated Playwright tests.
    
    Flow: Generate → Compile/Lint → Execute → Validate → PASS/FAIL
    On failure: Failure → Evidence Collection → RCA → Healing Recommendation → Controlled Fix → Revalidation
    """

    def __init__(
        self,
        evidence_collector: EvidenceCollector,
        cli_runner: PlaywrightCLIRunner,
        healing_agent: HealingAgent,
        max_healing_retries: int = 3,
        require_human_approval: bool = True,
    ):
        """
        Initialize the Validation Agent.

        Args:
            evidence_collector: Agent responsible for collecting execution evidence.
            cli_runner: Runner for Playwright CLI commands.
            healing_agent: Agent for proposing and applying healing recommendations.
            max_healing_retries: Maximum number of healing attempts per test.
            require_human_approval: Whether human approval is required before healing actions.
        """
        self.evidence_collector = evidence_collector
        self.cli_runner = cli_runner
        self.healing_agent = healing_agent
        self.max_healing_retries = max_healing_retries
        self.require_human_approval = require_human_approval
        self._validation_history: Dict[str, List[ValidationResult]] = {}

    def validate_test(
        self,
        test_case: TestCase,
        generated_playwright_code: str,
        output_test_path: str,
        test_config: Optional[Dict[str, Any]] = None,
    ) -> ValidationResult:
        """
        Execute the complete validation flow for a migrated Playwright test.

        Args:
            test_case: The original Selenium test case being validated.
            generated_playwright_code: The generated Playwright/TypeScript code.
            output_test_path: Path where the generated test file is stored.
            test_config: Optional configuration for test execution.

        Returns:
            ValidationResult with final PASS/FAIL status.
        """
        test_id = test_case.id
        timestamp = datetime.utcnow().isoformat() + "Z"

        logger.info(f"Starting validation for test: {test_id}")

        # Initialize validation result with steps
        validation_result = ValidationResult(
            test_id=test_id,
            overall_status=ValidationStatus.PENDING.value,
            steps=[
                ValidationStep(name="Generate", status="PENDING"),
                ValidationStep(name="Compile/Lint", status="PENDING"),
                ValidationStep(name="Execute", status="PENDING"),
                ValidationStep(name="Validate", status="PENDING"),
            ],
            evidence=[],
            timestamp=timestamp,
        )

        # Step 1: Verify Generation
        validation_result = self._execute_generate_step(
            test_case, generated_playwright_code, validation_result
        )

        if validation_result.steps[0].status == "FAILED":
            return self._finalize_validation(validation_result, timestamp)

        # Step 2: Compile/Lint
        validation_result = self._execute_compile_lint_step(
            output_test_path, validation_result
        )

        if validation_result.steps[1].status == "FAILED":
            return self._handle_failure_and_heal(
                test_case, output_test_path, validation_result, test_config
            )

        # Step 3: Execute
        validation_result = self._execute_test_step(
            output_test_path, validation_result, test_config
        )

        if validation_result.steps[2].status == "FAILED":
            return self._handle_failure_and_heal(
                test_case, output_test_path, validation_result, test_config
            )

        # Step 4: Validate
        validation_result = self._execute_validate_step(
            test_case, generated_playwright_code, validation_result
        )

        # Finalize with authoritative PASS/FAIL determination
        return self._finalize_validation(validation_result, timestamp)

    def _execute_generate_step(
        self,
        test_case: TestCase,
        generated_code: str,
        validation_result: ValidationResult,
    ) -> ValidationResult:
        """Step 1: Verify that code generation produced valid output."""
        logger.info("Step 1/4: Verifying code generation...")

        validation_result.steps[0].status = "RUNNING"

        if not generated_code or len(generated_code.strip()) == 0:
            validation_result.steps[0].status = "FAILED"
            validation_result.steps[0].details = "Generated code is empty"
            return validation_result

        # Basic syntax validation for TypeScript/JavaScript
        basic_checks = [
            ("import" in generated_code or "require" in generated_code, "Missing imports"),
            ("test(" in generated_code or "it(" in generated_code, "Missing test definition"),
            ("await" in generated_code, "Missing async/await for Playwright"),
        ]

        for check, error_msg in basic_checks:
            if not check:
                validation_result.steps[0].status = "FAILED"
                validation_result.steps[0].details = f"Generation check failed: {error_msg}"
                return validation_result

        validation_result.steps[0].status = "COMPLETED"
        validation_result.steps[0].details = f"Generated {len(generated_code)} characters of Playwright code"

        logger.info("Step 1/4: Code generation verified successfully")
        return validation_result

    def _execute_compile_lint_step(
        self,
        test_path: str,
        validation_result: ValidationResult,
    ) -> ValidationResult:
        """Step 2: Compile and lint the generated Playwright test."""
        logger.info("Step 2/4: Running compile/lint...")

        validation_result.steps[1].status = "RUNNING"

        # Run TypeScript compilation check
        compile_result = self.cli_runner.run_command(
            ["npx", "tsc", "--noEmit", test_path],
            timeout=60,
        )

        if not compile_result.get("success", False):
            evidence = self.evidence_collector.collect_compile_evidence(
                test_path, compile_result.get("output", "")
            )
            validation_result.evidence.extend(evidence)
            validation_result.steps[1].status = "FAILED"
            validation_result.steps[1].details = f"TypeScript compilation failed: {compile_result.get('error', 'Unknown error')}"
            return validation_result

        # Run Playwright linting
        lint_result = self.cli_runner.run_command(
            ["npx", "playwright", "test", "--dry-run", test_path],
            timeout=30,
        )

        if not lint_result.get("success", False):
            evidence = self.evidence_collector.collect_lint_evidence(
                test_path, lint_result.get("output", "")
            )
            validation_result.evidence.extend(evidence)
            validation_result.steps[1].status = "FAILED"
            validation_result.steps[1].details = f"Linting failed: {lint_result.get('error', 'Unknown error')}"
            return validation_result

        validation_result.steps[1].status = "COMPLETED"
        validation_result.steps[1].details = "Compilation and linting passed"

        logger.info("Step 2/4: Compile/lint passed")
        return validation_result

    def _execute_test_step(
        self,
        test_path: str,
        validation_result: ValidationResult,
        test_config: Optional[Dict[str, Any]] = None,
    ) -> ValidationResult:
        """Step 3: Execute the Playwright test."""
        logger.info("Step 3/4: Executing Playwright test...")

        validation_result.steps[2].status = "RUNNING"

        # Run the actual Playwright test
        config = test_config or {}
        test_result = self.cli_runner.run_playwright_test(
            test_path,
            timeout=config.get("timeout", 120),
            headed=config.get("headed", False),
            trace=config.get("trace", True),
        )

        if not test_result.get("success", False):
            # Collect execution evidence on failure
            evidence = self.evidence_collector.collect_execution_evidence(
                test_path,
                test_result.get("output", ""),
                test_result.get("exit_code", 1),
            )
            validation_result.evidence.extend(evidence)

            validation_result.steps[2].status = "FAILED"
            validation_result.steps[2].details = f"Test execution failed: {test_result.get('error', 'Unknown error')}"
            return validation_result

        # Collect success evidence
        evidence = self.evidence_collector.collect_execution_evidence(
            test_path,
            test_result.get("output", ""),
            test_result.get("exit_code", 0),
        )
        validation_result.evidence.extend(evidence)

        validation_result.steps[2].status = "COMPLETED"
        validation_result.steps[2].details = f"Test executed successfully in {test_result.get('duration', 'N/A')}s"

        logger.info("Step 3/4: Test execution completed")
        return validation_result

    def _execute_validate_step(
        self,
        test_case: TestCase,
        generated_code: str,
        validation_result: ValidationResult,
    ) -> ValidationResult:
        """Step 4: Validate the test against expected behavior."""
        logger.info("Step 4/4: Performing validation checks...")

        validation_result.steps[3].status = "RUNNING"

        # Check all previous steps completed successfully
        for i in range(3):
            if validation_result.steps[i].status != "COMPLETED":
                validation_result.steps[3].status = "FAILED"
                validation_result.steps[3].details = f"Previous step {i+1} did not complete successfully"
                return validation_result

        # Perform behavioral validation
        validation_checks = self._run_validation_checks(test_case, generated_code)

        if not validation_checks["all_passed"]:
            validation_result.steps[3].status = "FAILED"
            validation_result.steps[3].details = f"Validation checks failed: {validation_checks['failures']}"
            return validation_result

        validation_result.steps[3].status = "COMPLETED"
        validation_result.steps[3].details = "All validation checks passed"

        logger.info("Step 4/4: Validation checks passed")
        return validation_result

    def _run_validation_checks(
        self,
        test_case: TestCase,
        generated_code: str,
    ) -> Dict[str, Any]:
        """
        Run validation checks comparing generated code against expected behavior.

        Returns:
            Dictionary with 'all_passed' boolean and 'failures' list.
        """
        failures = []

        # Check 1: Test ID consistency
        if test_case.id not in generated_code:
            failures.append("Test ID not found in generated code")

        # Check 2: Classification-appropriate transformations
        if test_case.classification == Classification.MIGRATE:
            # Verify Selenium patterns were replaced with Playwright equivalents
            selenium_patterns = ["WebDriver", "By.id", "By.cssSelector", "ChromeDriver"]
            playwright_patterns = ["chromium", "page.locator", "page.click", "page.fill"]

            for pattern in selenium_patterns:
                if pattern in generated_code:
                    failures.append(f"Legacy Selenium pattern '{pattern}' found in migrated code")

        # Check 3: Required Playwright imports present
        required_imports = ["@playwright/test"]
        for imp in required_imports:
            if imp not in generated_code:
                failures.append(f"Missing required import: {imp}")

        # Check 4: Test structure validation
        if "test(" not in generated_code and "it(" not in generated_code:
            failures.append("No test definition found")

        return {
            "all_passed": len(failures) == 0,
            "failures": failures,
        }

    def _handle_failure_and_heal(
        self,
        test_case: TestCase,
        output_path: str,
        validation_result: ValidationResult,
        test_config: Optional[Dict[str, Any]] = None,
    ) -> ValidationResult:
        """
        Handle validation failure by invoking healing workflow.

        This method:
        1. Collects evidence
        2. Performs RCA
        3. Generates healing recommendations
        4. Applies healing (if approved)
        5. Re-validates
        """
        logger.info("Handling validation failure - initiating healing workflow")

        # Get current retry count
        test_id = test_case.id
        retry_count = self._get_retry_count(test_id)

        if retry_count >= self.max_healing_retries:
            logger.warning(f"Max healing retries ({self.max_healing_retries}) reached for {test_id}")
            validation_result.overall_status = ValidationStatus.FAILED.value
            validation_result.evidence.append(
                Evidence(
                    id=f"evidence-{test_id}-max-retries",
                    type="HEALING_LIMIT",
                    description=f"Maximum healing retries ({self.max_healing_retries}) exhausted",
                    source="validation_agent",
                    timestamp=datetime.utcnow().isoformat() + "Z",
                )
            )
            return validation_result

        # Collect comprehensive evidence
        evidence = self.evidence_collector.collect_comprehensive_evidence(
            test_case, output_path, validation_result
        )
        validation_result.evidence.extend(evidence)

        # Get healing recommendation
        healing_result = self.healing_agent.analyze_and_recommend(
            test_case=test_case,
            validation_result=validation_result,
            evidence=evidence,
        )

        # Check if healing requires human approval
        if self.require_human_approval and healing_result.requires_approval:
            logger.info(f"Healing action requires human approval for {test_id}")
            validation_result.evidence.append(
                Evidence(
                    id=f"evidence-{test_id}-approval-required",
                    type="APPROVAL_REQUIRED",
                    description=healing_result.recommendation_summary,
                    source="validation_agent",
                    timestamp=datetime.utcnow().isoformat() + "Z",
                )
            )
            # Return with approval pending status
            validation_result.overall_status = ValidationStatus.PENDING.value
            return validation_result

        # Apply healing if approved or not required
        if healing_result.recommended_action:
            logger.info(f"Applying healing action for {test_id}")
            apply_result = self.healing_agent.apply_healing(
                test_case=test_case,
                healing_plan=healing_result,
                output_path=output_path,
            )

            if apply_result.success:
                # Increment retry count
                self._increment_retry_count(test_id)

                # Re-validate after healing
                logger.info(f"Re-validating after healing for {test_id}")
                return self._revalidate_after_healing(
                    test_case, apply_result, output_path, validation_result, test_config
                )

        # Healing did not succeed
        validation_result.overall_status = ValidationStatus.FAILED.value
        return validation_result

    def _revalidate_after_healing(
        self,
        test_case: TestCase,
        healing_result: Any,
        output_path: str,
        original_validation: ValidationResult,
        test_config: Optional[Dict[str, Any]] = None,
    ) -> ValidationResult:
        """
        Re-validate a test after healing has been applied.

        Healing may propose or apply approved repairs, but only Validation Agent
        can mark the test as PASS.
        """
        logger.info(f"Re-validating test {test_case.id} after healing")

        # Create new validation result for re-validation
        new_validation = ValidationResult(
            test_id=test_case.id,
            overall_status=ValidationStatus.RUNNING.value,
            steps=[
                ValidationStep(name="Generate", status="COMPLETED"),
                ValidationStep(name="Compile/Lint", status="RUNNING"),
                ValidationStep(name="Execute", status="PENDING"),
                ValidationStep(name="Validate", status="PENDING"),
            ],
            evidence=list(original_validation.evidence),
            timestamp=datetime.utcnow().isoformat() + "Z",
        )

        # Copy healing evidence
        if hasattr(healing_result, 'evidence'):
            new_validation.evidence.extend(healing_result.evidence)

        # Step 2: Re-compile/lint
        new_validation = self._execute_compile_lint_step(output_path, new_validation)

        if new_validation.steps[1].status == "FAILED":
            return self._handle_failure_and_heal(
                test_case, output_path, new_validation, test_config
            )

        # Step 3: Re-execute
        new_validation = self._execute_test_step(output_path, new_validation, test_config)

        if new_validation.steps[2].status == "FAILED":
            return self._handle_failure_and_heal(
                test_case, output_path, new_validation, test_config
            )

        # Step 4: Final validation
        # Load the healed code
        healed_code = healing_result.generated_code if hasattr(healing_result, 'generated_code') else ""

        new_validation = self._execute_validate_step(
            test_case, healed_code, new_validation
        )

        return self._finalize_validation(new_validation, new_validation.timestamp)

    def _finalize_validation(
        self,
        validation_result: ValidationResult,
        timestamp: str,
    ) -> ValidationResult:
        """
        Finalize the validation result with authoritative PASS/FAIL determination.

        Only this method may set overall_status to PASS.
        """
        # Determine overall status based on all steps
        all_completed = all(step.status == "COMPLETED" for step in validation_result.steps)

        if all_completed:
            # Only Validation Agent can authorize PASS
            validation_result.overall_status = ValidationStatus.PASSED.value
            validation_result.evidence.append(
                Evidence(
                    id=f"evidence-{validation_result.test_id}-pass",
                    type="VALIDATION_PASS",
                    description="Validation Agent authorized PASS",
                    source="validation_agent",
                    timestamp=timestamp,
                )
            )
            logger.info(f"Validation PASSED for test: {validation_result.test_id}")
        else:
            validation_result.overall_status = ValidationStatus.FAILED.value
            logger.warning(f"Validation FAILED for test: {validation_result.test_id}")

        validation_result.timestamp = timestamp

        # Store in history
        test_id = validation_result.test_id
        if test_id not in self._validation_history:
            self._validation_history[test_id] = []
        self._validation_history[test_id].append(validation_result)

        return validation_result

    def _get_retry_count(self, test_id: str) -> int:
        """Get the current healing retry count for a test."""
        return len(self._validation_history.get(test_id, [])) - 1

    def _increment_retry_count(self, test_id: str) -> int:
        """Increment and return the healing retry count."""
        return self._get_retry_count(test_id) + 1

    def get_validation_history(self, test_id: str) -> List[ValidationResult]:
        """Retrieve validation history for a test case."""
        return self._validation_history.get(test_id, [])

    def approve_healing(
        self,
        test_id: str,
        healing_action: str,
    ) -> bool:
        """
        Approve a pending healing action.

        Args:
            test_id: The test case identifier.
            healing_action: Description of the approved healing action.

        Returns:
            True if approval was recorded successfully.
        """
        logger.info(f"Healing approved for test {test_id}: {healing_action}")
        # This would be integrated with a human approval system
        # For now, we return True as the approval was given
        return True

    def validate_behavioural_equivalence(
        self,
        selenium_test: TestCase,
        playwright_code: str,
        execution_results: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Validate behavioral equivalence between Selenium and Playwright implementations.

        This compares structured legacy intent/actions/assertions with generated
        Playwright intent/actions/assertions. Where executable evidence is available,
        actual execution observations are considered.

        Args:
            selenium_test: The original Selenium test case.
            playwright_code: The generated Playwright code.
            execution_results: Optional execution results for evidence-based comparison.

        Returns:
            Dictionary with equivalence assessment details.
        """
        logger.info(f"Validating behavioral equivalence for test: {selenium_test.id}")

        equivalence_result = {
            "test_id": selenium_test.id,
            "is_equivalent": False,
            "verified_aspects": [],
            "unverified_aspects": [],
            "execution_evidence_available": execution_results is not None,
            "confidence": "LOW",
        }

        # Parse and compare actions
        selenium_actions = self._extract_actions(selenium_test.selenium_code, "selenium")
        playwright_actions = self._extract_actions(playwright_code, "playwright")

        # Verify action sequence equivalence
        action_equivalence = self._compare_action_sequences(
            selenium_actions, playwright_actions
        )
        equivalence_result["verified_aspects"].extend(action_equivalence["verified"])
        equivalence_result["unverified_aspects"].extend(action_equivalence["unverified"])

        # Verify assertions equivalence
        selenium_assertions = self._extract_assertions(selenium_test.selenium_code)
        playwright_assertions = self._extract_assertions(playwright_code)

        assertion_equivalence = self._compare_assertions(
            selenium_assertions, playwright_assertions
        )
        equivalence_result["verified_aspects"].extend(assertion_equivalence["verified"])
        equivalence_result["unverified_aspects"].extend(assertion_equivalence["unverified"])

        # Include execution evidence if available
        if execution_results and execution_results.get("success"):
            equivalence_result["execution_match"] = True
            equivalence_result["verified_aspects"].append("EXECUTION_OUTCOME")
        elif execution_results:
            equivalence_result["execution_match"] = False
            equivalence_result["unverified_aspects"].append("EXECUTION_OUTCOME")

        # Determine overall equivalence
        unverified_count = len(equivalence_result["unverified_aspects"])
        if unverified_count == 0:
            equivalence_result["is_equivalent"] = True
            equivalence_result["confidence"] = "HIGH"
        elif unverified_count <= 2:
            equivalence_result["is_equivalent"] = True
            equivalence_result["confidence"] = "MEDIUM"
        else:
            equivalence_result["is_equivalent"] = False
            equivalence_result["confidence"] = "LOW"

        # Log unverified aspects explicitly
        if unverified_count > 0:
            logger.warning(
                f"Behavioral equivalence for {selenium_test.id} has unverified aspects: "
                f"{equivalence_result['unverified_aspects']}"
            )

        return equivalence_result

    def _extract_actions(self, code: str, source: str) -> List[Dict[str, str]]:
        """Extract action sequences from code."""
        actions = []

        if source == "selenium":
            # Extract Selenium action patterns
            action_patterns = [
                ("click", ["click()", ".click(", "click("]),
                ("fill", ["sendKeys(", "fill(", ".fill("]),
                ("select", ["selectBy", ".select("]),
                ("navigate", ["get(", ".navigate(", "to("]),
                ("wait", ["waitFor", "implicitlyWait", "sleep(", ".wait("]),
            ]
        else:
            # Extract Playwright action patterns
            action_patterns = [
                ("click", ["page.click(", "locator.click("]),
                ("fill", ["page.fill(", "locator.fill(", "page.type("]),
                ("select", ["page.selectOption(", "locator.selectOption("]),
                ("navigate", ["page.goto(", "page.navigate("]),
                ("wait", ["page.waitFor", "waitForSelector", ".wait("]),
            ]

        for action_type, patterns in action_patterns:
            for pattern in patterns:
                if pattern in code:
                    actions.append({"type": action_type, "pattern": pattern})

        return actions

    def _extract_assertions(self, code: str) -> List[Dict[str, str]]:
        """Extract assertion patterns from code."""
        assertions = []

        assertion_patterns = [
            ("assertEquals", ["assertEquals(", "assert.equal(", "expect(...).toBe("]),
            ("assertTrue", ["assertTrue(", "assert.isTrue(", "expect(...).toBeTruthy("]),
            ("assertFalse", ["assertFalse(", "assert.isFalse(", "expect(...).toBeFalsy("]),
            ("assertContains", ["assertThat(.*contains", "toContain(", "includes("]),
            ("assertVisible", ["isDisplayed()", "isVisible(", "toBeVisible()"]),
        ]

        for assertion_type, patterns in assertion_patterns:
            for pattern in patterns:
                if pattern in code:
                    assertions.append({"type": assertion_type, "pattern": pattern})

        return assertions

    def _compare_action_sequences(
        self,
        selenium_actions: List[Dict[str, str]],
        playwright_actions: List[Dict[str, str]],
    ) -> Dict[str, List[str]]:
        """Compare action sequences between Selenium and Playwright."""
        verified = []
        unverified = []

        selenium_action_types = [a["type"] for a in selenium_actions]
        playwright_action_types = [a["type"] for a in playwright_actions]

        # Check if all Selenium actions have Playwright equivalents
        for action_type in selenium_action_types:
            if action_type in playwright_action_types:
                verified.append(f"ACTION:{action_type}")
            else:
                unverified.append(f"ACTION:{action_type} - no Playwright equivalent found")

        return {"verified": verified, "unverified": unverified}

    def _compare_assertions(
        self,
        selenium_assertions: List[Dict[str, str]],
        playwright_assertions: List[Dict[str, str]],
    ) -> Dict[str, List[str]]:
        """Compare assertions between Selenium and Playwright."""
        verified = []
        unverified = []

        selenium_assertion_types = [a["type"] for a in selenium_assertions]
        playwright_assertion_types = [a["type"] for a in playwright_assertions]

        # Map Selenium assertions to Playwright equivalents
        assertion_mapping = {
            "assertEquals": ["assertEquals", "assertTrue", "assertFalse"],
            "assertTrue": ["assertTrue", "assertEquals"],
            "assertFalse": ["assertFalse"],
            "assertContains": ["assertContains", "assertTrue"],
            "assertVisible": ["assertTrue", "assertVisible"],
        }

        for selenium_type in selenium_assertion_types:
            equivalent_types = assertion_mapping.get(selenium_type, [])
            if any(et in playwright_assertion_types for et in equivalent_types):
                verified.append(f"ASSERTION:{selenium_type}")
            else:
                unverified.append(f"ASSERTION:{selenium_type} - no Playwright equivalent found")

        return {"verified": verified, "unverified": unverified}