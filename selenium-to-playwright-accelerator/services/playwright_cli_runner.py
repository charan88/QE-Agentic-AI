"""Playwright CLI runner for executing Playwright commands and capturing output."""

import asyncio
import json
import logging
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

logger = logging.getLogger(__name__)


class CLICommand(str, Enum):
    """Supported Playwright CLI commands."""
    INSTALL = "install"
    TEST = "test"
    LIST = "list"
    SHOW_REPORT = "show-report"
    OPEN = "open"
    CRITICAL = "codegen"


class CommandStatus(str, Enum):
    """Status of a CLI command execution."""
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    TIMEOUT = "TIMEOUT"
    NOT_FOUND = "NOT_FOUND"


@dataclass
class CLIResult:
    """Result of a Playwright CLI command execution."""
    command: str
    args: List[str]
    status: CommandStatus
    return_code: int
    stdout: str
    stderr: str
    duration_seconds: float
    timestamp: str = field(default_factory=lambda: datetime.utcnow().isoformat())
    parsed_output: Optional[Dict[str, Any]] = None
    error_message: Optional[str] = None


@dataclass
class TestResult:
    """Parsed test execution results."""
    total_tests: int = 0
    passed: int = 0
    failed: int = 0
    skipped: int = 0
    flaky: int = 0
    test_details: List[Dict[str, Any]] = field(default_factory=list)
    suite_name: Optional[str] = None
    duration_seconds: float = 0.0


class PlaywrightCLIRunner:
    """Executes Playwright CLI commands and captures results."""

    def __init__(
        self,
        working_dir: Optional[Path] = None,
        timeout_seconds: int = 300,
        playwright_path: Optional[Path] = None,
        config_file: Optional[str] = None
    ):
        """
        Initialize the Playwright CLI runner.

        Args:
            working_dir: Directory to execute commands from.
            timeout_seconds: Default timeout for command execution.
            playwright_path: Path to playwright executable (auto-detected if None).
            config_file: Optional Playwright config file path.
        """
        self.working_dir = working_dir or Path.cwd()
        self.timeout_seconds = timeout_seconds
        self.playwright_path = playwright_path
        self.config_file = config_file
        self._detected_playwright_path: Optional[Path] = None

    def _resolve_playwright_path(self) -> Path:
        """Resolve the playwright executable path."""
        if self.playwright_path:
            return self.playwright_path

        if self._detected_playwright_path:
            return self._detected_playwright_path

        possible_paths = [
            Path("node_modules/.bin/playwright"),
            Path("node_modules/.bin/playwright.js"),
            Path(sys.prefix) / "bin" / "playwright",
            Path.home() / ".local" / "bin" / "playwright",
        ]

        for path in possible_paths:
            if path.exists():
                self._detected_playwright_path = path
                return path

        detected = shutil.which("playwright")
        if detected:
            self._detected_playwright_path = Path(detected)
            return self._detected_playwright_path

        return Path("playwright")

    def _build_command(
        self,
        command: CLICommand,
        args: Optional[List[str]] = None,
        project: Optional[str] = None,
        list_only: bool = False
    ) -> List[str]:
        """Build the full command list."""
        cmd = [str(self._resolve_playwright_path())]
        cmd.append(command.value)

        if project:
            cmd.extend(["--project", project])

        if list_only and command == CLICommand.TEST:
            cmd.append("--list")

        if self.config_file:
            cmd.extend(["--config", self.config_file])

        if args:
            cmd.extend(args)

        return cmd

    async def _run_async(
        self,
        command: List[str],
        timeout: Optional[int] = None
    ) -> tuple[int, str, str, float]:
        """Execute command asynchronously and capture output."""
        timeout = timeout or self.timeout_seconds
        start_time = asyncio.get_event_loop().time()

        try:
            process = await asyncio.create_subprocess_exec(
                *command,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=str(self.working_dir)
            )

            try:
                stdout_bytes, stderr_bytes = await asyncio.wait_for(
                    process.communicate(),
                    timeout=timeout
                )
            except asyncio.TimeoutError:
                process.kill()
                await process.wait()
                raise

            stdout = stdout_bytes.decode("utf-8", errors="replace")
            stderr = stderr_bytes.decode("utf-8", errors="replace")
            duration = asyncio.get_event_loop().time() - start_time

            return process.returncode, stdout, stderr, duration

        except FileNotFoundError:
            return -1, "", f"Command not found: {command[0]}", 0.0
        except Exception as e:
            return -1, "", str(e), 0.0

    def run(
        self,
        command: CLICommand,
        args: Optional[List[str]] = None,
        timeout: Optional[int] = None,
        project: Optional[str] = None,
        list_only: bool = False,
        capture_json: bool = True
    ) -> CLIResult:
        """
        Execute a Playwright CLI command synchronously.

        Args:
            command: The Playwright command to execute.
            args: Additional arguments for the command.
            timeout: Override default timeout.
            project: Project name for test execution.
            list_only: List tests without running (for TEST command).
            capture_json: Attempt to parse JSON output.

        Returns:
            CLIResult with execution details.
        """
        cmd = self._build_command(command, args, project, list_only)
        logger.info(f"Executing: {' '.join(cmd)}")

        try:
            import shutil
            start_time = datetime.now()
            result = subprocess.run(
                cmd,
                cwd=str(self.working_dir),
                capture_output=True,
                text=True,
                timeout=timeout or self.timeout_seconds
            )
            duration = (datetime.now() - start_time).total_seconds()

            status = CommandStatus.SUCCESS if result.returncode == 0 else CommandStatus.FAILED
            parsed = None

            if capture_json and result.stdout:
                parsed = self._try_parse_json(result.stdout)

            return CLIResult(
                command=command.value,
                args=args or [],
                status=status,
                return_code=result.returncode,
                stdout=result.stdout,
                stderr=result.stderr,
                duration_seconds=duration,
                parsed_output=parsed,
                error_message=result.stderr if result.returncode != 0 else None
            )

        except subprocess.TimeoutExpired:
            return CLIResult(
                command=command.value,
                args=args or [],
                status=CommandStatus.TIMEOUT,
                return_code=-1,
                stdout="",
                stderr=f"Command timed out after {timeout or self.timeout_seconds} seconds",
                duration_seconds=timeout or self.timeout_seconds,
                error_message="Execution timeout"
            )
        except FileNotFoundError:
            return CLIResult(
                command=command.value,
                args=args or [],
                status=CommandStatus.NOT_FOUND,
                return_code=-1,
                stdout="",
                stderr=f"Playwright executable not found at {self._resolve_playwright_path()}",
                duration_seconds=0.0,
                error_message="Playwright not found in PATH"
            )
        except Exception as e:
            return CLIResult(
                command=command.value,
                args=args or [],
                status=CommandStatus.FAILED,
                return_code=-1,
                stdout="",
                stderr=str(e),
                duration_seconds=0.0,
                error_message=str(e)
            )

    def install(
        self,
        browsers: Optional[List[str]] = None,
        with_deps: bool = False,
        timeout: Optional[int] = None
    ) -> CLIResult:
        """
        Install Playwright browsers.

        Args:
            browsers: List of browsers to install (chromium, firefox, webkit).
                     If None, installs all.
            with_deps: Install system dependencies.
            timeout: Command timeout.

        Returns:
            CLIResult from the install command.
        """
        args = []
        if browsers:
            args.extend(browsers)
        if with_deps:
            args.append("--with-deps")

        return self.run(CLICommand.INSTALL, args, timeout)

    def run_tests(
        self,
        test_pattern: Optional[str] = None,
        project: Optional[str] = None,
        headed: bool = False,
        timeout: Optional[int] = None,
        grep: Optional[str] = None,
        retries: int = 0,
        workers: Optional[int] = None,
        list_only: bool = False
    ) -> CLIResult:
        """
        Run Playwright tests.

        Args:
            test_pattern: Glob pattern for test files.
            project: Project name to run.
            headed: Run in headed mode.
            timeout: Test timeout in milliseconds.
            grep: Filter tests by description pattern.
            retries: Number of retries for failed tests.
            workers: Number of parallel workers.
            list_only: Only list tests without running.

        Returns:
            CLIResult from the test command.
        """
        args = []
        if test_pattern:
            args.append(test_pattern)
        if headed:
            args.append("--headed")
        if timeout:
            args.extend(["--timeout", str(timeout)])
        if grep:
            args.extend(["--grep", grep])
        if retries > 0:
            args.extend(["--retries", str(retries)])
        if workers:
            args.extend(["--workers", str(workers)])

        return self.run(CLICommand.TEST, args, timeout, project, list_only)

    def lint(
        self,
        file_path: Optional[str] = None,
        fix: bool = False
    ) -> CLIResult:
        """
        Run Playwright lint checks.

        Args:
            file_path: Specific file to lint.
            fix: Auto-fix issues where possible.

        Returns:
            CLIResult from lint command.
        """
        args = []
        if file_path:
            args.append(file_path)
        if fix:
            args.append("--fix")

        return self.run(CLICommand.CRITICAL, args, timeout=120)

    def list_tests(
        self,
        project: Optional[str] = None
    ) -> CLIResult:
        """
        List all available tests.

        Args:
            project: Project name to filter by.

        Returns:
            CLIResult containing test list.
        """
        return self.run(CLICommand.TEST, [], project=project, list_only=True)

    def _try_parse_json(self, output: str) -> Optional[Dict[str, Any]]:
        """Attempt to parse JSON from output."""
        if not output:
            return None

        output = output.strip()

        try:
            return json.loads(output)
        except json.JSONDecodeError:
            pass

        json_lines = []
        for line in output.split("\n"):
            line = line.strip()
            if line.startswith("{") and line.endswith("}"):
                try:
                    json_lines.append(json.loads(line))
                except json.JSONDecodeError:
                    continue

        if len(json_lines) == 1:
            return json_lines[0]
        elif len(json_lines) > 1:
            return {"items": json_lines, "count": len(json_lines)}

        return None

    def parse_test_output(self, result: CLIResult) -> TestResult:
        """
        Parse Playwright test output into structured TestResult.

        Args:
            result: CLIResult from run_tests.

        Returns:
            Parsed TestResult with test statistics.
        """
        test_result = TestResult()

        if result.parsed_output and isinstance(result.parsed_output, dict):
            stats = result.parsed_output.get("stats", {})
            test_result.total_tests = stats.get("total", 0)
            test_result.passed = stats.get("passed", 0)
            test_result.failed = stats.get("failed", 0)
            test_result.skipped = stats.get("skipped", 0)
            test_result.flaky = stats.get("flaky", 0)
            test_result.suite_name = result.parsed_output.get("suites", [{}])[0].get("title")
            test_result.test_details = result.parsed_output.get("suites", [])
            test_result.duration_seconds = stats.get("duration", 0) / 1000.0
            return test_result

        stdout = result.stdout

        if "tests" in stdout.lower() and ("passed" in stdout.lower() or "failed" in stdout.lower()):
            for line in stdout.split("\n"):
                line_lower = line.lower()
                if "test" in line_lower and "run" in line_lower:
                    parts = line.split()
                    for i, part in enumerate(parts):
                        if part.lower() in ("passed", "failed", "skipped", "flaky"):
                            try:
                                count = int(parts[i - 1])
                                if "passed" in part.lower():
                                    test_result.passed = count
                                elif "failed" in part.lower():
                                    test_result.failed = count
                                elif "skipped" in part.lower():
                                    test_result.skipped = count
                                elif "flaky" in part.lower():
                                    test_result.flaky = count
                            except (ValueError, IndexError):
                                pass

            test_result.total_tests = (
                test_result.passed + test_result.failed +
                test_result.skipped + test_result.flaky
            )

        if "No tests found" in stdout or "No tests" in stdout:
            test_result.total_tests = 0

        test_result.duration_seconds = result.duration_seconds
        return test_result


def run_playwright_cli(
    command: str,
    args: Optional[List[str]] = None,
    working_dir: Optional[Union[str, Path]] = None,
    timeout: int = 300
) -> CLIResult:
    """
    Convenience function to run a Playwright CLI command.

    Args:
        command: Command name (install, test, codegen, etc.).
        args: Additional command arguments.
        working_dir: Working directory for execution.
        timeout: Command timeout in seconds.

    Returns:
        CLIResult from command execution.
    """
    try:
        cmd_enum = CLICommand(command.lower())
    except ValueError:
        return CLIResult(
            command=command,
            args=args or [],
            status=CommandStatus.FAILED,
            return_code=-1,
            stdout="",
            stderr=f"Unknown command: {command}",
            duration_seconds=0.0,
            error_message=f"Unknown Playwright command: {command}"
        )

    runner = PlaywrightCLIRunner(
        working_dir=Path(working_dir) if working_dir else None,
        timeout_seconds=timeout
    )

    return runner.run(cmd_enum, args, timeout)


if __name__ == "__main__":
    import argparse
    import os

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
    )

    parser = argparse.ArgumentParser(description="Playwright CLI Runner")
    parser.add_argument("command", choices=["install", "test", "lint", "list"])
    parser.add_argument("args", nargs="*", help="Additional command arguments")
    parser.add_argument("--dir", "-d", help="Working directory")
    parser.add_argument("--timeout", "-t", type=int, default=300, help="Timeout in seconds")
    parser.add_argument("--json", action="store_true", help="Output as JSON")

    args = parser.parse_args()

    result = run_playwright_cli(
        command=args.command,
        args=args.args,
        working_dir=args.dir or os.getcwd(),
        timeout=args.timeout
    )

    if args.json:
        output = {
            "command": result.command,
            "status": result.status.value,
            "return_code": result.return_code,
            "stdout": result.stdout,
            "stderr": result.stderr,
            "duration_seconds": result.duration_seconds,
            "timestamp": result.timestamp
        }
        print(json.dumps(output, indent=2))
    else:
        print(f"Command: {result.command} {' '.join(result.args)}")
        print(f"Status: {result.status.value}")
        print(f"Return Code: {result.return_code}")
        print(f"Duration: {result.duration_seconds:.2f}s")
        print(f"\nStdout:\n{result.stdout}")
        if result.stderr:
            print(f"\nStderr:\n{result.stderr}")

    sys.exit(0 if result.status == CommandStatus.SUCCESS else 1)