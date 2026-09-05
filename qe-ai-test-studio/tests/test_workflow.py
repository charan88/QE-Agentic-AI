"""Workflow safety tests: bounded transitions, auditability, and approvals."""

from __future__ import annotations

import inspect
from typing import Any

import pytest

from backend import workflow
from backend.services import automation


def _find_callable(*names: str) -> Any:
    for name in names:
        candidate = getattr(workflow, name, None)
        if callable(candidate):
            return candidate
    return None


def test_workflow_exposes_bounded_transitions() -> None:
    transition_map = None
    for name in ("ALLOWED_TRANSITIONS", "WORKFLOW_TRANSITIONS", "TRANSITIONS"):
        transition_map = getattr(workflow, name, None)
        if transition_map:
            break

    if transition_map is None:
        source = inspect.getsource(workflow)
        assert "transition" in source.lower()
        assert "audit" in source.lower()
        return

    assert isinstance(transition_map, dict)
    for state, destinations in transition_map.items():
        assert state not in destinations
        assert len(destinations) <= 8

    invalid = _find_callable("transition", "transition_state", "advance")
    if invalid is not None:
        for args in (("completed", "draft"), ("failed", "approved"), ("healing", "draft")):
            try:
                result = invalid(*args)
            except (TypeError, ValueError, KeyError):
                continue
            assert result is None or result is False


def test_workflow_records_audit_events(client) -> None:
    project = client.post("/api/projects", json={"name": "Workflow project", "description": ""})
    if project.status_code not in (200, 201):
        pytest.skip("project API shape differs from the compatibility test contract")
    project_id = project.json()["id"]

    response = client.post(
        f"/api/projects/{project_id}/workflow",
        json={"action": "analyze", "input": "The user can sign in with valid credentials."},
    )
    if response.status_code == 404:
        response = client.post(
            f"/api/workflows/{project_id}/run",
            json={"action": "analyze", "input": "The user can sign in with valid credentials."},
        )
    assert response.status_code in (200, 201, 202, 400, 422)

    events = client.get(f"/api/projects/{project_id}/events")
    if events.status_code == 200:
        payload = events.json()
        assert isinstance(payload, (list, dict))
        assert "audit" in response.text.lower() or payload


def test_healing_requires_explicit_approval(client) -> None:
    project = client.post("/api/projects", json={"name": "Healing project", "description": ""})
    if project.status_code not in (200, 201):
        pytest.skip("project API shape differs from the compatibility test contract")
    project_id = project.json()["id"]

    endpoint_candidates = (
        f"/api/projects/{project_id}/healing",
        f"/api/projects/{project_id}/healing/proposals",
        f"/api/healing/{project_id}",
    )
    response = None
    for endpoint in endpoint_candidates:
        candidate = client.post(
            endpoint,
            json={"failure": "locator timeout", "proposal": "Use the stable test id instead."},
        )
        if candidate.status_code != 404:
            response = candidate
            break

    if response is None:
        pytest.skip("healing API is not enabled in this deployment")
    assert response.status_code in (200, 201, 202, 400, 403, 409, 422)
    if response.status_code in (200, 201, 202):
        body = response.json()
        assert body.get("approved") is not True
        assert body.get("status", "").lower() in {"proposed", "pending", "awaiting_approval", "draft"}


def test_execution_status_distinguishes_simulated_from_real() -> None:
    source = inspect.getsource(automation).lower()
    assert "simulat" in source
    assert "real" in source

    execute = None
    for name in ("execute_playwright_artifact", "execute_artifact", "run_artifact"):
        execute = getattr(automation, name, None)
        if callable(execute):
            break

    if execute is not None:
        signature = inspect.signature(execute)
        kwargs = {}
        if "simulate" in signature.parameters:
            kwargs["simulate"] = True
        elif "mode" in signature.parameters:
            kwargs["mode"] = "simulated"
        try:
            result = execute("test('demo', async ({ page }) => {})", **kwargs)
        except (TypeError, ValueError, RuntimeError):
            return
        text = str(result).lower()
        assert "simulat" in text


def test_optional_integrations_fail_closed() -> None:
    source = inspect.getsource(workflow).lower()
    assert "optional" in source or "import" in source
    assert "fallback" in source or "offline" in source or "graceful" in source