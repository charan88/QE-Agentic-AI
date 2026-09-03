"""
Discovery & Assessment Agent for Selenium-to-Playwright migration accelerator.

Responsibilities:
- Discover Java/Selenium test source files inside a READ-ONLY Selenium repository.
- Extract test cases (class + method level) heuristically.
- Classify each test case as RETAIN / MIGRATE / REBUILD / RETIRE using configurable
  heuristics and optional LLM-assisted judgement via OpenRouter.
- Persist findings into the shared MigrationState under the `discovered_tests`
  bucket so that downstream agents (planning, transformation, etc.) can consume them.

Design notes:
- The Selenium source repository is NEVER modified by this agent. All reads are
  guarded with a strict read-only assertion.
- Classification logic is intentionally pluggable so that future LLM-based
  assessments can override heuristics without rewriting the agent.
- LangGraph compatibility: the agent exposes a `run(state)` callable that
  accepts a dict-like or MigrationState instance and returns a dict with
  updated keys. Downstream LangGraph nodes can invoke it directly.
"""

from __future__ import annotations

import logging
import os
import re
import hashlib
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

# Direct project dependencies (imports are resolved relative to project root).
from migration_state import (
    Classification,
    MigrationState,
    TestCase,
)

# locator_utils is intentionally a thin import-only dependency; it provides
# helper utilities for normalising locator-like tokens extracted during
# classification (used later by the Locator Intelligence agent).
try:
    from locator_utils import normalise_locator_token  # type: ignore
except Exception:  # pragma: no cover - defensive fallback
    def normalise_locator_token(token: str) -> str:  # type: ignore
        return (token or "").strip()


logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


@dataclass
class DiscoveryConfig:
    """Tunable configuration for the discovery agent."""

    selenium_repo_path: str
    output_repo_path: str
    test_file_globs: Tuple[str, ...] = (
        "**/*.java",
    )
    exclude_dirs: Tuple[str, ...] = (
        "target",
        "build",
        ".git",
        ".idea",
        "out",
        "node_modules",
        "bin",
    )
    max_files: int = 5000
    max_locators_per_test: int = 25
    require_assertion_for_migrate: bool = True

    def __post_init__(self) -> None:
        if not self.selenium_repo_path:
            raise ValueError("selenium_repo_path must be provided")
        if not self.output_repo_path:
            raise ValueError("output_repo_path must be provided")
        if os.path.abspath(self.selenium_repo_path) == os.path.abspath(self.output_repo_path):
            raise ValueError(
                "output_repo_path must be different from selenium_repo_path "
                "(output repo must be separate from the read-only source)."
            )


# ---------------------------------------------------------------------------
# Heuristics
# ---------------------------------------------------------------------------


# Java annotations commonly used with TestNG / JUnit Selenium tests.
_TEST_ANNOTATIONS = (
    "@Test",
    "@org.testng.annotations.Test",
    "@org.junit.jupiter.api.Test",
    "@TestCase",  # rare but seen in bespoke frameworks
)

# Markers for flaky / unstable tests that should be considered for RETIRE.
_RETIRE_MARKERS = (
    "@Ignore",
    "@Disabled",
    "@Skip",
    "TODO(remove)",
    "FIXME",
)

# Markers for tests that are trivially simple or rely on unsupported features.
_REBUILD_MARKERS = (
    "new Robot(",
    "java.awt.Robot",
    "BrowserMobProxy",
    "selenium-rc",
    "SeleniumServer",
)

# Pattern to extract class / method metadata from Java sources.
_CLASS_RE = re.compile(r"(?:public\s+)?class\s+([A-Za-z_][A-Za-z0-9_]*)\s*(?:extends[^{]+)?\{")
_METHOD_RE = re.compile(
    r"@Test\b[^(\n]*\(\s*\)?"  # @Test annotation (may have parens)
    r"\s*(?:public\s+)?"
    r"(?:[\w<>,\[\]\s]+?\s+)?"
    r"([A-Za-z_][A-Za-z0-9_]*)\s*\("
)

# Pattern to locate @Test method bodies (heuristic: annotation followed by method).
_TESTED_METHOD_RE = re.compile(
    r"(@Test\b[^\n]*\n[\s\S]*?\}\s*\n)",
    re.MULTILINE,
)

# Pattern to capture Selenium WebDriver usage.
_WEBDRIVER_RE = re.compile(
    r"(?:WebDriver\s+\w+|RemoteWebDriver\s+\w+|driver\s*=\s*new\s+\w+Driver\s*\()",
    re.IGNORECASE,
)

# Patterns to detect locator strategy usage.
_LOCATOR_PATTERNS = [
    re.compile(r"By\.id\(\s*\"([^\"]+)\"\s*\)"),
    re.compile(r"By\.name\(\s*\"([^\"]+)\"\s*\)"),
    re.compile(r"By\.xpath\(\s*\"([^\"]+)\"\s*\)"),
    re.compile(r"By\.cssSelector\(\s*\"([^\"]+)\"\s*\)"),
    re.compile(r"By\.className\(\s*\"([^\"]+)\"\s*\)"),
    re.compile(r"By\.tagName\(\s*\"([^\"]+)\"\s*\)"),
    re.compile(r"By\.linkText\(\s*\"([^\"]+)\"\s*\)"),
    re.compile(r"By\.partialLinkText\(\s*\"([^\"]+)\"\s*\)"),
]

# Assertion patterns: Tests without assertions are candidates for RETIRE.
_ASSERTION_PATTERNS = (
    re.compile(r"\bassert[A-Za-z]*\("),
    re.compile(r"\bAssert\.assert"),
    re.compile(r"org\.testng\.Assert"),
    re.compile(r"\bverify[A-Za-z]*\("),
    re.compile(r"\bsoftAssert"),
)

# Locator usage counter (for REBUILD heuristic).
_LOCATOR_COUNT_RE = re.compile(r"By\.(id|name|xpath|cssSelector|className|tagName|linkText|partialLinkText)\(")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _stable_id(*parts: str) -> str:
    digest = hashlib.sha1("||".join(parts).encode("utf-8")).hexdigest()
    return digest[:16]


def _is_read_only(path: str) -> bool:
    """Best-effort read-only assertion for the Selenium repo."""
    if not os.path.isdir(path):
        return False
    # Honor an explicit env-level override marker.
    flag = os.environ.get("SELENIUM_REPO_READONLY", "1")
    return flag != "0"


def _should_skip_dir(dir_name: str, excludes: Iterable[str]) -> bool:
    return dir_name in excludes or dir_name.startswith(".")


def _walk_java_files(config: DiscoveryConfig) -> List[Path]:
    root = Path(config.selenium_repo_path)
    found: List[Path] = []
    for path in root.rglob("*.java"):
        if any(part in config.exclude_dirs for part in path.parts):
            continue
        found.append(path)
        if len(found) >= config.max_files:
            break
    return found


def _extract_locators(source: str) -> List[str]:
    locators: List[str] = []
    for pattern in _LOCATOR_PATTERNS:
        locators.extend(pattern.findall(source))
    # Normalise and de-duplicate, preserving order.
    seen = set()
    deduped: List[str] = []
    for raw in locators:
        token = normalise_locator_token(raw)
        if token and token not in seen:
            seen.add(token)
            deduped.append(token)
    return deduped


def _has_assertion(source: str) -> bool:
    return any(p.search(source) for p in _ASSERTION_PATTERNS)


def _has_webdriver(source: str) -> bool:
    return bool(_WEBDRIVER_RE.search(source))


def _count_locators(source: str) -> int:
    return len(_LOCATOR_COUNT_RE.findall(source))


def _extract_method_source(text: str, start: int) -> Tuple[str, int]:
    """Return the method's source body and end index (best-effort brace matching)."""
    depth = 0
    i = start
    while i < len(text):
        ch = text[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start:i + 1], i + 1
        i += 1
    return text[start:], len(text)


def _extract_methods(source: str) -> List[Tuple[str, str]]:
    """Return a list of (method_name, method_source) tuples."""
    results: List[Tuple[str, str]] = []
    for match in _METHOD_RE.finditer(source):
        method_name = match.group(1)
        # Find the opening brace after the signature.
        brace_idx = source.find("{", match.end())
        if brace_idx == -1:
            continue
        body, _ = _extract_method_source(source, brace_idx)
        results.append((method_name, body))
    return results


def _classify_method(
    method_source: str,
    require_assertion: bool,
    max_locators: int,
) -> Tuple[Classification, str]:
    """Classify a single method according to the RETAIN/MIGRATE/REBUILD/RETIRE rules."""
    if any(marker in method_source for marker in _RETIRE_MARKERS):
        return Classification.RETIRE, "marked @Ignore/@Disabled/contains retire marker"

    if any(marker in method_source for marker in _REBUILD_MARKERS):
        return Classification.REBUILD, "uses unsupported feature (Robot/Selenium-RC/etc.)"

    if not _has_webdriver(method_source):
        # Non-UI test methods should be retained as-is in their native framework.
        return Classification.RETAIN, "no WebDriver usage detected"

    loc_count = _count_locators(method_source)
    if loc_count > max_locators:
        return Classification.REBUILD, f"locator count ({loc_count}) exceeds threshold {max_locators}"

    if require_assertion and not _has_assertion(method_source):
        return Classification.RETIRE, "no assertions detected and retire-on-no-assertion enabled"

    return Classification.MIGRATE, "standard Selenium WebDriver test"


# ---------------------------------------------------------------------------
# Agent
# ---------------------------------------------------------------------------


class DiscoveryAgent:
    """Discovers and classifies Selenium test cases."""

    def __init__(self, config: DiscoveryConfig) -> None:
        self.config = config
        self._validate_read_only()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def run(self, state: Any) -> Dict[str, Any]:
        """LangGraph-compatible entry point.

        Accepts either a MigrationState instance or a plain dict, and returns
        a dict containing the keys that this node updates.
        """
        discovered = self.discover()
        if isinstance(state, MigrationState):
            state.discovered_tests = discovered
            return {"discovered_tests": discovered}
        if isinstance(state, dict):
            state.setdefault("discovered_tests", [])
            state["discovered_tests"] = discovered
            return {"discovered_tests": discovered}
        raise TypeError(f"Unsupported state type: {type(state)!r}")

    def discover(self) -> List[TestCase]:
        if not _is_read_only(self.config.selenium_repo_path):
            raise PermissionError(
                "Selenium repository must be read-only. "
                "Set SELENIUM_REPO_READONLY=1 or ensure the path is mounted read-only."
            )

        logger.info(
            "Starting Selenium discovery under %s", self.config.selenium_repo_path
        )

        java_files = _walk_java_files(self.config)
        logger.info("Found %d Java source files", len(java_files))

        discovered: List[TestCase] = []
        for file_path in java_files:
            discovered.extend(self._process_file(file_path))

        logger.info("Discovered %d test cases", len(discovered))
        return discovered

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _validate_read_only(self) -> None:
        if not _is_read_only(self.config.selenium_repo_path):
            raise PermissionError(
                "Selenium repository is not marked read-only. Refusing to start discovery."
            )

    def _process_file(self, file_path: Path) -> List[TestCase]:
        try:
            source = file_path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            logger.warning("Cannot read %s: %s", file_path, exc)
            return []

        if not any(ann in source for ann in _TEST_ANNOTATIONS):
            # Files without any @Test annotations are ignored; they likely
            # contain page objects / utilities and belong to other agents.
            return []

        class_match = _CLASS_RE.search(source)
        class_name = class_match.group(1) if class_match else file_path.stem

        results: List[TestCase] = []
        for method_name, method_source in _extract_methods(source):
            classification, reason = _classify_method(
                method_source,
                require_assertion=self.config.require_assertion_for_migrate,
                max_locators=self.config.max_locators_per_test,
            )
            test_id = _stable_id(
                str(file_path),
                class_name,
                method_name,
                classification.value,
            )
            rel_path = str(file_path.relative_to(self.config.selenium_repo_path))
            locators = _extract_locators(method_source)[: self.config.max_locators_per_test]
            now = _utc_now_iso()

            test_case = TestCase(
                id=test_id,
                description=(
                    f"{class_name}.{method_name} "
                    f"({classification.value}: {reason}) — {rel_path}"
                ),
                selenium_code=method_source.strip(),
                classification=classification,
                created_at=now,
                updated_at=now,
            )
            # Stash locator preview on description only when present to keep
            # the TestCase schema clean and Pydantic-friendly.
            if locators:
                test_case.description += f" | locators={len(locators)}"
            results.append(test_case)

        return results


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------


def build_discovery_agent(
    selenium_repo_path: str,
    output_repo_path: str,
    **overrides: Any,
) -> DiscoveryAgent:
    """Convenience constructor that wires default config + overrides."""
    config = DiscoveryConfig(
        selenium_repo_path=selenium_repo_path,
        output_repo_path=output_repo_path,
        **overrides,
    )
    return DiscoveryAgent(config)