from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .config import settings
from .db import init_db
from .routes import analytics, health, knowledge, projects, requirements, workflows

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parents[1]
FRONTEND_DIR = BASE_DIR / "frontend"


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    init_db()
    yield


app = FastAPI(
    title="QE AI Test Automation Studio",
    version="1.0.0",
    description="Offline-first, project-scoped quality engineering automation platform.",
    lifespan=lifespan,
)

origins = getattr(settings, "cors_origins", ["http://localhost:8000", "http://127.0.0.1:8000"])
if isinstance(origins, str):
    origins = [item.strip() for item in origins.split(",") if item.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins or ["http://localhost:8000"],
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)


@app.exception_handler(RequestValidationError)
async def validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
    return JSONResponse(
        status_code=422,
        content={"detail": "Request validation failed", "errors": exc.errors()},
    )


@app.exception_handler(Exception)
async def unhandled_error(_request: Request, exc: Exception) -> JSONResponse:
    logger.exception("Unhandled application error", exc_info=exc)
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error"},
    )


for route_router in (
    health.router,
    projects.router,
    requirements.router,
    requirements.compatibility_router,
    knowledge.router,
    knowledge.compatibility_router,
    workflows.router,
    workflows.compatibility_router,
    analytics.router,
    analytics.compatibility_router,
):
    # Route modules already declare their public /api prefixes.
    app.include_router(route_router)


if FRONTEND_DIR.is_dir():
    app.mount(
        "/",
        StaticFiles(directory=str(FRONTEND_DIR), html=True),
        name="frontend",
    )


@app.get("/", include_in_schema=False)
def frontend_root() -> object:
    index = FRONTEND_DIR / "index.html"
    if index.exists():
        from fastapi.responses import FileResponse

        return FileResponse(index)
    return {"service": "qe-ai-test-automation-studio", "status": "ok"}