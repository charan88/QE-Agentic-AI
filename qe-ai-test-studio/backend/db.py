"""SQLite engine, sessions, and project-scoped persistence helpers."""

from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
from typing import Generator, TypeVar

from sqlalchemy import Engine, create_engine, event, inspect, select, text
from sqlalchemy.orm import Session, sessionmaker

from .config import settings
from .models import Base, Project


def _sqlite_path(database_url: str) -> Path | None:
    if not database_url.startswith(("sqlite:///", "sqlite+pysqlite:///")):
        return None
    raw = database_url.split("///", 1)[1]
    if raw == ":memory:":
        return None
    return Path(raw).expanduser()


def create_engine_for_url(database_url: str | None = None) -> Engine:
    """Create a SQLite engine with foreign keys and sensible local defaults."""
    url = database_url or settings.database_url
    path = _sqlite_path(url)
    if path:
        path.parent.mkdir(parents=True, exist_ok=True)
    connect_args = {"check_same_thread": False}
    engine = create_engine(
        url,
        connect_args=connect_args,
        pool_pre_ping=True,
        future=True,
    )

    @event.listens_for(engine, "connect")
    def _enable_sqlite_foreign_keys(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    return engine


engine = create_engine_for_url()
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, class_=Session)


def _configured_database_url() -> str:
    """Return the database URL currently requested by the process environment.

    ``settings`` is loaded when the application is imported, while tests may
    select an isolated database afterward. Reading the environment here keeps
    initialization and the session factory pointed at the same database.
    """
    return os.getenv("QE_DATABASE_URL") or os.getenv("DATABASE_URL") or settings.database_url


def init_db(target_engine: Engine | None = None) -> None:
    """Create tables on the active database and keep the session factory in sync."""
    global engine

    if target_engine is not None:
        db_engine = target_engine
    else:
        requested_url = _configured_database_url()
        current_url = engine.url.render_as_string(hide_password=False)
        if requested_url != current_url:
            engine.dispose()
            engine = create_engine_for_url(requested_url)
            # Route modules retain the imported sessionmaker object, so
            # reconfigure it rather than replacing it.
            SessionLocal.configure(bind=engine)
        db_engine = engine

    Base.metadata.create_all(bind=db_engine)

    # ``create_all`` does not add columns to an existing SQLite database. Keep
    # older local databases compatible with the project environment contract.
    columns = {column["name"] for column in inspect(db_engine).get_columns("projects")}
    if "environment" not in columns:
        with db_engine.begin() as connection:
            connection.execute(
                text("ALTER TABLE projects ADD COLUMN environment VARCHAR(64) NOT NULL DEFAULT 'offline'")
            )


@contextmanager
def session_scope() -> Generator[Session, None, None]:
    """Yield a transaction and roll it back on any exception."""
    session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@contextmanager
def session_scope_for(target_engine: Engine) -> Generator[Session, None, None]:
    """Transaction helper useful for isolated tests."""
    factory = sessionmaker(bind=target_engine, autoflush=False, expire_on_commit=False, class_=Session)
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


T = TypeVar("T")


def get_project(session: Session, project_id: str) -> Project:
    """Return a project or raise a stable ValueError for service/API translation."""
    project = session.get(Project, project_id)
    if project is None:
        raise ValueError("project not found")
    return project


def require_project_id(session: Session, project_id: str) -> str:
    """Validate project existence before any project-scoped operation."""
    get_project(session, project_id)
    return project_id


def scoped_query(session: Session, model: type[T], project_id: str):
    """Build a query constrained to a model's project_id column.

    Routes should use this helper rather than accepting an object ID alone.
    """
    require_project_id(session, project_id)
    if not hasattr(model, "project_id"):
        raise TypeError(f"{model.__name__} is not project-scoped")
    return select(model).where(model.project_id == project_id)


def get_scoped(session: Session, model: type[T], object_id: str, project_id: str) -> T | None:
    """Fetch an object only when both its ID and project ownership match."""
    require_project_id(session, project_id)
    if not hasattr(model, "project_id"):
        raise TypeError(f"{model.__name__} is not project-scoped")
    return session.scalar(
        select(model).where(model.id == object_id, model.project_id == project_id)
    )