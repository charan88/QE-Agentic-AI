from __future__ import annotations

import re
import secrets
from pathlib import Path
from typing import Any

from fastapi import HTTPException, UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import settings
from .models import Project


_ALLOWED_UPLOAD_EXTENSIONS = {".txt", ".md", ".markdown", ".json", ".yaml", ".yml", ".pdf", ".docx"}
_UNSAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


def require_project(db: Session, project_id: str) -> Project:
    project = db.scalar(select(Project).where(Project.id == project_id))
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return project


def assert_project_access(db: Session, project_id: str, requested_project_id: str | None = None) -> Project:
    if requested_project_id is not None and requested_project_id != project_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Project boundary violation")
    return require_project(db, project_id)


def normalize_filename(filename: str | None) -> str:
    raw = (filename or "").replace("\\", "/")
    if not raw or raw in {".", ".."} or "/" in raw or "\x00" in raw:
        raise HTTPException(status_code=400, detail="Unsafe filename")
    name = Path(raw).name
    if name in {"", ".", ".."} or name.startswith(".") and name in {".", ".."}:
        raise HTTPException(status_code=400, detail="Unsafe filename")
    normalized = _UNSAFE_NAME.sub("_", name).strip(" .")
    if not normalized or normalized in {".", ".."}:
        raise HTTPException(status_code=400, detail="Unsafe filename")
    return normalized[:255]


def validate_upload_name(filename: str | None) -> str:
    name = normalize_filename(filename)
    if Path(name).suffix.lower() not in _ALLOWED_UPLOAD_EXTENSIONS:
        raise HTTPException(status_code=415, detail="Unsupported document type")
    return name


def project_root(project_id: str) -> Path:
    base = Path(getattr(settings, "storage_path", Path("data/storage"))).resolve()
    root = (base / project_id).resolve()
    if root != base and base not in root.parents:
        raise HTTPException(status_code=400, detail="Invalid project path")
    root.mkdir(parents=True, exist_ok=True)
    return root


def safe_project_path(
    project_id: str | Path | None = None,
    relative_path: str | Path | None = None,
    *,
    create_parent: bool = False,
    root: Path | None = None,
) -> Path:
    """Resolve a project-relative path without allowing root escape.

    Callers may supply a project id, or an already-resolved project root for
    file-oriented code that does not use the configured storage directory.
    The latter form is also useful for isolated workspace operations.
    """
    if relative_path is None or "\x00" in str(relative_path):
        raise HTTPException(status_code=400, detail="Invalid relative path")

    if root is not None:
        root_path = Path(root).resolve()
        relative = relative_path
    elif isinstance(project_id, Path):
        root_path = project_id.resolve()
        relative = relative_path
    elif isinstance(relative_path, Path):
        # Compatibility with the positional (relative_path, root) form.
        root_path = relative_path.resolve()
        relative = project_id
    else:
        if project_id is None:
            raise HTTPException(status_code=400, detail="Invalid project path")
        root_path = project_root(str(project_id))
        relative = relative_path

    if relative is None or not str(relative):
        raise HTTPException(status_code=400, detail="Invalid relative path")
    candidate = (root_path / str(relative)).resolve()
    if candidate != root_path and root_path not in candidate.parents:
        raise HTTPException(status_code=400, detail="Path traversal rejected")
    if create_parent:
        candidate.parent.mkdir(parents=True, exist_ok=True)
    return candidate


def upload_size_limit() -> int:
    return int(getattr(settings, "max_upload_bytes", 10 * 1024 * 1024))


async def read_upload(upload: UploadFile) -> tuple[str, bytes]:
    name = validate_upload_name(upload.filename)
    data = await upload.read(upload_size_limit() + 1)
    if len(data) > upload_size_limit():
        raise HTTPException(status_code=413, detail="Upload exceeds configured size limit")
    return name, data


def validate_execution_request(command: Any, *, allow_simulation: bool = True) -> None:
    if not isinstance(command, dict):
        raise HTTPException(status_code=400, detail="Execution request must be an object")
    if command.get("mode", "simulated") not in {"real", "simulated"}:
        raise HTTPException(status_code=400, detail="Execution mode must be real or simulated")
    if not allow_simulation and command.get("mode") == "simulated":
        raise HTTPException(status_code=403, detail="Simulation is disabled")
    if any(key in command for key in ("shell", "command", "exec", "program")):
        raise HTTPException(status_code=400, detail="Arbitrary command execution is not permitted")
    if "path" in command:
        safe_project_path(str(command.get("project_id", "")), str(command["path"]))


def request_token() -> str:
    return secrets.token_urlsafe(24)