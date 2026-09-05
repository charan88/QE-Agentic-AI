"""Validated environment configuration for the QE Studio backend.

The configuration intentionally uses only the standard library so the backend can
start in deterministic offline mode without optional provider dependencies.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Final
from urllib.parse import urlparse


TRUE_VALUES: Final = frozenset({"1", "true", "yes", "on", "y"})
FALSE_VALUES: Final = frozenset({"0", "false", "no", "off", "n"})


def _bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    normalized = value.strip().lower()
    if normalized in TRUE_VALUES:
        return True
    if normalized in FALSE_VALUES:
        return False
    raise ValueError(f"{name} must be a boolean value")


def _positive_int(name: str, default: int, minimum: int = 1) -> int:
    value = os.getenv(name)
    if value is None:
        return default
    try:
        parsed = int(value)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer") from exc
    if parsed < minimum:
        raise ValueError(f"{name} must be >= {minimum}")
    return parsed


def _path(name: str, default: str) -> Path:
    value = Path(os.getenv(name, default)).expanduser()
    return value.resolve()


def _url(name: str, default: str) -> str:
    value = os.getenv(name, default).strip()
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"{name} must be an absolute HTTP(S) URL")
    return value.rstrip("/")


@dataclass(frozen=True, slots=True)
class Settings:
    """Application settings with safe, explicit defaults."""

    app_name: str
    environment: str
    offline_mode: bool
    demo_mode: bool
    database_url: str
    data_dir: Path
    upload_dir: Path
    frontend_dir: Path
    api_prefix: str
    cors_origins: tuple[str, ...]
    provider_base_url: str | None
    provider_api_key: str | None
    provider_model: str
    provider_timeout_seconds: int
    enable_openai: bool
    enable_langchain: bool
    enable_langgraph: bool
    enable_langsmith: bool
    langsmith_endpoint: str | None
    langsmith_project: str | None
    embedding_dimensions: int
    chunk_size: int
    chunk_overlap: int
    max_upload_bytes: int
    workflow_max_steps: int
    secret_key: str

    def ensure_directories(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.upload_dir.mkdir(parents=True, exist_ok=True)


def load_settings() -> Settings:
    """Read and validate environment variables.

    ``OFFLINE_MODE`` defaults to true. Provider integrations therefore never
    become active accidentally in a local checkout.
    """

    root = Path(__file__).resolve().parents[1]
    data_dir = _path("QE_DATA_DIR", str(root / "data"))
    frontend_dir = _path("QE_FRONTEND_DIR", str(root / "frontend"))
    database_url = os.getenv(
        "QE_DATABASE_URL", f"sqlite:///{(data_dir / 'qe_studio.db').as_posix()}"
    )
    if not database_url.startswith(("sqlite:///", "sqlite+pysqlite:///")):
        raise ValueError("QE_DATABASE_URL must use SQLite for this distribution")

    origins = tuple(
        item.strip()
        for item in os.getenv("QE_CORS_ORIGINS", "http://127.0.0.1:8000,http://localhost:8000").split(",")
        if item.strip()
    )
    dimensions = _positive_int("QE_EMBEDDING_DIMENSIONS", 64)
    chunk_size = _positive_int("QE_CHUNK_SIZE", 900)
    overlap = _positive_int("QE_CHUNK_OVERLAP", 120, 0)
    if overlap >= chunk_size:
        raise ValueError("QE_CHUNK_OVERLAP must be smaller than QE_CHUNK_SIZE")

    provider_url = os.getenv("QE_PROVIDER_BASE_URL") or None
    if provider_url:
        provider_url = _url("QE_PROVIDER_BASE_URL", provider_url)

    langsmith_endpoint = os.getenv("LANGSMITH_ENDPOINT") or None
    if langsmith_endpoint:
        langsmith_endpoint = _url("LANGSMITH_ENDPOINT", langsmith_endpoint)

    return Settings(
        app_name=os.getenv("QE_APP_NAME", "QE AI Test Automation Studio"),
        environment=os.getenv("QE_ENVIRONMENT", "development"),
        offline_mode=_bool("QE_OFFLINE_MODE", True),
        demo_mode=_bool("QE_DEMO_MODE", True),
        database_url=database_url,
        data_dir=data_dir,
        upload_dir=_path("QE_UPLOAD_DIR", str(data_dir / "uploads")),
        frontend_dir=frontend_dir,
        api_prefix=os.getenv("QE_API_PREFIX", "/api/v1").rstrip("/"),
        cors_origins=origins,
        provider_base_url=provider_url,
        provider_api_key=os.getenv("QE_PROVIDER_API_KEY") or None,
        provider_model=os.getenv("QE_PROVIDER_MODEL", "gpt-4o-mini"),
        provider_timeout_seconds=_positive_int("QE_PROVIDER_TIMEOUT_SECONDS", 30),
        enable_openai=_bool("QE_ENABLE_OPENAI", False),
        enable_langchain=_bool("QE_ENABLE_LANGCHAIN", False),
        enable_langgraph=_bool("QE_ENABLE_LANGGRAPH", False),
        enable_langsmith=_bool("QE_ENABLE_LANGSMITH", False),
        langsmith_endpoint=langsmith_endpoint,
        langsmith_project=os.getenv("LANGSMITH_PROJECT") or None,
        embedding_dimensions=dimensions,
        chunk_size=chunk_size,
        chunk_overlap=overlap,
        max_upload_bytes=_positive_int("QE_MAX_UPLOAD_BYTES", 10 * 1024 * 1024),
        workflow_max_steps=_positive_int("QE_WORKFLOW_MAX_STEPS", 12),
        secret_key=os.getenv("QE_SECRET_KEY", "local-development-only-change-me"),
    )


settings = load_settings()
settings.ensure_directories()