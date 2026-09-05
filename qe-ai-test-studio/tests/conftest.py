"""Shared deterministic fixtures for the API and service test suite."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Iterator

import pytest
from fastapi.testclient import TestClient

# These defaults must be established before importing the application modules.
# The production configuration reads them at import time.
os.environ.setdefault("QE_OFFLINE_MODE", "true")
os.environ.setdefault("QE_ENVIRONMENT", "test")
os.environ.setdefault("QE_CORS_ORIGINS", "http://testserver")

from backend import db
from backend.main import app


@pytest.fixture()
def isolated_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the application at a fresh SQLite file for one test.

    The compatibility assignments cover both the current settings-backed DB
    location and the older module-level path used by early local deployments.
    """
    path = tmp_path / "qe-test.sqlite3"
    monkeypatch.setenv("QE_DATABASE_URL", f"sqlite:///{path}")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{path}")
    if hasattr(db, "DB_PATH"):
        monkeypatch.setattr(db, "DB_PATH", path, raising=False)
    if hasattr(db, "DATABASE_PATH"):
        monkeypatch.setattr(db, "DATABASE_PATH", path, raising=False)
    if hasattr(db, "database_path"):
        monkeypatch.setattr(db, "database_path", lambda: path, raising=False)
    db.init_db()
    return path


@pytest.fixture()
def client(isolated_db: Path) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


def _project_payload(name: str) -> dict[str, Any]:
    return {
        "name": name,
        "description": "Deterministic test project",
        "environment": "offline",
    }


@pytest.fixture()
def project(client: TestClient) -> dict[str, Any]:
    response = client.post("/api/projects", json=_project_payload("Fixture Project"))
    assert response.status_code in (200, 201), response.text
    return response.json()


@pytest.fixture()
def second_project(client: TestClient) -> dict[str, Any]:
    response = client.post("/api/projects", json=_project_payload("Other Project"))
    assert response.status_code in (200, 201), response.text
    return response.json()


@pytest.fixture()
def sample_data() -> dict[str, Any]:
    fixture_path = Path(__file__).parents[1] / "fixtures" / "sample_data.json"
    if not fixture_path.exists():
        return {"project": _project_payload("Fixture Project")}
    return json.loads(fixture_path.read_text(encoding="utf-8"))


@pytest.fixture()
def project_id(project: dict[str, Any]) -> str:
    return str(project.get("id") or project.get("project_id"))


@pytest.fixture()
def second_project_id(second_project: dict[str, Any]) -> str:
    return str(second_project.get("id") or second_project.get("project_id"))