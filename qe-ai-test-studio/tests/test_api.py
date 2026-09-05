from __future__ import annotations

import json
from typing import Any

from fastapi.testclient import TestClient


def pid(value: dict[str, Any]) -> str:
    return str(value.get("id") or value.get("project_id"))


def requirement_payload(text: str = "Users can sign in with valid credentials.") -> dict[str, Any]:
    return {"title": "Sign in", "description": text, "source": "test"}


def test_project_isolation_and_requirement_crud(
    client: TestClient, project: dict[str, Any], second_project: dict[str, Any]
) -> None:
    first, other = pid(project), pid(second_project)
    created = client.post(
        "/api/requirements",
        params={"project_id": first},
        json=requirement_payload(),
    )
    assert created.status_code in (200, 201)
    requirement = created.json()
    requirement_id = str(requirement.get("id") or requirement.get("requirement_id"))

    own = client.get("/api/requirements", params={"project_id": first})
    assert own.status_code == 200
    assert any(str(item.get("id") or item.get("requirement_id")) == requirement_id for item in own.json())

    foreign = client.get("/api/requirements", params={"project_id": other})
    assert foreign.status_code == 200
    assert all(str(item.get("id") or item.get("requirement_id")) != requirement_id for item in foreign.json())

    updated = client.put(
        f"/api/requirements/{requirement_id}",
        params={"project_id": first},
        json={"title": "Updated sign in", "description": requirement_payload()["description"]},
    )
    assert updated.status_code in (200, 204)

    deleted = client.delete(
        f"/api/requirements/{requirement_id}", params={"project_id": first}
    )
    assert deleted.status_code in (200, 204)
    assert client.get("/api/requirements", params={"project_id": first}).status_code == 200


def test_requirement_quality_validation_is_deterministic(client: TestClient, project_id: str) -> None:
    response = client.post(
        "/api/requirements/validate",
        params={"project_id": project_id},
        json={"title": "Bad", "description": "TBD"},
    )
    assert response.status_code == 200
    body = response.json()
    assert "score" in body
    assert "issues" in body
    assert isinstance(body["issues"], list)

    repeat = client.post(
        "/api/requirements/validate",
        params={"project_id": project_id},
        json={"title": "Bad", "description": "TBD"},
    )
    assert repeat.json() == body


def test_ingestion_supported_format_and_project_scope(
    client: TestClient, project_id: str, second_project_id: str
) -> None:
    upload = client.post(
        "/api/knowledge/ingest",
        params={"project_id": project_id},
        files={"file": ("notes.md", b"# Login\nUsers may authenticate with email.", "text/markdown")},
    )
    assert upload.status_code in (200, 201), upload.text
    body = upload.json()
    assert body.get("project_id", project_id) == project_id
    assert body.get("chunks", body.get("chunk_count", 0)) is not None

    listed = client.get("/api/knowledge", params={"project_id": project_id})
    assert listed.status_code == 200
    other = client.get("/api/knowledge", params={"project_id": second_project_id})
    assert other.status_code == 200
    assert len(other.json()) == 0 or all(item.get("project_id") == second_project_id for item in other.json())


def test_workflow_analytics_and_sse(client: TestClient, project_id: str) -> None:
    start = client.post("/api/workflows/run", params={"project_id": project_id}, json={"goal": "analyze requirements"})
    assert start.status_code in (200, 201, 202), start.text
    result = start.json()
    assert any(key in result for key in ("run_id", "workflow_id", "id", "status"))

    analytics = client.get("/api/analytics", params={"project_id": project_id})
    assert analytics.status_code == 200
    assert isinstance(analytics.json(), dict)

    events = client.get("/api/workflows/events", params={"project_id": project_id})
    assert events.status_code == 200
    assert "text/event-stream" in events.headers.get("content-type", "")
    assert "data:" in events.text


def test_unknown_project_does_not_leak_or_create(client: TestClient) -> None:
    response = client.get("/api/requirements", params={"project_id": "not-a-real-project"})
    assert response.status_code in (404, 200)
    if response.status_code == 200:
        assert response.json() == []


def test_json_ingestion(client: TestClient, project_id: str) -> None:
    payload = json.dumps({"feature": "checkout", "acceptance": ["card accepted", "receipt shown"]})
    response = client.post(
        "/api/knowledge/ingest",
        params={"project_id": project_id},
        files={"file": ("requirements.json", payload, "application/json")},
    )
    assert response.status_code in (200, 201)