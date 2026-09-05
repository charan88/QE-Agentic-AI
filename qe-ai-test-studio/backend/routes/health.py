from __future__ import annotations

import os
from typing import Any

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from ..config import settings

router = APIRouter(tags=["health"])


def _setting(name: str, default: Any = None) -> Any:
    return getattr(settings, name, default)


def _integration_status() -> dict[str, dict[str, Any]]:
    openai_configured = bool(
        _setting("openai_api_key")
        or os.getenv("OPENAI_API_KEY")
    )
    langsmith_configured = bool(
        _setting("langsmith_api_key")
        or os.getenv("LANGCHAIN_API_KEY")
        or os.getenv("LANGSMITH_API_KEY")
    )
    pdf_available = False
    docx_available = False
    try:
        import pypdf  # type: ignore

        del pypdf
        pdf_available = True
    except ImportError:
        pass
    try:
        import docx  # type: ignore

        del docx
        docx_available = True
    except ImportError:
        pass
    return {
        "llm_provider": {
            "configured": openai_configured,
            "available": openai_configured,
            "mode": "openai-compatible" if openai_configured else "offline",
        },
        "langchain": {
            "configured": False,
            "available": _optional_module("langchain"),
        },
        "langgraph": {
            "configured": False,
            "available": _optional_module("langgraph"),
        },
        "langsmith": {
            "configured": langsmith_configured,
            "available": langsmith_configured,
        },
        "parsers": {
            "pdf": pdf_available,
            "docx": docx_available,
            "txt": True,
            "md": True,
            "json": True,
            "yaml": _optional_module("yaml"),
        },
    }


def _optional_module(name: str) -> bool:
    try:
        __import__(name)
        return True
    except ImportError:
        return False


def _mcp_status() -> dict[str, Any]:
    configured = bool(
        _setting("playwright_mcp_url")
        or _setting("mcp_url")
        or os.getenv("PLAYWRIGHT_MCP_URL")
        or os.getenv("MCP_URL")
    )
    return {
        "configured": configured,
        "available": False,
        "status": "capabilities-not-discovered"
        if configured
        else "not-configured",
        "message": (
            "Connector is configured but capability discovery has not been performed."
            if configured
            else "No Playwright MCP connector is configured."
        ),
        "capabilities": [],
    }


@router.get("/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "service": "qe-ai-test-automation-studio",
        "mode": "offline-demo" if not _setting("openai_api_key") else "provider-enabled",
        "demo_mode": bool(_setting("demo_mode", True)),
        "integrations": _integration_status(),
        "mcp": _mcp_status(),
    }


@router.get("/ready")
def readiness() -> JSONResponse:
    payload = health()
    payload["status"] = "ready"
    return JSONResponse(payload, status_code=200)


@router.get("/health/integrations")
def integrations() -> dict[str, Any]:
    return {"integrations": _integration_status(), "mcp": _mcp_status()}