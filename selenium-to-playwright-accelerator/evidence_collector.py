"""
Evidence Collector Module
Collects execution evidence, screenshots, logs, and test output for failure analysis.
"""

import os
import json
import base64
import hashlib
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Any, Union
from dataclasses import dataclass, field
import subprocess
import tempfile
import shutil

try:
    from .migration_state import Evidence, ValidationStep, ValidationResult, EvidenceType
except ImportError:
    from migration_state import Evidence, EvidenceType


@dataclass
class ScreenshotMetadata:
    """Metadata for captured screenshots."""
    filename: str
    filepath: str
    timestamp: str
    test_phase: str  # e.g., "before_healing", "after_healing", "failure_point"
    viewport_size: Optional[str] = None
    full_page: bool = False


@dataclass
class LogEntry:
    """Structured log entry."""
    level: str  # DEBUG, INFO, WARNING, ERROR
    message: str
    timestamp: str
    source: Optional[str] = None


@dataclass
class ExecutionArtifact:
    """Execution output artifact."""
    artifact_type: str  # stdout, stderr, exit_code, trace
    content: str
    timestamp: str
    metadata: Dict[str, Any] = field(default_factory=dict)


class EvidenceCollector:
    """
    Collects and manages evidence for migration validation and failure analysis.
    Implements the evidence collection phase of the validation flow.
    """

    def __init__(
        self,
        output_dir: Optional[str] = None,
        max_evidence_age_days: int = 30,
        compress_screenshots: bool = True,
        screenshot_format: str = "png"
    ):
        """
        Initialize the EvidenceCollector.
        
        Args:
            output_dir: Base directory for storing evidence. Defaults to temp directory.
            max_evidence_age_days: Maximum age for retained evidence files.
            compress_screenshots: Whether to compress screenshot files.
            screenshot_format: Image format for screenshots (png, jpeg).
        """
        self.output_dir = Path(output_dir) if output_dir else Path(tempfile.mkdtemp(prefix="evidence_"))
        self.max_evidence_age_days = max_evidence_age_days
        self.compress_screenshots = compress_screenshots
        self.screenshot_format = screenshot_format
        
        self._screenshots: List[ScreenshotMetadata] = []
        self._log_entries: List[LogEntry] = []
        self._execution_artifacts: Dict[str, List[ExecutionArtifact]] = {}
        self._evidence_cache: Dict[str, Evidence] = {}
        
        self._setup_directories()

    def _setup_directories(self) -> None:
        """Create necessary subdirectories for evidence organization."""
        subdirs = ["screenshots", "logs", "execution", "test_output", "traces"]
        for subdir in subdirs:
            (self.output_dir / subdir).mkdir(parents=True, exist_ok=True)

    def _generate_evidence_id(self, evidence_type: str, context: str = "") -> str:
        """Generate a unique evidence identifier."""
        timestamp = datetime.utcnow().isoformat()
        content = f"{evidence_type}:{context}:{timestamp}"
        hash_digest = hashlib.sha256(content.encode()).hexdigest()[:12]
        return f"{evidence_type.lower()}_{hash_digest}"

    def _timestamp_now(self) -> str:
        """Get current UTC timestamp in ISO format."""
        return datetime.utcnow().isoformat() + "Z"

    def capture_screenshot(
        self,
        page,
        test_id: str,
        phase: str,
        full_page: bool = False,
        viewport_size: Optional[tuple] = None
    ) -> Evidence:
        """
        Capture a screenshot from a Playwright page.
        
        Args:
            page: Playwright page object.
            test_id: Identifier of the test being executed.
            phase: Phase of test execution (e.g., "pre_validation", "post_healing").
            full_page: Whether to capture the full scrollable page.
            viewport_size: Optional (width, height) tuple for viewport.
            
        Returns:
            Evidence object with screenshot details.
        """
        timestamp = self._timestamp_now()
        screenshot_id = self._generate_evidence_id("screenshot", f"{test_id}_{phase}")
        
        filename = f"{screenshot_id}.{self.screenshot_format}"
        filepath = self.output_dir / "screenshots" / filename
        
        try:
            if viewport_size:
                page.set_viewport_size({"width": viewport_size[0], "height": viewport_size[1]})
            
            screenshot_bytes = page.screenshot(full_page=full_page, type=self.screenshot_format)
            
            with open(filepath, "wb") as f:
                f.write(screenshot_bytes if isinstance(screenshot_bytes, bytes) else screenshot_bytes.encode())
            
            screenshot_meta = ScreenshotMetadata(
                filename=filename,
                filepath=str(filepath),
                timestamp=timestamp,
                test_phase=phase,
                viewport_size=f"{viewport_size[0]}x{viewport_size[1]}" if viewport_size else None,
                full_page=full_page
            )
            self._screenshots.append(screenshot_meta)
            
            evidence = Evidence(
                id=screenshot_id,
                type="SCREENSHOT",
                description=f"Screenshot captured during {phase} phase for test {test_id}",
                source=str(filepath),
                timestamp=timestamp
            )
            self._evidence_cache[screenshot_id] = evidence
            return evidence
            
        except Exception as e:
            error_id = self._generate_evidence_id("screenshot_error", f"{test_id}_{phase}")
            evidence = Evidence(
                id=error_id,
                type="SCREENSHOT_ERROR",
                description=f"Failed to capture screenshot: {str(e)}",
                source=None,
                timestamp=timestamp
            )
            self._evidence_cache[error_id] = evidence
            return evidence

    def capture_playwright_trace(
        self,
        trace_path: str,
        test_id: str,
        metadata: Optional[Dict[str, Any]] = None
    ) -> Evidence:
        """
        Capture and store a Playwright trace file.
        
        Args:
            trace_path: Path to the trace file.
            test_id: Identifier of the test.
            metadata: Optional metadata to store alongside trace.
            
        Returns:
            Evidence object with trace details.
        """
        timestamp = self._timestamp_now()
        trace_id = self._generate_evidence_id("trace", test_id)
        
        if os.path.exists(trace_path):
            dest_filename = f"{trace_id}.zip"
            dest_path = self.output_dir / "traces" / dest_filename
            shutil.copy2(trace_path, dest_path)
            
            evidence = Evidence(
                id=trace_id,
                type="TRACE",
                description=f"Playwright trace for test {test_id}",
                source=str(dest_path),
                timestamp=timestamp
            )
        else:
            evidence = Evidence(
                id=trace_id,
                type="TRACE_ERROR",
                description=f"Trace file not found at {trace_path}",
                source=trace_path,
                timestamp=timestamp
            )
        
        self._evidence_cache[trace_id] = evidence
        return evidence

    def collect_log_output(
        self,
        log_content: str,
        log_source: str,
        test_id: str,
        log_level: str = "INFO"
    ) -> List[Evidence]:
        """
        Collect and parse log output.
        
        Args:
            log_content: Raw log content as string.
            log_source: Origin of the logs (e.g., "playwright", "test_framework").
            test_id: Identifier of the test.
            log_level: Default log level if not parsable.
            
        Returns:
            List of Evidence objects for each parsed entry.
        """
        evidence_list = []
        
        log_id = self._generate_evidence_id("log", f"{test_id}_{log_source}")
        log_filename = f"{log_id}.log"
        log_filepath = self.output_dir / "logs" / log_filename
        
        with open(log_filepath, "w", encoding="utf-8") as f:
            f.write(log_content)
        
        evidence = Evidence(
            id=log_id,
            type="LOG",
            description=f"Log output from {log_source} for test {test_id}",
            source=str(log_filepath),
            timestamp=self._timestamp_now()
        )
        evidence_list.append(evidence)
        self._evidence_cache[log_id] = evidence
        
        for line in log_content.splitlines():
            if line.strip():
                self._log_entries.append(LogEntry(
                    level=log_level,
                    message=line.strip(),
                    timestamp=self._timestamp_now(),
                    source=log_source
                ))
        
        return evidence_list

    def collect_execution_output(
        self,
        stdout: str,
        stderr: str,
        exit_code: int,
        command: str,
        test_id: str,
        cwd: Optional[str] = None
    ) -> List[Evidence]:
        """
        Collect test execution output.
        
        Args:
            stdout: Standard output from test execution.
            stderr: Standard error from test execution.
            exit_code: Process exit code.
            command: Command that was executed.
            test_id: Identifier of the test.
            cwd: Working directory of execution.
            
        Returns:
            List of Evidence objects for execution artifacts.
        """
        evidence_list = []
        timestamp = self._timestamp_now()
        
        exec_id = self._generate_evidence_id("execution", test_id)
        output_dir = self.output_dir / "execution" / exec_id
        output_dir.mkdir(parents=True, exist_ok=True)
        
        stdout_evidence = ExecutionArtifact(
            artifact_type="stdout",
            content=stdout,
            timestamp=timestamp,
            metadata={"command": command, "cwd": cwd}
        )
        
        stderr_evidence = ExecutionArtifact(
            artifact_type="stderr",
            content=stderr,
            timestamp=timestamp,
            metadata={"command": command, "cwd": cwd}
        )
        
        self._execution_artifacts[test_id] = [
            stdout_evidence,
            stderr_evidence,
            ExecutionArtifact(
                artifact_type="exit_code",
                content=str(exit_code),
                timestamp=timestamp
            )
        ]
        
        with open(output_dir / "stdout.txt", "w", encoding="utf-8") as f:
            f.write(stdout)
        
        with open(output_dir / "stderr.txt", "w", encoding="utf-8") as f:
            f.write(stderr)
        
        with open(output_dir / "exit_code.txt", "w") as f:
            f.write(str(exit_code))
        
        with open(output_dir / "metadata.json", "w") as f:
            json.dump({
                "command": command,
                "cwd": cwd,
                "exit_code": exit_code,
                "timestamp": timestamp
            }, f, indent=2)
        
        for artifact in ["stdout", "stderr", "exit_code"]:
            evidence = Evidence(
                id=self._generate_evidence_id(f"exec_{artifact}", test_id),
                type=f"EXECUTION_{artifact.upper()}",
                description=f"{artifact.capitalize()} from test execution: {test_id}",
                source=str(output_dir / f"{artifact}.txt"),
                timestamp=timestamp
            )
            evidence_list.append(evidence)
            self._evidence_cache[evidence.id] = evidence
        
        return evidence_list

    def collect_test_output(
        self,
        test_report_path: str,
        test_id: str,
        report_format: str = "json"
    ) -> Evidence:
        """
        Collect test report/result output.
        
        Args:
            test_report_path: Path to test report file.
            test_id: Identifier of the test.
            report_format: Format of the report (json, xml, html).
            
        Returns:
            Evidence object with test report details.
        """
        timestamp = self._timestamp_now()
        evidence_id = self._generate_evidence_id("test_report", test_id)
        
        report_dir = self.output_dir / "test_output" / evidence_id
        report_dir.mkdir(parents=True, exist_ok=True)
        
        if os.path.exists(test_report_path):
            dest_path = report_dir / f"report.{report_format}"
            shutil.copy2(test_report_path, dest_path)
            
            evidence = Evidence(
                id=evidence_id,
                type="TEST_REPORT",
                description=f"Test report for {test_id}",
                source=str(dest_path),
                timestamp=timestamp
            )
        else:
            evidence = Evidence(
                id=evidence_id,
                type="TEST_REPORT_ERROR",
                description=f"Test report not found at {test_report_path}",
                source=test_report_path,
                timestamp=timestamp
            )
        
        self._evidence_cache[evidence_id] = evidence
        return evidence

    def gather_failure_evidence(
        self,
        test_id: str,
        page,
        exception: Exception,
        execution_output: Optional[Dict[str, Any]] = None
    ) -> List[Evidence]:
        """
        Gather comprehensive evidence for a test failure.
        
        Args:
            test_id: Identifier of the failed test.
            page: Playwright page object at failure point.
            exception: The exception that caused the failure.
            execution_output: Optional execution output dict.
            
        Returns:
            List of Evidence objects collected for the failure.
        """
        evidence_list = []
        
        screenshot = self.capture_screenshot(
            page=page,
            test_id=test_id,
            phase="failure_point",
            full_page=True
        )
        evidence_list.append(screenshot)
        
        failure_id = self._generate_evidence_id("failure", test_id)
        failure_data = {
            "test_id": test_id,
            "timestamp": self._timestamp_now(),
            "exception_type": type(exception).__name__,
            "exception_message": str(exception),
            "traceback": getattr(exception, "traceback", None) or str(exception)
        }
        
        failure_path = self.output_dir / "execution" / f"{failure_id}.json"
        with open(failure_path, "w") as f:
            json.dump(failure_data, f, indent=2)
        
        failure_evidence = Evidence(
            id=failure_id,
            type="FAILURE_INFO",
            description=f"Failure information for test {test_id}: {type(exception).__name__}",
            source=str(failure_path),
            timestamp=self._timestamp_now()
        )
        evidence_list.append(failure_evidence)
        self._evidence_cache[failure_id] = failure_evidence
        
        if execution_output:
            exec_evidence = self.collect_execution_output(
                stdout=execution_output.get("stdout", ""),
                stderr=execution_output.get("stderr", ""),
                exit_code=execution_output.get("exit_code", -1),
                command=execution_output.get("command", "unknown"),
                test_id=test_id
            )
            evidence_list.extend(exec_evidence)
        
        return evidence_list

    def build_validation_result(
        self,
        test_id: str,
        status: str,
        steps: List[ValidationStep],
        evidence_ids: List[str]
    ) -> ValidationResult:
        """
        Build a complete ValidationResult from collected evidence.
        
        Args:
            test_id: Identifier of the test.
            status: Overall status (PASS/FAIL).
            steps: List of validation steps completed.
            evidence_ids: List of evidence IDs to include.
            
        Returns:
            Complete ValidationResult object.
        """
        evidence_list = [
            self._evidence_cache[eid] 
            for eid in evidence_ids 
            if eid in self._evidence_cache
        ]
        
        return ValidationResult(
            test_id=test_id,
            overall_status=status,
            steps=steps,
            evidence=evidence_list,
            timestamp=self._timestamp_now()
        )

    def get_evidence_summary(self) -> Dict[str, Any]:
        """
        Get a summary of all collected evidence.
        
        Returns:
            Dictionary with evidence statistics and paths.
        """
        return {
            "total_evidence_items": len(self._evidence_cache),
            "screenshots_captured": len(self._screenshots),
            "log_entries": len(self._log_entries),
            "execution_artifacts": sum(len(v) for v in self._execution_artifacts.values()),
            "output_directory": str(self.output_dir),
            "evidence_by_type": self._get_evidence_counts()
        }

    def _get_evidence_counts(self) -> Dict[str, int]:
        """Get count of evidence items by type."""
        counts: Dict[str, int] = {}
        for evidence in self._evidence_cache.values():
            counts[evidence.type] = counts.get(evidence.type, 0) + 1
        return counts

    def export_evidence_bundle(self, bundle_path: Optional[str] = None) -> str:
        """
        Export all evidence as a structured bundle.
        
        Args:
            bundle_path: Optional custom path for the bundle.
            
        Returns:
            Path to the created evidence bundle.
        """
        timestamp = self._timestamp_now().replace(":", "-").replace(".", "-")
        bundle_name = f"evidence_bundle_{timestamp}.zip"
        bundle_path = bundle_path or str(self.output_dir.parent / bundle_name)
        
        shutil.make_archive(
            bundle_path.replace(".zip", ""),
            "zip",
            self.output_dir
        )
        
        return bundle_path

    def cleanup_old_evidence(self) -> int:
        """
        Remove evidence files older than max_evidence_age_days.
        
        Returns:
            Number of files removed.
        """
        import time
        cutoff_time = time.time() - (self.max_evidence_age_days * 24 * 60 * 60)
        removed_count = 0
        
        for filepath in self.output_dir.rglob("*"):
            if filepath.is_file():
                if filepath.stat().st_mtime < cutoff_time:
                    filepath.unlink()
                    removed_count += 1
        
        return removed_count

    def get_screenshots_for_phase(self, phase: str) -> List[ScreenshotMetadata]:
        """Get all screenshots for a specific test phase."""
        return [s for s in self._screenshots if s.test_phase == phase]

    def get_execution_for_test(self, test_id: str) -> List[ExecutionArtifact]:
        """Get all execution artifacts for a specific test."""
        return self._execution_artifacts.get(test_id, [])

    def get_logs_by_level(self, min_level: str = "INFO") -> List[LogEntry]:
        """Get log entries at or above the specified level."""
        level_order = {"DEBUG": 0, "INFO": 1, "WARNING": 2, "ERROR": 3}
        min_level_value = level_order.get(min_level, 0)
        
        return [
            entry for entry in self._log_entries
            if level_order.get(entry.level, 0) >= min_level_value
        ]