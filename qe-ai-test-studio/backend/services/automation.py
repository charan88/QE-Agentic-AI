"""Safe Playwright artifact generation, validation, execution, and healing services."""

from __future__ import annotations

import json
import re
import secrets
from datetime import datetime, timezone
from pathlib import PurePosixPath
from typing import Any, Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models
from ..config import settings

try:
    from ..security import safe_project_path
except ImportError:  # pragma: no cover
    safe_project_path = None


def _model(name: str) -> Any | None:
    return getattr(models, name, None)


def _columns(cls: Any) -> set[str]:
    try:
        return {column.key for column in cls.__table__.columns}
    except AttributeError:
        return set()


def _create(cls: Any, values: dict[str, Any]) -> Any:
    allowed = _columns(cls)
    return cls(**{key: value for key, value in values.items() if key in allowed})


def _value(obj: Any, *names: str, default: Any = None) -> Any:
    for name in names:
        value = getattr(obj, name, None)
        if value is not None:
            return value
    return default


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _slug(value: str) -> str:
    result = re.sub(r"[^a-zA-Z0-9_-]+", "-", value.strip()).strip("-").lower()
    return result or "test"


def generate_playwright_artifact(
    title: str,
    steps: Iterable[dict[str, Any] | str],
    *,
    project_id: str | None = None,
    url: str | None = None,
) -> dict[str, Any]:
    """Generate a deterministic TypeScript Playwright test without executing code."""
    lines = [
        "import { test, expect } from '@playwright/test';",
        "",
        f"test({json.dumps(title or 'Generated test')}, async ({{ page }}) => {{",
    ]
    if url:
        lines.append(f"  await page.goto({json.dumps(url)});")

    normalized_steps: list[dict[str, Any]] = []
    for raw in steps:
        if isinstance(raw, str):
            step = {"action": "comment", "value": raw}
        else:
            step = dict(raw)
        action = str(step.get("action", "comment")).lower()
        target = str(step.get("target", "")).strip()
        value = step.get("value", step.get("text", ""))
        if action in {"navigate", "goto"} and target:
            lines.append(f"  await page.goto({json.dumps(target)});")
        elif action in {"click", "press"} and target:
            method = "click" if action == "click" else "press"
            args = f", {json.dumps(str(value))}" if action == "press" and value else ""
            lines.append(f"  await page.{method}({json.dumps(target)}{args});")
        elif action in {"fill", "type"} and target:
            lines.append(f"  await page.locator({json.dumps(target)}).fill({json.dumps(str(value))});")
        elif action in {"assert_text", "expect_text"} and target:
            lines.append(
                f"  await expect(page.locator({json.dumps(target)})).toContainText({json.dumps(str(value))});"
            )
        elif action == "wait":
            try:
                milliseconds = max(0, min(int(value), 30_000))
            except (TypeError, ValueError):
                milliseconds = 500
            lines.append(f"  await page.waitForTimeout({milliseconds});")
        else:
            comment = str(step.get("value", step.get("description", target or "Unspecified step")))
            lines.append(f"  // TODO: {comment.replace(chr(10), ' ')}")
        normalized_steps.append({"action": action, "target": target, "value": value})

    lines.extend(["});", ""])
    artifact = "\n".join(lines)
    return {
        "filename": f"{_slug(title)}.spec.ts",
        "language": "typescript",
        "content": artifact,
        "steps": normalized_steps,
        "project_id": project_id,
        "mode": "offline-generated",
        "generated_at": _now().isoformat(),
    }


def validate_playwright_artifact(content: str) -> dict[str, Any]:
    """Perform deterministic static validation; no JavaScript is evaluated."""
    errors: list[str] = []
    warnings: list[str] = []
    source = content or ""
    if len(source) > 200_000:
        errors.append("Artifact exceeds the 200,000 character limit.")
    if "import" not in source or "@playwright/test" not in source:
        errors.append("Artifact must import from @playwright/test.")
    if not re.search(r"\btest\s*\(", source):
        errors.append("Artifact must declare at least one Playwright test.")
    if "child_process" in source or "exec(" in source or "spawn(" in source:
        errors.append("Arbitrary process execution is not permitted.")
    if re.search(r"\b(eval|Function)\s*\(", source):
        errors.append("Dynamic code execution is not permitted.")
    if "TODO:" in source:
        warnings.append("One or more steps require manual selector or assertion completion.")
    if "page.goto(" not in source:
        warnings.append("The test does not navigate to a page.")
    return {
        "valid": not errors,
        "errors": errors,
        "warnings": warnings,
        "line_count": len(source.splitlines()),
        "mode": "static",
    }


def execute_playwright(
    content: str,
    *,
    project_id: str,
    execution_id: str | None = None,
    allow_real: bool = False,
    working_directory: str | None = None,
) -> dict[str, Any]:
    """Return an explicit simulated result unless a separately configured runner exists.

    This service never executes arbitrary commands. Real execution is intentionally an
    adapter contract for a trusted application-owned runner.
    """
    validation = validate_playwright_artifact(content)
    if not validation["valid"]:
        return {
            "status": "rejected",
            "execution_mode": "not-run",
            "project_id": project_id,
            "execution_id": execution_id,
            "validation": validation,
        }

    configured_runner = bool(getattr(settings, "playwright_runner_url", None))
    if not allow_real or not configured_runner:
        return {
            "status": "simulated",
            "execution_mode": "simulated",
            "project_id": project_id,
            "execution_id": execution_id,
            "message": "Offline demo mode: Playwright was not executed.",
            "validation": validation,
        }

    # The configured runner is represented explicitly, rather than invoked by shell.
    return {
        "status": "queued",
        "execution_mode": "real-adapter",
        "project_id": project_id,
        "execution_id": execution_id,
        "message": "Execution requires the configured Playwright runner adapter.",
        "working_directory": working_directory,
        "validation": validation,
    }


class PlaywrightMCPConnector:
    """Configured-only capability discovery interface for a Playwright MCP server."""

    def __init__(self, endpoint: str | None = None) -> None:
        self.endpoint = endpoint or getattr(settings, "playwright_mcp_url", None)

    def discover_capabilities(self) -> dict[str, Any]:
        if not self.endpoint:
            return {
                "status": "unavailable",
                "configured": False,
                "capabilities": [],
                "message": "Playwright MCP is not configured.",
            }
        return {
            "status": "configured",
            "configured": True,
            "capabilities": [],
            "message": "Endpoint configured; capability discovery requires an MCP client adapter.",
            "endpoint": self.endpoint,
        }


def discover_mcp_capabilities(endpoint: str | None = None) -> dict[str, Any]:
    return PlaywrightMCPConnector(endpoint).discover_capabilities()


def create_healing_proposal(
    db: Session,
    *,
    project_id: str,
    execution_id: str | None,
    failure: str,
    artifact: str | None = None,
    suggested_change: str | None = None,
) -> dict[str, Any]:
    """Persist an approval-gated healing proposal; never applies it automatically."""
    proposal_cls = _model("HealingProposal")
    proposal = {
        "project_id": project_id,
        "execution_id": execution_id,
        "failure": failure[:10_000],
        "description": suggested_change or "Review the failed locator or assertion and approve a patch.",
        "proposal": suggested_change or "Inspect failure evidence and update the affected Playwright step.",
        "status": "pending_approval",
        "approved": False,
        "created_at": _now(),
    }
    if proposal_cls is None:
        return {"id": None, **proposal}
    record = _create(proposal_cls, proposal)
    db.add(record)
    db.commit()
    db.refresh(record)
    return {"id": getattr(record, "id", None), **proposal}


def validate_project_relative_path(path: str) -> str:
    """Reject absolute paths and traversal even when separators are mixed."""
    normalized = path.replace("\\", "/")
    pure = PurePosixPath(normalized)
    if pure.is_absolute() or ".." in pure.parts or normalized.startswith("~"):
        raise ValueError("Path must remain inside the project workspace.")
    return str(pure)


def persist_execution(
    db: Session,
    *,
    project_id: str,
    test_case_id: str | None,
    result: dict[str, Any],
) -> Any | None:
    execution_cls = _model("Execution")
    if execution_cls is None:
        return None
    record = _create(
        execution_cls,
        {
            "project_id": project_id,
            "test_case_id": test_case_id,
            "status": result.get("status"),
            "execution_mode": result.get("execution_mode"),
            "result_json": result,
            "metadata_json": result,
            "started_at": _now(),
            "finished_at": _now(),
        },
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return record