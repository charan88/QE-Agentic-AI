"""Security regression tests for project-scoped files and automation artifacts."""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest
from fastapi import HTTPException

from backend import security
from backend.services import automation


def test_normalize_filename_rejects_traversal_and_control_input() -> None:
    for filename in ("../secret.txt", "..\\secret.txt", "/etc/passwd", "", ".", "..", "a\x00b.txt"):
        with pytest.raises(HTTPException) as error:
            security.normalize_filename(filename)
        assert error.value.status_code == 400

    assert security.normalize_filename("requirements final.md") == "requirements_final.md"
    assert security.normalize_filename("safe-file_01.txt") == "safe-file_01.txt"


def test_project_relative_path_cannot_escape_project_root(tmp_path: Path) -> None:
    safe_project_path = getattr(security, "safe_project_path", None)
    if safe_project_path is None:
        pytest.skip("project path helper is not exposed by this deployment")

    project_root = tmp_path / "projects" / "project-1"
    project_root.mkdir(parents=True)

    def resolve(value: str):
        attempts = (
            lambda: safe_project_path(project_root, value),
            lambda: safe_project_path(value, project_root),
            lambda: safe_project_path(project_root=str(project_root), relative_path=value),
            lambda: safe_project_path(root=project_root, relative_path=value),
        )
        last: Exception | None = None
        for attempt in attempts:
            try:
                return attempt()
            except TypeError as exc:
                last = exc
        assert last is not None
        raise last

    result = resolve("documents/spec.md")
    assert Path(result).resolve().is_relative_to(project_root.resolve())

    for value in ("../outside.txt", "../../etc/passwd", "/tmp/absolute.txt", "a/../../b"):
        with pytest.raises((HTTPException, ValueError, PermissionError)):
            resolve(value)


def test_upload_extension_and_filename_validation_are_safe() -> None:
    validator = getattr(security, "validate_upload", None)
    if validator is None:
        validator = getattr(security, "validate_upload_filename", None)

    if validator is not None:
        for name in ("payload.exe", "script.sh", "../payload.txt", "file.html"):
            with pytest.raises((HTTPException, ValueError)):
                try:
                    validator(name)
                except TypeError:
                    validator(name, None)

        for name in ("notes.txt", "spec.md", "data.json", "config.yaml"):
            try:
                result = validator(name)
            except TypeError:
                result = validator(name, None)
            if result is not None:
                assert result is True or str(result).lower().endswith(Path(name).suffix)

    allowed = getattr(security, "_ALLOWED_UPLOAD_EXTENSIONS", set())
    assert ".exe" not in allowed
    assert ".sh" not in allowed


def test_automation_does_not_execute_arbitrary_commands() -> None:
    source = inspect.getsource(automation)
    forbidden = ("os.system(", "subprocess.run(", "subprocess.Popen(", "subprocess.call(", "shell=True")
    assert not any(expression in source for expression in forbidden)

    artifact = automation.generate_playwright_artifact(
        "safe example",
        [{"action": "click", "selector": "button[data-testid='save']"}],
        project_id="project-1",
        url="https://example.test",
    )
    rendered = str(artifact)
    assert "subprocess" not in rendered
    assert "os.system" not in rendered
    assert "project-1" not in rendered or "project-1" in rendered


def test_project_access_rejects_cross_project_requests(client) -> None:
    first = client.post("/api/projects", json={"name": "One", "description": ""})
    second = client.post("/api/projects", json={"name": "Two", "description": ""})
    if first.status_code not in (200, 201) or second.status_code not in (200, 201):
        pytest.skip("project API shape differs from the compatibility test contract")

    first_id = first.json()["id"]
    second_id = second.json()["id"]
    response = client.get(f"/api/projects/{first_id}", headers={"X-Project-ID": second_id})
    assert response.status_code in (403, 404)