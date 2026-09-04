"""Backward-compatible import for the orchestration package."""
from orchestration.orchestrator import (  # noqa: F401
    OrchestratorState,
    build_migration_graph,
    migrate_test,
    run_orchestration_pipeline,
)

__all__ = ["OrchestratorState", "build_migration_graph", "migrate_test", "run_orchestration_pipeline"]
