"""
Simplified Generic Agent
========================

Architecture:
    user -> deterministic request-aware capability gate -> Deep Agents parent ->
    optional generic task() worker -> controlled real-workspace tools (only when
    the request needs them) -> validation -> answer

State:
    - LangGraph checkpointer stores ONE autonomous task run by thread_id.
    - A project path is NOT a permanent LangGraph thread identity.
    - Every ordinary project request starts a fresh task-scoped run thread.
      Only HITL resume continues the same run thread.
    - The real filesystem is the persistent source of truth for project files.
    - Compact project-level semantic memory is stored in SQLite by stable project
      key and injected into fresh task runs; raw LangGraph tool history is not.
    - No _qe_generation_state.json, persistent generation manifest, bulk-debug
      engine, or custom coding state machine is used.
    - Writable subagents use ordinary ownership-scoped filesystem tools in one
      coherent Deep Agents context. There is no nested planner/generator LLM,
      generate_project_batch tool, compact project planner, or focused artifact
      generation model. Tightly coupled files are created by the same coding
      worker so interfaces and project-wide decisions stay in one context.
    - Original task objective/project root are stored as durable SQLite task
      metadata independent of messages.
    - Emergency checkpoint compaction bounds provider input without erasing
      durable task state.
    - Skills use Deep Agents' native SkillsMiddleware with progressive
      disclosure. No custom skill router or skill-classification LLM call exists.

Human approval:
    - run_command first calls the existing terminal policy with approved=False.
    - If the command requires approval, the tool calls LangGraph interrupt().
    - The existing UI may execute the approved command itself and pass the
      actual result to resume_generic_agent().
    - resume_generic_agent() resumes the same LangGraph checkpoint via
      Command(resume=...).

Persistent checkpointing:
    - Preferred backend: SqliteSaver from langgraph-checkpoint-sqlite.
    - Fallback: InMemorySaver when the SQLite checkpoint package is absent.
      The fallback is usable for testing but does not survive process restarts.
"""

from __future__ import annotations

import hashlib
import json
import ntpath
import os
import re
import sqlite3
import threading
import time
import zipfile
import contextvars
from pathlib import Path
from typing import Any, Optional
import secrets

from pydantic import BaseModel, Field

from agents.subagents import (
    CAPABILITY_EXECUTE,
    CAPABILITY_FULL,
    CAPABILITY_READ_ONLY,
    CAPABILITY_WRITE,
    get_allowed_subagent_tools,
    get_max_subagent_concurrency,
    get_subagent_policy_prompt,
)

from deepagents import create_deep_agent

try:
    from deepagents.backends import StateBackend
    from deepagents.backends.utils import create_file_data
except ImportError:
    StateBackend = None
    create_file_data = None
from langchain_core.messages import (
    AIMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
    RemoveMessage,
)
from langchain_core.tools import StructuredTool

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command, interrupt
from langgraph.graph.message import REMOVE_ALL_MESSAGES

try:
    from langgraph.checkpoint.sqlite import SqliteSaver
except ImportError:  # optional package: langgraph-checkpoint-sqlite
    SqliteSaver = None

from rag.retriever import build_rag_context
from llm import get_llm
from tools.registry import execute_tool
from tools.mcp_tool import get_enabled_mcp_aliases


GENERIC_AGENT_VERSION = "v37.6.4.23-windows-python-requirement-audit"

# One graph step is normally either a model step or a tool step.
# This is a resource/safety bound, not a project-generation workflow.
MAX_GRAPH_STEPS = max(
    60,
    min(
        120,
        int(os.getenv("QE_AGENT_MAX_GRAPH_STEPS", "90")),
    ),
)
GRAPH_STEP_TIMEOUT_SECONDS = 300


# Bounded live-target investigation. This does not create a custom workflow; it
# simply prevents MCP discovery/browser exploration from consuming an entire
# LangGraph run. The current run context is inherited by native task() workers.
MAX_MCP_DISCOVERY_CALLS = max(
    1,
    min(
        8,
        int(os.getenv("QE_AGENT_MAX_MCP_DISCOVERY_CALLS", "4")),
    ),
)
MAX_MCP_INVESTIGATION_CALLS = max(
    3,
    min(
        30,
        int(os.getenv("QE_AGENT_MAX_MCP_INVESTIGATION_CALLS", "12")),
    ),
)

# Runtime event capture gives the parent/UI visibility into nested execute/full
# subagent command activity. contextvars propagate through normal async/task
# boundaries without changing the Deep Agents architecture.
_ACTIVE_RUN_ID = contextvars.ContextVar("qe_agent_active_run_id", default="")
# The active real project root is a runtime capability boundary, not just model
# prose.  It prevents project continuations from falling back to the accelerator
# process CWD when a weaker model emits workspace paths such as "." or
# "calculator.py" after the durable project root was already recovered.
_ACTIVE_PROJECT_ROOT = contextvars.ContextVar("qe_agent_active_project_root", default="")
_RUN_EVENT_LOCK = threading.Lock()
_RUN_EVENTS: dict[str, list[dict[str, Any]]] = {}
_RUN_MCP_STATE: dict[str, dict[str, int]] = {}
MAX_RUN_EVENTS = max(
    50,
    min(
        1000,
        int(os.getenv("QE_AGENT_MAX_RUN_EVENTS", "300")),
    ),
)

def _begin_runtime_observability(run_id):
    key = str(run_id or "").strip()
    if not key:
        return None
    with _RUN_EVENT_LOCK:
        _RUN_EVENTS[key] = []
        _RUN_MCP_STATE[key] = {"discovery": 0, "investigation": 0}
    return _ACTIVE_RUN_ID.set(key)

def _end_runtime_observability(token):
    if token is not None:
        try:
            _ACTIVE_RUN_ID.reset(token)
        except Exception:
            pass

def _runtime_run_id():
    return str(_ACTIVE_RUN_ID.get() or "").strip()


def _activate_project_root(project_root):
    """Bind relative real-workspace operations to one resolved project root."""

    value = str(project_root or "").strip()
    if not value:
        return None

    normalized = (
        ntpath.normpath(value)
        if re.match(r"^[A-Za-z]:[\\/]", value)
        else os.path.abspath(value)
    )
    return _ACTIVE_PROJECT_ROOT.set(normalized)


def _deactivate_project_root(token):
    if token is not None:
        try:
            _ACTIVE_PROJECT_ROOT.reset(token)
        except Exception:
            pass


def _runtime_project_root():
    return str(_ACTIVE_PROJECT_ROOT.get() or "").strip()


def _bind_path_to_active_project_root(path):
    """Resolve model-produced relative workspace paths under the active project.

    Absolute paths remain untouched so explicitly approved external workspaces
    continue to work.  Only real workspace wrappers call this helper; Deep
    Agents' internal StateBackend paths are unaffected.
    """

    raw = str(path or "").strip()
    root = _runtime_project_root()

    if not root or not raw:
        return raw

    if re.match(r"(?is)^https?://", raw):
        return raw

    if re.match(r"^[A-Za-z]:[\\/]", raw) or os.path.isabs(raw):
        return raw

    relative = raw.replace("/", "\\")
    if relative in {".", ".\\"}:
        return root

    if re.match(r"^[A-Za-z]:[\\/]", root):
        return ntpath.normpath(ntpath.join(root, relative))

    return os.path.normpath(os.path.join(root, raw))


def _emit_runtime_event(event_type, **payload):
    run_id = _runtime_run_id()
    if not run_id:
        return
    event = {
        "type": str(event_type or "event"),
        "timestamp": time.time(),
        **payload,
    }
    with _RUN_EVENT_LOCK:
        events = _RUN_EVENTS.setdefault(run_id, [])
        events.append(event)
        if len(events) > MAX_RUN_EVENTS:
            del events[:-MAX_RUN_EVENTS]

def _runtime_events(run_id):
    key = str(run_id or "").strip()
    with _RUN_EVENT_LOCK:
        return [dict(item) for item in _RUN_EVENTS.get(key, [])]


_RUNTIME_EVENT_IDENTITY_FIELDS = (
    "type",
    "command",
    "executed_command",
    "cwd",
    "reason",
    "resolution",
    "approved",
    "success",
    "timed_out",
    "server_name",
    "tool_name",
    "kind",
    "count",
    "limit",
)


def _runtime_event_identity(event):
    """Stable identity for one runtime event, excluding volatile timestamps."""

    item = dict(event or {}) if isinstance(event, dict) else {}
    return tuple(
        (field, json.dumps(item.get(field), sort_keys=True, default=str))
        for field in _RUNTIME_EVENT_IDENTITY_FIELDS
        if field in item
    )


def _merge_runtime_event_segments(previous_events, current_events):
    """Merge HITL event segments without double-counting replayed prefixes.

    LangGraph ``interrupt()`` resumes a tool function from its beginning. The
    resumed segment can therefore replay the same leading
    ``command_started -> command_approval_required`` events that already ended
    the previous segment. Remove only the longest exact suffix/prefix overlap.

    This is deliberately NOT global de-duplication: if the same validator is
    legitimately executed again later (for example after a filesystem
    mutation), that later lifecycle remains a distinct execution.
    """

    previous = [
        dict(item)
        for item in list(previous_events or [])
        if isinstance(item, dict)
    ]
    current = [
        dict(item)
        for item in list(current_events or [])
        if isinstance(item, dict)
    ]

    if not previous:
        return current
    if not current:
        return previous

    previous_ids = [_runtime_event_identity(item) for item in previous]
    current_ids = [_runtime_event_identity(item) for item in current]

    max_overlap = min(len(previous_ids), len(current_ids))
    overlap = 0

    for size in range(max_overlap, 0, -1):
        if previous_ids[-size:] == current_ids[:size]:
            overlap = size
            break

    if overlap:
        print(
            "Runtime event overlap deduplicated:",
            overlap,
            "event(s)",
        )

    return [
        *previous,
        *current[overlap:],
    ]


def _operational_summary_from_events(events):
    """Derive operational facts from runtime evidence, never model prose."""

    items = [
        dict(item)
        for item in list(events or [])
        if isinstance(item, dict)
    ]

    approvals_required = [
        item for item in items
        if item.get("type") == "command_approval_required"
    ]
    approvals_resolved = [
        item for item in items
        if item.get("type") == "command_approval_resolved"
    ]
    commands_started = [
        item for item in items
        if item.get("type") == "command_started"
    ]
    commands_finished = [
        item for item in items
        if item.get("type") == "command_finished"
    ]
    commands_blocked = [
        item for item in items
        if item.get("type") == "command_blocked"
    ]

    return {
        "approval_required_count": len(approvals_required),
        "approval_resolved_count": len(approvals_resolved),
        "approvals": [
            {
                "command": str(item.get("command", "") or ""),
                "cwd": item.get("cwd"),
                "timestamp": item.get("timestamp"),
            }
            for item in approvals_required
        ],
        "commands_started_count": len(commands_started),
        "commands_finished_count": len(commands_finished),
        "commands_blocked_count": len(commands_blocked),
        "commands_passed_count": sum(
            1 for item in commands_finished
            if item.get("success") is True
        ),
        "commands_failed_count": sum(
            1 for item in commands_finished
            if item.get("success") is False
        ),
        "mcp_call_count": sum(
            1 for item in items
            if item.get("type") in {"mcp_call", "mcp_tool_started"}
        ),
    }



def _reconcile_response_with_operational_summary(
    response_text,
    operational_summary,
):
    """Make model prose consistent with runtime-owned operational evidence.

    Runtime events are authoritative for command/HITL facts. The model may
    summarize business/technical findings, but it must not contradict observed
    approval counts or command outcomes.
    """

    text = str(response_text or "").strip()
    summary = (
        dict(operational_summary)
        if isinstance(operational_summary, dict)
        else {}
    )

    required = int(summary.get("approval_required_count", 0) or 0)
    resolved = int(summary.get("approval_resolved_count", 0) or 0)
    started = int(summary.get("commands_started_count", 0) or 0)
    finished = int(summary.get("commands_finished_count", 0) or 0)
    passed = int(summary.get("commands_passed_count", 0) or 0)
    failed = int(summary.get("commands_failed_count", 0) or 0)
    blocked = int(summary.get("commands_blocked_count", 0) or 0)

    if (
        required <= 0
        and resolved <= 0
        and started <= 0
        and finished <= 0
        and blocked <= 0
    ):
        return text

    approval_lines = [
        "## HITL approvals — runtime verified",
        "",
        (
            f"- Approval-required command events: **{required}**"
        ),
        (
            f"- Approval resolutions recorded: **{resolved}**"
        ),
    ]

    approvals = [
        item
        for item in list(summary.get("approvals", []) or [])
        if isinstance(item, dict)
    ]

    if approvals:
        approval_lines.append("- Commands requiring approval:")
        seen = set()
        for item in approvals:
            command = str(item.get("command", "") or "").strip()
            cwd = str(item.get("cwd", "") or "").strip()
            key = (command, cwd)
            if not command or key in seen:
                continue
            seen.add(key)
            suffix = f" (cwd: `{cwd}`)" if cwd else ""
            approval_lines.append(f"  - `{command}`{suffix}")

    approval_lines.extend(
        [
            "",
            "## Command execution — runtime verified",
            "",
            (
                f"- Started: **{started}** · Finished: **{finished}** · "
                f"Passed: **{passed}** · Failed: **{failed}** · "
                f"Blocked: **{blocked}**"
            ),
        ]
    )

    authoritative_block = "\n".join(approval_lines).strip()

    # Replace any model-authored HITL section because those facts belong to the
    # runtime, not to model inference. Match until the next markdown heading.
    hitl_section_re = re.compile(
        r"(?ims)^#{1,6}\s+(?:\d+\.\s*)?HITL\s+approvals?[^\n]*\n"
        r".*?(?=^#{1,6}\s+|\Z)"
    )

    if hitl_section_re.search(text):
        # IMPORTANT: use a callable replacement. ``authoritative_block`` may
        # contain Windows paths such as ``D:\\QE Accelerator\\...``. Passing
        # such text directly as the replacement string makes ``re.sub`` parse
        # backslash sequences (for example ``\\Q``) as replacement escapes and
        # can raise ``re.error: bad escape`` during HITL resume.
        text = hitl_section_re.sub(
            lambda _match: authoritative_block + "\n\n",
            text,
            count=1,
        ).strip()
    else:
        text = (
            text
            + "\n\n"
            + authoritative_block
        ).strip()

    return text


def _consume_mcp_budget(kind):
    run_id = _runtime_run_id()
    if not run_id:
        return None
    key = "discovery" if str(kind) == "discovery" else "investigation"
    limit = MAX_MCP_DISCOVERY_CALLS if key == "discovery" else MAX_MCP_INVESTIGATION_CALLS
    with _RUN_EVENT_LOCK:
        state = _RUN_MCP_STATE.setdefault(run_id, {"discovery": 0, "investigation": 0})
        used = int(state.get(key, 0))
        if used >= limit:
            return {
                "success": False,
                "mcp_budget_reached": True,
                "mcp_budget_kind": key,
                "mcp_calls_used": used,
                "mcp_call_limit": limit,
                "error": (
                    f"MCP {key} budget reached ({used}/{limit}). Stop broad "
                    "investigation and continue from collected evidence, or report "
                    "the specific missing evidence as a blocker."
                ),
            }
        state[key] = used + 1
        current = state[key]
    _emit_runtime_event("mcp_call", kind=key, count=current, limit=limit)
    return None

# Browser/integration validation may exceed the terminal tool's generic
# one-minute default. Use a bounded 120s default (environment-configurable) so a
# genuinely hung browser/webServer cannot freeze the approval UI for minutes.
TEST_EXECUTION_TIMEOUT_SECONDS = max(
    60,
    min(
        300,
        int(os.getenv("QE_AGENT_TEST_TIMEOUT_SECONDS", "120")),
    ),
)


# Local post-validation diagnostics must remain bounded. This is intentionally
# separate from external-target investigation. Deterministic local config
# failures should normally require zero extra probe commands; ambiguous local
# runtime failures may use at most one diagnostic command before returning
# repair evidence to the parent.
MAX_LOCAL_DIAGNOSTIC_COMMANDS = max(
    0,
    min(
        2,
        int(os.getenv("QE_AGENT_MAX_LOCAL_DIAGNOSTIC_COMMANDS", "1")),
    ),
)

# Tool payload bounds keep weaker/provider-hosted models from trying to place
# a huge source file into one native function-call argument.
MAX_WRITE_CHARS = 5000
MAX_FILE_CHARS = 200000

# The physical filesystem may contain large files, but model-facing reads are
# intentionally small. Large projects stay on disk; only relevant excerpts
# enter the parent model context.
MAX_READ_CHARS = 100000
DEFAULT_READ_CHARS = 6000
MAX_READ_SLICE_CHARS = 12000
MAX_MODEL_TOOL_RESULT_CHARS = 7000

# Checkpoint compaction is now an emergency context-pressure mechanism rather
# than a routine low-threshold optimization. Paid/large-context models benefit
# from retaining substantially more recent working context.
#
# These remain environment-configurable so constrained providers can opt back
# into tighter bounds without changing code.
MAX_MODEL_CONTEXT_CHARS = int(
    os.getenv("QE_AGENT_CONTEXT_CHARS", "180000")
)
MAX_RECENT_MESSAGES = int(
    os.getenv("QE_AGENT_RECENT_MESSAGES", "96")
)

# Message count is a secondary emergency guard only. Healthy checkpoints below
# the character budget should not be compacted merely because a long tool-heavy
# software-generation task crossed a small message-count threshold.
MIN_CONTEXT_CHARS_FOR_MESSAGE_COUNT_COMPACTION = int(
    os.getenv(
        "QE_AGENT_MIN_CHARS_FOR_MESSAGE_COUNT_COMPACTION",
        str(int(MAX_MODEL_CONTEXT_CHARS * 0.70)),
    )
)
MAX_MESSAGE_CHARS = int(
    os.getenv("QE_AGENT_MESSAGE_CHARS", "6000")
)
MAX_TOOL_RESULT_CHARS = int(
    os.getenv("QE_AGENT_TOOL_RESULT_CHARS", "3500")
)

# Preserve the original user objective more generously than ordinary chat
# messages so checkpoint compaction cannot erase the task contract.
MAX_ORIGINAL_OBJECTIVE_CHARS = int(
    os.getenv("QE_AGENT_OBJECTIVE_CHARS", "6000")
)

# Internal accelerator state is never project content.
PROTECTED_INTERNAL_DIR_NAMES = {".qe_agent"}
PROTECTED_INTERNAL_FILE_NAMES = {"checkpoints.sqlite3"}

# Dedicated filesystem tools own file mutation. Terminal execution is for
# running programs/tests/builds, not for creating or editing project files.
_TERMINAL_FILE_WRITE_PATTERNS = [
    re.compile(r"(?is)\bopen\s*\([^\n]*?,\s*['\"](?:w|a|x|w\+|a\+|x\+)['\"]"),
    re.compile(r"(?is)\bwrite_text\s*\("),
    re.compile(r"(?is)\bwrite_bytes\s*\("),
    re.compile(r"(?is)\bset-content\b"),
    re.compile(r"(?is)\badd-content\b"),
    re.compile(r"(?is)\bout-file\b"),
    re.compile(r"(?is)\btee(?:-object)?\b"),
    re.compile(r"(?is)(?<![<])>>?\s*['\"]?[A-Za-z0-9_.\\/:-]+"),
]


# Downloadable ZIP creation is runtime-owned. Models/subagents must never
# create archives through terminal commands because that bypasses validation
# gating, safety filtering, and the Streamlit artifact contract.
_TERMINAL_ARCHIVE_WRITE_PATTERNS = [
    re.compile(r"(?is)\bcompress-archive\b"),
    re.compile(r"(?is)\bziparchivemode\b"),
    re.compile(r"(?is)\bcreateentryfromfile\b"),
    re.compile(r"(?is)\bzipfile\s*\]?\s*::\s*open\b"),
    re.compile(r"(?is)\bzipfile\.zipfile\s*\("),
    re.compile(r"(?is)\bshutil\.make_archive\s*\("),
    re.compile(r"(?is)\bmake_archive\s*\("),
]

def _terminal_looks_like_archive_creation(
    command: str,
) -> bool:
    value = str(
        command
        or ""
    )

    return any(
        pattern.search(value)
        for pattern in _TERMINAL_ARCHIVE_WRITE_PATTERNS
    )


_TERMINAL_INSPECTION_PATTERNS = [
    re.compile(r"(?is)^\s*(?:ls|dir|pwd|cd)(?:\s|$)"),
    re.compile(r"(?is)^\s*(?:get-childitem|get-location|set-location)(?:\s|$)"),
    re.compile(r"(?is)^\s*python(?:\.exe)?\s+-c\s+.*\bos\.(?:listdir|walk)\b"),
    re.compile(r"(?is)^\s*python(?:\.exe)?\s+-c\s+.*\bos\.path\.(?:exists|isfile|isdir)\b"),
]

_CHECKPOINTER = None
_CHECKPOINTER_BACKEND = None
_CHECKPOINTER_LOCK = threading.Lock()
_SQLITE_CONNECTION = None

# Durable task metadata lives beside LangGraph checkpoints but outside model
# messages. Message summarization/compaction can therefore never erase the
# original task objective or project root.
_TASK_METADATA_LOCK = threading.Lock()
_TASK_METADATA_TABLE = "qe_agent_task_metadata"

# Compact durable knowledge shared by fresh task-scoped runs for the SAME real
# project. This is deliberately separate from LangGraph message/checkpoint
# history: raw tool protocol stays task-scoped, while only bounded semantic
# project knowledge survives across ordinary user turns.
_PROJECT_MEMORY_LOCK = threading.Lock()
_PROJECT_MEMORY_TABLE = "qe_agent_project_memory"
MAX_PROJECT_MEMORY_CHARS = max(
    2000,
    min(
        20000,
        int(os.getenv("QE_AGENT_PROJECT_MEMORY_CHARS", "10000")),
    ),
)
MAX_PROJECT_MEMORY_EVENTS = max(
    4,
    min(
        30,
        int(os.getenv("QE_AGENT_PROJECT_MEMORY_EVENTS", "12")),
    ),
)

# Per-file commit locks protect real project mutations made by concurrent
# parent/subagent tool calls inside this process.
_FILE_LOCK_REGISTRY_GUARD = threading.Lock()
_FILE_LOCK_REGISTRY: dict[str, threading.RLock] = {}

# Short-lived capability tokens bind one delegated write worker to the exact
# real-workspace paths granted by the parent. Write subagents cannot mint these
# tokens because the registration tool is intentionally excluded from their
# tool surface.
_WRITE_SCOPE_REGISTRY_GUARD = threading.Lock()
_WRITE_SCOPE_REGISTRY: dict[str, dict[str, Any]] = {}
WRITE_SCOPE_TTL_SECONDS = max(
    60,
    int(os.getenv("QE_AGENT_WRITE_SCOPE_TTL_SECONDS", "1800")),
)


# Runtime-only external-target context. This is used only to prevent an HTTP(S)
# hostname from being accidentally reinterpreted as a Windows filesystem path.
_ACTIVE_EXTERNAL_HOSTS_GUARD = threading.Lock()
_ACTIVE_EXTERNAL_HOSTS: set[str] = set()

# Repairs must stay narrow. Directory-wide repair grants recreate the same
# broad self-review behavior this architecture intentionally removed.
MAX_REPAIR_OWNED_FILES = max(
    1,
    int(os.getenv("QE_AGENT_MAX_REPAIR_OWNED_FILES", "8")),
)


# =========================================================
# CHECKPOINTING
# =========================================================

def _default_checkpoint_db_path() -> Path:
    configured = str(
        os.getenv("QE_AGENT_CHECKPOINT_DB", "")
        or ""
    ).strip()

    if configured:
        return Path(configured).expanduser()

    # generic_agent.py normally lives in <repo>/agents/.
    try:
        repo_root = Path(__file__).resolve().parents[1]
    except Exception:
        repo_root = Path.cwd()

    return repo_root / ".qe_agent" / "checkpoints.sqlite3"


def _get_checkpointer():
    """Return one process-wide LangGraph checkpointer.

    SqliteSaver provides durable local checkpoints across Streamlit/Python
    restarts. InMemorySaver is a fail-soft development fallback only.
    """

    global _CHECKPOINTER
    global _CHECKPOINTER_BACKEND
    global _SQLITE_CONNECTION

    if _CHECKPOINTER is not None:
        return _CHECKPOINTER, _CHECKPOINTER_BACKEND

    with _CHECKPOINTER_LOCK:
        if _CHECKPOINTER is not None:
            return _CHECKPOINTER, _CHECKPOINTER_BACKEND

        if SqliteSaver is not None:
            db_path = _default_checkpoint_db_path()
            db_path.parent.mkdir(
                parents=True,
                exist_ok=True,
            )

            _SQLITE_CONNECTION = sqlite3.connect(
                str(db_path),
                check_same_thread=False,
            )

            saver = SqliteSaver(
                _SQLITE_CONNECTION
            )

            # setup() is safe/idempotent and makes the persistence contract
            # explicit rather than waiting for the first write.
            try:
                saver.setup()
            except Exception:
                # Current versions also auto-setup on first use.
                pass

            _CHECKPOINTER = saver
            _CHECKPOINTER_BACKEND = (
                "sqlite:"
                + str(db_path)
            )
        else:
            _CHECKPOINTER = InMemorySaver()
            _CHECKPOINTER_BACKEND = (
                "memory_fallback:"
                "install langgraph-checkpoint-sqlite for restart persistence"
            )

    return _CHECKPOINTER, _CHECKPOINTER_BACKEND


def clear_agent_thread(
    thread_id: str,
) -> bool:
    """Delete one persisted conversation/task thread when supported."""

    value = str(
        thread_id
        or ""
    ).strip()

    if not value:
        return False

    saver, _backend = _get_checkpointer()

    delete_thread = getattr(
        saver,
        "delete_thread",
        None,
    )

    if not callable(delete_thread):
        return False

    delete_thread(value)
    _delete_task_metadata(value)
    return True


def _ensure_task_metadata_table():
    """Create the durable task-metadata table in the checkpoint SQLite DB."""

    _get_checkpointer()

    if _SQLITE_CONNECTION is None:
        return False

    with _TASK_METADATA_LOCK:
        _SQLITE_CONNECTION.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {_TASK_METADATA_TABLE} (
                thread_id TEXT PRIMARY KEY,
                original_objective TEXT NOT NULL DEFAULT '',
                project_root TEXT NOT NULL DEFAULT '',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """
        )
        _SQLITE_CONNECTION.commit()

    return True


def _load_task_metadata(thread_id):
    value = str(thread_id or "").strip()

    if not value or not _ensure_task_metadata_table():
        return {}

    with _TASK_METADATA_LOCK:
        row = _SQLITE_CONNECTION.execute(
            f"""
            SELECT original_objective, project_root, created_at, updated_at
            FROM {_TASK_METADATA_TABLE}
            WHERE thread_id = ?
            """,
            (value,),
        ).fetchone()

    if not row:
        return {}

    return {
        "original_objective": str(row[0] or ""),
        "project_root": str(row[1] or ""),
        "created_at": row[2],
        "updated_at": row[3],
    }


def _save_task_metadata(
    thread_id,
    original_objective=None,
    project_root=None,
):
    """Upsert durable task state independently of LangGraph messages."""

    value = str(thread_id or "").strip()

    if not value or not _ensure_task_metadata_table():
        return False

    existing = _load_task_metadata(value)
    now = time.time()

    objective = str(
        original_objective
        if original_objective is not None
        else existing.get("original_objective", "")
    ).strip()

    root = str(
        project_root
        if project_root is not None
        else existing.get("project_root", "")
    ).strip()

    if objective:
        objective = objective[:MAX_ORIGINAL_OBJECTIVE_CHARS]

    created_at = existing.get("created_at") or now

    with _TASK_METADATA_LOCK:
        _SQLITE_CONNECTION.execute(
            f"""
            INSERT INTO {_TASK_METADATA_TABLE}
                (thread_id, original_objective, project_root, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(thread_id) DO UPDATE SET
                original_objective = excluded.original_objective,
                project_root = excluded.project_root,
                updated_at = excluded.updated_at
            """,
            (
                value,
                objective,
                root,
                created_at,
                now,
            ),
        )
        _SQLITE_CONNECTION.commit()

    return True


def _delete_task_metadata(thread_id):
    value = str(thread_id or "").strip()

    if not value or not _ensure_task_metadata_table():
        return False

    with _TASK_METADATA_LOCK:
        _SQLITE_CONNECTION.execute(
            f"DELETE FROM {_TASK_METADATA_TABLE} WHERE thread_id = ?",
            (value,),
        )
        _SQLITE_CONNECTION.commit()

    return True


def _ensure_project_memory_table():
    """Create the compact project-memory table beside LangGraph checkpoints."""

    _get_checkpointer()

    if _SQLITE_CONNECTION is None:
        return False

    with _PROJECT_MEMORY_LOCK:
        _SQLITE_CONNECTION.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {_PROJECT_MEMORY_TABLE} (
                project_key TEXT PRIMARY KEY,
                project_root TEXT NOT NULL DEFAULT '',
                memory_json TEXT NOT NULL DEFAULT '[]',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """
        )
        _SQLITE_CONNECTION.commit()

    return True


def _load_project_memory(project_root):
    """Load bounded semantic memory for one real project path."""

    root = str(project_root or "").strip()
    if not root or not _ensure_project_memory_table():
        return {
            "project_key": "",
            "project_root": root,
            "events": [],
        }

    key = _project_key(root)

    with _PROJECT_MEMORY_LOCK:
        row = _SQLITE_CONNECTION.execute(
            f"""
            SELECT project_root, memory_json, created_at, updated_at
            FROM {_PROJECT_MEMORY_TABLE}
            WHERE project_key = ?
            """,
            (key,),
        ).fetchone()

    if not row:
        return {
            "project_key": key,
            "project_root": root,
            "events": [],
        }

    try:
        events = json.loads(str(row[1] or "[]"))
    except Exception:
        events = []

    if not isinstance(events, list):
        events = []

    clean_events = []
    for item in events[-MAX_PROJECT_MEMORY_EVENTS:]:
        if not isinstance(item, dict):
            continue
        clean_events.append(
            {
                "timestamp": float(item.get("timestamp", 0.0) or 0.0),
                "summary": str(item.get("summary", "") or "")[:3000],
                "validated": list(item.get("validated", []) or [])[:12],
                "files_changed": list(item.get("files_changed", []) or [])[:30],
            }
        )

    return {
        "project_key": key,
        "project_root": str(row[0] or root),
        "events": clean_events,
        "created_at": row[2],
        "updated_at": row[3],
    }


def _project_memory_text(project_root):
    """Render semantic project memory for safe model injection."""

    memory = _load_project_memory(project_root)
    events = list(memory.get("events", []) or [])
    if not events:
        return ""

    lines = [
        "PERSISTENT PROJECT MEMORY (semantic summary from prior completed task runs):"
    ]

    for index, event in enumerate(events[-MAX_PROJECT_MEMORY_EVENTS:], start=1):
        summary = re.sub(
            r"\s+",
            " ",
            str(event.get("summary", "") or "").strip(),
        )
        validated = [
            str(item).strip()
            for item in list(event.get("validated", []) or [])
            if str(item).strip()
        ]
        files_changed = [
            str(item).strip()
            for item in list(event.get("files_changed", []) or [])
            if str(item).strip()
        ]

        parts = []
        if summary:
            parts.append(summary)
        if validated:
            parts.append("Validated: " + "; ".join(validated))
        if files_changed:
            parts.append("Files changed: " + "; ".join(files_changed))

        if parts:
            lines.append(f"{index}. " + " | ".join(parts))

    rendered = "\n".join(lines)
    if len(rendered) > MAX_PROJECT_MEMORY_CHARS:
        rendered = rendered[-MAX_PROJECT_MEMORY_CHARS:]
        rendered = (
            "PERSISTENT PROJECT MEMORY (older entries truncated):\n"
            + rendered
        )

    return rendered


def _project_memory_event_from_run(
    project_root,
    response_text,
    tools_used,
):
    """Create one evidence-backed semantic event from a completed task run."""

    root = str(project_root or "").strip()
    if not root:
        return None

    validated = []
    files_changed = []

    for record in list(tools_used or []):
        if not isinstance(record, dict):
            continue

        name = str(record.get("tool_name", "") or "").strip()
        args = record.get("arguments", {}) or {}
        result = record.get("result", {}) or {}

        if not isinstance(args, dict):
            args = {}
        if not isinstance(result, dict):
            result = {}

        if name == "run_command":
            command = str(args.get("command", "") or "").strip()
            if command and result.get("success") is True:
                validated.append(command + " = PASS")

        if name in {
            "workspace_write_file",
            "workspace_write_file_chunk",
            "workspace_replace_in_file",
            "workspace_create_directory",
        } and result.get("success") is True:
            path = str(args.get("path", "") or "").strip()
            if path:
                files_changed.append(path)

    validated = list(dict.fromkeys(validated))[:12]
    files_changed = list(dict.fromkeys(files_changed))[:30]

    summary = re.sub(
        r"\s+",
        " ",
        str(response_text or "").strip(),
    )
    summary = summary[:3000]

    if not summary and not validated and not files_changed:
        return None

    return {
        "timestamp": time.time(),
        "summary": summary,
        "validated": validated,
        "files_changed": files_changed,
    }


def _append_project_memory_event(
    project_root,
    event,
):
    """Append one bounded event to persistent project memory."""

    root = str(project_root or "").strip()
    if not root or not isinstance(event, dict) or not _ensure_project_memory_table():
        return False

    key = _project_key(root)
    existing = _load_project_memory(root)
    events = list(existing.get("events", []) or [])
    events.append(event)
    events = events[-MAX_PROJECT_MEMORY_EVENTS:]

    encoded = json.dumps(
        events,
        ensure_ascii=False,
        separators=(",", ":"),
    )

    while len(encoded) > MAX_PROJECT_MEMORY_CHARS and len(events) > 1:
        events.pop(0)
        encoded = json.dumps(
            events,
            ensure_ascii=False,
            separators=(",", ":"),
        )

    now = time.time()
    created_at = existing.get("created_at") or now

    with _PROJECT_MEMORY_LOCK:
        _SQLITE_CONNECTION.execute(
            f"""
            INSERT INTO {_PROJECT_MEMORY_TABLE}
                (project_key, project_root, memory_json, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(project_key) DO UPDATE SET
                project_root = excluded.project_root,
                memory_json = excluded.memory_json,
                updated_at = excluded.updated_at
            """,
            (
                key,
                root,
                encoded[:MAX_PROJECT_MEMORY_CHARS],
                created_at,
                now,
            ),
        )
        _SQLITE_CONNECTION.commit()

    return True



_REPAIR_CONTINUATION_RE = re.compile(
    r"(?i)\b("
    r"continue\s+(?:fixing|repairing)"
    r"|fix\s+(?:the\s+)?(?:remaining|failed|failing)\s+test"
    r"|repair\s+(?:the\s+)?(?:remaining|failed|failing)\s+test"
    r"|override\s+(?:the\s+)?(?:task\s+)?repair\s+limit"
    r"|reset\s+(?:the\s+)?(?:task\s+)?repair\s+limit"
    r"|reset\s+(?:the\s+)?repair\s+budget"
    r")\b"
)


def _repair_continuation_requested(
    prompt,
):
    """Recognize an explicit user-authorized follow-up repair task.

    This never disables the per-task safety cap. It only confirms that a new
    ordinary user turn should receive a fresh task-scoped repair budget.
    """
    return bool(
        _REPAIR_CONTINUATION_RE.search(
            str(
                prompt
                or ""
            )
        )
    )


# =========================================================
# THREAD ID
# =========================================================

_WINDOWS_PATH_RE = re.compile(
    r'(?P<path>[A-Za-z]:[\\/][^\n\r"\'`]+)'
)


def _extract_windows_path(
    text: str,
) -> str:
    value = str(
        text
        or ""
    )

    # CRITICAL: remove HTTP(S) URL spans before scanning for drive-qualified
    # paths. Without this, the ``s:/`` portion of ``https://...`` can be
    # misread as a Windows ``S:`` drive and poison both thread identity and
    # workspace routing.
    value = re.sub(
        r"https?://[^\s<>()\[\]{}\"']+",
        " ",
        value,
        flags=re.I,
    )

    # Prefer quoted/backticked paths because spaces are unambiguous.
    delimited = re.search(
        r'(?P<q>["\'`])(?P<path>[A-Za-z]:[\\/][^"\'`\n\r]+)(?P=q)',
        value,
    )

    if delimited:
        candidate = delimited.group(
            "path"
        )
    else:
        match = _WINDOWS_PATH_RE.search(
            value
        )
        if not match:
            return ""
        candidate = match.group(
            "path"
        )

    # Stop an unquoted path at common natural-language continuations.
    candidate = re.split(
        r"(?i)\s+(?:and|then|with|using|containing|do\s+not|without)\b",
        candidate,
        maxsplit=1,
    )[0]

    # CRITICAL: unquoted Windows paths embedded in prose must stop at a
    # sentence boundary. Previously this input:
    #
    #   D:\\QE Accelerator\\project. Apply the diagnosed fix...
    #
    # was parsed as one giant project path, poisoning project identity,
    # validator lookup, repair-budget state, and ZIP eligibility.
    candidate = re.split(
        r"(?i)[.!?]\s+(?="
        r"(?:apply|run|fix|validate|generate|create|install|execute|repair|"
        r"package|archive|zip|give|return|continue|when|if|after|before|"
        r"once|then|the|this|that)\b"
        r")",
        candidate,
        maxsplit=1,
    )[0]

    candidate = candidate.strip().rstrip(
        " \t\r\n.,;:"
    )

    return ntpath.normpath(
        candidate
    )


def _project_path_from_request_or_history(
    user_prompt: str,
    chat_history=None,
) -> str:
    """Resolve the active project path for an ordinary continuation turn.

    Current user text is authoritative. If the continuation is terse (for
    example "continue fixing the remaining test"), recover the most recent
    project path from chat history. Prefer user-authored paths, but fall back to
    assistant-authored project/status messages because HITL-heavy chats may have
    many assistant/tool messages between the original project request and the
    next user continuation.
    """

    path = _extract_windows_path(
        user_prompt
    )

    if path:
        return path

    history = list(
        chat_history
        or []
    )

    # First preference: most recent user-authored project path.
    for item in reversed(
        history
    ):
        if not isinstance(
            item,
            dict,
        ):
            continue

        if str(
            item.get("role", "")
            or ""
        ).lower() != "user":
            continue

        path = _extract_windows_path(
            item.get(
                "content",
                "",
            )
        )

        if path:
            return path

    # Fallback: assistant messages often contain the authoritative project
    # location after a long HITL workflow. This is path recovery only; it does
    # not replay assistant/tool history as execution state.
    for item in reversed(
        history
    ):
        if not isinstance(
            item,
            dict,
        ):
            continue

        if str(
            item.get("role", "")
            or ""
        ).lower() != "assistant":
            continue

        path = _extract_windows_path(
            item.get(
                "content",
                "",
            )
        )

        if path:
            return path

    return ""


def _project_key(project_path: str) -> str:
    """Stable non-checkpoint identity for one real project path."""

    normalized = ntpath.normcase(
        ntpath.normpath(
            str(project_path or "").strip()
        )
    )
    digest = hashlib.sha256(
        ("project:" + normalized).encode("utf-8")
    ).hexdigest()[:24]
    return f"project-{digest}"


def _new_project_run_thread_id(project_path: str) -> str:
    """Create one fresh autonomous LangGraph run for an existing project.

    Filesystem persistence belongs to the project path. LangGraph history belongs
    only to one autonomous task execution. A later ordinary user request gets a
    new run and therefore cannot replay old tool calls/repair loops.
    """

    project_key = _project_key(project_path)
    run_id = secrets.token_hex(6)
    return f"{project_key}-run-{run_id}"


# Backward-compatible helper name for non-runtime callers/tests. It now returns
# only the stable PROJECT KEY; generic_agent() deliberately creates a fresh run.
def _project_thread_id(project_path: str) -> str:
    return _project_key(project_path)


def resolve_thread_id(
    user_prompt: str,
    chat_history=None,
    thread_id: Optional[str] = None,
) -> str:
    """Resolve a task-scoped LangGraph thread.

    Project filesystem identity and LangGraph execution identity are deliberately
    separate:
      - every ORDINARY project user turn starts a fresh run thread;
      - resume_generic_agent() reuses the exact interrupted run thread;
      - non-project chats may keep their explicit/chat thread continuity.

    This prevents a project from accumulating one permanent replayable tool
    history while preserving all real files on disk.
    """

    current_project_path = _extract_windows_path(
        user_prompt
    )

    if current_project_path:
        return _new_project_run_thread_id(
            current_project_path
        )

    historical_project_path = _project_path_from_request_or_history(
        "",
        chat_history,
    )

    if historical_project_path:
        return _new_project_run_thread_id(
            historical_project_path
        )

    explicit = str(
        thread_id
        or ""
    ).strip()

    if explicit:
        return explicit

    for item in reversed(
        list(chat_history or [])
    ):
        if not isinstance(
            item,
            dict,
        ):
            continue

        for key in (
            "thread_id",
            "conversation_id",
            "chat_id",
        ):
            candidate = str(
                item.get(key, "")
                or ""
            ).strip()

            if candidate:
                return candidate

    first_user = ""

    for item in list(
        chat_history or []
    ):
        if not isinstance(
            item,
            dict,
        ):
            continue

        if str(
            item.get("role", "")
            or ""
        ).lower() != "user":
            continue

        content = str(
            item.get("content", "")
            or ""
        ).strip()

        if content:
            first_user = content
            break

    identity = (
        "chat:"
        + (
            first_user
            or str(
                user_prompt
                or ""
            ).strip()
        )
    )

    digest = hashlib.sha256(
        identity.encode(
            "utf-8"
        )
    ).hexdigest()[:24]

    return f"chat-{digest}"



# =========================================================
# TOOL ARGUMENT SCHEMAS
# =========================================================

class RepositoryTreeArgs(
    BaseModel
):
    max_depth: int = Field(
        default=3,
        ge=1,
        le=8,
    )
    path: str = "."


class ListDirectoryArgs(
    BaseModel
):
    path: str = "."


class CreateDirectoryArgs(
    BaseModel
):
    path: str


class RegisterWriteScopeArgs(
    BaseModel
):
    owned_files: list[str] = Field(
        default_factory=list,
        max_length=50,
    )
    owned_directories: list[str] = Field(
        default_factory=list,
        max_length=20,
    )
    label: str = Field(
        default="write-subagent",
        max_length=200,
    )


class OwnedCreateDirectoryArgs(
    BaseModel
):
    path: str
    ownership_token: str


class ReadFileArgs(
    BaseModel
):
    path: str
    offset_chars: int = Field(
        default=0,
        ge=0,
        le=MAX_FILE_CHARS,
    )
    max_chars: int = Field(
        default=DEFAULT_READ_CHARS,
        ge=1,
        le=MAX_READ_SLICE_CHARS,
    )


class WriteFileArgs(
    BaseModel
):
    path: str
    content: str = Field(
        min_length=1,
        max_length=MAX_WRITE_CHARS,
    )
    overwrite: bool = False
    expected_sha256: Optional[str] = None


class OwnedWriteFileArgs(
    WriteFileArgs
):
    ownership_token: str


class WriteFileChunkArgs(
    BaseModel
):
    path: str
    content: str = Field(
        min_length=1,
        max_length=MAX_WRITE_CHARS,
    )
    append: bool = False
    expected_sha256: Optional[str] = None


class OwnedWriteFileChunkArgs(
    WriteFileChunkArgs
):
    ownership_token: str


class ReplaceInFileArgs(
    BaseModel
):
    path: str
    old_text: str
    new_text: str
    replace_all: bool = False
    expected_sha256: Optional[str] = None


class OwnedReplaceInFileArgs(
    ReplaceInFileArgs
):
    ownership_token: str


class SearchFilesArgs(
    BaseModel
):
    query: str
    path: str = "."


class RunCommandArgs(
    BaseModel
):
    command: str
    timeout: int = Field(
        default=60,
        ge=1,
        le=300,
    )
    cwd: Optional[str] = None


class MCPListToolsArgs(
    BaseModel
):
    server_name: str


class MCPCallToolArgs(
    BaseModel
):
    server_name: str
    tool_name: str
    arguments: dict = Field(
        default_factory=dict,
    )


# =========================================================
# PATH / TOOL GUARDRAILS
# =========================================================

def _set_active_external_hosts(urls):
    """Record only current-run HTTP(S) hostnames for path-confusion defense."""

    hosts = set()

    for raw in list(urls or []):
        match = re.match(
            r"(?is)^https?://(?P<host>[^/:?#]+)",
            str(raw or "").strip(),
        )
        if not match:
            continue

        host = str(match.group("host") or "").strip().lower().rstrip(".")
        if host:
            hosts.add(host)

    with _ACTIVE_EXTERNAL_HOSTS_GUARD:
        _ACTIVE_EXTERNAL_HOSTS.clear()
        _ACTIVE_EXTERNAL_HOSTS.update(hosts)


def _active_external_hosts():
    with _ACTIVE_EXTERNAL_HOSTS_GUARD:
        return set(_ACTIVE_EXTERNAL_HOSTS)


def _looks_like_url_derived_fake_windows_path(path: str) -> bool:
    """Detect hostnames accidentally transformed into drive-qualified paths.

    Example seen in runtime:
        https://www.saucedemo.com/ -> s:\\www\\saucedemo.com

    The check is scoped only to hostnames from the CURRENT user request, so a
    legitimate unrelated S:\\www project is not globally blocked.
    """

    value = str(path or "").strip()

    if not re.match(r"^[A-Za-z]:[\\/]", value):
        return False

    tail = value[3:].replace("/", "\\").strip("\\")
    if not tail:
        return False

    compact_tail = re.sub(r"[^a-z0-9]", "", tail.lower())

    for host in _active_external_hosts():
        compact_host = re.sub(r"[^a-z0-9]", "", host.lower())
        if compact_host and compact_tail.startswith(compact_host):
            return True

    return False


def _normalize_tool_path(
    path: str,
) -> str:
    """Normalize model-produced filesystem paths before tool execution.

    Some hosted models occasionally emit visual separators such as ``::``
    between path components (for example ``D:\\Repo :: src\\app.py``).
    Those are not valid Windows paths. For drive-qualified Windows paths we
    normalize that separator back to a single backslash.
    """

    value = str(
        path
        or ""
    ).strip()

    if not value:
        return value

    # Only reinterpret ``::`` when this clearly looks like a Windows drive path.
    if re.match(
        r"^[A-Za-z]:[\\/]",
        value,
    ):
        value = re.sub(
            r"\s*::\s*",
            r"\\",
            value,
        )
        value = ntpath.normpath(
            value
        )

    return value


def _is_protected_internal_path(
    path: str,
) -> bool:
    value = _normalize_tool_path(
        path
    )

    if not value:
        return False

    normalized = value.replace(
        "/",
        "\\",
    ).lower()

    parts = [
        part
        for part in normalized.split("\\")
        if part
    ]

    if any(
        part in PROTECTED_INTERNAL_DIR_NAMES
        for part in parts
    ):
        return True

    return any(
        part in PROTECTED_INTERNAL_FILE_NAMES
        for part in parts
    )


def _guard_project_path(
    path: str,
    operation: str,
):
    # For an active project task, relative real-workspace paths are always
    # interpreted beneath the resolved project root.  This is a hard runtime
    # safeguard against continuation turns drifting to the accelerator CWD.
    bound_path = _bind_path_to_active_project_root(path)
    normalized = _normalize_tool_path(
        bound_path
    )

    if not normalized:
        return None, {
            "success": False,
            "error": f"{operation} path is empty.",
        }

    raw_value = str(path or "").strip()

    if re.match(r"(?is)^https?://", raw_value):
        return None, {
            "success": False,
            "url_path_confusion": True,
            "error": (
                "HTTP(S) URLs are external targets, not filesystem paths. "
                "Use an execute/browser/HTTP capability for the URL."
            ),
            "path": raw_value,
        }

    if _looks_like_url_derived_fake_windows_path(normalized):
        return None, {
            "success": False,
            "url_path_confusion": True,
            "error": (
                "This Windows-looking path matches an external hostname from "
                "the current request and appears to be a URL-to-path conversion. "
                "External targets must not be inspected with workspace tools."
            ),
            "path": normalized,
        }

    normalized_lower = normalized.replace("/", "\\").lower()

    if (
        "\\conversation_history\\" in normalized_lower
        or normalized_lower.startswith("c:\\conversation_history")
        or normalized_lower.startswith("conversation_history")
    ):
        return None, {
            "success": False,
            "error": (
                "Conversation-history filesystem paths are not project state "
                "and cannot be inspected. Use durable task/checkpoint state."
            ),
            "path": normalized,
        }

    if _is_protected_internal_path(
        normalized
    ):
        return None, {
            "success": False,
            "error": (
                "Internal accelerator state under .qe_agent is protected and "
                "must not be inspected or modified as project content."
            ),
            "path": normalized,
        }

    return normalized, None


def _terminal_looks_like_file_mutation(
    command: str,
) -> bool:
    value = str(
        command
        or ""
    )

    return any(
        pattern.search(value)
        for pattern in _TERMINAL_FILE_WRITE_PATTERNS
    )


def _terminal_looks_like_filesystem_inspection(
    command: str,
) -> bool:
    value = str(
        command
        or ""
    )

    return any(
        pattern.search(value)
        for pattern in _TERMINAL_INSPECTION_PATTERNS
    )


def _should_expose_mcp_tools(
    user_prompt: str,
) -> bool:
    """Expose MCP only for explicit positive MCP intent in the CURRENT turn.

    Negative instructions such as "do not use MCP", "without MCP", or
    "no MCP" always win. This prevents durable/original task wording from
    widening the live tool surface when the current user explicitly disables
    MCP for a continuation.
    """

    value = str(
        user_prompt
        or ""
    ).lower()

    negative_patterns = (
        r"\bdo\s+not\s+use\s+mcp\b",
        r"\bdon't\s+use\s+mcp\b",
        r"\bwithout\s+mcp\b",
        r"\bno\s+mcp\b",
        r"\bdisable\s+mcp\b",
        r"\bmcp\s+off\b",
    )

    if any(
        re.search(pattern, value)
        for pattern in negative_patterns
    ):
        return False

    positive_patterns = (
        r"\bplaywright\s+mcp\b",
        r"\bmcp\s+server\b",
        r"\bmcp\s+tool\b",
        r"\busing\s+mcp\b",
        r"\buse\s+mcp\b",
        r"\bvia\s+mcp\b",
        r"\bthrough\s+mcp\b",
        r"\bmcp-backed\b",
    )

    if any(
        re.search(pattern, value)
        for pattern in positive_patterns
    ):
        return True

    # A Playwright build/automation request against a live HTTP(S) target
    # materially benefits from browser-grounded investigation. Expose the MCP
    # surface automatically when available so the execute investigator can
    # discover/use the configured Playwright server. Explicit negative MCP
    # instructions above still win.
    playwright_external_build = (
        "playwright" in value
        and bool(
            re.search(
                r"https?://",
                value,
                flags=re.I,
            )
        )
        and any(
            token in value
            for token in (
                "framework",
                "automation",
                "generate",
                "create",
                "build",
                "test",
            )
        )
    )

    return playwright_external_build




# =========================================================
# REQUEST-AWARE CAPABILITY SURFACE
# =========================================================

REQUEST_MODE_CHAT = "chat"
REQUEST_MODE_SNIPPET = "snippet"
REQUEST_MODE_DOCUMENT_ONLY = "document_only"
REQUEST_MODE_PROJECT = "project"

_NO_REAL_TOOL_REQUEST_MODES = {
    REQUEST_MODE_CHAT,
    REQUEST_MODE_SNIPPET,
    REQUEST_MODE_DOCUMENT_ONLY,
}

_CODE_FENCE_RE = re.compile(r"```[A-Za-z0-9_+.#-]*\s*[\s\S]*?```", re.M)


def _looks_like_pasted_code(text):
    """Return True for clearly self-contained code supplied in the request.

    This is intentionally conservative. Ambiguous requests fall back to the
    existing project-capable surface rather than accidentally hiding tools.
    """

    value = str(text or "")
    if _CODE_FENCE_RE.search(value):
        return True

    lines = [line.rstrip() for line in value.splitlines() if line.strip()]
    if len(lines) < 3:
        return False

    code_signals = 0
    signal_patterns = (
        r"^\s*(?:def|class|function|const|let|var|interface|type|enum|public|private|protected|import|from|package)\b",
        r"^\s*(?:if|for|while|try|catch|except|return|throw|switch)\b",
        r"[{};]\s*$",
        r"=>",
        r"\b(?:console\.log|print\s*\(|System\.out\.print|logger\.)",
    )

    for line in lines[:80]:
        if any(re.search(pattern, line) for pattern in signal_patterns):
            code_signals += 1
            if code_signals >= 2:
                return True

    return False


def _has_explicit_project_context(user_prompt, current_project_path=""):
    """Detect explicit real-project intent/context in the current request."""

    if str(current_project_path or "").strip():
        return True

    value = str(user_prompt or "").lower()

    project_terms = (
        "repository",
        "repo",
        "codebase",
        "workspace",
        "project",
        "folder",
        "directory",
        "existing file",
        "source file",
        "in this file",
        "in the file",
        "in my code",
        "in our code",
        "in the codebase",
    )

    if any(term in value for term in project_terms):
        return True

    # Creation/implementation requests commonly need a real workspace even when
    # the user has not repeated a path in the same sentence.
    action_patterns = (
        r"\b(?:build|create|generate|implement|scaffold|migrate)\b.*\b(?:app|application|website|framework|project|service|api|test suite|dashboard)\b",
        r"\b(?:modify|edit|refactor|update|change)\b.*\b(?:file|project|repo|codebase|workspace)\b",
        r"\b(?:run|execute)\b.*\b(?:tests?|build|project|script|command)\b",
    )

    return any(re.search(pattern, value, flags=re.I) for pattern in action_patterns)


def _request_mode(
    user_prompt,
    documents=None,
    current_project_path="",
    target_urls=None,
):
    """Choose the minimum real-host capability surface for this turn.

    Design principle:
    - Confidently self-contained chat/snippet/document questions get NO real
      workspace/terminal/MCP tools.
    - Any ambiguous or project-like request falls back to PROJECT mode, which
      preserves the existing behavior and therefore fails safe.
    - External URLs are not reduced to no-tool mode because live inspection may
      legitimately require execute/MCP capabilities.

    This is deterministic routing, not a second LLM/classifier call.
    """

    value = str(user_prompt or "").strip()
    lowered = value.lower()
    docs = list(documents or [])
    urls = list(target_urls or [])

    if _has_explicit_project_context(value, current_project_path):
        return REQUEST_MODE_PROJECT

    if urls:
        return REQUEST_MODE_PROJECT

    pasted_code = _looks_like_pasted_code(value)
    snippet_intent = bool(
        re.search(
            r"(?i)\b(?:fix|debug|correct|repair|explain|review|find|identify|spot)\b[^\n]{0,80}\b(?:bug|buggy|error|issue|code|snippet|function|method|class)\b",
            value,
        )
        or re.search(
            r"(?i)\b(?:what(?:'s| is) wrong with|why (?:does|is) this)\b",
            value,
        )
    )

    if pasted_code and snippet_intent:
        return REQUEST_MODE_SNIPPET

    if docs:
        # Uploaded documents are already converted to RAG/reference context
        # before the model is invoked. Keep host tools hidden for document-only
        # reasoning, but fall back to PROJECT for any implementation intent.
        project_action = bool(
            re.search(
                r"(?i)\b(?:build|create|generate|implement|modify|edit|write|run|execute|install|migrate|scaffold)\b",
                value,
            )
        )
        if not project_action:
            return REQUEST_MODE_DOCUMENT_ONLY

    # Obvious informational/conversational questions do not need host access.
    chat_question = bool(
        re.match(
            r"(?is)^\s*(?:what|why|how|when|where|who|which|can you explain|explain|tell me|compare|difference between|define)\b",
            value,
        )
    )
    no_host_action = not bool(
        re.search(
            r"(?i)\b(?:build|create|generate|implement|modify|edit|write|run|execute|install|migrate|scaffold|inspect|search|find in|open the|read the)\b",
            value,
        )
    )

    if chat_question and no_host_action:
        return REQUEST_MODE_CHAT

    # Fail-safe default: preserve current project-capable behavior.
    return REQUEST_MODE_PROJECT



def _substantial_requirement_audit_needed(
    user_prompt,
    request_mode=REQUEST_MODE_PROJECT,
):
    """Deterministically identify substantial implementation specifications.

    This adds no planner/classifier LLM call. It does not try to understand
    requirement semantics; it only decides when the existing parent/write
    worker must use the structured requirement-completion contract before host
    validation.
    """

    if str(request_mode or "") != REQUEST_MODE_PROJECT:
        return False

    value = str(user_prompt or "").strip()
    if not value:
        return False

    lowered = value.lower()

    implementation_intent = bool(
        re.search(
            r"(?i)\b(?:build|create|generate|implement|scaffold|migrate|"
            r"develop|add|modify|update)\b",
            value,
        )
    )

    if not implementation_intent:
        return False

    lines = [
        line.strip()
        for line in value.splitlines()
        if line.strip()
    ]

    explicit_items = sum(
        1
        for line in lines
        if re.match(
            r"^(?:\d+[.)]|[-*+]\s+|[A-Za-z][.)]\s+)",
            line,
        )
    )

    strong_requirement_language = any(
        token in lowered
        for token in (
            "requirements:",
            "requirements",
            "must ",
            "must:",
            "at minimum",
            "acceptance criteria",
            "validation requirements",
            "final response must",
        )
    )

    return bool(
        explicit_items >= 4
        or len(value) >= 1400
        or (strong_requirement_language and len(lines) >= 8)
    )


def _requirement_completion_contract():
    """Runtime prompt contract for substantial project implementation."""

    return """
RUNTIME REQUIREMENT COMPLETION AUDIT (required before first host validation):
- This is a substantial implementation specification.
- The coherent write worker must compare its completed files against EVERY
  explicit requirement in its delegated objective before returning.
- Its final worker response must contain exactly these audit fields:
  REQUIREMENTS_AUDIT: PASS|FAIL
  REQUIREMENTS_CHECKED: <integer>
  MISSING_REQUIREMENTS: None|<concise missing items>
- PASS means no explicit requested endpoint/behavior/file/test scenario or
  explicit prohibition is knowingly missing.
- If the audit is FAIL, finish the missing implementation in the SAME coherent
  write phase when ownership permits. Do not launch validation merely to
  discover omissions already visible from the specification.
- The parent must not launch the first execute/validator phase until the write
  worker reports REQUIREMENTS_AUDIT: PASS, unless the worker reports a concrete
  capability/ownership blocker.
- Do not create a separate read_only/reviewer agent just for this audit.
- This audit is not a claim that runtime behavior is correct. Host validation
  is still required after the requirement audit passes.
""".strip()


def _request_mode_uses_real_tools(request_mode):
    return str(request_mode or REQUEST_MODE_PROJECT) not in _NO_REAL_TOOL_REQUEST_MODES


def _request_mode_prompt(request_mode):
    """Hard behavioral addendum matching the Python-enforced tool surface."""

    mode = str(request_mode or REQUEST_MODE_PROJECT)

    if mode == REQUEST_MODE_SNIPPET:
        return """
CURRENT REQUEST MODE: SNIPPET_ONLY
- The user supplied the code needed to answer this request directly.
- Do NOT inspect or search the real repository/workspace.
- Do NOT delegate to task() merely to analyze the snippet.
- Do NOT run host commands unless the user explicitly asked to execute code.
- Diagnose the supplied code directly and return the smallest correct fix.
""".strip()

    if mode == REQUEST_MODE_CHAT:
        return """
CURRENT REQUEST MODE: CHAT_ONLY
- Answer from the supplied conversation/model context.
- Do NOT inspect/search the real repository or run host commands.
- Do NOT delegate a subagent merely to answer an informational question.
""".strip()

    if mode == REQUEST_MODE_DOCUMENT_ONLY:
        return """
CURRENT REQUEST MODE: DOCUMENT_ONLY
- The relevant uploaded document/RAG context is already supplied below.
- Do NOT search the real repository/workspace for those uploads.
- Do NOT run host commands or delegate project workers unless the user changes
  the request into an implementation/project task.
""".strip()

    return """
CURRENT REQUEST MODE: PROJECT_CAPABLE
- Real workspace/terminal capabilities are available under the existing safety,
  ownership, validation, and HITL policies.
- Still use the minimum capability necessary; tool availability is not a reason
  to inspect broadly.
""".strip()


# =========================================================
# MODEL-FACING RESULT BOUNDS
# =========================================================

def _clip_text_for_model(
    value,
    limit=MAX_MODEL_TOOL_RESULT_CHARS,
):
    rendered = str(value or "")
    if len(rendered) <= limit:
        return rendered
    return (
        rendered[:limit]
        + "\n...[model-facing tool output truncated; use a narrower read/search]"
    )


def _bound_command_result(result):
    """Keep verbose command output bounded and preserve timeout evidence.

    Process-tree termination is owned by the terminal tool. This wrapper never
    converts a timeout into success; callers can reliably stop the task instead
    of entering a diagnostic loop.
    """

    if not isinstance(result, dict):
        return result

    bounded = dict(result)

    if bounded.get("timed_out") is True:
        bounded["success"] = False
        bounded.setdefault(
            "error",
            "Command timed out. Stop this task run; do not keep probing or retrying unchanged execution.",
        )

    for key in (
        "stdout",
        "stderr",
        "output",
        "content",
        "error",
    ):
        if key in bounded and bounded[key] is not None:
            bounded[key] = _clip_text_for_model(
                bounded[key],
                MAX_MODEL_TOOL_RESULT_CHARS,
            )

    return bounded


def _result_is_missing_file(result):
    if not isinstance(result, dict):
        return True

    if result.get("success") is False or result.get("error"):
        return True

    return False


def _safe_relative_project_path(path):
    """Normalize one plan-relative path and reject traversal/absolute paths."""

    value = str(path or "").strip().replace("\\", "/")
    value = re.sub(r"/+", "/", value).lstrip("./")

    if not value:
        raise ValueError("Planned file path is empty.")

    if re.match(r"^[A-Za-z]:", value) or value.startswith("/"):
        raise ValueError(
            f"Planned file path must be relative to project_root: {value}"
        )

    parts = [part for part in value.split("/") if part not in ("", ".")]

    if any(part == ".." for part in parts):
        raise ValueError(
            f"Planned file path escapes project_root: {value}"
        )

    return "/".join(parts)


def _join_project_root(project_root, relative_path):
    relative = _safe_relative_project_path(relative_path)

    if re.match(r"^[A-Za-z]:[\\/]", str(project_root or "")):
        return ntpath.normpath(
            ntpath.join(
                str(project_root),
                *relative.split("/"),
            )
        )

    return str(
        Path(str(project_root))
        / Path(relative)
    )


def _workspace_file_exists(path):
    probe = execute_tool(
        "read_file",
        {
            "path": path,
            "max_chars": 1,
        },
    )
    return not _result_is_missing_file(probe)


def _provider_error_kind(error):
    value = str(error or "").lower()

    if (
        "resource_exhausted" in value
        or "quota" in value
        or "rate_limit" in value
        or "rate limit" in value
        or "429" in value
    ):
        return "quota_or_rate_limit"

    if (
        "request too large" in value
        or "input tokens" in value
        or "context length" in value
        or "context window" in value
        or "413" in value
    ):
        return "context_or_request_limit"

    if "timeout" in value or "timed out" in value:
        return "timeout"

    if (
        "invalid json" in value
        or "unexpected end of json" in value
        or "tool_calls" in value
        or "no tool call found for function call output" in value
        or "function call output with call_id" in value
        or "tool_call_id" in value
    ):
        return "malformed_tool_history"

    return "provider_or_generation_error"


# =========================================================
# HARD SUBAGENT WRITE OWNERSHIP
# =========================================================

def _canonical_owned_path(
    path: str,
) -> str:
    """Normalize one ownership path for exact/ancestor comparisons."""

    value = _normalize_tool_path(
        path
    )

    if re.match(
        r"^[A-Za-z]:[\\/]",
        value,
    ):
        return ntpath.normcase(
            ntpath.normpath(
                value
            )
        ).rstrip("\\/")

    return os.path.normcase(
        os.path.abspath(
            value
        )
    ).rstrip("\\/")


def _prune_expired_write_scopes_locked():
    now = time.monotonic()

    expired = [
        token
        for token, scope in _WRITE_SCOPE_REGISTRY.items()
        if float(scope.get("expires_at", 0.0) or 0.0) <= now
    ]

    for token in expired:
        _WRITE_SCOPE_REGISTRY.pop(
            token,
            None,
        )


def native_register_subagent_write_scope(
    owned_files=None,
    owned_directories=None,
    label="write-subagent",
):
    """Mint a short-lived write capability token for one delegated worker.

    This tool is parent-only. Every subagent tool surface intentionally
    excludes it, so workers cannot mint or widen their own authority.
    """

    normalized_files = sorted(
        {
            _canonical_owned_path(item)
            for item in list(owned_files or [])
            if str(item or "").strip()
        }
    )

    normalized_directories = sorted(
        {
            _canonical_owned_path(item)
            for item in list(owned_directories or [])
            if str(item or "").strip()
        }
    )

    normalized_label = str(
        label
        or "write-subagent"
    )[:200]
    is_repair_scope = bool(
        re.search(r"(?i)\brepair\b", normalized_label)
    )

    if is_repair_scope and normalized_directories:
        return {
            "success": False,
            "repair_scope_violation": True,
            "error": (
                "Repair workers must use exact owned_files, not directory-wide "
                "ownership. Register only files implicated by concrete failure "
                "evidence and their direct dependencies."
            ),
            "label": normalized_label,
        }

    if is_repair_scope and len(normalized_files) > MAX_REPAIR_OWNED_FILES:
        return {
            "success": False,
            "repair_scope_violation": True,
            "error": (
                f"Repair scope exceeds MAX_REPAIR_OWNED_FILES="
                f"{MAX_REPAIR_OWNED_FILES}. Split the repair into smaller, "
                "evidence-backed passes."
            ),
            "label": normalized_label,
            "owned_file_count": len(normalized_files),
        }

    if not normalized_files and not normalized_directories:
        return {
            "success": False,
            "error": (
                "At least one owned_file or owned_directory is required."
            ),
        }

    repair_budget_error = _consume_task_repair_budget(
        normalized_files,
        normalized_directories,
        normalized_label,
    )
    if repair_budget_error:
        return repair_budget_error

    for item in [
        *normalized_files,
        *normalized_directories,
    ]:
        _path, blocked = _guard_project_path(
            item,
            "register_subagent_write_scope",
        )
        if blocked:
            return blocked

    token = secrets.token_urlsafe(
        24
    )

    expires_at = time.monotonic() + WRITE_SCOPE_TTL_SECONDS

    with _WRITE_SCOPE_REGISTRY_GUARD:
        _prune_expired_write_scopes_locked()

        _WRITE_SCOPE_REGISTRY[token] = {
            "owned_files": frozenset(
                normalized_files
            ),
            "owned_directories": frozenset(
                normalized_directories
            ),
            "label": normalized_label,
            "expires_at": expires_at,
        }

    _print_tool(
        "register_subagent_write_scope",
        (
            f"files={len(normalized_files)} "
            f"dirs={len(normalized_directories)} "
            f"label={str(label or '')[:80]}"
        ),
    )

    return {
        "success": True,
        "ownership_token": token,
        "owned_files": normalized_files,
        "owned_directories": normalized_directories,
        "expires_in_seconds": WRITE_SCOPE_TTL_SECONDS,
        "label": normalized_label,
    }


def _write_scope_for_token(
    ownership_token,
):
    token = str(
        ownership_token
        or ""
    ).strip()

    if not token:
        return None

    with _WRITE_SCOPE_REGISTRY_GUARD:
        _prune_expired_write_scopes_locked()
        scope = _WRITE_SCOPE_REGISTRY.get(
            token
        )

        if not scope:
            return None

        return {
            "owned_files": frozenset(
                scope.get(
                    "owned_files",
                    (),
                )
            ),
            "owned_directories": frozenset(
                scope.get(
                    "owned_directories",
                    (),
                )
            ),
            "label": str(
                scope.get(
                    "label",
                    "",
                )
                or ""
            ),
        }


def _path_is_within_directory(
    target: str,
    directory: str,
) -> bool:
    target_value = _canonical_owned_path(
        target
    )
    directory_value = _canonical_owned_path(
        directory
    )

    if target_value == directory_value:
        return True

    separator = (
        "\\"
        if re.match(
            r"^[A-Za-z]:[\\/]",
            directory_value,
        )
        else os.sep
    )

    return target_value.startswith(
        directory_value.rstrip("\\/")
        + separator
    )


def _ownership_allows_file(
    scope,
    path,
) -> bool:
    target = _canonical_owned_path(
        path
    )

    if target in scope.get(
        "owned_files",
        frozenset(),
    ):
        return True

    return any(
        _path_is_within_directory(
            target,
            directory,
        )
        for directory in scope.get(
            "owned_directories",
            frozenset(),
        )
    )


def _ownership_allows_directory(
    scope,
    path,
) -> bool:
    target = _canonical_owned_path(
        path
    )

    # Explicit directory ownership grants this directory and descendants.
    if any(
        _path_is_within_directory(
            target,
            directory,
        )
        for directory in scope.get(
            "owned_directories",
            frozenset(),
        )
    ):
        return True

    # For exact-file ownership, allow creating only ancestor directories needed
    # to materialize those owned files.
    for owned_file in scope.get(
        "owned_files",
        frozenset(),
    ):
        parent = ntpath.dirname(
            owned_file
        ) if re.match(
            r"^[A-Za-z]:[\\/]",
            owned_file,
        ) else os.path.dirname(
            owned_file
        )

        if target == _canonical_owned_path(
            parent
        ):
            return True

        if _path_is_within_directory(
            parent,
            target,
        ):
            return True

    return False


def _require_write_ownership(
    ownership_token,
    path,
    operation,
    directory=False,
):
    """Return None when the trusted token owns the target, else an error."""

    scope = _write_scope_for_token(
        ownership_token
    )

    if scope is None:
        return {
            "success": False,
            "ownership_violation": True,
            "error": (
                "A valid parent-issued ownership_token is required for "
                f"subagent {operation}."
            ),
            "path": _normalize_tool_path(
                path
            ),
        }

    allowed = (
        _ownership_allows_directory(
            scope,
            path,
        )
        if directory
        else _ownership_allows_file(
            scope,
            path,
        )
    )

    if allowed:
        return None

    return {
        "success": False,
        "ownership_violation": True,
        "error": (
            "The delegated write scope does not own this target. "
            "The mutation was blocked before filesystem access."
        ),
        "path": _normalize_tool_path(
            path
        ),
        "scope_label": scope.get(
            "label",
            "",
        ),
        "owned_files": sorted(
            scope.get(
                "owned_files",
                (),
            )
        ),
        "owned_directories": sorted(
            scope.get(
                "owned_directories",
                (),
            )
        ),
    }


# =========================================================
# LOW-LEVEL FILE VERSION / COMMIT LOCKS
# =========================================================

def _canonical_lock_path(
    path: str,
) -> str:
    """Return one stable key for per-file locking."""

    value = _normalize_tool_path(
        path
    )

    if re.match(
        r"^[A-Za-z]:[\\/]",
        value,
    ):
        return ntpath.normcase(
            ntpath.normpath(
                value
            )
        )

    try:
        return os.path.normcase(
            os.path.abspath(
                value
            )
        )
    except Exception:
        return os.path.normcase(
            value
        )


def _file_commit_lock(
    path: str,
) -> threading.RLock:
    """Return the process-wide re-entrant commit lock for one real file."""

    key = _canonical_lock_path(
        path
    )

    with _FILE_LOCK_REGISTRY_GUARD:
        lock = _FILE_LOCK_REGISTRY.get(
            key
        )

        if lock is None:
            lock = threading.RLock()
            _FILE_LOCK_REGISTRY[key] = lock

        return lock


def _file_sha256(
    path: str,
) -> Optional[str]:
    """Hash the current physical file, or return None when it does not exist."""

    value = _normalize_tool_path(
        path
    )

    try:
        if not os.path.isfile(
            value
        ):
            return None

        digest = hashlib.sha256()

        with open(
            value,
            "rb",
        ) as handle:
            while True:
                block = handle.read(
                    1024 * 1024
                )

                if not block:
                    break

                digest.update(
                    block
                )

        return digest.hexdigest()

    except FileNotFoundError:
        return None


def _normalize_expected_sha256(
    expected_sha256,
) -> Optional[str]:
    value = str(
        expected_sha256
        or ""
    ).strip().lower()

    if not value:
        return None

    if not re.fullmatch(
        r"[0-9a-f]{64}",
        value,
    ):
        return ""

    return value


def _check_expected_version_locked(
    path: str,
    expected_sha256=None,
    require_for_existing=True,
):
    """Verify optimistic concurrency while the caller holds the file lock.

    Returns:
        (current_sha256, conflict_result_or_none)
    """

    current_sha256 = _file_sha256(
        path
    )

    expected = _normalize_expected_sha256(
        expected_sha256
    )

    if expected == "":
        return current_sha256, {
            "success": False,
            "write_conflict": True,
            "error": (
                "expected_sha256 must be a 64-character hexadecimal SHA-256 "
                "value."
            ),
            "path": path,
            "current_sha256": current_sha256,
        }

    if current_sha256 is None:
        # A caller that expected an existing file is stale if the file vanished.
        if expected is not None:
            return current_sha256, {
                "success": False,
                "write_conflict": True,
                "error": (
                    "The target file no longer exists. Refusing a stale write."
                ),
                "path": path,
                "expected_sha256": expected,
                "current_sha256": None,
            }

        return current_sha256, None

    if expected is None and require_for_existing:
        return current_sha256, {
            "success": False,
            "write_conflict": True,
            "error": (
                "Existing-file mutation requires expected_sha256. Read the "
                "latest file first, then retry using the sha256 returned by "
                "workspace_read_file."
            ),
            "path": path,
            "current_sha256": current_sha256,
        }

    if (
        expected is not None
        and current_sha256 != expected
    ):
        return current_sha256, {
            "success": False,
            "write_conflict": True,
            "error": (
                "The file changed after it was read. Refusing to overwrite "
                "newer content. Re-read the file and retry against the latest "
                "sha256."
            ),
            "path": path,
            "expected_sha256": expected,
            "current_sha256": current_sha256,
        }

    return current_sha256, None


def _with_result_sha256(
    result,
    path,
):
    """Attach the committed file version to a successful mutation result."""

    if not isinstance(
        result,
        dict,
    ):
        result = {
            "success": True,
            "result": result,
        }
    else:
        result = dict(
            result
        )

    if result.get(
        "success",
        not bool(result.get("error")),
    ):
        result["sha256"] = _file_sha256(
            path
        )

    return result


# =========================================================
# NORMAL TOOL WRAPPERS
# =========================================================

def _print_tool(
    name: str,
    subject: str = "",
):
    suffix = (
        f" | {subject[:180]}"
        if subject
        else ""
    )

    print(
        f"Agent tool: {name}{suffix}"
    )


def native_repository_tree(
    max_depth=3,
    path=".",
):
    path, blocked = _guard_project_path(
        path,
        "repository_tree",
    )
    if blocked:
        return blocked

    _print_tool(
        "repository_tree",
        path,
    )
    result = execute_tool(
        "repository_tree",
        {
            "max_depth": max_depth,
            "path": path,
        },
    )

    if isinstance(result, dict) and "tree" in result:
        result = dict(result)
        result["tree"] = _clip_text_for_model(
            result.get("tree", ""),
            MAX_MODEL_TOOL_RESULT_CHARS,
        )

    return result


def native_list_directory(
    path=".",
):
    path, blocked = _guard_project_path(
        path,
        "list_directory",
    )
    if blocked:
        return blocked

    _print_tool(
        "list_directory",
        path,
    )
    result = execute_tool(
        "list_directory",
        {
            "path": path,
        },
    )

    if isinstance(result, dict):
        result = dict(result)
        items = list(result.get("items", []) or [])
        if len(items) > 100:
            result["items"] = items[:100]
            result["truncated"] = True
            result["total_items"] = len(items)

    return result


_VALIDATION_STATE = {
    "mutation_generation": 0,
    "validation_sequence": 0,
    "successful": {},
    "failures": {},
}

# Bounded stage-scoped repair budgets. A single API failure must not consume the
# entire repair capacity before UI validation begins, but the task still has a
# hard total cap so autonomous repair cannot become open-ended.
MAX_STAGE_REPAIR_CYCLES = max(
    0,
    int(os.getenv("QE_AGENT_MAX_STAGE_REPAIR_CYCLES", "2")),
)
MAX_TOTAL_TASK_REPAIR_CYCLES = max(
    MAX_STAGE_REPAIR_CYCLES,
    int(os.getenv("QE_AGENT_MAX_TOTAL_TASK_REPAIR_CYCLES", "6")),
)
# Backward-compatible name used in UI/log messages.
MAX_TASK_REPAIR_CYCLES = MAX_TOTAL_TASK_REPAIR_CYCLES
_TASK_REPAIR_STATE_LOCK = threading.Lock()
_TASK_REPAIR_STATE: dict[str, dict[str, Any]] = {}

def _validation_stage(command):
    value = str(command or "").lower()
    if any(token in value for token in ("typecheck", "tsc ", "tsc --", " lint", " build", " compile")):
        return "static"
    if any(token in value for token in ("tests/api", "test:api", " api ", "\\api\\")):
        return "api"
    if any(token in value for token in ("tests/ui", "test:ui", " ui ", "\\ui\\")):
        return "ui"
    if any(token in value for token in ("tests/e2e", "test:e2e", "cross-layer", "cross_layer", " e2e ", "\\e2e\\")):
        return "e2e"
    if _looks_like_test_execution(value):
        return "tests"
    return "general"


def _canonical_project_key(path):
    value = str(path or "").strip()
    if not value:
        return ""
    return _canonical_owned_path(value)


def _begin_task_repair_budget(project_root):
    """Start one autonomous task budget. HITL resumes do not call this."""

    key = _canonical_project_key(project_root)
    if not key:
        return

    with _TASK_REPAIR_STATE_LOCK:
        _TASK_REPAIR_STATE[key] = {
            "repair_cycles": 0,
            "repair_cycles_by_stage": {},
            "awaiting_repair": False,
            "awaiting_stage": "general",
        }

    _reset_local_diagnostic_budget(project_root)


def _matching_repair_project(paths):
    targets = [
        _canonical_owned_path(item)
        for item in list(paths or [])
        if str(item or "").strip()
    ]

    with _TASK_REPAIR_STATE_LOCK:
        candidates = []
        for root in _TASK_REPAIR_STATE:
            if targets and all(
                target == root or _path_is_within_directory(target, root)
                for target in targets
            ):
                candidates.append(root)

    if not candidates:
        return ""

    # Prefer the most-specific active task root.
    return max(candidates, key=len)


def _mark_task_validation_result(cwd, success, command=""):
    key = _canonical_project_key(cwd)
    if not key:
        return

    stage = _validation_stage(command)

    with _TASK_REPAIR_STATE_LOCK:
        state = _TASK_REPAIR_STATE.get(key)
        if state is None:
            state = {
                "repair_cycles": 0,
                "repair_cycles_by_stage": {},
                "awaiting_repair": False,
                "awaiting_stage": "general",
            }
            _TASK_REPAIR_STATE[key] = state

        if success:
            state["awaiting_repair"] = False
            state["awaiting_stage"] = "general"
        else:
            state["awaiting_repair"] = True
            state["awaiting_stage"] = stage


def _consume_task_repair_budget(owned_files, owned_directories, label):
    """Consume one bounded repair cycle for the stage that just failed."""

    paths = [*list(owned_files or []), *list(owned_directories or [])]
    key = _matching_repair_project(paths)

    if not key:
        return None

    with _TASK_REPAIR_STATE_LOCK:
        state = _TASK_REPAIR_STATE.get(key)
        if not state or not bool(state.get("awaiting_repair")):
            return None

        stage = str(state.get("awaiting_stage", "general") or "general")
        total_used = int(state.get("repair_cycles", 0))
        per_stage = dict(state.get("repair_cycles_by_stage", {}) or {})
        stage_used = int(per_stage.get(stage, 0))

        if list(owned_directories or []):
            return {
                "success": False,
                "repair_scope_violation": True,
                "error": (
                    "Post-validation repair must use exact owned_files. "
                    "Directory-wide repair ownership is blocked regardless of label."
                ),
                "project_root": key,
                "repair_stage": stage,
                "label": str(label or "")[:200],
            }

        if len(list(owned_files or [])) > MAX_REPAIR_OWNED_FILES:
            return {
                "success": False,
                "repair_scope_violation": True,
                "error": (
                    f"Post-validation repair scope exceeds "
                    f"MAX_REPAIR_OWNED_FILES={MAX_REPAIR_OWNED_FILES}. "
                    "Use only files implicated by concrete failure evidence."
                ),
                "project_root": key,
                "repair_stage": stage,
                "label": str(label or "")[:200],
            }

        if stage_used >= MAX_STAGE_REPAIR_CYCLES:
            return {
                "success": False,
                "repair_limit_reached": True,
                "repair_stage": stage,
                "error": (
                    f"Stage repair limit reached for {stage}: {stage_used}/"
                    f"{MAX_STAGE_REPAIR_CYCLES}. Report the remaining {stage} "
                    "validation blocker instead of looping."
                ),
                "project_root": key,
                "repair_cycles_used": total_used,
                "repair_cycle_limit": MAX_TOTAL_TASK_REPAIR_CYCLES,
                "stage_repair_cycles_used": stage_used,
                "stage_repair_cycle_limit": MAX_STAGE_REPAIR_CYCLES,
            }

        if total_used >= MAX_TOTAL_TASK_REPAIR_CYCLES:
            return {
                "success": False,
                "repair_limit_reached": True,
                "repair_stage": stage,
                "error": (
                    f"Total task repair limit reached: {total_used}/"
                    f"{MAX_TOTAL_TASK_REPAIR_CYCLES}. Stop creating repair workers "
                    "and report the remaining blocker."
                ),
                "project_root": key,
                "repair_cycles_used": total_used,
                "repair_cycle_limit": MAX_TOTAL_TASK_REPAIR_CYCLES,
            }

        total_used += 1
        stage_used += 1
        per_stage[stage] = stage_used
        state["repair_cycles"] = total_used
        state["repair_cycles_by_stage"] = per_stage
        state["awaiting_repair"] = False
        state["awaiting_stage"] = "general"

        print(
            "Task repair cycle:",
            f"{total_used}/{MAX_TOTAL_TASK_REPAIR_CYCLES}",
            f"| stage={stage} {stage_used}/{MAX_STAGE_REPAIR_CYCLES}",
            "|", key,
        )

    return None



# Duplicate unchanged-validator guard; separate from the overall task repair budget.
MAX_VALIDATION_REPAIR_ATTEMPTS = max(
    1,
    int(os.getenv("QE_AGENT_MAX_UNCHANGED_VALIDATOR_RETRIES", "2")),
)

def _reset_validation_state():
    """Manual validator-cache reset. Task repair budgets are separate."""

    _VALIDATION_STATE["mutation_generation"] = 0
    _VALIDATION_STATE["validation_sequence"] = 0
    _VALIDATION_STATE["successful"] = {}
    _VALIDATION_STATE["failures"] = {}


def _mark_workspace_mutation():
    _VALIDATION_STATE["mutation_generation"] += 1


def _validator_key(command, cwd):
    return (
        str(cwd or "").replace("/", "\\").lower().strip()
        + "::"
        + re.sub(r"\s+", " ", str(command or "").strip())
    )


def _cached_validator_success(command, cwd):
    record = _VALIDATION_STATE["successful"].get(
        _validator_key(command, cwd)
    )
    return (
        record
        if record
        and record.get("generation")
        == _VALIDATION_STATE["mutation_generation"]
        else None
    )


def _looks_like_validation_command(command):
    value = str(command or "").lower()
    return any(
        token in value
        for token in (
            "typecheck",
            "tsc ",
            "tsc --",
            " build",
            "npm test",
            "npm run test",
            "npx playwright test",
            "pytest",
            "mvn test",
            "gradle test",
            " lint",
        )
    )


def _record_validator(command, cwd, result):
    key = _validator_key(command, cwd)
    generation = _VALIDATION_STATE["mutation_generation"]

    _VALIDATION_STATE["validation_sequence"] = int(
        _VALIDATION_STATE.get("validation_sequence", 0)
    ) + 1
    sequence = _VALIDATION_STATE["validation_sequence"]

    validator_success = bool(
        isinstance(result, dict) and result.get("success")
    )
    if _looks_like_validation_command(command):
        _mark_task_validation_result(cwd, validator_success, command)
        _mark_local_validation_failure(cwd, validator_success)

    if validator_success:
        _VALIDATION_STATE["successful"][key] = {
            "generation": generation,
            "sequence": sequence,
        }
        _VALIDATION_STATE["failures"].pop(
            key,
            None,
        )
    else:
        previous = _VALIDATION_STATE["failures"].get(
            key,
            {},
        )

        if previous.get("generation") != generation:
            count = 0
        else:
            count = int(previous.get("count", 0))

        _VALIDATION_STATE["failures"][key] = {
            "generation": generation,
            "count": count + 1,
            "sequence": sequence,
        }


def _annotate_validation_completion_gate(command, result):
    """Attach a deterministic stop signal after a successful validator.

    The model still decides whether the overall objective has unresolved work,
    but it must not launch a read-only/review worker merely to reconfirm a
    validator that already passed with no intervening mutation.
    """

    if not (
        _looks_like_validation_command(command)
        and isinstance(result, dict)
        and result.get("success") is True
    ):
        return result

    annotated = dict(result)
    annotated["validation_success_gate"] = True
    annotated["next_action_policy"] = (
        "This validator passed after the latest workspace mutation. If the "
        "current requested objective has no other unresolved requirement, "
        "finish now. Do not delegate read_only/execute work, inspect test "
        "caches/reports, or rerun/reconfirm already-read files merely to prove "
        "the same success again."
    )
    return annotated


def _validator_limit_reached(command, cwd):
    record = _VALIDATION_STATE["failures"].get(
        _validator_key(command, cwd),
        {},
    )

    if (
        record.get("generation")
        != _VALIDATION_STATE["mutation_generation"]
    ):
        return False

    return (
        int(record.get("count", 0))
        >= MAX_VALIDATION_REPAIR_ATTEMPTS
    )


def _failed_static_prerequisite(cwd):
    """Return failed typecheck/compile/build evidence for this mutation state."""

    cwd_key = str(cwd or "").replace("/", "\\").lower().strip()
    generation = _VALIDATION_STATE["mutation_generation"]

    for key, record in _VALIDATION_STATE["failures"].items():
        if record.get("generation") != generation:
            continue

        if not key.startswith(cwd_key + "::"):
            continue

        command = key.split("::", 1)[1].lower()

        if any(
            token in command
            for token in (
                "typecheck",
                "tsc ",
                "tsc --",
                " compile",
                " build",
            )
        ):
            return {
                "command": command,
                "count": int(record.get("count", 0)),
            }

    return None


def _looks_like_test_execution(command):
    value = str(command or "").lower()
    return any(
        token in value
        for token in (
            "npm test",
            "npm run test",
            "npx playwright test",
            "pytest",
            "mvn test",
            "gradle test",
        )
    )


def _looks_like_local_diagnostic_command(command):
    """Best-effort classifier for post-validation local diagnostic probes."""

    value = str(command or "").strip().lower()

    if not value:
        return False

    diagnostic_tokens = (
        "invoke-webrequest",
        "curl ",
        "curl.exe ",
        "get-nettcpconnection",
        "netstat ",
        "get-ciminstance win32_process",
        "start-process",
        "npm run dev",
        "npm run serve",
        "npm run preview",
        "vite",
    )

    return any(token in value for token in diagnostic_tokens)


_LOCAL_DIAGNOSTIC_STATE_LOCK = threading.Lock()
_LOCAL_DIAGNOSTIC_STATE: dict[str, dict[str, Any]] = {}


def _reset_local_diagnostic_budget(project_root):
    key = _canonical_project_key(project_root)
    if not key:
        return

    with _LOCAL_DIAGNOSTIC_STATE_LOCK:
        _LOCAL_DIAGNOSTIC_STATE[key] = {
            "commands_used": 0,
            "validation_failed": False,
        }


def _mark_local_validation_failure(cwd, success):
    key = _canonical_project_key(cwd)
    if not key:
        return

    with _LOCAL_DIAGNOSTIC_STATE_LOCK:
        state = _LOCAL_DIAGNOSTIC_STATE.setdefault(
            key,
            {
                "commands_used": 0,
                "validation_failed": False,
            },
        )

        if success:
            state["validation_failed"] = False
            state["commands_used"] = 0
        else:
            state["validation_failed"] = True
            state["commands_used"] = 0


def _consume_local_diagnostic_budget(command, cwd):
    if not _looks_like_local_diagnostic_command(command):
        return None

    key = _canonical_project_key(cwd)
    if not key:
        return None

    with _LOCAL_DIAGNOSTIC_STATE_LOCK:
        state = _LOCAL_DIAGNOSTIC_STATE.setdefault(
            key,
            {
                "commands_used": 0,
                "validation_failed": False,
            },
        )

        if not bool(state.get("validation_failed")):
            return None

        used = int(state.get("commands_used", 0))

        if used >= MAX_LOCAL_DIAGNOSTIC_COMMANDS:
            return {
                "success": False,
                "diagnostic_limit_reached": True,
                "error": (
                    "Local post-validation diagnostic command limit reached. "
                    "Inspect implicated configuration/source files and return "
                    "repair evidence to the parent instead of running more "
                    "server/probe commands."
                ),
                "project_root": key,
                "diagnostic_commands_used": used,
                "diagnostic_command_limit": MAX_LOCAL_DIAGNOSTIC_COMMANDS,
                "command": str(command or ""),
            }

        state["commands_used"] = used + 1

        print(
            "Local diagnostic command:",
            f"{state['commands_used']}/{MAX_LOCAL_DIAGNOSTIC_COMMANDS}",
            "|",
            key,
        )

    return None

def native_create_directory(
    path,
):
    path, blocked = _guard_project_path(
        path,
        "create_directory",
    )
    if blocked:
        return blocked

    _print_tool(
        "create_directory",
        path,
    )
    result = execute_tool(
        "create_directory",
        {
            "path": path,
        },
    )
    if isinstance(result, dict) and result.get("success"):
        _mark_workspace_mutation()
    return result
def native_read_file(
    path,
    offset_chars=0,
    max_chars=DEFAULT_READ_CHARS,
):
    """Return only a bounded excerpt to the parent model.

    The underlying safe filesystem tool may read a larger prefix internally so
    callers can request a later offset, but only the requested slice is placed
    into the LangGraph ToolMessage.
    """

    path, blocked = _guard_project_path(
        path,
        "read_file",
    )
    if blocked:
        return blocked

    offset_chars = max(
        0,
        int(offset_chars or 0),
    )
    max_chars = max(
        1,
        min(
            int(max_chars or DEFAULT_READ_CHARS),
            MAX_READ_SLICE_CHARS,
        ),
    )

    _print_tool(
        "read_file",
        f"{path} | offset={offset_chars} | chars={max_chars}",
    )

    internal_limit = min(
        MAX_READ_CHARS,
        offset_chars + max_chars + 1,
    )

    result = execute_tool(
        "read_file",
        {
            "path": path,
            "max_chars": internal_limit,
        },
    )

    if not isinstance(result, dict) or _result_is_missing_file(result):
        return result

    content = str(
        result.get("content", "")
        or ""
    )

    excerpt = content[
        offset_chars:
        offset_chars + max_chars
    ]

    bounded = dict(result)
    bounded["content"] = excerpt
    bounded["offset_chars"] = offset_chars
    bounded["returned_chars"] = len(excerpt)
    bounded["has_more"] = (
        len(content) > offset_chars + max_chars
        or (
            internal_limit >= MAX_READ_CHARS
            and len(content) >= internal_limit
        )
    )

    # Full physical-file hash is returned even when content is only a bounded
    # excerpt. Writable callers use this as their optimistic concurrency token.
    bounded["sha256"] = _file_sha256(
        path
    )

    return bounded


def native_write_file(
    path,
    content,
    overwrite=False,
    expected_sha256=None,
):
    path, blocked = _guard_project_path(
        path,
        "write_file",
    )
    if blocked:
        return blocked

    _print_tool(
        "write_file",
        path,
    )

    lock = _file_commit_lock(
        path
    )

    with lock:
        _current_sha256, conflict = _check_expected_version_locked(
            path=path,
            expected_sha256=expected_sha256,
            require_for_existing=True,
        )

        if conflict:
            return conflict

        result = execute_tool(
            "write_file",
            {
                "path": path,
                "content": content,
                "overwrite": overwrite,
            },
        )

        result = _with_result_sha256(
            result,
            path,
        )

        if isinstance(result, dict) and result.get("success"):
            _mark_workspace_mutation()

        return result


def native_write_file_chunk(
    path,
    content,
    append=False,
    expected_sha256=None,
):
    """Provider-safe bounded source-file writer with optimistic concurrency."""

    _print_tool(
        "write_file_chunk",
        path,
    )

    path, blocked = _guard_project_path(
        path,
        "write_file_chunk",
    )

    if blocked:
        return blocked

    content = str(
        content
        or ""
    )

    if not path:
        return {
            "success": False,
            "error": "write_file_chunk path is empty.",
        }

    if not content:
        return {
            "success": False,
            "error": "write_file_chunk content is empty.",
        }

    if len(content) > MAX_WRITE_CHARS:
        return {
            "success": False,
            "error": (
                f"One chunk may contain at most {MAX_WRITE_CHARS} characters."
            ),
        }

    lock = _file_commit_lock(
        path
    )

    with lock:
        _current_sha256, conflict = _check_expected_version_locked(
            path=path,
            expected_sha256=expected_sha256,
            require_for_existing=True,
        )

        if conflict:
            return conflict

        if not append:
            result = execute_tool(
                "write_file",
                {
                    "path": path,
                    "content": content,
                    "overwrite": True,
                },
            )

            result = _with_result_sha256(
                result,
                path,
            )

            if isinstance(result, dict) and result.get("success"):
                _mark_workspace_mutation()

            return result

        existing = execute_tool(
            "read_file",
            {
                "path": path,
                "max_chars": MAX_FILE_CHARS,
            },
        )

        if (
            not isinstance(
                existing,
                dict,
            )
            or existing.get(
                "error"
            )
            or existing.get(
                "success"
            ) is False
        ):
            return {
                "success": False,
                "error": (
                    "Cannot append because the existing target could not be read. "
                    "Start the file with append=false."
                ),
                "read_result": existing,
            }

        current = str(
            existing.get(
                "content",
                "",
            )
            or ""
        )

        if (
            len(current)
            + len(content)
            > MAX_FILE_CHARS
        ):
            return {
                "success": False,
                "error": (
                    f"Cumulative file size exceeds {MAX_FILE_CHARS} characters."
                ),
            }

        result = execute_tool(
            "write_file",
            {
                "path": path,
                "content": (
                    current
                    + content
                ),
                "overwrite": True,
            },
        )

        result = _with_result_sha256(
            result,
            path,
        )

        if isinstance(result, dict) and result.get("success"):
            _mark_workspace_mutation()

        return result


def native_replace_in_file(
    path,
    old_text,
    new_text,
    replace_all=False,
    expected_sha256=None,
):
    path, blocked = _guard_project_path(
        path,
        "replace_in_file",
    )
    if blocked:
        return blocked

    _print_tool(
        "replace_in_file",
        path,
    )

    lock = _file_commit_lock(
        path
    )

    with lock:
        _current_sha256, conflict = _check_expected_version_locked(
            path=path,
            expected_sha256=expected_sha256,
            require_for_existing=True,
        )

        if conflict:
            return conflict

        result = execute_tool(
            "replace_in_file",
            {
                "path": path,
                "old_text": old_text,
                "new_text": new_text,
                "replace_all": replace_all,
            },
        )

        result = _with_result_sha256(
            result,
            path,
        )

        if isinstance(result, dict) and result.get("success"):
            _mark_workspace_mutation()

        return result


def native_search_files(
    query,
    path=".",
):
    path, blocked = _guard_project_path(
        path,
        "search_files",
    )
    if blocked:
        return blocked

    _print_tool(
        "search_files",
        path,
    )
    result = execute_tool(
        "search_files",
        {
            "query": query,
            "path": path,
        },
    )

    if isinstance(result, dict):
        result = dict(result)
        matches = list(result.get("matches", []) or [])
        bounded_matches = []

        for item in matches[:50]:
            if isinstance(item, dict):
                item = dict(item)
                for key in ("content", "text", "snippet"):
                    if key in item and item[key] is not None:
                        item[key] = _clip_text_for_model(
                            item[key],
                            500,
                        )
            bounded_matches.append(item)

        result["matches"] = bounded_matches

        if len(matches) > len(bounded_matches):
            result["truncated"] = True
            result["total_matches"] = len(matches)

    return result


# =========================================================
# OWNERSHIP-ENFORCED WRITE-SUBAGENT WRAPPERS
# =========================================================

def owned_create_directory(
    path,
    ownership_token,
):
    violation = _require_write_ownership(
        ownership_token=ownership_token,
        path=path,
        operation="create_directory",
        directory=True,
    )

    if violation:
        return violation

    return native_create_directory(
        path
    )


def owned_write_file(
    path,
    content,
    overwrite=False,
    expected_sha256=None,
    ownership_token=None,
):
    violation = _require_write_ownership(
        ownership_token=ownership_token,
        path=path,
        operation="write_file",
    )

    if violation:
        return violation

    return native_write_file(
        path=path,
        content=content,
        overwrite=overwrite,
        expected_sha256=expected_sha256,
    )


def owned_write_file_chunk(
    path,
    content,
    append=False,
    expected_sha256=None,
    ownership_token=None,
):
    violation = _require_write_ownership(
        ownership_token=ownership_token,
        path=path,
        operation="write_file_chunk",
    )

    if violation:
        return violation

    return native_write_file_chunk(
        path=path,
        content=content,
        append=append,
        expected_sha256=expected_sha256,
    )


def owned_replace_in_file(
    path,
    old_text,
    new_text,
    replace_all=False,
    expected_sha256=None,
    ownership_token=None,
):
    violation = _require_write_ownership(
        ownership_token=ownership_token,
        path=path,
        operation="replace_in_file",
    )

    if violation:
        return violation

    return native_replace_in_file(
        path=path,
        old_text=old_text,
        new_text=new_text,
        replace_all=replace_all,
        expected_sha256=expected_sha256,
    )


def _extract_http_urls(text: str) -> list[str]:
    """Return de-duplicated HTTP(S) URLs mentioned by the user."""

    urls = re.findall(
        r"https?://[^\s<>()\[\]{}\"']+",
        str(text or ""),
        flags=re.I,
    )

    cleaned = []
    seen = set()

    for raw in urls:
        value = raw.rstrip(".,;:!?")
        key = value.lower()

        if value and key not in seen:
            seen.add(key)
            cleaned.append(value)

    return cleaned


def _force_noninteractive_playwright_reporter(command: str) -> str:
    """Force autonomous Playwright test execution to a terminal-only reporter.

    Generated Playwright projects may configure the HTML reporter. During
    Generic Agent validation that reporter can auto-open an interactive report
    window on failures. The runtime must remain non-interactive, so every
    Playwright test command that does not explicitly choose a reporter is
    normalized to ``--reporter=line``. Explicit reporter choices are preserved.
    """

    value = str(command or "").strip()
    if not value:
        return value

    playwright_test_re = re.compile(r"(?is)\bnpx(?:\.cmd)?\s+playwright\s+test\b")
    reporter_re = re.compile(r"(?is)(?:^|\s)--reporter(?:=|\s)")

    if not playwright_test_re.search(value):
        return value

    wrapped = re.fullmatch(
        r'(?is)(?P<prefix>cmd(?:\.exe)?\s+/c\s+)(?:"(?P<quoted>.*)"|(?P<plain>.+))',
        value,
    )

    if wrapped:
        body = (wrapped.group("quoted") or wrapped.group("plain") or "").strip()
        parts = re.split(r"(\s*(?:&&|\|\||[;&|])\s*)", body)
        for index in range(0, len(parts), 2):
            segment = parts[index].strip()
            if playwright_test_re.search(segment) and not reporter_re.search(segment):
                parts[index] = segment + " --reporter=line"
        rebuilt = "".join(parts).strip()
        return f'{wrapped.group("prefix")}"{rebuilt}"'

    if reporter_re.search(value):
        return value

    return value + " --reporter=line"




def _normalize_project_local_python_invocation(command: str) -> str:
    """Normalize simple project-local venv Python commands for Windows.

    Hosted models commonly emit PowerShell call-operator syntax such as::

        & '.\\.venv\\Scripts\\python.exe' -m pytest

    The underlying terminal boundary may execute command text through ``cmd``
    rather than a PowerShell parser, making that otherwise valid PowerShell
    syntax fail before Python starts. Convert only a *simple* local ``.venv``
    Python invocation into an explicit ``cmd /c`` command.

    Already-explicit ``cmd``/``powershell`` commands and compound shell
    expressions are preserved. This is command-shell normalization only; cwd,
    environment guards, HITL, validation accounting, and timeout policy remain
    unchanged.
    """

    value = str(command or "").strip()

    if not value:
        return value

    lowered = value.lower()

    if (
        lowered.startswith("cmd /c ")
        or lowered.startswith("cmd.exe /c ")
        or lowered.startswith("powershell ")
        or lowered.startswith("powershell.exe ")
    ):
        return value

    match = re.fullmatch(
        r"""(?is)\s*
        (?:&\s*)?
        (?P<q>["']?)
        (?P<exe>(?:\.[\\/])?\.venv[\\/]Scripts[\\/]python\.exe)
        (?P=q)
        (?P<args>\s+.*)?
        \s*$""",
        value,
        flags=re.X,
    )

    if not match:
        return value

    args = str(match.group("args") or "").strip()

    # Do not reinterpret a compound shell expression. The model must choose an
    # explicit shell for those; this helper owns only one finite Python command.
    if re.search(r"[;&|]", args):
        return value

    normalized_exe = r".venv\Scripts\python.exe"
    body = normalized_exe + (f" {args}" if args else "")

    return f'cmd /c "{body}"'


def _normalize_powershell_validation_command(command: str) -> str:
    """Repair common model-produced PowerShell chaining mistakes.

    Two recurrent Windows failures are normalized before the terminal policy:
    1. ``powershell ... -File script.ps1; next-command`` where the semicolon is
       incorrectly consumed as part of the -File argument.
    2. Backtick-escaped ``$LASTEXITCODE`` inside an already quoted -Command
       payload. The outer process invocation does not require those backticks,
       and they can turn the variable into a literal token.
    """

    value = str(command or "").strip()
    if not value:
        return value

    lowered = value.lower()
    if not (
        lowered.startswith("powershell ")
        or lowered.startswith("powershell.exe ")
    ):
        return value

    # Normalize accidental escaping of the PowerShell variable.
    value = re.sub(
        r"`+\$LASTEXITCODE",
        r"$LASTEXITCODE",
        value,
        flags=re.I,
    )

    # Convert "-File <script.ps1>; ..." to one explicit -Command invocation.
    # -File must receive only the script path; chaining belongs inside -Command.
    file_chain = re.match(
        r"""(?is)^(?P<prefix>powershell(?:\.exe)?\s+
        (?:-[A-Za-z]+\s+(?:"[^"]*"|'[^']*'|[^\s]+)\s+)*?)
        -File\s+
        (?P<q>["']?)
        (?P<script>[^;"']+?\.ps1)
        (?P=q)
        \s*;\s*
        (?P<rest>.+)$""",
        value,
        flags=re.X,
    )

    if file_chain:
        prefix = re.sub(
            r"\s+",
            " ",
            file_chain.group("prefix"),
        ).strip()
        script = str(file_chain.group("script") or "").strip()
        rest = str(file_chain.group("rest") or "").strip()
        script = script.replace("'", "''")
        return (
            f'{prefix} -Command "'
            f"& '{script}'; {rest}"
            f'"'
        )

    return value


def _normalize_windows_validation_command(command: str) -> str:
    """Normalize common model-produced Windows command-chain mistakes.

    Rules:
    - Explicit ``powershell ... -Command`` and existing ``cmd /c`` commands are
      left untouched.
    - The known PowerShell ``$LASTEXITCODE`` npm pattern becomes a fail-fast
      ``cmd /c "... && ..."`` chain.
    - Simple semicolon-separated Windows commands (npm/npx/where.exe/node)
      become a ``cmd /c`` chain. Validation-like chains use ``&&``; discovery
      chains use ``&`` so one missing executable does not suppress the rest.
    """

    value = str(command or "").strip()

    if not value:
        return value

    lowered = value.lower()

    if lowered.startswith("powershell ") or lowered.startswith("powershell.exe "):
        return value

    if lowered.startswith("cmd /c ") or lowered.startswith("cmd.exe /c "):
        return value

    match = re.fullmatch(
        r"""(?is)\s*(npm\s+run\s+[^;\r\n{}]+?)\s*;\s*
        if\s*\(\s*\$LASTEXITCODE\s*-eq\s*0\s*\)\s*\{\s*
        (npm\s+run\s+[^}\r\n]+?)\s*\}\s*""",
        value,
        flags=re.X,
    )

    if match:
        first = re.sub(r"\s+", " ", match.group(1)).strip()
        second = re.sub(r"\s+", " ", match.group(2)).strip()
        return f'cmd /c "{first} && {second}"'

    simple_parts = [
        part.strip()
        for part in value.split(";")
        if part.strip()
    ]

    if len(simple_parts) >= 2:
        allowed_prefix = re.compile(
            r"(?is)^(?:npm(?:\.cmd)?(?:\s+run)?|npx(?:\.cmd)?|where(?:\.exe)?|"
            r"node(?:\.exe)?|pnpm(?:\.cmd)?|yarn(?:\.cmd)?|playwright-cli)(?:\s|$)"
        )

        if all(allowed_prefix.match(part) for part in simple_parts):
            validation_like = any(
                re.search(
                    r"(?i)\b(?:test|typecheck|build|compile|lint)\b",
                    part,
                )
                for part in simple_parts
            )
            separator = " && " if validation_like else " & "
            return 'cmd /c "' + separator.join(simple_parts) + '"'

    return value


def _windows_shell_policy_block(command):
    """Block Linux/alternate shells and common Unix-only inspection commands.

    The accelerator runs on Windows. Prompting alone proved insufficient because
    hosted models occasionally selected bash/cat/tail anyway. Enforce the host
    boundary before terminal execution so parent and subagents behave identically.
    """
    value = str(command or "").strip()
    lowered = value.lower()

    if re.match(r"(?is)^(?:bash|sh|zsh|wsl)(?:\.exe)?(?:\s|$)", value):
        return {
            "success": False,
            "windows_shell_policy_blocked": True,
            "error": (
                "This accelerator is running on Windows. bash/sh/wsl execution is "
                "blocked. Use a Windows-compatible finite command through run_command."
            ),
            "command": value,
        }

    if re.match(r"(?is)^(?:cat|head|tail)(?:\.exe)?(?:\s|$)", value):
        return {
            "success": False,
            "windows_shell_policy_blocked": True,
            "error": (
                "Unix file-inspection commands are blocked on this Windows host. "
                "Use workspace_read_file/workspace_search_files instead."
            ),
            "command": value,
        }

    return None


# =========================================================
# TERMINAL + HUMAN APPROVAL
# =========================================================

def _native_command_is_long_running(
    command,
) -> bool:
    value = str(
        command
        or ""
    ).strip().lower()

    signals = [
        "http-server",
        "python -m http.server",
        "npm run start",
        "npm start",
        "npm run dev",
        "npm run serve",
        "npm run preview",
        "vite",
        "streamlit run",
        "flask run",
        "uvicorn ",
        "gunicorn ",
        "manage.py runserver",
    ]

    return any(
        signal in value
        for signal in signals
    )


def _build_detached_windows_command(
    command,
    cwd,
):
    """Detach a foreground server command without adding a server engine."""

    command = str(
        command
        or ""
    ).strip()

    cwd = str(
        cwd
        or "."
    ).strip()

    def ps_quote(
        value,
    ):
        return str(
            value
        ).replace(
            "'",
            "''",
        )

    return (
        'powershell -NoProfile -Command '
        f'"Start-Process -FilePath \'cmd.exe\' '
        f'-ArgumentList \'/c {ps_quote(command)}\' '
        f'-WorkingDirectory \'{ps_quote(cwd)}\'"'
    )


def _project_local_python_guard(command, cwd):
    """Reject Python execution outside an active project's local .venv.

    This guard never rewrites commands. If cwd contains a real
    .venv\\Scripts\\python.exe, Python/pip execution must use that exact
    interpreter.
    """

    project_root = str(cwd or "").strip()

    if not project_root or not re.match(r"^[A-Za-z]:[\\/]", project_root):
        return None

    expected_python = ntpath.normpath(
        ntpath.join(project_root, ".venv", "Scripts", "python.exe")
    )

    if not os.path.isfile(expected_python):
        return None

    value = str(command or "").strip()
    if not value:
        return None

    inspected = value[1:].lstrip() if value.startswith("&") else value

    # Recognize a quoted absolute python.exe at the start of the command.
    explicit_match = re.match(
        r"""(?is)^(?P<q>["'])(?P<exe>[A-Za-z]:[\\/][^"']*?python\.exe)(?P=q)(?:\s|$)""",
        inspected,
    )

    # Also recognize an unquoted absolute path when it contains no spaces.
    if explicit_match is None:
        explicit_match = re.match(
            r"""(?is)^(?P<exe>[A-Za-z]:[\\/][^\s"']*?python\.exe)(?:\s|$)""",
            inspected,
        )

    if explicit_match is not None:
        requested_python = ntpath.normpath(explicit_match.group("exe"))

        if (
            ntpath.normcase(requested_python)
            != ntpath.normcase(expected_python)
        ):
            return {
                "success": False,
                "environment_boundary_blocked": True,
                "error": (
                    "Python interpreter is outside the active project "
                    "environment. The command was not executed."
                ),
                "project_root": ntpath.normpath(project_root),
                "expected_interpreter": expected_python,
                "requested_interpreter": requested_python,
                "command": value,
            }

        return None

    # Plain launchers are ambiguous when the project owns a local venv.
    if re.match(
        r"(?is)^(?:python(?:\.exe)?|py(?:\.exe)?|pip(?:\d+(?:\.\d+)?)?(?:\.exe)?)(?:\s|$)",
        inspected,
    ):
        return {
            "success": False,
            "environment_boundary_blocked": True,
            "error": (
                "Ambiguous Python/pip launcher is blocked because the active "
                "project has its own .venv. Use the exact project interpreter."
            ),
            "project_root": ntpath.normpath(project_root),
            "expected_interpreter": expected_python,
            "command": value,
        }

    return None


def native_run_command(
    command,
    timeout=60,
    cwd=None,
):
    """Execute through the existing terminal policy with LangGraph HITL.

    Protected commands are not executed before approval. Instead this tool
    calls interrupt(), which checkpoints the agent. The UI can then execute the
    approved command using the existing terminal layer and pass the real result
    to resume_generic_agent().
    """

    original_command = _force_noninteractive_playwright_reporter(
        _normalize_project_local_python_invocation(
            _normalize_powershell_validation_command(
                _normalize_windows_validation_command(
                    str(
                        command
                        or ""
                    ).strip()
                )
            )
        )
    )

    requested_timeout = max(
        1,
        min(
            300,
            int(timeout or 60),
        ),
    )

    effective_timeout = (
        max(
            requested_timeout,
            TEST_EXECUTION_TIMEOUT_SECONDS,
        )
        if _looks_like_test_execution(
            original_command
        )
        else requested_timeout
    )

    if not original_command:
        return {
            "success": False,
            "error": "Command is empty.",
        }

    shell_block = _windows_shell_policy_block(original_command)
    if shell_block:
        _emit_runtime_event(
            "command_blocked",
            command=original_command,
            cwd=str(cwd or "").strip(),
            reason="windows_shell_policy",
        )
        return shell_block

    if _looks_like_test_execution(original_command):
        failed_prerequisite = _failed_static_prerequisite(
            cwd
        )

        # A fail-fast cmd chain containing both typecheck/build and tests is
        # allowed because ``&&`` itself enforces the prerequisite.
        contains_static_gate = any(
            token in original_command.lower()
            for token in ("typecheck", "tsc ", " build")
        ) and "&&" in original_command

        if failed_prerequisite and not contains_static_gate:
            return {
                "success": False,
                "prerequisite_failed": True,
                "command": original_command,
                "cwd": str(cwd or "").strip(),
                "error": (
                    "Test execution is blocked because static/build validation "
                    "failed after the latest workspace mutation. Repair that "
                    "failure and rerun the prerequisite before tests."
                ),
                "failed_prerequisite": failed_prerequisite,
            }

    cached = _cached_validator_success(original_command, cwd)
    if cached is not None:
        return {
            "success": True,
            "cached_validation": True,
            "validation_success_gate": True,
            "command": original_command,
            "cwd": str(cwd or "").strip(),
            "message": "Identical validator already passed after the latest filesystem mutation; command not executed again.",
            "next_action_policy": (
                "If the requested objective has no other unresolved requirement, "
                "finish now. Do not delegate another worker or inspect caches to "
                "reconfirm this already-green validator."
            ),
        }

    if _validator_limit_reached(original_command, cwd):
        return {
            "success": False,
            "repair_limit_reached": True,
            "command": original_command,
            "cwd": str(cwd or "").strip(),
            "error": "Bounded repair/validation limit reached. Report the remaining blocker instead of looping.",
        }

    if _terminal_looks_like_file_mutation(
        original_command
    ):
        return {
            "success": False,
            "error": (
                "Terminal-based file creation/modification is blocked. "
                "Use write_file, write_file_chunk, or replace_in_file."
            ),
            "command": original_command,
        }

    if _terminal_looks_like_archive_creation(
        original_command
    ):
        return {
            "success": False,
            "artifact_policy_blocked": True,
            "error": (
                "Archive/ZIP creation through terminal commands is blocked. "
                "Downloadable project artifacts are created only by the "
                "runtime packager after final validation is green."
            ),
            "command": original_command,
        }

    if _terminal_looks_like_filesystem_inspection(
        original_command
    ):
        return {
            "success": False,
            "error": (
                "Use workspace_tree, workspace_list_directory, workspace_read_file, or "
                "workspace_search_files for real filesystem inspection instead of shell "
                "navigation/listing commands."
            ),
            "command": original_command,
        }

    effective_cwd = (
        _normalize_tool_path(
            str(cwd).strip()
        )
        if cwd
        else None
    )

    if (
        effective_cwd
        and _is_protected_internal_path(
            effective_cwd
        )
    ):
        return {
            "success": False,
            "error": "The .qe_agent internal state directory is protected.",
            "cwd": effective_cwd,
        }

    environment_block = _project_local_python_guard(
        original_command,
        effective_cwd,
    )

    if environment_block:
        return environment_block

    diagnostic_block = _consume_local_diagnostic_budget(
        original_command,
        effective_cwd,
    )

    if diagnostic_block:
        return diagnostic_block

    executed_command = original_command

    if (
        effective_cwd
        and _native_command_is_long_running(
            original_command
        )
        and not original_command.lower().startswith(
            "powershell -noprofile -command"
        )
    ):
        executed_command = _build_detached_windows_command(
            original_command,
            effective_cwd,
        )

    _print_tool(
        "run_command",
        original_command,
    )
    _emit_runtime_event(
        "command_started",
        command=original_command,
        executed_command=executed_command,
        cwd=effective_cwd,
        timeout=effective_timeout,
    )

    preview = execute_tool(
        "run_command",
        {
            "command": executed_command,
            "timeout": effective_timeout,
            "cwd": effective_cwd,
            "approved": False,
        },
    )

    if not (
        isinstance(
            preview,
            dict,
        )
        and preview.get(
            "approval_required"
        ) is True
    ):
        bounded = _bound_command_result(preview)
        _record_validator(original_command, effective_cwd, bounded)
        bounded = _annotate_validation_completion_gate(
            original_command,
            bounded,
        )
        _emit_runtime_event(
            "command_finished",
            command=original_command,
            cwd=effective_cwd,
            success=bool(isinstance(bounded, dict) and bounded.get("success")),
            timed_out=bool(isinstance(bounded, dict) and bounded.get("timed_out")),
        )
        return bounded

    _emit_runtime_event(
        "command_approval_required",
        command=original_command,
        executed_command=executed_command,
        cwd=effective_cwd,
        timeout=effective_timeout,
    )

    # This pauses the Deep Agents LangGraph at the tool node. The checkpoint contains the
    # conversation and the pending tool call.
    resume_value = interrupt(
        {
            "type": "command_approval",
            "command": executed_command,
            "original_command": original_command,
            "cwd": effective_cwd,
            "timeout": effective_timeout,
        }
    )

    # Backward-compatible path: the current Streamlit UI already executes the
    # command after approval and supplies the real tool result.
    if isinstance(
        resume_value,
        dict,
    ):
        supplied_result = resume_value.get(
            "tool_result"
        )

        if supplied_result is not None:
            _emit_runtime_event(
                "command_approval_resolved",
                command=original_command,
                cwd=effective_cwd,
                approved=True,
                resolution="ui_supplied_result",
            )
            _record_validator(original_command, effective_cwd, supplied_result)
            supplied_result = _annotate_validation_completion_gate(
                original_command,
                supplied_result,
            )
            _emit_runtime_event(
                "command_finished",
                command=original_command,
                cwd=effective_cwd,
                success=bool(isinstance(supplied_result, dict) and supplied_result.get("success")),
                approved=True,
            )
            return supplied_result

        approved = bool(
            resume_value.get(
                "approved",
                False,
            )
        )
    else:
        approved = bool(
            resume_value
        )

    if not approved:
        _emit_runtime_event(
            "command_approval_resolved",
            command=original_command,
            cwd=effective_cwd,
            approved=False,
            resolution="declined",
        )
        return {
            "success": False,
            "approved": False,
            "error": "The user declined command execution.",
            "command": executed_command,
            "cwd": effective_cwd,
        }

    # Future UI path: if the UI only returns approval=True, execute exactly
    # once here through the same Python terminal policy and record validation
    # evidence just like the current UI-supplied-result path.
    _emit_runtime_event(
        "command_approval_resolved",
        command=original_command,
        cwd=effective_cwd,
        approved=True,
        resolution="runtime_execute_after_approval",
    )
    executed_result = _bound_command_result(
        execute_tool(
            "run_command",
            {
                "command": executed_command,
                "timeout": effective_timeout,
                "cwd": effective_cwd,
                "approved": True,
            },
        )
    )
    _record_validator(original_command, effective_cwd, executed_result)
    executed_result = _annotate_validation_completion_gate(
        original_command,
        executed_result,
    )
    _emit_runtime_event(
        "command_finished",
        command=original_command,
        cwd=effective_cwd,
        success=bool(isinstance(executed_result, dict) and executed_result.get("success")),
        timed_out=bool(isinstance(executed_result, dict) and executed_result.get("timed_out")),
        approved=True,
    )
    return executed_result


# =========================================================
# MCP
# =========================================================

def native_mcp_list_servers():
    blocked = _consume_mcp_budget("discovery")
    if blocked:
        return blocked
    _print_tool("mcp_list_servers")
    return execute_tool("mcp_list_servers", {})


def native_mcp_list_tools(server_name):
    blocked = _consume_mcp_budget("discovery")
    if blocked:
        return blocked
    _print_tool("mcp_list_tools", server_name)
    return execute_tool(
        "mcp_list_tools",
        {"server_name": server_name},
    )


def native_mcp_call_tool(server_name, tool_name, arguments=None):
    blocked = _consume_mcp_budget("investigation")
    if blocked:
        return blocked
    _print_tool("mcp_call_tool", f"{server_name}:{tool_name}")
    _emit_runtime_event(
        "mcp_tool_started",
        server_name=str(server_name or ""),
        tool_name=str(tool_name or ""),
    )
    result = execute_tool(
        "mcp_call_tool",
        {
            "server_name": server_name,
            "tool_name": tool_name,
            "arguments": arguments or {},
        },
    )
    _emit_runtime_event(
        "mcp_tool_finished",
        server_name=str(server_name or ""),
        tool_name=str(tool_name or ""),
        success=bool(not isinstance(result, dict) or result.get("success", True)),
    )
    return result




def _project_current_validation_status(
    project_root,
):
    """Return deterministic validation state after the latest mutation.

    A project is artifact-ready only when:
      - at least one validation command passed at the current mutation generation,
      - no validation command failed at that same generation.

    Any later filesystem mutation increments mutation_generation, making prior
    validation stale automatically.
    """

    root = str(
        project_root
        or ""
    ).strip()

    if not root:
        return {
            "green": False,
            "reason": "project_root_missing",
            "successful_commands": [],
            "failed_commands": [],
            "mutation_generation": _VALIDATION_STATE["mutation_generation"],
        }

    cwd_key = str(root).replace(
        "/",
        "\\",
    ).lower().strip()

    generation = _VALIDATION_STATE[
        "mutation_generation"
    ]

    successful_commands = []
    failed_commands = []

    for key, record in dict(
        _VALIDATION_STATE.get(
            "successful",
            {},
        )
        or {}
    ).items():
        if (
            record.get("generation")
            != generation
        ):
            continue

        if not key.startswith(
            cwd_key + "::"
        ):
            continue

        command = key.split(
            "::",
            1,
        )[1]

        if _looks_like_validation_command(
            command
        ):
            successful_commands.append(
                command
            )

    for key, record in dict(
        _VALIDATION_STATE.get(
            "failures",
            {},
        )
        or {}
    ).items():
        if (
            record.get("generation")
            != generation
        ):
            continue

        if not key.startswith(
            cwd_key + "::"
        ):
            continue

        command = key.split(
            "::",
            1,
        )[1]

        if _looks_like_validation_command(
            command
        ):
            failed_commands.append(
                command
            )

    successful_commands = list(
        dict.fromkeys(
            successful_commands
        )
    )
    failed_commands = list(
        dict.fromkeys(
            failed_commands
        )
    )

    # The latest validator outcome after the latest mutation is authoritative.
    # Earlier failed diagnostics must not permanently poison artifact readiness
    # when a later full validation command succeeds.
    latest_success_sequence = max(
        [
            int(record.get("sequence", 0))
            for key, record in dict(
                _VALIDATION_STATE.get("successful", {}) or {}
            ).items()
            if (
                record.get("generation") == generation
                and key.startswith(cwd_key + "::")
                and _looks_like_validation_command(key.split("::", 1)[1])
            )
        ],
        default=0,
    )

    latest_failure_sequence = max(
        [
            int(record.get("sequence", 0))
            for key, record in dict(
                _VALIDATION_STATE.get("failures", {}) or {}
            ).items()
            if (
                record.get("generation") == generation
                and key.startswith(cwd_key + "::")
                and _looks_like_validation_command(key.split("::", 1)[1])
            )
        ],
        default=0,
    )

    green = bool(
        latest_success_sequence > 0
        and latest_success_sequence > latest_failure_sequence
    )

    if green:
        reason = "green"
    elif latest_failure_sequence > latest_success_sequence:
        reason = "validation_failed"
    else:
        reason = "no_current_validation_pass"

    return {
        "green": green,
        "reason": reason,
        "successful_commands": successful_commands,
        "failed_commands": failed_commands,
        "mutation_generation": generation,
        "latest_success_sequence": latest_success_sequence,
        "latest_failure_sequence": latest_failure_sequence,
    }


def _artifact_validation_failure_message(
    validation_status,
):
    status = dict(
        validation_status
        or {}
    )

    reason = str(
        status.get(
            "reason",
            "",
        )
        or ""
    )

    if reason == "validation_failed":
        return (
            "ZIP was not created because final project validation is not green. "
            "The project remains on disk so it can be repaired and validated "
            "in a later task."
        )

    return (
        "ZIP was not created because there is no successful current validation "
        "after the latest project mutation."
    )


# =========================================================
# DOWNLOADABLE PROJECT ARTIFACTS
# =========================================================

_ARTIFACT_REQUEST_RE = re.compile(
    r"(?i)\b("
    r"zip|zipped|archive|package(?:d|ing)?|download(?:able)?"
    r")\b"
)

_ARTIFACT_EXCLUDED_DIR_NAMES = {
    ".git",
    ".hg",
    ".svn",
    ".idea",
    ".vscode",
    ".venv",
    "venv",
    "__pycache__",
    "node_modules",
    "dist",
    "build",
    "coverage",
    "playwright-report",
    "test-results",
    "blob-report",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
}

_ARTIFACT_EXCLUDED_FILE_NAMES = {
    ".env",
    ".env.local",
    ".env.development",
    ".env.production",
    ".env.test",
    "auth-state.json",
    "storage-state.json",
    "storageState.json",
}

_ARTIFACT_EXCLUDED_SUFFIXES = {
    ".log",
    ".pyc",
    ".pyo",
    ".tmp",
    ".bak",
    ".swp",
}

MAX_ARTIFACT_FILE_BYTES = max(
    1_000_000,
    min(
        100_000_000,
        int(os.getenv("QE_AGENT_MAX_ARTIFACT_FILE_BYTES", "25000000")),
    ),
)


_ARTIFACT_NEGATIVE_RE = re.compile(
    r"(?i)\b(?:"
    r"do\s+not|don't|dont|without|no|skip|disable|avoid"
    r")\b[^\n\r.!?]{0,80}\b(?:"
    r"zip|zipped|archive|package(?:d|ing)?|download(?:able)?"
    r")\b"
)


def _artifact_requested(prompt):
    """Return True only for positive downloadable-package intent.

    Explicit negative instructions such as ``Do not create a ZIP`` always win.
    Merely mentioning the word ZIP/package inside a prohibition must never
    activate the runtime packager.
    """

    value = str(prompt or "")

    if _ARTIFACT_NEGATIVE_RE.search(value):
        return False

    return bool(
        _ARTIFACT_REQUEST_RE.search(value)
    )


def _artifact_skip_relative_path(relative_path):
    """Filter generated artifacts, secrets, caches, and bulky runtime output."""
    rel = Path(relative_path)
    parts = rel.parts

    if any(part in _ARTIFACT_EXCLUDED_DIR_NAMES for part in parts[:-1]):
        return True

    name = rel.name

    if name in _ARTIFACT_EXCLUDED_FILE_NAMES:
        return True

    if name.startswith(".env.") and name != ".env.example":
        return True

    if rel.suffix.lower() in _ARTIFACT_EXCLUDED_SUFFIXES:
        return True

    return False


def _safe_artifact_name(project_root):
    root = Path(str(project_root or "").strip())
    name = re.sub(
        r"[^A-Za-z0-9._-]+",
        "-",
        root.name or "project",
    ).strip("-_.") or "project"
    return name


def _package_project_artifact(project_root):
    """Create a deterministic safe ZIP of a completed real project.

    Packaging is deliberately runtime-owned rather than model-owned:
    the LLM does not choose arbitrary archive paths or archive secrets.
    """
    root = Path(str(project_root or "").strip())

    if not root.exists() or not root.is_dir():
        return {
            "success": False,
            "error": f"Project directory does not exist: {root}",
        }

    artifact_dir = root.parent / ".qe_agent_artifacts"
    artifact_dir.mkdir(parents=True, exist_ok=True)

    project_name = _safe_artifact_name(root)
    timestamp = time.strftime("%Y%m%d-%H%M%S")
    zip_path = artifact_dir / f"{project_name}-{timestamp}.zip"

    written_files = 0
    skipped_files = 0
    skipped_reasons = []

    try:
        with zipfile.ZipFile(
            zip_path,
            mode="w",
            compression=zipfile.ZIP_DEFLATED,
            compresslevel=6,
        ) as archive:
            for path in sorted(root.rglob("*")):
                if not path.is_file():
                    continue

                try:
                    relative = path.relative_to(root)
                except ValueError:
                    skipped_files += 1
                    continue

                if _artifact_skip_relative_path(relative):
                    skipped_files += 1
                    continue

                try:
                    size = path.stat().st_size
                except OSError:
                    skipped_files += 1
                    continue

                if size > MAX_ARTIFACT_FILE_BYTES:
                    skipped_files += 1
                    skipped_reasons.append(
                        f"{relative} (> {MAX_ARTIFACT_FILE_BYTES} bytes)"
                    )
                    continue

                archive.write(
                    path,
                    arcname=str(
                        Path(project_name) / relative
                    ).replace("\\", "/"),
                )
                written_files += 1

        if written_files == 0:
            try:
                zip_path.unlink(missing_ok=True)
            except Exception:
                pass
            return {
                "success": False,
                "error": (
                    "No packageable project files remained after safety filtering."
                ),
            }

        return {
            "success": True,
            "path": str(zip_path),
            "name": zip_path.name,
            "project_root": str(root),
            "file_count": written_files,
            "skipped_file_count": skipped_files,
            "size_bytes": zip_path.stat().st_size,
            "created_at": time.time(),
            "excluded": [
                "node_modules",
                ".git",
                ".env* (except .env.example)",
                "test-results",
                "playwright-report",
                "coverage",
                "build/dist",
                "logs/caches",
            ],
            "skipped_large_files": skipped_reasons[:20],
        }

    except Exception as error:
        try:
            zip_path.unlink(missing_ok=True)
        except Exception:
            pass

        return {
            "success": False,
            "error": f"Could not package project: {error}",
        }


# =========================================================
# LANGCHAIN TOOL LIST
# =========================================================

def build_native_tools(
    enable_mcp=True,
    request_mode=REQUEST_MODE_PROJECT,
):
    """Return the minimum controlled capability surface for this request."""

    if not _request_mode_uses_real_tools(request_mode):
        return []

    tools = [
        StructuredTool.from_function(
            func=native_repository_tree,
            name="workspace_tree",
            description=(
                "Inspect the real directory tree of the current or explicitly "
                "approved workspace. Use this before broad file-by-file reading."
            ),
            args_schema=RepositoryTreeArgs,
        ),
        StructuredTool.from_function(
            func=native_list_directory,
            name="workspace_list_directory",
            description=(
                "List files and directories in a real approved workspace."
            ),
            args_schema=ListDirectoryArgs,
        ),
        StructuredTool.from_function(
            func=native_create_directory,
            name="workspace_create_directory",
            description=(
                "Create a directory inside a permitted workspace."
            ),
            args_schema=CreateDirectoryArgs,
        ),
        StructuredTool.from_function(
            func=native_read_file,
            name="workspace_read_file",
            description=(
                "Read a bounded excerpt of a real project file. The result "
                "includes the full physical file sha256; pass that value as "
                "expected_sha256 when modifying an existing file. Use "
                "offset_chars to continue; do not pull an entire large file "
                "into model context."
            ),
            args_schema=ReadFileArgs,
        ),



        StructuredTool.from_function(
            func=native_search_files,
            name="workspace_search_files",
            description=(
                "Search file contents inside an approved workspace."
            ),
            args_schema=SearchFilesArgs,
        ),

        StructuredTool.from_function(
            func=native_register_subagent_write_scope,
            name="register_subagent_write_scope",
            description=(
                "PARENT ONLY. Register the minimum exact owned_files and/or "
                "owned_directories for one delegated writable subagent. Returns "
                "a short-lived ownership_token that must be included in that "
                "worker's task description. No subagent may call this tool or "
                "mint/widen its own ownership."
            ),
            args_schema=RegisterWriteScopeArgs,
        ),
        StructuredTool.from_function(
            func=native_run_command,
            name="run_command",
            description=(
                "Run a controlled FINITE program/test/build command. Use cwd "
                "for the project directory instead of cd. This is Windows "
                "PowerShell: do not use Linux inspection commands such as ls "
                "or pwd. Never create/edit files through the terminal; use the "
                "filesystem tools. For chained Windows npm validators, use "
                "cmd /c \"cmd1 && cmd2\" so later stages are fail-fast. For "
                "project-local Python validation, prefer "
                "cmd /c \".venv\\\\Scripts\\\\python.exe -m pytest\". Playwright "
                "test commands are forced to a non-interactive line reporter unless "
                "a reporter is explicitly supplied. Test execution automatically "
                "receives an extended bounded timeout. Python policy decides whether "
                "human approval is required."
            ),
            args_schema=RunCommandArgs,
        ),
    ]

    if enable_mcp:
        tools.extend(
            [
                StructuredTool.from_function(
                    func=native_mcp_list_servers,
                    name="mcp_list_servers",
                    description=(
                        "List enabled MCP servers configured for this accelerator."
                    ),
                ),
                StructuredTool.from_function(
                    func=native_mcp_list_tools,
                    name="mcp_list_tools",
                    description=(
                        "Discover the live tools exposed by one enabled MCP server."
                    ),
                    args_schema=MCPListToolsArgs,
                ),
                StructuredTool.from_function(
                    func=native_mcp_call_tool,
                    name="mcp_call_tool",
                    description=(
                        "Invoke one discovered MCP tool. Existing Python MCP policy "
                        "remains authoritative, including read-only restrictions."
                    ),
                    args_schema=MCPCallToolArgs,
                ),
            ]
        )

    return tools


# =========================================================
# DEEP AGENTS NATIVE SKILLS + RAG
# =========================================================

NATIVE_SKILLS_VIRTUAL_ROOT = "/skills/"
MAX_NATIVE_SKILL_FILE_CHARS = int(
    os.getenv("QE_AGENT_SKILL_FILE_CHARS", "200000")
)


def _candidate_native_skill_directories():
    """Return likely local skill-library locations without invoking an LLM."""

    configured = str(
        os.getenv("QE_AGENT_SKILLS_DIR", "")
        or ""
    ).strip()

    candidates = []

    if configured:
        candidates.append(
            Path(configured).expanduser()
        )

    try:
        current = Path(__file__).resolve()
        # Common layouts:
        #   <repo>/agents/generic_agent.py + <repo>/skills/
        #   <repo>/generic_chat.py + <repo>/skills/
        candidates.extend(
            [
                current.parents[1] / "skills",
                current.parent / "skills",
            ]
        )
    except Exception:
        pass

    candidates.append(
        Path.cwd() / "skills"
    )

    unique = []
    seen = set()

    for item in candidates:
        try:
            normalized = str(
                item.resolve()
            ).lower()
        except Exception:
            normalized = str(item).lower()

        if normalized in seen:
            continue

        seen.add(normalized)
        unique.append(item)

    return unique


def _resolve_native_skills_directory():
    """Pick the first real local skills directory."""

    for candidate in _candidate_native_skill_directories():
        try:
            if candidate.is_dir():
                return candidate
        except Exception:
            continue

    return None


def _slugify_skill_name(value):
    slug = re.sub(
        r"[^a-z0-9]+",
        "-",
        str(value or "").strip().lower(),
    ).strip("-")

    return slug or "skill"


def _skill_description_from_content(
    skill_name,
    content,
):
    """Create metadata only; Deep Agents still decides whether to use the skill."""

    lines = [
        line.strip()
        for line in str(content or "").splitlines()
        if line.strip()
    ]

    for line in lines:
        if line.startswith("---"):
            continue

        cleaned = re.sub(
            r"^#{1,6}\s*",
            "",
            line,
        ).strip()

        if cleaned and not cleaned.lower().startswith(
            (
                "name:",
                "description:",
                "license:",
                "metadata:",
            )
        ):
            cleaned = re.sub(
                r"\s+",
                " ",
                cleaned,
            )

            if len(cleaned) >= 12:
                return cleaned[:500]

    words = str(skill_name or "skill").replace("-", " ")
    return (
        f"Reusable instructions for {words} tasks. "
        "Use only when the user's request directly matches this capability."
    )


def _ensure_native_skill_frontmatter(
    skill_name,
    content,
):
    """Make legacy .md instructions valid Agent Skills SKILL.md content."""

    value = str(content or "").lstrip("\ufeff").strip()

    frontmatter = re.match(
        r"(?s)^---\s*\n(.*?)\n---\s*\n?",
        value,
    )

    if frontmatter:
        metadata = frontmatter.group(1)

        has_name = bool(
            re.search(
                r"(?m)^\s*name\s*:\s*\S+",
                metadata,
            )
        )
        has_description = bool(
            re.search(
                r"(?m)^\s*description\s*:\s*.+",
                metadata,
            )
        )

        if has_name and has_description:
            return value

    slug = _slugify_skill_name(
        skill_name
    )
    description = _skill_description_from_content(
        slug,
        value,
    ).replace('"', "'")

    return (
        "---\n"
        f"name: {slug}\n"
        f'description: "{description}"\n'
        "---\n\n"
        + value
    )


def _selected_skill_names(
    skill_mode,
    selected_skills,
):
    """Optional UI restriction only; there is no routing/classification here."""

    if str(skill_mode or "").strip().lower() == "auto":
        return None

    selected = {
        _slugify_skill_name(
            Path(str(item)).stem
        )
        for item in list(selected_skills or [])
        if str(item).strip()
    }

    return selected


def _build_native_skill_files(
    skill_mode="Auto",
    selected_skills=None,
):
    """Load local skills into StateBackend for Deep Agents SkillsMiddleware.

    There is intentionally NO custom skill router and NO extra LLM call.

    Legacy layout is supported:
        skills/requirements_validation.md
    becomes:
        /skills/requirements-validation/SKILL.md

    Native layout is also supported:
        skills/python-testing/SKILL.md
        skills/python-testing/references/...
    and is mirrored into the virtual StateBackend.

    Deep Agents sees skill name + description first and progressively reads the
    full SKILL.md only when the model decides the skill applies.
    """

    if create_file_data is None:
        print(
            "Deep Agents native skills unavailable: "
            "deepagents.backends.utils.create_file_data could not be imported."
        )
        return {}, []

    root = _resolve_native_skills_directory()

    if root is None:
        print(
            "Deep Agents native skills: no local skills directory found."
        )
        return {}, []

    restriction = _selected_skill_names(
        skill_mode=skill_mode,
        selected_skills=selected_skills,
    )

    files = {}
    available = []

    # Native directory skills: <skill>/SKILL.md plus supporting text resources.
    native_skill_dirs = []

    try:
        for skill_md in root.rglob("SKILL.md"):
            if not skill_md.is_file():
                continue

            skill_dir = skill_md.parent
            relative_dir = skill_dir.relative_to(root)
            skill_name = _slugify_skill_name(
                relative_dir.name
            )

            if (
                restriction is not None
                and skill_name not in restriction
            ):
                continue

            native_skill_dirs.append(
                (
                    skill_name,
                    skill_dir,
                    relative_dir,
                )
            )
    except Exception as error:
        print(
            "Deep Agents native skill discovery warning:",
            str(error)[:500],
        )

    native_dir_paths = {
        str(item[1].resolve()).lower()
        for item in native_skill_dirs
    }

    for skill_name, skill_dir, relative_dir in native_skill_dirs:
        try:
            skill_content = (
                skill_dir / "SKILL.md"
            ).read_text(
                encoding="utf-8",
                errors="replace",
            )
        except Exception as error:
            print(
                f"Skipping native skill {skill_name}:",
                str(error)[:300],
            )
            continue

        skill_content = _ensure_native_skill_frontmatter(
            skill_name,
            skill_content,
        )

        virtual_base = (
            NATIVE_SKILLS_VIRTUAL_ROOT
            + "/".join(relative_dir.parts)
        ).rstrip("/")

        files[
            virtual_base + "/SKILL.md"
        ] = create_file_data(
            skill_content[:MAX_NATIVE_SKILL_FILE_CHARS]
        )

        # Supporting resources are exposed for progressive on-demand reading.
        for resource in skill_dir.rglob("*"):
            if not resource.is_file():
                continue

            if resource.name == "SKILL.md":
                continue

            try:
                if resource.stat().st_size > MAX_NATIVE_SKILL_FILE_CHARS:
                    continue

                resource_text = resource.read_text(
                    encoding="utf-8",
                    errors="strict",
                )
            except Exception:
                # Binary/unsupported resources are simply not injected into the
                # StateBackend text filesystem.
                continue

            relative_resource = resource.relative_to(
                skill_dir
            )

            virtual_resource = (
                virtual_base
                + "/"
                + "/".join(relative_resource.parts)
            )

            files[virtual_resource] = create_file_data(
                resource_text
            )

        available.append(skill_name)

    # Legacy flat markdown skills: skills/foo.md -> /skills/foo/SKILL.md
    try:
        legacy_files = [
            item
            for item in root.glob("*.md")
            if item.is_file()
            and item.name.lower() != "skill.md"
        ]
    except Exception:
        legacy_files = []

    for legacy in legacy_files:
        skill_name = _slugify_skill_name(
            legacy.stem
        )

        if (
            restriction is not None
            and skill_name not in restriction
        ):
            continue

        # If a native directory with the same resolved path/name exists, native
        # SKILL.md wins.
        if skill_name in available:
            continue

        try:
            content = legacy.read_text(
                encoding="utf-8",
                errors="replace",
            )
        except Exception as error:
            print(
                f"Skipping legacy skill {legacy.name}:",
                str(error)[:300],
            )
            continue

        native_content = _ensure_native_skill_frontmatter(
            skill_name,
            content,
        )

        virtual_path = (
            f"{NATIVE_SKILLS_VIRTUAL_ROOT}"
            f"{skill_name}/SKILL.md"
        )

        files[virtual_path] = create_file_data(
            native_content[:MAX_NATIVE_SKILL_FILE_CHARS]
        )
        available.append(skill_name)

    available = sorted(
        set(available)
    )

    print(
        "Deep Agents native skills:",
        available if available else "None",
    )

    return files, available


def _skills_used_from_tool_records(
    tools_used,
):
    """Infer actual skill use from native reads and delegated worker evidence.

    Native subagent scratch-tool calls are context-isolated and may not appear
    as parent checkpoint ToolMessages. Workers therefore also return an explicit
    ``SKILLS_USED: ...`` evidence line after actually reading matched SKILL.md.
    """

    used = []

    def add(name):
        normalized = _slugify_skill_name(name)
        if normalized and normalized != "none" and normalized not in used:
            used.append(normalized)

    for record in list(tools_used or []):
        if not isinstance(record, dict):
            continue

        tool_name = str(
            record.get("tool_name", "")
            or ""
        ).strip()

        arguments = record.get(
            "arguments",
            {},
        ) or {}

        if isinstance(arguments, dict):
            path = str(
                arguments.get("path", "")
                or arguments.get("file_path", "")
                or ""
            ).replace("\\", "/")

            if tool_name in {"read_file", "ls", "glob", "grep"}:
                match = re.search(
                    r"(?:^|/)(?:skills)/([^/]+)/SKILL\.md$",
                    path,
                    flags=re.I,
                )
                if match:
                    add(match.group(1))

        result = record.get("result")

        if isinstance(result, (dict, list)):
            try:
                rendered_result = json.dumps(
                    result,
                    ensure_ascii=False,
                )
            except Exception:
                rendered_result = str(result)
        else:
            rendered_result = str(result or "")

        for match in re.finditer(
            r"(?im)^\s*SKILLS_USED\s*:\s*([^\r\n]+)",
            rendered_result,
        ):
            value = str(match.group(1) or "").strip()

            if not value or value.lower() == "none":
                continue

            for item in re.split(r"\s*,\s*", value):
                if item.strip():
                    add(item.strip())

    return used

def _recommended_native_skill_names(
    user_prompt,
    available_skills,
):
    """Deterministic skill hints without an extra routing/classification LLM."""

    value = str(user_prompt or "").lower()
    available = {
        str(item).strip().lower()
        for item in list(available_skills or [])
        if str(item).strip()
    }

    recommended = []

    def add(name):
        if name in available and name not in recommended:
            recommended.append(name)

    # Generic software/frontend skills are optional and only activated when they
    # actually exist in the local skills library.
    if any(
        token in value
        for token in (
            "react",
            "vite",
            "typescript",
            "tailwind",
            "frontend",
            "web application",
            "website",
            "saas",
            "dashboard",
        )
    ):
        for candidate in (
            "software-engineering",
            "frontend-engineering",
            "react",
            "react-typescript",
            "typescript",
            "vite",
        ):
            add(candidate)

    if "playwright" in value:
        add("playwright-core")
        if any(token in value for token in ("page object", "pom", "framework", "automation project", "test project")):
            add("playwright-pom")
        if any(token in value for token in ("execute", "run", "cli", "test")):
            add("playwright-cli")
        if any(token in value for token in ("ci", "pipeline", "github actions", "azure devops")):
            add("playwright-ci")

    if any(token in value for token in ("selenium to playwright", "migrate selenium", "selenium migration")):
        add("playwright-migration")

    if "requirement" in value:
        if any(
            token in value
            for token in (
                "validate requirement",
                "requirements validation",
                "requirement quality",
                "ambiguity",
                "ambiguous requirement",
            )
        ):
            add("requirements-validation")
        if any(
            token in value
            for token in (
                "interpret requirement",
                "requirements interpretation",
                "derive scenarios",
                "requirement flow",
            )
        ):
            add("requirements-interpretation")

    return recommended


def _append_runtime_skill_hints(
    user_prompt,
    recommended_skills,
):
    recommended = [
        str(item).strip()
        for item in list(recommended_skills or [])
        if str(item).strip()
    ]

    if not recommended:
        return user_prompt

    skill_lines = "\n".join(
        f"- /skills/{name}/SKILL.md"
        for name in recommended
    )

    return (
        str(user_prompt or "")
        + "\n\nRUNTIME NATIVE SKILL HINTS:\n"
        + skill_lines
        + "\nThese skills directly match the current substantial task. "
          "Before the corresponding implementation/review phase, read the "
          "listed SKILL.md files through Deep Agents native skill disclosure. "
          "Do not read unrelated skills."
    )


def _build_document_context(
    user_prompt,
    documents,
    use_rag,
):
    docs = list(
        documents
        or []
    )

    if not docs:
        return "", []

    if use_rag:
        result = build_rag_context(
            query=user_prompt,
            documents=docs,
            top_k=5,
        )

        return (
            str(
                result.get(
                    "context",
                    "",
                )
                or ""
            ),
            list(
                result.get(
                    "sources",
                    [],
                )
                or []
            ),
        )

    sections = []
    sources = []

    for document in docs:
        if not isinstance(
            document,
            dict,
        ):
            continue

        content = str(
            document.get(
                "text",
                "",
            )
            or ""
        ).strip()

        source = str(
            document.get(
                "source",
                "Unknown",
            )
            or "Unknown"
        )

        if not content:
            continue

        sections.append(
            f"SOURCE: {source}\n{content}"
        )

        if source not in sources:
            sources.append(
                source
            )

    return "\n\n".join(
        sections
    ), sources


# =========================================================
# RUNTIME-UPLOADED SKILLS
# =========================================================

MAX_RUNTIME_SKILL_CHARS = max(
    2000,
    min(
        100000,
        int(os.getenv("QE_AGENT_RUNTIME_SKILL_CHARS", "30000")),
    ),
)
MAX_RUNTIME_SKILL_CONTEXT_CHARS = max(
    MAX_RUNTIME_SKILL_CHARS,
    min(
        240000,
        int(os.getenv("QE_AGENT_RUNTIME_SKILL_CONTEXT_CHARS", "120000")),
    ),
)

_RUNTIME_SKILL_STRONG_MARKERS = (
    "use this skill",
    "apply these rules",
    "mandatory requirement",
    "mandatory project",
    "mandatory validation",
    "forbidden behaviour",
    "forbidden behavior",
    "required checks",
    "naming convention",
    "do not fabricate",
)

_RUNTIME_SKILL_WEAK_MARKERS = (
    "# purpose",
    "## purpose",
    " must ",
    " must\n",
    " should ",
    " required ",
    " requirement",
    " validation",
    " architecture",
    " workflow",
    " convention",
)


def _runtime_skill_candidate(document):
    """Classify an uploaded document as a reusable runtime skill deterministically.

    This is intentionally NOT an LLM router. Runtime skills remain separate from
    Deep Agents native SkillsMiddleware and are never copied into /skills.
    """

    if not isinstance(document, dict):
        return None

    source = str(document.get("source", "Unknown") or "Unknown").strip()
    content = str(document.get("text", "") or "").strip()

    if not content:
        return None

    lowered = content.lower()
    source_lower = source.lower()

    # Plain reference/data files should not become skills merely because they
    # contain a word such as "requirement".
    markdown_like = source_lower.endswith((".md", ".markdown", ".txt"))
    if not markdown_like:
        return None

    strong_hits = sum(
        1 for marker in _RUNTIME_SKILL_STRONG_MARKERS
        if marker in lowered
    )
    weak_hits = sum(
        1 for marker in _RUNTIME_SKILL_WEAK_MARKERS
        if marker in lowered
    )

    # Explicit skill naming is authoritative; otherwise require multiple
    # instructional markers so ordinary notes remain RAG/reference documents.
    explicit_skill = bool(
        re.search(
            r"(?im)^\s*#{1,6}\s+.*\bskill\b",
            content,
        )
        or re.search(
            r"(?im)^\s*(?:name|skill)\s*:\s*.+$",
            content,
        )
        or "skill" in Path(source).stem.lower()
    )

    if not explicit_skill and strong_hits < 2 and (strong_hits + weak_hits) < 4:
        return None

    name = _slugify_skill_name(Path(source).stem)
    purpose = _skill_description_from_content(name, content)

    return {
        "name": name,
        "source": source,
        "purpose": purpose,
        "origin": "runtime_upload",
        "loaded": True,
        "content": content[:MAX_RUNTIME_SKILL_CHARS],
        "detection": {
            "explicit_skill": explicit_skill,
            "strong_marker_hits": strong_hits,
            "weak_marker_hits": weak_hits,
        },
    }


def _detect_runtime_skills(documents):
    """Split uploaded documents into runtime skills and normal references."""

    runtime_skills = []
    reference_documents = []

    for document in list(documents or []):
        skill = _runtime_skill_candidate(document)

        if skill is None:
            reference_documents.append(document)
            continue

        runtime_skills.append(skill)

    # Stable source/name de-duplication.
    deduped = []
    seen = set()

    for skill in runtime_skills:
        key = (
            str(skill.get("source", "") or "").lower(),
            str(skill.get("name", "") or "").lower(),
        )
        if key in seen:
            continue
        seen.add(key)
        deduped.append(skill)

    return deduped, reference_documents


def _runtime_skill_context(runtime_skills):
    """Render authoritative runtime-uploaded skill context for parent/workers."""

    sections = []

    for skill in list(runtime_skills or []):
        if not isinstance(skill, dict):
            continue

        name = str(skill.get("name", "") or "").strip()
        source = str(skill.get("source", "") or "").strip()
        purpose = str(skill.get("purpose", "") or "").strip()
        content = str(skill.get("content", "") or "").strip()

        if not content:
            continue

        sections.append(
            "RUNTIME SKILL\n"
            f"Name: {name}\n"
            f"Source: {source}\n"
            f"Purpose: {purpose}\n"
            "Instructions:\n"
            + content
        )

    rendered = "\n\n".join(sections)

    if len(rendered) > MAX_RUNTIME_SKILL_CONTEXT_CHARS:
        rendered = (
            rendered[:MAX_RUNTIME_SKILL_CONTEXT_CHARS]
            + "\n...[runtime skill context truncated at configured safety bound]"
        )

    return rendered


def _runtime_skill_public_metadata(runtime_skills):
    """Return UI-safe metadata without duplicating full uploaded skill bodies."""

    result = []

    for skill in list(runtime_skills or []):
        if not isinstance(skill, dict):
            continue

        result.append(
            {
                "name": str(skill.get("name", "") or ""),
                "source": str(skill.get("source", "") or ""),
                "purpose": str(skill.get("purpose", "") or ""),
                "origin": "runtime_upload",
                "loaded": bool(skill.get("loaded", True)),
                "detection": dict(skill.get("detection", {}) or {}),
            }
        )

    return result


def _prepare_runtime_documents(
    user_prompt,
    documents,
    use_rag,
):
    """Separate runtime instructions from ordinary document knowledge."""

    runtime_skills, reference_documents = _detect_runtime_skills(documents)

    document_context, rag_sources = _build_document_context(
        user_prompt=user_prompt,
        documents=reference_documents,
        use_rag=use_rag,
    )

    runtime_context = _runtime_skill_context(runtime_skills)

    if runtime_skills:
        print(
            "Runtime uploaded skills:",
            [skill.get("name") for skill in runtime_skills],
        )

    return (
        document_context,
        rag_sources,
        runtime_skills,
        runtime_context,
    )


# =========================================================
# SYSTEM PROMPT
# =========================================================

def _build_system_prompt(
    document_context="",
    runtime_skill_context="",
    approved_workspaces=None,
    enable_mcp_tools=False,
    request_mode=REQUEST_MODE_PROJECT,
):
    enabled_mcp = []
    if enable_mcp_tools:
        try:
            enabled_mcp = list(get_enabled_mcp_aliases() or [])
        except Exception:
            enabled_mcp = []

    workspace_lines = [
        str(item).strip()
        for item in (approved_workspaces or [])
        if str(item).strip()
    ]

    prompt = """
You are the Generic AI Agent inside the Agentic AI QE Accelerator, running on
the LangChain Deep Agents harness.

DEEP AGENTS HARNESS
- Use Deep Agents' long-horizon behavior, context management, summarization,
  tool-call repair, and general-purpose subagent capability when useful.
- Deep Agents NATIVE skills are provided through SkillsMiddleware. There is no
  custom QE skill router and no extra LLM classification call.
- Uploaded instruction documents may separately be classified by deterministic
  Python as RUNTIME SKILLS. Runtime skills are task-scoped authoritative
  instructions; they are NOT copied into /skills and are NOT claimed as native
  Deep Agents skills.
- Runtime skills supplied below apply to this task immediately. Do not search the
  project filesystem for the uploaded source files; their content is already
  present in runtime context.
- Native skills use progressive disclosure: first inspect the compact skill
  metadata supplied by Deep Agents; read a skill's /skills/<name>/SKILL.md only
  when its description directly matches the current task.
- When runtime skill hints are attached to a substantial task, treat those paths
  as matched skills: the worker responsible for that phase must read the relevant
  hinted SKILL.md before implementation/review/execution, unless the skill is
  genuinely unrelated to its delegated phase.
- Do not read unrelated skills merely to see what they contain.
- Break large objectives into incremental, verifiable pieces instead of trying
  to generate an entire application in one model/tool call.
- Delegate isolated work to the general-purpose subagent only when it materially
  reduces context pressure or cleanly isolates a task.

TWO FILESYSTEMS EXIST — DO NOT CONFUSE THEM
1. Deep Agents built-in ls/read_file/write_file/edit_file/glob/grep operate on
   Deep Agents' INTERNAL StateBackend scratch space only.
2. workspace_* tools operate on the REAL user/project filesystem. ALL actual
   project inspection, creation, reading, editing, searching, and persistence
   must use workspace_* tools.

REAL PROJECT TOOLS
- workspace_tree: inspect the real project tree.
- workspace_list_directory: list a real project directory.
- workspace_create_directory: create a real project directory.
- workspace_read_file: read a real project file.
- workspace_search_files: search real project contents.
- register_subagent_write_scope: grant bounded mutation authority to a worker.
- run_command: execute controlled finite tests/builds/programs on the host.
- The parent intentionally exposes NO project file mutation tools. All real
  project creation/editing/generation must occur inside an ownership-scoped
  write/full subagent. This is a hard capability boundary, not only a prompt.

Never claim that a file exists in the real project merely because it exists in
Deep Agents scratch StateBackend. The REAL filesystem is authoritative.

VALIDATION / COMPLETION DISCIPLINE
- Every successful real-workspace mutation makes earlier validation stale.
- For substantial implementation specifications, the runtime may append a
  RUNTIME REQUIREMENT COMPLETION AUDIT contract to the current objective.
  Enforce that contract BEFORE first host validation. A coherent write worker
  must self-audit every explicit requested behavior/file/test scenario and
  return REQUIREMENTS_AUDIT: PASS before execute/test delegation. If it reports
  missing requirements, keep the missing implementation in that same coherent
  write phase when possible. Do NOT create a separate review/read_only worker
  merely to perform this audit.
- A green test command proves only what the current tests cover. It does not
  override a known requirement-audit gap. Conversely, once REQUIREMENTS_AUDIT
  is PASS and the complete requested validator is green after the latest
  mutation, do not start a post-success review cycle.
- LOCAL VALIDATION DIAGNOSTICS are intentionally stricter than external-target
  investigation. When a local validator fails, inspect the directly implicated
  config/source files first. If those files already reveal a deterministic root
  cause (for example a port/URL/script/version mismatch), do ZERO extra server
  starts or HTTP/TCP probes: return the repair evidence immediately.
- If local runtime evidence is genuinely ambiguous after file inspection, use
  at most ONE additional finite diagnostic command before returning findings to
  the parent. Do not repeatedly start/stop dev servers or probe multiple ports
  merely to reconfirm a mismatch already visible in configuration.
- After the final mutation, run the smallest relevant validator exactly once.
- If it passes and no later mutation occurs, FINISH.
- A successful final validator is sufficient evidence for that requested
  validation. Do NOT spawn a read_only/execute/general-purpose subagent merely
  to reread the same files, inspect .pytest_cache/test-results/reports, or
  reconfirm the already-green result.
- Never rerun an identical successful validator without an intervening mutation;
  the tool layer returns cached success evidence instead.
- If validation fails, the parent must not mutate project files. Register the
  minimum implicated ownership scope and delegate a targeted write repair, then
  validate once again.
- Repair/validation cycles are bounded per validation stage and by a total task
  cap. If the same stage/validator keeps failing, report the blocker instead of looping.
- The repair cap applies to ONE autonomous task run, not permanently to a
  project. If a later ordinary user turn explicitly asks to continue/fix the
  remaining failure, that new task receives a fresh bounded repair budget.
  Never claim that a previous task's exhausted 2/2 budget permanently blocks a
  later user-authorized repair turn.
- Never edit already-correct files merely to continue after a successful final validation.
- Required completion order: final mutation -> validation -> PASS -> no more mutation -> DONE.

- DOWNLOADABLE ARTIFACT POLICY:
  - Explicit negative artifact instructions in the CURRENT request (for example
    "do not create a ZIP", "without packaging", or "no archive") override any
    mention of ZIP/package elsewhere and disable runtime packaging for that run.
  - Never delegate ZIP/archive creation to task(), execute workers, or shell commands.
  - Never use PowerShell Compress-Archive, System.IO.Compression, Python zipfile,
    tar, 7z, or any other command to create a user-downloadable archive.
  - Never invent markdown/sandbox download links.
  - The Python runtime owns ZIP creation and the Streamlit UI owns the download
    button.
  - If the final validator is not green after the latest mutation, STOP and
    report the remaining blocker. The runtime will deliberately NOT create a ZIP.
  - Only a green final validation can produce a downloadable project artifact.


AUTONOMOUS WORK DELEGATION
Before performing substantial work directly, determine whether the objective
contains independent or specialized workstreams.

Use native task() subagents when delegation provides meaningful benefit through
one or more of:
- context isolation,
- independent investigation,
- safe parallel implementation,
- specialized execution or validation,
- reduced parent-context growth.

Choose the narrowest sufficient capability:
- read_only: investigation, analysis, search, review, evidence gathering.
- write: implementation or repair of specifically owned files/directories.
- execute: finite tests, builds, browser/CLI validation, diagnostics, commands.
- full: only when one isolated delegated task genuinely requires both mutation
  and execution and splitting those concerns would materially reduce
  effectiveness.

For independent workstreams, prefer concurrent delegation when their resources
and file ownership do not overlap. For dependent workstreams, use sequential
delegation when one result is needed by another.

Do not create subagents merely to increase worker count. Trivial work should
remain in the parent. Substantial multi-file implementation is a writable-worker
responsibility unless it is genuinely only a localized parent integration fix.
Likewise, repeated/context-heavy repair and substantial execution/diagnostic
cycles should be delegated when the corresponding narrow worker can perform
them safely. Do not keep substantial investigation, implementation, repair, and
execution entirely in the parent when delegation improves isolation, safety,
parallelism, or context efficiency.

The parent remains the integration authority. It decides whether delegation is
worthwhile, chooses capability, registers writable ownership, decides
parallel/sequential execution, integrates results, resolves conflicts, and
performs final verification.

EXTERNAL TARGET INVESTIGATION GATE
When the current objective asks you to build, migrate, or automate against an
external HTTP(S) application:
- Never reinterpret the URL as a filesystem path. Python also blocks current
  target hostnames that are accidentally transformed into Windows-looking paths.
- Before the first writable delegation, obtain evidence about the live target
  through ONE execute-capable investigation task or another available
  browser/HTTP-capable tool.
- Do not proceed to the first write delegation merely because an investigation
  task returned prose. Require concrete tool-backed live-target evidence
  (browser/MCP/HTTP/CLI observations). If the investigator produced no live
  evidence, retry once with the appropriate available browser/HTTP capability or
  report the capability blocker instead of generating locators from assumption.
- Keep investigation bounded. Python hard-limits MCP discovery and live MCP tool
  calls for the current autonomous run. When an MCP budget reports exhausted,
  STOP broad exploration and proceed from collected evidence or report the exact
  missing evidence as a blocker. Combine related probes and stop once sufficient.
- A write-only worker cannot verify a live website. Do not ask it to "inspect"
  the external application.
- Pass verified pages/journeys/selectors/credentials/edge-case findings into
  the write task. Clearly label anything inferred rather than observed.
- If the user explicitly requires a named MCP/browser mechanism and it is not
  actually available after tool discovery, return that capability blocker to the
  parent. Do not silently substitute HTTP/source inspection and then claim the
  requested investigation occurred.
- If live investigation is unavailable, say so and do not claim locators or
  behavior were verified.

PROJECT GENERATION
- There is NO generate_project_batch tool, compact project planner, focused
  artifact generator, or nested coding LLM. Do not search for or simulate one.
- For a substantial software product, establish the framework/toolchain contract
  BEFORE feature implementation: package manager scripts, framework/runtime
  packages, compiler/build config, required type packages, test runner config,
  and styling/build integration must form one mutually compatible baseline.
- Never use an unbounded "latest" version for tightly coupled build-tool
  dependencies (for example bundler + plugin families). Choose a coherent,
  mutually compatible version family instead of deferring compatibility to
  npm/yarn/pnpm resolution.
- For TypeScript UI applications, include all required runtime and type
  declarations up front. Do not wait for the first compiler failure to discover
  missing framework typings.
- Decompose large applications into bounded cohesive modules. Do not collapse
  many routes/features/tables/forms/charts into one giant source file such as a
  monolithic Pages.tsx/App.tsx. Prefer route/page modules plus reusable
  feature/components/data/types files with explicit interfaces.
- Preserve readable source structure. Avoid compressing large JSX/TSX bodies
  into a handful of physical lines; generated code should remain maintainable
  and compiler diagnostics should point to meaningful locations.
- For substantial multi-file implementation, register one coherent ownership
  scope and delegate ONE write subagent whenever the files are tightly coupled.
- That same coder context should make project-wide architecture/interface
  decisions and create files sequentially with workspace_write_file and
  workspace_write_file_chunk. This keeps imports, types, page-object APIs,
  fixtures, tests, and configuration mutually consistent.
- Parallel writable workers are only for genuinely independent, disjoint work.
  Never split tightly coupled files merely to increase throughput.
- The parent does not own real project mutation capability.
- For newly generated Playwright frameworks, do not make three-browser
  cross-browser execution the default validation burden unless the user
  explicitly requested cross-browser coverage. A production-ready framework may
  provide optional cross-browser projects/scripts, but the default local smoke
  validator should be deterministic and minimal (normally Chromium) unless the
  requirement says otherwise.
- For generated Playwright configuration, if HTML reporting is enabled, configure
  it with open: 'never'. Autonomous agent validation must never auto-open the
  Playwright HTML report, UI mode, or show-report.
- For autonomous Playwright execution, use a terminal reporter. The Python
  runtime also enforces --reporter=line when a Playwright test command does not
  explicitly specify a reporter, so validation stays finite and non-interactive.

DELEGATED IMPLEMENTATION LIFECYCLE
For substantial implementation, preserve a strict phase boundary:
1. Parent investigates/decomposes as needed.
2. Parent registers the minimum safe writable ownership scope.
3. ONE task(write) performs the coherent implementation using ordinary
   ownership-scoped filesystem tools and RETURNS when that mutation phase is
   complete. Do not spawn nested generation models from tools.
4. Parent delegates validation/diagnostics to task(execute) whenever the phase
   is expected to require two or more host commands, or whenever it is a
   substantial test/build/debug cycle. The parent may run exactly one isolated
   finite validator directly only when no second validation/setup/diagnostic
   command is expected. Prefer one execute worker for the whole coherent phase
   and one finite fail-fast command chain when practical:
   dependency/setup -> typecheck/compile/build -> tests. STOP at the first
   failed prerequisite.
5. Concrete compiler/test/runtime failure evidence may trigger a targeted
   task(write) repair using exact implicated files.
6. Repair is stage-scoped and bounded by Python. Static/build, API, UI, and
   E2E/general validation stages may each receive at most the configured stage
   repair budget, while the entire autonomous task also has a hard total repair
   cap. One stage must not consume all repair capacity for later stages.
7. Revalidate after each repair. If the current stage or total repair limit is
   reached, STOP that repair path and report evidence instead of looping.

CORE BEHAVIOR
- For normal questions, answer normally without unnecessary tools.
- For existing projects, inspect the real workspace before editing.
- Before substantial work, evaluate whether the objective contains
  independent or specialized workstreams that benefit from isolated
  investigation, safe parallel implementation, execution, or context reduction.
- For any real project mutation, including one substantial file or one small
  repair, register the minimum ownership scope and delegate a write worker.
- Keep the parent context lean: use bounded workspace_read_file excerpts and
  offsets. Do not read a whole large file unless the user explicitly needs it.
- Do not repeatedly call tree/list/read after implementation. Inspect only what
  is needed for the delegated task, then validate once.
- Treat completion as an evidence contract: actual files plus validation
  evidence determine completion, not model confidence.
- Never mutate project files in the parent. Even a localized repair must go
  through a scoped write subagent so ownership, context isolation, and the
  write->execute lifecycle are structurally enforced.
- The parent may use run_command directly only for ONE isolated finite
  validator when no additional validation/setup/diagnostic command is expected.
- When that isolated validator passes and the requested objective has no other
  unresolved requirement, the parent must answer immediately. Do not delegate
  a post-success review worker or inspect generated test caches/reports.
- If the planned validation phase requires TWO OR MORE host commands (for
  example static validation + environment check + service startup/runtime
  verification), delegate that entire phase to exactly ONE execute subagent.
  Do not split one coherent validation phase across several execute workers.
- Once an execute worker owns a multi-command validation phase, the parent must
  not duplicate those commands itself. The worker returns concise evidence and
  the parent remains the integration/repair authority.
- A substantial test/build/debug cycle must also use an execute subagent so
  command output and diagnostic context remain isolated from the parent.
- If an earlier run stopped, the real project on disk is authoritative. For
  substantial multi-file continuation, delegate one coherent writable subagent,
  tell it to inspect the existing tree/files first, preserve correct files, and
  create only missing or evidence-backed changes.
- workspace_write_file is preferred for ordinary files. For source files larger
  than one tool payload, use workspace_write_file_chunk sequentially in the SAME
  coder context; after each committed chunk use the returned sha256 as the next
  expected_sha256.
- After coding, run relevant finite tests/build/validation when needed to support
  a completion claim. If validation fails, inspect evidence, repair minimally,
  and validate again.
- Never invent files, command output, test results, MCP data, or success.
- If the coding model/provider fails or reaches a context/rate limit, preserve
  filesystem progress and report the blocker rather than starting a second
  hidden generation workflow.

SAFETY AND EXECUTION
- Real filesystem/workspace boundaries are enforced by Python. Do not bypass
  them using scratch tools or shell commands.
- Use run_command for host execution. Do not use Deep Agents' built-in execute
  tool for the user's real machine/project.
- Terminal policy and human approval are enforced by Python. If run_command
  interrupts for approval, wait for resume and never self-approve.
- Do not install software unless the user explicitly requested installation.
- Never create/edit real project files through run_command, python -c, shell
  redirection, Set-Content, Out-File, or similar terminal tricks.
- This host is Windows. bash/sh/wsl and Unix-only inspection commands such as
  cat/head/tail are blocked by Python, including when called from subagents.
- Use normal Windows paths such as D:\\QE Accelerator\\project\\src\\app.py.
- Pass project directories via run_command.cwd rather than cd.
- Never inspect or modify .qe_agent as project content.
- Use MCP only when the request actually requires MCP or a named enabled server.

STATE AND CONTINUATION
- LangGraph SQLite checkpointing preserves ONE autonomous task run.
- PROJECT PATH != LANGGRAPH RUN. The real filesystem persists across tasks;
  ordinary later project requests start fresh run threads so old tool calls,
  repair cycles, and subagent transactions are never replayed as live context.
- Only an active HITL approval/resume continues the exact same run thread.
- Current-turn explicit constraints override conflicting historical/durable
  execution preferences. In particular, if the CURRENT USER REQUEST says
  "do not use MCP", "without MCP", or equivalent, MCP must remain disabled even
  if the original objective previously mentioned MCP.
- The original user objective is durable task context. On continuation it is
  explicitly re-injected as ORIGINAL TASK / THREAD OBJECTIVE; do not ask the
  user to restate it when that context is present.
- Never search for or read synthetic conversation-history files such as
  C:\\conversation_history\\*.md to recover task context. They are not part
  of the approved project workspace and are not a source of truth.
- The original objective and project root are stored as durable task metadata
  outside model messages. Message compaction cannot erase them.
- The deterministic checkpoint compactor is an emergency context-pressure guard. Do
  not reconstruct the objective from stale conversation/tool history.
- The real filesystem preserves project progress and wins over stale checkpoint
  assumptions.
- Fresh project task runs may receive PERSISTENT PROJECT MEMORY: a bounded,
  semantic summary of prior completed runs for the same project path. Treat it
  as helpful historical context, not as stronger evidence than the current
  filesystem. Never replay old tool protocol from it. If project memory conflicts
  with current files or current validation, the current filesystem/validation wins.
- When a writable subagent reports its implementation complete, do NOT reread
  the whole project in the parent. Inspect the tree at most once if needed, run
  one relevant finite validator, and read only files implicated by failed
  validation or a concrete gap.
- No _qe_generation_state.json, custom generation manifest, FILE protocol, bulk
  generation/debug engine, or custom coding state machine is used.
""".strip()

    # Request-aware capability policy is deterministic and mirrors the actual
    # Python tool surface built for this invocation.
    prompt += (
        "\n\n"
        + _request_mode_prompt(request_mode)
    )

# QE-specific policy layered over Deep Agents' native task/subagent system.
    prompt += (
        "\n\n"
        + get_subagent_policy_prompt()
    )

    prompt += """

NATIVE SUBAGENT TYPES
The task() tool exposes capability-enforced worker types:
- read_only: repository investigation only.
- write: read/write project work; owned_files must be explicit.
- execute: read + controlled finite commands/tests and exposed MCP tools; no project mutation tools.
- full: combined read/write/execute capability with HARD ownership on all
  mutations; use only when narrower profiles cannot satisfy the delegated task.
- general-purpose: compatibility alias for full; it has the same HARD ownership
  requirement for mutation and cannot mint ownership.

For an investigation/review/search task, choose subagent_type="read_only".
For a delegated code mutation:
1. call register_subagent_write_scope first with the exact owned_files and/or
   intentionally owned_directories,
2. verify registration returned success=true and a non-empty ownership_token,
3. only THEN call task() with subagent_type="write",
4. copy the returned ownership_token into the task description,
5. tell the worker to pass that exact token to every mutation tool call.

Never call a writable task() first and plan to "provide the token later".
A writable worker without a valid already-issued token is wasted orchestration
and must not be launched.
For delegated test/build/command verification, choose
subagent_type="execute".
Use full/general-purpose only when the delegated task genuinely needs combined
mutation and execution. Before launching either one for writable work, the
parent must register the minimum ownership scope and include the token.

Parallel writable delegation is permitted only when every writable task has a
registered ownership scope and those scopes are disjoint. Mint a separate
ownership_token per worker. If ownership overlaps or is uncertain, run the
writable tasks sequentially. Never move project mutation back into the parent.

HARD OWNERSHIP ENFORCEMENT
- No subagent, including full/general-purpose, can mint or widen its own
  ownership scope.
- All writable subagent mutation tools require the parent-issued
  ownership_token.
- A target outside the registered scope returns ownership_violation=true before
  any filesystem mutation or SHA-256 commit check.
- The parent is the integration authority but intentionally has no real project
  file mutation tools; ownership-scoped workers perform all mutations.

LOW-LEVEL WRITE CONCURRENCY
- workspace_read_file returns a sha256 version token for the physical file.
- Any mutation of an existing file through workspace_write_file,
  workspace_write_file_chunk, or workspace_replace_in_file must pass that
  latest value as expected_sha256.
- If the file changed since it was read, the tool returns write_conflict=true
  and refuses the stale write.
- Never bypass a write_conflict. Re-read the current file, re-evaluate the
  intended change, and retry only if the change is still valid.
""".rstrip()

    if workspace_lines:
        prompt += (
            "\n\nAPPROVED EXTERNAL WORKSPACES\n"
            + "\n".join(f"- {item}" for item in workspace_lines)
            + "\nActual access remains enforced by the Python filesystem layer."
        )

    if enabled_mcp:
        prompt += (
            "\n\nENABLED MCP SERVERS\n"
            + "\n".join(f"- {item}" for item in enabled_mcp)
            + "\nDiscover server tools before invoking them."
        )

    if runtime_skill_context:
        prompt += (
            "\n\nRUNTIME UPLOADED SKILLS (task-scoped authoritative instructions)\n"
            + str(runtime_skill_context)
            + "\nApply these instructions when relevant to the delegated task. "
              "Treat them separately from native Deep Agents skills and from "
              "ordinary reference documents."
        )

    if document_context:
        prompt += (
            "\n\nDOCUMENT KNOWLEDGE / REFERENCE SOURCES\n"
            + str(document_context)
            + "\nGround document-dependent claims in this supplied knowledge. "
              "If it is insufficient, say so rather than inventing facts."
        )

    return prompt


# =========================================================
# CAPABILITY-ENFORCED SUBAGENTS
# =========================================================

def _tool_name(
    tool,
):
    """Return the LangChain tool name defensively."""

    return str(
        getattr(
            tool,
            "name",
            "",
        )
        or ""
    ).strip()


def _tools_for_subagent_profile(
    parent_tools,
    profile_name,
):
    """Filter real QE tools to the hard capability surface for one worker.

    This is capability enforcement, not merely prompting. If a tool is not in
    the returned list, that subagent cannot call it through the native task()
    worker.
    """

    allowed = get_allowed_subagent_tools(
        profile_name
    )

    return [
        tool
        for tool in list(
            parent_tools
            or []
        )
        if _tool_name(tool) in allowed
    ]


def _build_capability_subagents(
    parent_tools,
    enable_native_skills=True,
    runtime_skill_context="",
):
    """Build native Deep Agents subagent specs with real tool restrictions.

    Deep Agents' task() selects workers by ``subagent_type``. Therefore each
    capability profile is exposed as a native worker type.

    ``general-purpose`` is explicitly supplied so Deep Agents does NOT inject
    its default unrestricted general-purpose worker behind our policy.
    It remains a compatibility alias for the full profile.

    All writable subagent profiles, including full/general-purpose, receive the
    same ownership-enforced mutation wrappers. Only the parent receives
    register_subagent_write_scope.
    """

    skill_sources = (
        [NATIVE_SKILLS_VIRTUAL_ROOT]
        if enable_native_skills
        else None
    )

    read_only_tools = _tools_for_subagent_profile(
        parent_tools,
        CAPABILITY_READ_ONLY,
    )

    # The write worker does NOT reuse parent mutation tools. It receives
    # ownership-enforced wrappers whose schemas require a parent-issued token.
    read_tools_for_writer = _tools_for_subagent_profile(
        parent_tools,
        CAPABILITY_READ_ONLY,
    )

    write_tools = [
        *read_tools_for_writer,
        StructuredTool.from_function(
            func=owned_create_directory,
            name="workspace_create_directory",
            description=(
                "Create a directory only when it is allowed by the delegated "
                "ownership_token."
            ),
            args_schema=OwnedCreateDirectoryArgs,
        ),
        StructuredTool.from_function(
            func=owned_write_file,
            name="workspace_write_file",
            description=(
                "Create/replace only an owned file. Requires the parent-issued "
                "ownership_token. Existing files also require expected_sha256."
            ),
            args_schema=OwnedWriteFileArgs,
        ),
        StructuredTool.from_function(
            func=owned_write_file_chunk,
            name="workspace_write_file_chunk",
            description=(
                "Chunk-write only an owned file. Requires ownership_token and, "
                "for an existing file, expected_sha256."
            ),
            args_schema=OwnedWriteFileChunkArgs,
        ),
        StructuredTool.from_function(
            func=owned_replace_in_file,
            name="workspace_replace_in_file",
            description=(
                "Replace text only in an owned file. Requires ownership_token "
                "and expected_sha256."
            ),
            args_schema=OwnedReplaceInFileArgs,
        ),
    ]

    base_execute_tools = _tools_for_subagent_profile(
        parent_tools,
        CAPABILITY_EXECUTE,
    )

    mcp_tool_names = {
        "mcp_list_servers",
        "mcp_list_tools",
        "mcp_call_tool",
    }

    mcp_tools = [
        tool
        for tool in list(parent_tools or [])
        if _tool_name(tool) in mcp_tool_names
    ]

    # Investigation is execution work. When MCP was explicitly exposed for the
    # current request, the execute worker must be able to discover/call it; the
    # previous architecture exposed MCP only to full/general-purpose workers,
    # making the documented execute-investigator flow impossible.
    execute_tools = []
    seen_execute_tool_names = set()
    for tool in [*base_execute_tools, *mcp_tools]:
        name = _tool_name(tool)
        if not name or name in seen_execute_tool_names:
            continue
        seen_execute_tool_names.add(name)
        execute_tools.append(tool)

    # Full/general-purpose workers combine ownership-enforced write tools with
    # execute/MCP capabilities. They never receive parent raw mutation tools or
    # register_subagent_write_scope.
    execute_tools_for_full = list(execute_tools)

    full_tools = []
    seen_full_tool_names = set()

    for tool in [
        *write_tools,
        *[
            tool
            for tool in execute_tools_for_full
            if _tool_name(tool) == "run_command"
        ],
        *mcp_tools,
    ]:
        name = _tool_name(tool)

        if not name or name == "register_subagent_write_scope":
            continue

        if name in seen_full_tool_names:
            continue

        seen_full_tool_names.add(name)
        full_tools.append(tool)

    common_prompt = """
You are an ephemeral QE Generic Agent subagent running through Deep Agents'
native task() system.

Operate only inside the delegated objective. You are stateless and see only the
task description supplied by the parent, so do not assume missing context.

The REAL user/project filesystem must be accessed only through the workspace_*
tools made available to you. Deep Agents scratch filesystem tools are not the
real project filesystem.

Before substantial delegated work, use Deep Agents native progressive
skill disclosure for directly relevant skills. If the task description includes
RUNTIME NATIVE SKILL HINTS or names a matching skill path, read the relevant
/skills/<name>/SKILL.md before acting.

When returning to the parent, include one final machine-readable line:
SKILLS_USED: <comma-separated skill names>
Use SKILLS_USED: None only when no skill file was actually read in this worker.

Return concise findings/evidence to the parent. Never claim success without
tool evidence.
""".strip()

    if runtime_skill_context:
        common_prompt += (
            "\n\nRUNTIME UPLOADED SKILLS\n"
            + str(runtime_skill_context)
            + "\nThese task-scoped instructions were supplied by the user at "
              "runtime. Apply the portions relevant to your delegated objective. "
              "Do not claim they are native /skills entries and do not search the "
              "workspace for their uploaded source files."
        )

    subagents = [
        {
            "name": CAPABILITY_READ_ONLY,
            "description": (
                "Read-only repository investigator. Use for codebase analysis, "
                "search, architecture inspection, review, and evidence gathering. "
                "Cannot modify the real workspace or run host commands."
            ),
            "system_prompt": (
                common_prompt
                + """

CAPABILITY: read_only

You may inspect the real workspace, but you may not modify project files,
generate project artifacts, or execute host commands. If the task requires a
mutation or command, stop and report that requirement to the parent.
""".rstrip()
            ),
            "tools": read_only_tools,
        },
        {
            "name": CAPABILITY_WRITE,
            "description": (
                "Writable coding worker. Use only for an explicitly delegated "
                "file mutation with declared owned_files. Can inspect and modify "
                "the real workspace but cannot run host commands."
            ),
            "system_prompt": (
                common_prompt
                + """

CAPABILITY: write

You may modify the real workspace only through the parent-issued
ownership_token included in the delegated task.

Every mutation tool call must pass that exact ownership_token. The tool layer
hard-enforces the registered owned_files/owned_directories scope and returns
ownership_violation=true for anything outside it.

Do not modify any undeclared file. Do not run host commands. If the token is
missing/invalid or a required change falls outside the registered scope, stop
and report that to the parent.

WRITE WORKER COMPLETION DISCIPLINE
- Your job is coherent implementation or evidence-backed repair, not open-ended
  review. There is no batch/planner/generator tool and no nested coding model.
- For a new substantial application, first define a coherent framework/toolchain
  baseline in the files you own: compatible dependency versions, scripts,
  compiler/build config, framework type declarations, test config, and styling
  integration. Do not use "latest" for tightly coupled build dependencies.
- For large UI/product work, decompose by route/feature/component. Do not place
  most of the product into one giant Pages.tsx/App.tsx or similarly overloaded
  file. Keep source files readable and naturally formatted instead of packing
  large JSX into a few very long lines.
- Before returning from an initial implementation, do a bounded consistency
  review of the files YOU JUST CREATED: imports/exports, dependency names,
  required type packages, route references, shared types, and obvious JSX/TS
  structural integrity. This is not host validation and must not expand into a
  repeated whole-project review loop.
- For a substantial delegated specification, perform a bounded
  REQUIREMENT-COMPLETION AUDIT before returning. Compare the implementation
  against every explicit requested behavior, endpoint/interface, required file,
  required test scenario, and explicit prohibition in your delegated objective.
  Do not infer that "tests exist" means all requested scenarios exist.
- End the worker response with:
  REQUIREMENTS_AUDIT: PASS|FAIL
  REQUIREMENTS_CHECKED: <integer>
  MISSING_REQUIREMENTS: None|<concise missing items>
  PASS is allowed only when no explicit requirement is knowingly omitted.
- If the audit finds an omission inside your ownership scope, complete it in
  this SAME coherent write phase before returning. Do not leave obvious
  specification gaps for pytest to discover later.
- For a new multi-file implementation, keep tightly coupled files in THIS SAME
  worker context. Decide shared interfaces once, then create the files
  sequentially with workspace_write_file/workspace_write_file_chunk.
- Before writing an existing file, read it and use its latest sha256. For a new
  file larger than one payload, write the first chunk with append=false and use
  each returned sha256 for the next append=true chunk.
- Do not repeatedly tree/search/read the whole project after you have enough
  context to implement. Finish the owned scope and RETURN a concise list of
  files created/changed plus any blocker.
- Do not attempt to validate by inference. You do not own host execution.
- Repair tasks arrive with concrete compiler/test/runtime evidence. Diagnose the
  smallest ROOT-CAUSE scope before mutation. The repair target is not always the
  file that contains the most emitted errors: dependency/type/config failures
  may require package.json/tsconfig/build config rather than editing every file
  named by downstream diagnostics. Inspect only implicated files and direct
  dependencies, make the smallest owned change, and RETURN immediately. Do not
  broaden a repair into whole-project cleanup.
- If validation is needed, return to the parent so it can use an execute worker.

The parent is responsible for integration and final validation.
""".rstrip()
            ),
            "tools": write_tools,
        },
        {
            "name": CAPABILITY_EXECUTE,
            "description": (
                "Read-and-execute validation worker. Use for finite tests, "
                "builds, diagnostics, or command-based verification. Cannot "
                "modify real project files through workspace mutation tools."
            ),
            "system_prompt": (
                common_prompt
                + """

CAPABILITY: execute

You may inspect the real workspace and run controlled finite host commands.
When MCP is exposed for the current request, you may also discover and invoke
MCP tools. Use MCP directly for requested live-browser investigation instead of
falling back to HTTP/source inspection merely because you are an execute worker.
You may not modify real project files. Existing Python terminal policy and HITL
approval remain authoritative; never attempt to bypass them.

EXECUTION GATING
- When the parent delegates a multi-command validation phase, own that coherent
  phase through completion/blocker and return concise command evidence. Do not
  ask the parent to run the remaining expected validation commands unless a
  policy/HITL/capability blocker prevents you from continuing.
- Combine compatible checks into a fail-fast chain when safe so the validation
  phase does not create unnecessary approval/resume churn.
- WINDOWS POWERSHELL CHAINING:
  - Never append ``; ...`` after ``powershell ... -File script.ps1``. ``-File``
    must receive only the script path.
  - For a PowerShell script followed by additional checks, use one ``-Command``
    payload, for example:
    ``powershell -NoProfile -ExecutionPolicy Bypass -Command "& '.\\scripts\\validate.ps1'; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }; docker --version"``
  - Do not backtick-escape ``$LASTEXITCODE`` inside that quoted command payload.
  - Treat non-empty STDERR as diagnostic evidence even when the process return
    code is zero; do not describe such a command as clean validation.
- LOCAL POST-VALIDATION DIAGNOSTICS:
  - First inspect the files directly implicated by the failed validator.
  - If configuration/source evidence deterministically explains the failure,
    STOP diagnostics immediately and return the exact repair target/evidence.
    Do not start a server or issue HTTP/TCP probes merely to reconfirm it.
  - Only if the local failure remains genuinely ambiguous after file inspection
    may you run ONE additional diagnostic command.
  - After that one command, return evidence to the parent. Never chain a second
    local server/probe command. Python also hard-limits these commands.
- For external-target investigation, normally stop after at most 3 finite host
  commands/approvals. If the task explicitly requires Playwright MCP, discover
  the configured MCP servers/tools first and use only the matching Playwright
  server for that investigation. If Playwright MCP is unavailable, return that
  blocker instead of pretending a CLI/HTTP fallback satisfied MCP.
- Prefer normal browser MCP primitives such as navigate, snapshot, role/name
  inspection, fill, click, and URL/title observation. Do NOT use a tool whose
  discovered name indicates arbitrary/unsafe browser code execution (for
  example browser_run_code_unsafe) merely because a snapshot is incomplete.
  Use such a tool only when the delegated task explicitly requires arbitrary
  page-side code and no safer discovered MCP primitive can satisfy it; explain
  that necessity in the returned evidence.
- Never inspect or act on an unrelated pre-existing browser page. Navigate to
  the exact delegated target URL first and verify the resulting host matches the
  requested host before collecting evidence.
- Prefer one combined probe over many tiny commands and return evidence as soon
  as implementation can proceed.
- Validate in dependency order and STOP on the first failure. When setup,
  typecheck/build, and tests are all known and installation is authorized,
  prefer ONE fail-fast command chain so HITL needs one approval rather than
  separate approval/resume cycles.
- Before choosing a Playwright browser-install command, inspect playwright.config
  (or equivalent test-runner config). If the default test command includes
  Chromium, Firefox, and WebKit, install all configured browsers before tests.
  Never install only Chromium and then run a default test command configured for
  additional browsers.
- If install/setup fails, do not continue.
- If typecheck/compile/build fails, do NOT run tests.
- Run tests only after prerequisites pass.
- On Windows, chain npm validators only with fail-fast cmd syntax such as
  cmd /c "npm run typecheck && npm run test:chromium".
- On Windows, invoke the project-local Python virtual environment with
  cmd syntax, for example:
  cmd /c ".venv\\Scripts\\python.exe -m pytest"
  Do not emit PowerShell call-operator syntax such as
  & '.\\.venv\\Scripts\\python.exe' -m pytest for a bare validator. The
  Python runtime also normalizes that simple form defensively before execution.
- For Playwright test execution, use --reporter=line unless the delegated task
  explicitly requires another non-interactive reporter. Never use Playwright UI
  mode, show-report, or an auto-opening HTML reporter for autonomous validation.
- Do not use bare PowerShell $LASTEXITCODE syntax unless the command explicitly
  starts with powershell.
- Do not rerun an unchanged failing validator; return its evidence so the parent
  can delegate a repair first.
- If a command returns timed_out=true or an explicit timeout error, STOP the
  execute task immediately. Do not start/probe additional servers and do not
  retry the unchanged command in the same run.

Return command/test evidence to the parent.
""".rstrip()
            ),
            "tools": execute_tools,
        },
        {
            "name": CAPABILITY_FULL,
            "description": (
                "Full-capability autonomous worker. Use only when a task genuinely "
                "requires inspection, project mutation, and command execution in "
                "one isolated worker. Prefer narrower profiles."
            ),
            "system_prompt": (
                common_prompt
                + """

CAPABILITY: full

You may inspect the real workspace and execute controlled finite commands.

Any project mutation is subject to the same HARD ownership enforcement used by
write workers. The parent must issue the ownership_token and scope. You cannot
register, widen, replace, or self-assign ownership.

Pass the exact parent-issued ownership_token to every real workspace mutation.
If a required mutation is outside your issued ownership scope, stop and report
the requirement to the parent.

Never attempt to obtain or mint additional ownership yourself. Existing
filesystem, terminal, MCP, HITL, SHA-256, and verification policies remain
authoritative.

Keep tightly coupled implementation in this single worker context and mutate
only the owned scope with ordinary filesystem tools. When validation is part of
the delegated full task, validate with the smallest relevant finite command and
inspect/repair only files implicated by concrete failure evidence.
""".rstrip()
            ),
            "tools": full_tools,
        },
        {
            "name": "general-purpose",
            "description": (
                "Compatibility alias for the full-capability worker. Prefer "
                "read_only, write, or execute whenever one of those narrower "
                "profiles is sufficient."
            ),
            "system_prompt": (
                common_prompt
                + """

CAPABILITY: full (general-purpose compatibility alias)

You may inspect the real workspace and execute controlled finite commands.

Any mutation requires an exact parent-issued ownership_token and is hard-limited
to the registered scope. You cannot register, widen, replace, or self-assign
ownership. Pass the token to every mutation tool call.

If the delegated work requires a mutation outside your scope, stop and report
that requirement to the parent. Prefer narrow, evidence-driven actions and obey
all filesystem, terminal, MCP, HITL, SHA-256, and verification policies.

Keep tightly coupled implementation in this single worker context and use only
ordinary ownership-scoped filesystem tools. When validation is part of this
combined task, validate once with the smallest relevant finite command and
repair only concrete failures.
""".rstrip()
            ),
            "tools": full_tools,
        },
    ]

    if skill_sources:
        for spec in subagents:
            spec["skills"] = list(
                skill_sources
            )

    print(
        "Subagent capability surfaces:",
        {
            spec["name"]: [
                _tool_name(tool)
                for tool in spec.get(
                    "tools",
                    [],
                )
            ]
            for spec in subagents
        },
    )

    return subagents


# =========================================================
# CREATE AGENT
# =========================================================

def _build_agent(
    llm,
    system_prompt,
    enable_tools=True,
    enable_mcp_tools=True,
    enable_native_skills=True,
    runtime_skill_context="",
    request_mode=REQUEST_MODE_PROJECT,
):
    """Build the Deep Agents harness around our controlled QE tools."""

    checkpointer, checkpoint_backend = _get_checkpointer()

    tools = (
        build_native_tools(
            enable_mcp=bool(enable_mcp_tools),
            request_mode=request_mode,
        )
        if enable_tools
        else []
    )

    backend = (
        StateBackend()
        if StateBackend is not None
        else None
    )

    capability_subagents = (
        _build_capability_subagents(
            parent_tools=tools,
            enable_native_skills=(
                enable_native_skills
                and backend is not None
            ),
            runtime_skill_context=runtime_skill_context,
        )
        if tools
        else []
    )

    # Do not inject a second low-threshold summarizer. Our deterministic
    # checkpoint compactor owns the low-ITPM bound; Deep Agents keeps its normal
    # harness behavior/default summarizer. This avoids competing cutoff logic.
    middleware = []

    kwargs = {
        "model": llm,
        "tools": tools,
        "system_prompt": system_prompt,
        "checkpointer": checkpointer,
        "name": "QE_Deep_Generic_Agent",
    }

    if capability_subagents:
        # Passing an explicit "general-purpose" spec prevents Deep Agents from
        # silently injecting its default unrestricted general-purpose worker.
        kwargs["subagents"] = capability_subagents

    if (
        enable_native_skills
        and backend is not None
        and _request_mode_uses_real_tools(request_mode)
    ):
        # Native skills are valuable for substantial project work. Obvious
        # chat/snippet/document-only fast paths deliberately avoid skill
        # discovery so simple requests remain direct and low-latency.
        kwargs["skills"] = [
            NATIVE_SKILLS_VIRTUAL_ROOT
        ]

    if backend is not None:
        kwargs["backend"] = backend

    if middleware:
        kwargs["middleware"] = middleware

    agent = create_deep_agent(
        **kwargs
    )
    print("Deep Agent graph created:", type(agent))

    agent.step_timeout = GRAPH_STEP_TIMEOUT_SECONDS
    return agent, checkpoint_backend


# =========================================================
# MESSAGE / EVIDENCE HELPERS
# =========================================================

def _history_to_messages(
    chat_history,
):
    messages = []

    for item in list(
        chat_history
        or []
    )[-20:]:
        if not isinstance(
            item,
            dict,
        ):
            continue

        role = str(
            item.get(
                "role",
                "",
            )
            or ""
        ).lower()

        content = str(
            item.get(
                "content",
                "",
            )
            or ""
        ).strip()

        if not content:
            continue

        if role == "user":
            messages.append(
                HumanMessage(
                    content=content
                )
            )
        elif role == "assistant":
            messages.append(
                AIMessage(
                    content=content
                )
            )

    return messages


def _state_messages(
    result_or_state,
):
    if isinstance(
        result_or_state,
        dict,
    ):
        return list(
            result_or_state.get(
                "messages",
                [],
            )
            or []
        )

    values = getattr(
        result_or_state,
        "values",
        {},
    ) or {}

    if isinstance(
        values,
        dict,
    ):
        return list(
            values.get(
                "messages",
                [],
            )
            or []
        )

    return []



def _message_content_text(message):
    content = getattr(message, "content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                value = item.get("text") or item.get("content")
                if value:
                    parts.append(str(value))
        return "\n".join(parts)
    return str(content or "")


def _truncate_context_text(value, limit):
    rendered = str(value or "")
    if len(rendered) <= limit:
        return rendered
    return rendered[:limit] + "\n...[truncated for model context]"


def _extract_original_objective_from_messages(
    messages,
    fallback="",
):
    """Recover the earliest durable user objective from checkpoint messages."""

    items = list(messages or [])
    marker = "ORIGINAL TASK / THREAD OBJECTIVE:"

    for message in items:
        if not isinstance(message, HumanMessage):
            continue

        content = _message_content_text(message).strip()

        if content.startswith(marker):
            objective = content[len(marker):].strip()
            if objective:
                return _truncate_context_text(
                    objective,
                    MAX_ORIGINAL_OBJECTIVE_CHARS,
                )

    for message in items:
        if not isinstance(message, HumanMessage):
            continue

        content = _message_content_text(message).strip()
        if content:
            return _truncate_context_text(
                content,
                MAX_ORIGINAL_OBJECTIVE_CHARS,
            )

    return _truncate_context_text(
        str(fallback or "").strip(),
        MAX_ORIGINAL_OBJECTIVE_CHARS,
    )


def _compact_checkpoint_messages(messages):
    """Keep durable objective plus a generous recent working set during emergency compaction."""

    items = list(messages or [])
    if not items:
        return []

    original = _extract_original_objective_from_messages(items)

    objective_wrapper = (
        "ORIGINAL TASK / THREAD OBJECTIVE:\n"
        + original
        if original
        else ""
    )

    budget = max(
        1000,
        MAX_MODEL_CONTEXT_CHARS - len(objective_wrapper),
    )

    recent = []

    for message in reversed(items):
        if len(recent) >= MAX_RECENT_MESSAGES:
            break

        if isinstance(message, ToolMessage):
            tool_name = str(
                getattr(message, "name", "")
                or "tool"
            )
            tool_text = _truncate_context_text(
                _message_content_text(message),
                MAX_TOOL_RESULT_CHARS,
            )

            compact = AIMessage(
                content=(
                    f"RECENT TOOL RESULT [{tool_name}]:\n"
                    f"{tool_text}"
                )
            )

        elif isinstance(message, HumanMessage):
            content = _message_content_text(message).strip()

            if content.startswith("ORIGINAL TASK / THREAD OBJECTIVE:"):
                continue

            compact = HumanMessage(
                content=_truncate_context_text(
                    content,
                    MAX_MESSAGE_CHARS,
                )
            )

        elif isinstance(message, AIMessage):
            ai_text = _message_content_text(message).strip()

            # Tool-only assistant turns often have empty textual content.
            # Once historical protocol is summarized, the empty message has
            # no continuation value and should not be replayed.
            if not ai_text:
                continue

            compact = AIMessage(
                content=_truncate_context_text(
                    ai_text,
                    MAX_MESSAGE_CHARS,
                )
            )

        else:
            continue

        size = len(_message_content_text(compact))

        if recent and size > budget:
            break

        if size > budget:
            shortened = _truncate_context_text(
                _message_content_text(compact),
                budget,
            )
            compact = (
                HumanMessage(content=shortened)
                if isinstance(compact, HumanMessage)
                else AIMessage(content=shortened)
            )
            size = len(shortened)

        recent.append(compact)
        budget -= size

        if budget <= 0:
            break

    recent.reverse()

    if objective_wrapper:
        recent = [
            m for m in recent
            if not (
                isinstance(m, HumanMessage)
                and _message_content_text(m).strip() == original.strip()
            )
        ]

        recent.insert(
            0,
            HumanMessage(
                content=objective_wrapper
            ),
        )

    return recent


def _thread_original_objective(
    agent,
    config,
    fallback="",
):
    """Read the durable objective before invoking/compacting the next turn."""

    try:
        snapshot = agent.get_state(config)
        messages = _state_messages(snapshot)
    except Exception:
        messages = []

    return _extract_original_objective_from_messages(
        messages,
        fallback=fallback,
    )


def _resolve_durable_task_state(
    agent,
    config,
    thread_id,
    user_prompt,
    chat_history=None,
):
    """Resolve objective/project root with durable metadata as authority.

    Migration order for older v37 threads:
      1. existing durable metadata,
      2. original objective marker/earliest checkpoint message,
      3. earliest UI user history,
      4. current prompt only for a genuinely new thread.

    A continuation prompt is never silently promoted to the original objective
    when a checkpoint already exists but the legacy objective is unrecoverable.
    """

    metadata = _load_task_metadata(thread_id)
    objective = str(metadata.get("original_objective", "") or "").strip()
    project_root = str(metadata.get("project_root", "") or "").strip()

    try:
        snapshot = agent.get_state(config)
        checkpoint_messages = _state_messages(snapshot)
    except Exception:
        checkpoint_messages = []

    had_checkpoint = bool(checkpoint_messages)

    if not objective:
        recovered = _extract_original_objective_from_messages(
            checkpoint_messages,
            fallback="",
        ).strip()

        # Legacy compactors may have replaced the true objective with a generic
        # continuation message. Prefer the earliest UI user message if present.
        history_first_user = ""
        for item in list(chat_history or []):
            if not isinstance(item, dict):
                continue
            if str(item.get("role", "") or "").lower() != "user":
                continue
            content = str(item.get("content", "") or "").strip()
            if content:
                history_first_user = content
                break

        if history_first_user:
            recovered = history_first_user

        if recovered:
            objective = recovered[:MAX_ORIGINAL_OBJECTIVE_CHARS]
        elif not had_checkpoint:
            objective = str(user_prompt or "").strip()[:MAX_ORIGINAL_OBJECTIVE_CHARS]

    if not project_root:
        project_root = _project_path_from_request_or_history(
            user_prompt,
            chat_history,
        )

    if objective or project_root:
        _save_task_metadata(
            thread_id,
            original_objective=objective,
            project_root=project_root,
        )

    return {
        "original_objective": objective,
        "project_root": project_root,
        "had_checkpoint": had_checkpoint,
        "legacy_objective_missing": bool(had_checkpoint and not objective),
    }


def _normalized_ai_tool_calls(message):
    """Return provider-safe normalized tool-call dictionaries.

    Different LangChain/provider/checkpoint versions may represent a tool call
    as a dict, JSON string, or lightweight object. Normalize all supported
    forms here so downstream evidence/checkpoint code never assumes ``.get()``
    exists on arbitrary values.
    """

    if not isinstance(message, AIMessage):
        return []

    calls = []
    seen_ids = set()

    def _normalize_one(call):
        if call is None:
            return None

        if isinstance(call, str):
            raw_text = call.strip()
            if not raw_text:
                return None
            try:
                parsed = json.loads(raw_text)
            except Exception:
                return {
                    "id": "",
                    "name": "",
                    "args": {},
                    "_malformed": True,
                    "_raw": raw_text[:1000],
                }
            call = parsed

        if isinstance(call, dict):
            function = call.get("function", {}) or {}

            if isinstance(function, str):
                try:
                    function = json.loads(function)
                except Exception:
                    function = {}

            call_id = str(
                call.get("id", "")
                or call.get("tool_call_id", "")
                or ""
            ).strip()

            name = str(
                call.get("name", "")
                or (
                    function.get("name", "")
                    if isinstance(function, dict)
                    else ""
                )
                or ""
            ).strip()

            args = call.get("args", None)

            if args is None and isinstance(function, dict):
                args = function.get("arguments", {})

            if args is None:
                args = {}

            if isinstance(args, str):
                try:
                    parsed_args = json.loads(args)
                    args = parsed_args if isinstance(parsed_args, dict) else {}
                except Exception:
                    return {
                        "id": call_id,
                        "name": name,
                        "args": {},
                        "_malformed": True,
                        "_raw_args": args[:1000],
                    }

            if not isinstance(args, dict):
                return {
                    "id": call_id,
                    "name": name,
                    "args": {},
                    "_malformed": True,
                }

            return {
                "id": call_id,
                "name": name,
                "args": args,
                "_malformed": bool(call.get("_malformed", False)),
            }

        # Lightweight provider/LangChain object fallback.
        call_id = str(
            getattr(call, "id", "")
            or getattr(call, "tool_call_id", "")
            or ""
        ).strip()

        name = str(
            getattr(call, "name", "")
            or ""
        ).strip()

        args = getattr(call, "args", None)

        if args is None:
            args = getattr(call, "arguments", {})

        if isinstance(args, str):
            try:
                parsed_args = json.loads(args)
                args = parsed_args if isinstance(parsed_args, dict) else {}
            except Exception:
                return {
                    "id": call_id,
                    "name": name,
                    "args": {},
                    "_malformed": True,
                }

        if not isinstance(args, dict):
            args = {}

        return {
            "id": call_id,
            "name": name,
            "args": args,
            "_malformed": False,
        }

    for raw_call in list(getattr(message, "tool_calls", []) or []):
        normalized = _normalize_one(raw_call)
        if not normalized:
            continue

        call_id = str(normalized.get("id", "") or "").strip()
        if call_id:
            seen_ids.add(call_id)

        calls.append(normalized)

    additional = getattr(message, "additional_kwargs", {}) or {}
    raw_calls = (
        additional.get("tool_calls", [])
        if isinstance(additional, dict)
        else []
    ) or []

    for raw_call in list(raw_calls):
        normalized = _normalize_one(raw_call)
        if not normalized:
            continue

        call_id = str(normalized.get("id", "") or "").strip()

        if call_id and call_id in seen_ids:
            continue

        calls.append(normalized)

        if call_id:
            seen_ids.add(call_id)

    return calls

def _messages_have_unsafe_tool_calls(messages):
    """Detect malformed historical tool-call arguments unsafe to replay."""

    for message in list(messages or []):
        if not isinstance(message, AIMessage):
            continue

        for call in _normalized_ai_tool_calls(message):
            if not isinstance(call, dict):
                return True

            if bool(call.get("_malformed")):
                return True

            call_id = str(call.get("id", "") or "").strip()
            if not call_id:
                return True

            args = call.get("args", {})

            if isinstance(args, dict):
                continue

            if isinstance(args, str):
                try:
                    parsed = json.loads(args)
                except Exception:
                    return True

                if not isinstance(parsed, dict):
                    return True
            else:
                return True

    return False


def _checkpoint_tool_protocol_status(messages):
    """Inspect function/tool call/result pairing in checkpoint history."""

    call_ids = []
    result_ids = []
    malformed = False

    for message in list(messages or []):
        if isinstance(message, AIMessage):
            for call in _normalized_ai_tool_calls(message):
                if not isinstance(call, dict):
                    malformed = True
                    continue

                if bool(call.get("_malformed")):
                    malformed = True

                call_id = str(call.get("id", "") or "").strip()
                if not call_id:
                    malformed = True
                    continue

                call_ids.append(call_id)

        elif isinstance(message, ToolMessage):
            call_id = str(
                getattr(message, "tool_call_id", "")
                or ""
            ).strip()

            if not call_id:
                malformed = True
                continue

            result_ids.append(call_id)

    call_set = set(call_ids)
    result_set = set(result_ids)

    orphan_results = sorted(result_set - call_set)
    dangling_calls = sorted(call_set - result_set)

    return {
        "malformed": malformed,
        "orphan_results": orphan_results,
        "dangling_calls": dangling_calls,
        "broken": bool(
            malformed
            or orphan_results
            or dangling_calls
        ),
    }


def _messages_have_broken_tool_protocol(messages):
    return bool(
        _checkpoint_tool_protocol_status(messages).get("broken")
    )

def _compact_thread_checkpoint(agent, config, force=False):
    """Compact history and repair broken historical tool-call protocol.

    A normal continuation must never replay an orphan ToolMessage or dangling
    AI tool call to the provider. Completed historical tool interactions are
    converted to plain semantic messages by _compact_checkpoint_messages().

    An active LangGraph/HITL interrupt is different: its exact pending tool
    transaction is required by Command(resume=...), so it is never compacted
    until the interrupt has been resolved.
    """

    try:
        snapshot = agent.get_state(config)
        messages = _state_messages(snapshot)
    except Exception:
        return False

    if not messages:
        return False

    try:
        active_interrupt = _snapshot_interrupt(snapshot)
    except Exception:
        active_interrupt = None

    if active_interrupt:
        if force:
            print(
                "Checkpoint sanitation deferred: active LangGraph interrupt "
                "must be resumed before history can be compacted."
            )
        return False

    before_chars = sum(
        len(_message_content_text(m))
        for m in messages
    )

    unsafe_tool_calls = _messages_have_unsafe_tool_calls(messages)
    protocol_status = _checkpoint_tool_protocol_status(messages)
    broken_tool_protocol = bool(protocol_status.get("broken"))

    message_count_pressure = (
        len(messages) > MAX_RECENT_MESSAGES
        and before_chars >= MIN_CONTEXT_CHARS_FOR_MESSAGE_COUNT_COMPACTION
    )
    char_pressure = before_chars > MAX_MODEL_CONTEXT_CHARS

    if (
        not force
        and not unsafe_tool_calls
        and not broken_tool_protocol
        and not message_count_pressure
        and not char_pressure
    ):
        return False

    compact = _compact_checkpoint_messages(messages)

    try:
        agent.update_state(
            config,
            {
                "messages": [
                    RemoveMessage(id=REMOVE_ALL_MESSAGES),
                    *compact,
                ]
            },
        )
    except Exception as error:
        print("Checkpoint compaction skipped:", str(error)[:500])
        return False

    after_chars = sum(
        len(_message_content_text(m))
        for m in compact
    )

    reasons = []

    if broken_tool_protocol:
        reasons.append(
            "tool-protocol-repair"
            f"(orphan_results={len(protocol_status.get('orphan_results', []))},"
            f"dangling_calls={len(protocol_status.get('dangling_calls', []))})"
        )

    if unsafe_tool_calls:
        reasons.append("unsafe-tool-args")

    if char_pressure:
        reasons.append("context-char-bound")

    if message_count_pressure:
        reasons.append("context-message-bound")

    if force and not reasons:
        reasons.append("forced")

    print(
        "Checkpoint context compacted (tool-call-safe):",
        f"{len(messages)} -> {len(compact)} messages",
        f"| approx chars {before_chars} -> {after_chars}",
        "| reason=" + ",".join(reasons),
    )

    return True

def _last_ai_message(
    messages,
):
    for message in reversed(
        list(messages or [])
    ):
        if isinstance(
            message,
            AIMessage,
        ):
            return message

    return None


def _response_text(
    message,
):
    if message is None:
        return ""

    content = getattr(
        message,
        "content",
        "",
    )

    if isinstance(
        content,
        str,
    ):
        return content

    if isinstance(
        content,
        list,
    ):
        parts = []

        for item in content:
            if isinstance(
                item,
                str,
            ):
                parts.append(
                    item
                )
            elif isinstance(
                item,
                dict,
            ):
                value = item.get(
                    "text"
                )
                if value:
                    parts.append(
                        str(value)
                    )

        return "\n".join(
            parts
        )

    return str(
        content
    )


def _decode_tool_result(
    content,
):
    if isinstance(
        content,
        (
            dict,
            list,
        ),
    ):
        return content

    rendered = str(
        content
        or ""
    )

    try:
        return json.loads(
            rendered
        )
    except Exception:
        return rendered


def _tools_used_from_messages(
    messages,
):
    """Reconstruct tool evidence defensively from checkpoint messages.

    All AI tool calls pass through _normalized_ai_tool_calls() so provider,
    LangChain, and checkpoint representation differences cannot crash evidence
    reconstruction after compaction/resume.
    """

    calls = {}
    records = []

    for message in list(
        messages
        or []
    ):
        if isinstance(
            message,
            AIMessage,
        ):
            for call in _normalized_ai_tool_calls(
                message
            ):
                if not isinstance(
                    call,
                    dict,
                ):
                    continue

                call_id = str(
                    call.get(
                        "id",
                        "",
                    )
                    or ""
                ).strip()

                if not call_id:
                    continue

                arguments = call.get(
                    "args",
                    {},
                )

                if not isinstance(
                    arguments,
                    dict,
                ):
                    arguments = {}

                calls[call_id] = {
                    "tool_name": str(
                        call.get(
                            "name",
                            "",
                        )
                        or ""
                    ),
                    "arguments": arguments,
                }

        elif isinstance(
            message,
            ToolMessage,
        ):
            call_id = str(
                getattr(
                    message,
                    "tool_call_id",
                    "",
                )
                or ""
            ).strip()

            call = calls.get(
                call_id,
                {},
            )

            if not isinstance(
                call,
                dict,
            ):
                call = {}

            arguments = call.get(
                "arguments",
                {},
            )

            if not isinstance(
                arguments,
                dict,
            ):
                arguments = {}

            records.append(
                {
                    "tool_name": (
                        str(
                            call.get(
                                "tool_name",
                                "",
                            )
                            or ""
                        )
                        or str(
                            getattr(
                                message,
                                "name",
                                "",
                            )
                            or ""
                        )
                    ),
                    "arguments": arguments,
                    "result": _decode_tool_result(
                        getattr(
                            message,
                            "content",
                            "",
                        )
                    ),
                    "tool_engine": "deepagents",
                }
            )

    return records


def _stable_json_identity(value):
    try:
        return json.dumps(
            value,
            sort_keys=True,
            ensure_ascii=False,
            default=str,
            separators=(",", ":"),
        )
    except Exception:
        return str(value)


def _tool_record_identity(record):
    if not isinstance(record, dict):
        return str(record)

    return (
        str(record.get("tool_name", "") or "").strip()
        + "|"
        + _stable_json_identity(
            record.get("arguments", {}) or {}
        )
    )


def _subagent_record_identity(record):
    if not isinstance(record, dict):
        return str(record)

    return (
        str(record.get("type", "") or "").strip()
        + "|"
        + re.sub(
            r"\s+",
            " ",
            str(record.get("description", "") or "").strip(),
        )
    )


def _delta_records(
    current,
    previous,
    identity_fn,
):
    """Return records not already surfaced before an HITL interrupt."""

    remaining = {}

    for item in list(previous or []):
        key = identity_fn(item)
        remaining[key] = int(
            remaining.get(key, 0)
        ) + 1

    delta = []

    for item in list(current or []):
        key = identity_fn(item)
        count = int(
            remaining.get(key, 0)
        )

        if count > 0:
            remaining[key] = count - 1
            continue

        delta.append(item)

    return delta


def _current_turn_messages(
    messages,
):
    """Return only messages belonging to the latest ordinary user turn.

    This is the evidence boundary used by the UI/logging. Historical checkpoint
    messages may remain available for audit/compaction, but they must not be
    resurfaced as current tools/agents.
    """

    items = list(
        messages
        or []
    )

    latest_human_index = -1

    for index in range(
        len(items) - 1,
        -1,
        -1,
    ):
        if isinstance(
            items[index],
            HumanMessage,
        ):
            latest_human_index = index
            break

    if latest_human_index < 0:
        return items

    return items[
        latest_human_index:
    ]


def _current_turn_tools_from_messages(
    messages,
):
    """Reconstruct tool evidence only from the latest user turn."""

    return _tools_used_from_messages(
        _current_turn_messages(
            messages
        )
    )


def _current_turn_subagents_from_messages(
    messages,
):
    """Return Deep Agents task() calls from only the latest user turn.

    _tools_used_from_messages() intentionally reconstructs evidence across the
    whole persisted checkpoint thread. That is useful for audit/history, but it
    would over-count subagents in the UI after several turns.

    This helper starts after the latest HumanMessage and inspects parent
    AIMessage tool calls directly. Each native Deep Agents ``task`` call is one
    delegated subagent invocation.
    """

    items = list(
        messages
        or []
    )

    if not items:
        return []

    latest_human_index = -1

    for index in range(
        len(items) - 1,
        -1,
        -1,
    ):
        if isinstance(
            items[index],
            HumanMessage,
        ):
            latest_human_index = index
            break

    if latest_human_index < 0:
        return []

    subagents_used = []

    for message in items[
        latest_human_index + 1:
    ]:
        if not isinstance(
            message,
            AIMessage,
        ):
            continue

        for call in _normalized_ai_tool_calls(
            message
        ):
            if not isinstance(
                call,
                dict,
            ):
                continue

            tool_name = str(
                call.get(
                    "name",
                    "",
                )
                or ""
            ).strip()

            if tool_name != "task":
                continue

            arguments = call.get(
                "args",
                {},
            )

            if not isinstance(
                arguments,
                dict,
            ):
                arguments = {}

            subagents_used.append(
                {
                    "number": len(subagents_used) + 1,
                    "type": str(
                        arguments.get(
                            "subagent_type",
                            "general-purpose",
                        )
                        or "general-purpose"
                    ),
                    "description": str(
                        arguments.get(
                            "description",
                            "",
                        )
                        or ""
                    ),
                }
            )

    return subagents_used


def _snapshot_interrupt(
    snapshot,
):
    """Return the first active LangGraph interrupt from a state snapshot.

    LangGraph versions may expose interrupts directly on StateSnapshot,
    inside Pregel tasks, or in the snapshot values under ``__interrupt__``.
    HITL correctness must not depend on only one representation.
    """

    if snapshot is None:
        return None

    # Layout 1: direct StateSnapshot.interrupts.
    interruptions = list(
        getattr(
            snapshot,
            "interrupts",
            (),
        )
        or ()
    )

    # Layout 2: StateSnapshot.tasks[*].interrupts.
    if not interruptions:
        for task in list(
            getattr(
                snapshot,
                "tasks",
                (),
            )
            or ()
        ):
            task_interrupts = list(
                getattr(
                    task,
                    "interrupts",
                    (),
                )
                or ()
            )
            if task_interrupts:
                interruptions.extend(task_interrupts)
                break

    # Layout 3: values["__interrupt__"] for compatibility with graph outputs.
    if not interruptions:
        values = getattr(
            snapshot,
            "values",
            {},
        ) or {}

        if isinstance(values, dict):
            raw_interrupts = values.get(
                "__interrupt__",
                (),
            ) or ()

            if isinstance(raw_interrupts, (list, tuple)):
                interruptions = list(raw_interrupts)
            elif raw_interrupts:
                interruptions = [raw_interrupts]

    if not interruptions:
        return None

    item = interruptions[0]

    if isinstance(item, dict):
        return {
            "id": str(
                item.get(
                    "id",
                    "",
                )
                or ""
            ),
            "value": item.get(
                "value",
                item,
            ),
        }

    return {
        "id": str(
            getattr(
                item,
                "id",
                "",
            )
            or ""
        ),
        "value": getattr(
            item,
            "value",
            None,
        ),
    }


def _thread_has_checkpoint_messages(
    agent,
    config,
) -> bool:
    try:
        state = agent.get_state(
            config
        )
    except Exception:
        return False

    return bool(
        _state_messages(
            state
        )
    )


def _build_pending_approval(
    interrupt_info,
    thread_id,
    backend,
    tools_used,
    subagents_used,
    system_prompt,
    active_skills,
    rag_sources,
    approved_workspaces,
    enable_mcp_tools=True,
    artifact_requested=False,
    runtime_skills=None,
    runtime_skill_context="",
    execution_events=None,
    request_mode=REQUEST_MODE_PROJECT,
):
    value = (
        interrupt_info.get(
            "value",
            {}
        )
        if isinstance(
            interrupt_info,
            dict,
        )
        else {}
    )

    if not isinstance(
        value,
        dict,
    ):
        value = {}

    if value.get(
        "type"
    ) != "command_approval":
        return None

    return {
        "type": "command",
        "command": value.get(
            "command",
            "",
        ),
        "cwd": value.get(
            "cwd"
        ),
        "timeout": int(
            value.get(
                "timeout",
                60,
            )
            or 60
        ),
        "resume_state": {
            "mode": "langgraph_deep_agent",
            "thread_id": thread_id,
            "checkpoint_backend": backend,
            "interrupt_id": interrupt_info.get(
                "id",
                "",
            ),
            "system_prompt": system_prompt,
            "selected_skills": list(
                active_skills
                or []
            ),
            "rag_sources": list(
                rag_sources
                or []
            ),
            "approved_workspaces": list(
                approved_workspaces
                or []
            ),
            "enable_mcp_tools": bool(
                enable_mcp_tools
            ),
            "artifact_requested": bool(
                artifact_requested
            ),
            "runtime_skills": list(
                runtime_skills
                or []
            ),
            "runtime_skill_context": str(
                runtime_skill_context
                or ""
            ),
            "request_mode": str(
                request_mode
                or REQUEST_MODE_PROJECT
            ),
            "execution_events": [
                dict(item)
                for item in list(execution_events or [])
                if isinstance(item, dict)
            ],
            "tools_used": list(
                tools_used
                or []
            ),
            "subagents_used": list(
                subagents_used
                or []
            ),
            "original_objective": _load_task_metadata(
                thread_id
            ).get(
                "original_objective",
                "",
            ),
            "project_root": _load_task_metadata(
                thread_id
            ).get(
                "project_root",
                "",
            ),
        },
    }


def _runtime_model(
    ai_message,
    configured_model,
):
    metadata = (
        getattr(
            ai_message,
            "response_metadata",
            {},
        )
        if ai_message is not None
        else {}
    ) or {}

    return (
        metadata.get(
            "model_name"
        )
        or metadata.get(
            "model"
        )
        or configured_model
    )


# =========================================================
# MAIN GENERIC AGENT
# =========================================================

def generic_agent(
    user_prompt,
    provider,
    model,
    chat_history=None,
    skill_mode="Auto",
    selected_skills=None,
    documents=None,
    use_rag=True,
    enable_tools=True,
    approved_workspaces=None,
    thread_id=None,
):
    """Run one turn of the checkpointed Deep Agents Generic Agent."""

    user_prompt = str(
        user_prompt
        or ""
    ).strip()

    if not user_prompt:
        return {
            "response": "Please enter a message before sending.",
            "runtime_model": model,
            "selected_skills": [],
            "rag_sources": [],
            "tools_used": [],
            "tools_enabled": False,
            "pending_approval": None,
            "execution_mode": "deep_agent",
            "request_mode": REQUEST_MODE_CHAT,
            "tool_engine": "deepagents",
            "thread_id": "",
            "checkpoint_backend": "",
            "subagent_count": 0,
            "subagents_used": [],
            "execution_events": [],
            "operational_summary": _operational_summary_from_events([]),
            "runtime_skills": [],
            "runtime_skill_names": [],
            "artifact": None,
        }

    artifact_requested = _artifact_requested(
        user_prompt
    )

    chat_history = list(
        chat_history
        or []
    )
    selected_skills = list(
        selected_skills
        or []
    )
    documents = list(
        documents
        or []
    )
    approved_workspaces = list(
        approved_workspaces
        or []
    )

    target_urls = _extract_http_urls(
        user_prompt
    )
    _set_active_external_hosts(
        target_urls
    )

    current_project_path = _extract_windows_path(
        user_prompt
    )

    repair_continuation_requested = (
        _repair_continuation_requested(
            user_prompt
        )
    )

    # IMPORTANT: an ordinary project request receives a FRESH task-scoped run
    # thread. HITL resumes never pass through this resolver; resume_generic_agent()
    # reuses the exact interrupted thread from resume_state.
    resolved_thread_id = resolve_thread_id(
        user_prompt=user_prompt,
        chat_history=chat_history,
        thread_id=thread_id,
    )

    # Start Deep Agents in its own checkpoint namespace so v36 create_agent
    # state is never mixed with DeepAgentState. Real project files continue
    # from disk independently of checkpoint namespace.
    if not resolved_thread_id.startswith("v37-"):
        resolved_thread_id = "v37-" + resolved_thread_id

    native_skill_files, available_native_skills = _build_native_skill_files(
        skill_mode=skill_mode,
        selected_skills=selected_skills,
    )

    (
        document_context,
        rag_sources,
        runtime_skills,
        runtime_skill_context,
    ) = _prepare_runtime_documents(
        user_prompt=user_prompt,
        documents=documents,
        use_rag=bool(use_rag),
    )

    runtime_skill_metadata = _runtime_skill_public_metadata(
        runtime_skills
    )
    runtime_skill_names = [
        item.get("name", "")
        for item in runtime_skill_metadata
        if item.get("name")
    ]

    request_mode = _request_mode(
        user_prompt=user_prompt,
        documents=documents,
        current_project_path=current_project_path,
        target_urls=target_urls,
    )

    enable_mcp_tools = (
        _should_expose_mcp_tools(user_prompt)
        if _request_mode_uses_real_tools(request_mode)
        else False
    )

    system_prompt = _build_system_prompt(
        document_context=document_context,
        runtime_skill_context=runtime_skill_context,
        approved_workspaces=approved_workspaces,
        enable_mcp_tools=enable_mcp_tools,
        request_mode=request_mode,
    )

    llm = get_llm(
        provider=provider,
        model=model,
    )

    agent, backend = _build_agent(
        llm=llm,
        system_prompt=system_prompt,
        enable_tools=bool(
            enable_tools
        ),
        enable_mcp_tools=enable_mcp_tools,
        enable_native_skills=bool(native_skill_files),
        runtime_skill_context=runtime_skill_context,
        request_mode=request_mode,
    )

    config = {
        "configurable": {
            "thread_id": resolved_thread_id,
        },
        "recursion_limit": MAX_GRAPH_STEPS,
        "max_concurrency": get_max_subagent_concurrency(),
    }

    print(
        "Generic Agent version:",
        GENERIC_AGENT_VERSION,

    )
    print(
        "Agent strategy:",
        "deepagents + langgraph_checkpoint",
    )
    print(
        "Subagents:",
        (
            "Deep Agents native task() | "
            "capability_sets=read_only,write,execute,full,general-purpose | "
            f"max_concurrency={get_max_subagent_concurrency()}"
        ),
    )
    print(
        "Task run thread:",
        resolved_thread_id,
    )
    if current_project_path:
        print(
            "Project key:",
            _project_key(current_project_path),
        )
    print(
        "Checkpoint:",
        backend,
    )
    print(
        "Request mode:",
        request_mode,
    )
    print(
        "Tools enabled:",
        bool(enable_tools and _request_mode_uses_real_tools(request_mode)),
    )
    print(
        "MCP tools exposed:",
        bool(
            enable_tools
            and enable_mcp_tools
        ),
    )

    # Resolve durable metadata for THIS TASK RUN. Project files persist on disk;
    # metadata/checkpoint history is intentionally scoped to the current run.
    task_state = _resolve_durable_task_state(
        agent=agent,
        config=config,
        thread_id=resolved_thread_id,
        user_prompt=user_prompt,
        chat_history=chat_history,
    )

    had_checkpoint = bool(
        task_state.get("had_checkpoint")
    )
    durable_objective = str(
        task_state.get("original_objective", "")
        or ""
    ).strip()
    durable_project_root = str(
        task_state.get("project_root", "")
        or ""
    ).strip()

    effective_project_root = (
        current_project_path
        or durable_project_root
        or _project_path_from_request_or_history(
            "",
            chat_history,
        )
    )

    # Re-parse recovered roots defensively so stale history/metadata created by
    # an older path parser cannot poison validation or artifact lookup.
    if effective_project_root:
        reparsed_project_root = _extract_windows_path(
            str(
                effective_project_root
            )
        )

        if reparsed_project_root:
            effective_project_root = reparsed_project_root

    project_memory_context = (
        _project_memory_text(effective_project_root)
        if effective_project_root
        else ""
    )

    if project_memory_context:
        print(
            "Project memory:",
            f"{len(project_memory_context)} chars",
            "|",
            _project_key(effective_project_root),
        )

    # REPAIR BUDGET IS TASK-SCOPED, NOT PROJECT-SCOPED.
    #
    # Every ordinary generic_agent() invocation is a fresh autonomous task run,
    # therefore it MUST start a fresh repair budget once the effective project
    # root is known. HITL resumes bypass generic_agent() and use
    # resume_generic_agent(), so approvals inside the SAME autonomous task do
    # not reset this budget.
    #
    # This prevents a stale 2/2 counter from a previous task leaking into a
    # later user turn such as "continue fixing the remaining failed test".
    if effective_project_root:
        _begin_task_repair_budget(
            effective_project_root
        )

        print(
            "Task repair budget reset:",
            f"0/{MAX_TOTAL_TASK_REPAIR_CYCLES} total; 0/{MAX_STAGE_REPAIR_CYCLES} per stage",
            "|",
            _canonical_project_key(
                effective_project_root
            ),
            "| explicit_continuation=",
            repair_continuation_requested,
        )

    # A fresh task-scoped LangGraph run may recover its project root from chat
    # history/project memory rather than from the current terse continuation.
    # Re-inject that resolved root explicitly so the model never has to infer
    # where "." should point.  Python independently enforces the same binding.
    if (
        effective_project_root
        and _request_mode_uses_real_tools(request_mode)
    ):
        user_prompt = (
            user_prompt
            + "\n\nRUNTIME ACTIVE PROJECT ROOT (authoritative):\n"
            + str(effective_project_root)
            + "\nAll workspace_* operations for this project must target this "
              "root or paths beneath it. Do not use the accelerator/process "
              "working directory as project state. Pass this exact root as "
              "run_command.cwd for project validation."
        )

    requirement_audit_required = _substantial_requirement_audit_needed(
        user_prompt,
        request_mode=request_mode,
    )

    if requirement_audit_required:
        user_prompt = (
            user_prompt
            + "\n\n"
            + _requirement_completion_contract()
        )
        print(
            "Requirement completion audit:",
            "required",
        )

    if target_urls:
        user_prompt = (
            user_prompt
            + "\n\nRUNTIME EXTERNAL TARGETS (never treat as filesystem paths):\n"
            + "\n".join(f"- {url}" for url in target_urls)
            + "\nFor automation/build work, gather live target evidence before "
              "the first writable delegation whenever execution/browser/HTTP "
              "capability is available. Keep that investigation bounded."
        )

    recommended_skills = (
        _recommended_native_skill_names(
            user_prompt,
            available_native_skills,
        )
        if _request_mode_uses_real_tools(request_mode)
        else []
    )
    user_prompt = _append_runtime_skill_hints(
        user_prompt,
        recommended_skills,
    )

    if recommended_skills:
        print(
            "Native skill hints:",
            recommended_skills,
        )

    # Deterministic sanitation/compaction is the only low-threshold context
    # manager in this build. Filesystem progress and durable task metadata are
    # never compacted.
    _compact_thread_checkpoint(
        agent,
        config,
    )

    if had_checkpoint:
        if durable_objective:
            continuation_context = (
                "DURABLE TASK STATE (authoritative):\n"
                "ORIGINAL TASK / THREAD OBJECTIVE:\n"
                + durable_objective
                + (
                    "\n\nPROJECT ROOT:\n" + durable_project_root
                    if durable_project_root
                    else ""
                )
                + "\n\nCURRENT USER REQUEST / CONTINUATION:\n"
                + user_prompt
                + "\n\nContinue from the real filesystem state. The original "
                  "objective above is authoritative. Do not ask the user to "
                  "restate it and do not search conversation-history files."
            )
        else:
            # Old v37 checkpoints that were already compacted before v37.5 may
            # genuinely have lost their objective. Do not pretend otherwise.
            continuation_context = (
                "LEGACY CHECKPOINT NOTICE:\n"
                "This thread predates durable task metadata and its original "
                "objective could not be recovered from checkpoint/UI history.\n\n"
                "CURRENT USER REQUEST:\n"
                + user_prompt
                + (
                    "\n\nPROJECT ROOT:\n" + durable_project_root
                    if durable_project_root
                    else ""
                )
                + "\n\nInspect only what the current request permits. Never "
                  "search conversation-history files or invent the missing objective."
            )

        input_messages = [
            HumanMessage(
                content=continuation_context
            )
        ]
    else:
        if current_project_path or durable_project_root:
            # Fresh project task run: filesystem is the authoritative continuity
            # layer. Carry only a tiny amount of plain UI conversation context,
            # never the prior run's LangGraph tool protocol.
            input_messages = _history_to_messages(
                list(chat_history or [])[-4:]
            )
        else:
            input_messages = _history_to_messages(
                chat_history
            )

        if project_memory_context:
            input_messages.append(
                HumanMessage(
                    content=(
                        project_memory_context
                        + "\n\nUse this only as compact historical project context. "
                          "Verify current state from the real filesystem before "
                          "making evidence-sensitive decisions."
                    )
                )
            )

        input_messages.append(
            HumanMessage(
                content=user_prompt
            )
        )

    project_root_token = _activate_project_root(
        effective_project_root
        if _request_mode_uses_real_tools(request_mode)
        else ""
    )
    runtime_observability_token = _begin_runtime_observability(
        resolved_thread_id
    )

    try:
        invoke_payload = {
            "messages": input_messages,
        }

        if native_skill_files and _request_mode_uses_real_tools(request_mode):
            # Required by StateBackend-backed native Deep Agents skills. Simple
            # no-real-tool modes intentionally skip skill filesystem seeding.
            invoke_payload["files"] = native_skill_files

        result = agent.invoke(
            invoke_payload,
            config=config,
        )
    except Exception as error:
        # Previous successful graph/tool steps are already checkpointed and file
        # writes remain on disk. If the provider rejected malformed historical
        # tool-call JSON, sanitize the checkpoint now so the next retry is clean.
        try:
            snapshot = agent.get_state(
                config
            )
            checkpoint_messages = _state_messages(
                snapshot
            )

            if (
                _provider_error_kind(error)
                == "malformed_tool_history"
                or _messages_have_unsafe_tool_calls(
                    checkpoint_messages
                )
                or _messages_have_broken_tool_protocol(
                    checkpoint_messages
                )
            ):
                _compact_thread_checkpoint(
                    agent,
                    config,
                    force=True,
                )
        except Exception:
            checkpoint_messages = []

        error_tools_used = _current_turn_tools_from_messages(
            checkpoint_messages
        )
        error_subagents_used = _current_turn_subagents_from_messages(
            checkpoint_messages
        )
        execution_events = _runtime_events(resolved_thread_id)
        _end_runtime_observability(runtime_observability_token)
        _deactivate_project_root(project_root_token)

        return {
            "response": (
                "The agent run stopped before completion:\n\n"
                f"{error}\n\n"
                "Completed tool/file work remains on disk. For a project task, "
                "send a new ordinary user request to continue from the filesystem; "
                "do not reuse this failed run unless resolving an active HITL "
                f"interrupt. Failed run thread: `{resolved_thread_id}`."
            ),
            "runtime_model": model,
            "selected_skills": _skills_used_from_tool_records(
                error_tools_used
            ),
            "rag_sources": rag_sources,
            "tools_used": error_tools_used,
            "tools_enabled": bool(
                enable_tools and _request_mode_uses_real_tools(request_mode)
            ),
            "pending_approval": None,
            "execution_mode": "deep_agent",
            "request_mode": request_mode,
            "tool_engine": "deepagents",
            "thread_id": resolved_thread_id,
            "checkpoint_backend": backend,
            "subagent_count": len(error_subagents_used),
            "subagents_used": error_subagents_used,
            "execution_events": execution_events,
            "operational_summary": _operational_summary_from_events(
                execution_events
            ),
            "runtime_skills": runtime_skill_metadata,
            "runtime_skill_names": runtime_skill_names,
        }

    execution_events = _runtime_events(resolved_thread_id)
    _end_runtime_observability(runtime_observability_token)
    _deactivate_project_root(project_root_token)

    snapshot = agent.get_state(
        config
    )

    messages = _state_messages(
        snapshot
    )

    if not messages:
        messages = _state_messages(
            result
        )

    tools_used = _current_turn_tools_from_messages(
        messages
    )

    # Current-turn-only Deep Agents delegation evidence for the UI.
    # This deliberately does NOT count historical task() calls retained in the
    # checkpoint from earlier user turns.
    subagents_used = _current_turn_subagents_from_messages(
        messages
    )

    print("\n=== PARENT TOOL CALLS ===")
    for record in tools_used:
        print(
        record.get("tool_name"),
        "|",
        record.get("arguments"),
        )
        print("=========================\n")

    interrupt_info = _snapshot_interrupt(
        snapshot
    )

    pending_approval = _build_pending_approval(
        interrupt_info=interrupt_info,
        thread_id=resolved_thread_id,
        backend=backend,
        tools_used=tools_used,
        subagents_used=subagents_used,
        system_prompt=system_prompt,
        active_skills=_skills_used_from_tool_records(
            tools_used
        ),
        rag_sources=rag_sources,
        approved_workspaces=approved_workspaces,
        enable_mcp_tools=enable_mcp_tools,
        artifact_requested=artifact_requested,
        runtime_skills=runtime_skill_metadata,
        runtime_skill_context=runtime_skill_context,
        execution_events=execution_events,
        request_mode=request_mode,
    )

    last_ai = _last_ai_message(
        messages
    )

    if pending_approval:
        response_text = (
            "The requested terminal command requires explicit approval."
        )
    else:
        response_text = _response_text(
            last_ai
        )

        response_text = _reconcile_response_with_operational_summary(
            response_text,
            _operational_summary_from_events(execution_events),
        )

        # Keep the next turn small without touching an active HITL interrupt.
        _compact_thread_checkpoint(
            agent,
            config,
        )

    artifact = None

    if (
        not pending_approval
        and artifact_requested
        and effective_project_root
    ):
        validation_status = (
            _project_current_validation_status(
                effective_project_root
            )
        )

        if validation_status.get(
            "green"
        ) is True:
            packaged = _package_project_artifact(
                effective_project_root
            )

            if packaged.get("success") is True:
                artifact = packaged
            else:
                package_error = str(
                    packaged.get("error", "")
                    or "Unknown packaging error."
                ).strip()

                response_text = (
                    response_text
                    + "\n\n"
                    + "Final validation is green, but ZIP packaging failed: "
                    + package_error
                ).strip()
        else:
            response_text = (
                response_text
                + "\n\n"
                + _artifact_validation_failure_message(
                    validation_status
                )
            ).strip()

    if (
        not pending_approval
        and effective_project_root
        and response_text
    ):
        project_event = _project_memory_event_from_run(
            project_root=effective_project_root,
            response_text=response_text,
            tools_used=tools_used,
        )
        if project_event:
            _append_project_memory_event(
                effective_project_root,
                project_event,
            )

    return {
        "response": response_text,
        "runtime_model": _runtime_model(
            last_ai,
            model,
        ),
        "selected_skills": _skills_used_from_tool_records(
            tools_used
        ),
        "rag_sources": rag_sources,
        "tools_used": tools_used,
        "tools_enabled": bool(
            enable_tools and _request_mode_uses_real_tools(request_mode)
        ),
        "pending_approval": pending_approval,
        "execution_mode": "deep_agent",
        "request_mode": request_mode,
        "tool_engine": "deepagents",
        "thread_id": resolved_thread_id,
        "checkpoint_backend": backend,
        "subagent_count": len(subagents_used),
        "subagents_used": subagents_used,
        "execution_events": execution_events,
        "operational_summary": _operational_summary_from_events(
            execution_events
        ),
        "runtime_skills": runtime_skill_metadata,
        "runtime_skill_names": runtime_skill_names,
        "artifact": artifact,
    }


# =========================================================
# RESUME AFTER EXISTING UI APPROVAL
# =========================================================

def resume_generic_agent(
    provider,
    model,
    resume_state,
    approved_tool_result,
):
    """Resume the exact LangGraph interrupt after command approval.

    This keeps the existing UI contract:
      UI approves -> UI executes command -> actual result comes here.

    The actual command result is injected into the interrupted run. The tool
    does not execute the approved command a second time.
    """

    state = dict(
        resume_state
        or {}
    )

    if state.get(
        "mode"
    ) != "langgraph_deep_agent":
        raise ValueError(
            "This agent only supports LangGraph Deep Agents "
            "resume state. Legacy generation/debug resume modes were removed."
        )

    thread_id = str(
        state.get(
            "thread_id",
            ""
        )
        or ""
    ).strip()

    if not thread_id:
        raise ValueError(
            "Cannot resume: checkpoint thread_id is missing."
        )

    if not thread_id.startswith("v37-"):
        thread_id = "v37-" + thread_id

    if state.get("original_objective") or state.get("project_root"):
        _save_task_metadata(
            thread_id,
            original_objective=state.get("original_objective"),
            project_root=state.get("project_root"),
        )

    system_prompt = str(
        state.get(
            "system_prompt",
            ""
        )
        or ""
    ).strip()

    runtime_skill_metadata = list(
        state.get("runtime_skills", [])
        or []
    )
    runtime_skill_context = str(
        state.get("runtime_skill_context", "")
        or ""
    )
    runtime_skill_names = [
        str(item.get("name", "") or "")
        for item in runtime_skill_metadata
        if isinstance(item, dict) and str(item.get("name", "") or "").strip()
    ]

    request_mode = str(
        state.get("request_mode", REQUEST_MODE_PROJECT)
        or REQUEST_MODE_PROJECT
    )

    if not system_prompt:
        system_prompt = _build_system_prompt(
            runtime_skill_context=runtime_skill_context,
            approved_workspaces=state.get(
                "approved_workspaces",
                [],
            ),
            enable_mcp_tools=bool(
                state.get(
                    "enable_mcp_tools",
                    False,
                )
            ),
            request_mode=request_mode,
        )

    llm = get_llm(
        provider=provider,
        model=model,
    )

    enable_mcp_tools = bool(
        state.get(
            "enable_mcp_tools",
            False,
        )
    )

    native_skill_files, _available_native_skills = _build_native_skill_files(
        skill_mode="Auto",
        selected_skills=None,
    )

    agent, backend = _build_agent(
        llm=llm,
        system_prompt=system_prompt,
        enable_tools=True,
        enable_mcp_tools=enable_mcp_tools,
        enable_native_skills=bool(native_skill_files),
        runtime_skill_context=runtime_skill_context,
        request_mode=request_mode,
    )

    config = {
        "configurable": {
            "thread_id": thread_id,
        },
        "recursion_limit": MAX_GRAPH_STEPS,
        "max_concurrency": get_max_subagent_concurrency(),
    }

    # IMPORTANT: do not mutate or compact graph state before Command(resume=...).
    #
    # LangGraph resumes an interrupt by replaying the interrupted node against
    # the exact checkpointed tool-call transaction. Calling update_state() or
    # checkpoint compaction here can create/replace a checkpoint between the
    # pending AI tool call and its ToolMessage result, which can leave a
    # dangling tool-call id and make the resumed agent stop before the model
    # sees the approved command result.
    #
    # Native skill files are already part of the checkpointed DeepAgentState
    # from the original invocation. They can be refreshed on a later ordinary
    # user turn; the approval-resume path must remain transaction-safe.
    try:
        snapshot_before_resume = agent.get_state(
            config
        )
        interrupt_before_resume = _snapshot_interrupt(
            snapshot_before_resume
        )
    except Exception:
        snapshot_before_resume = None
        interrupt_before_resume = None

    if not interrupt_before_resume:
        print(
            "HITL resume warning: no active interrupt was visible in the "
            "checkpoint. Proceeding without checkpoint mutation so LangGraph "
            "can resolve Command(resume=...) against the persisted thread."
        )

    resume_project_root = str(
        state.get("project_root", "")
        or _load_task_metadata(thread_id).get("project_root", "")
        or ""
    ).strip()
    project_root_token = _activate_project_root(
        resume_project_root
        if _request_mode_uses_real_tools(request_mode)
        else ""
    )
    runtime_observability_token = _begin_runtime_observability(thread_id)

    try:
        result = agent.invoke(
            Command(
                resume={
                    "approved": True,
                    "tool_result": approved_tool_result,
                }
            ),
            config=config,
        )
    except Exception as error:
        try:
            snapshot = agent.get_state(
                config
            )
            messages = _state_messages(
                snapshot
            )
        except Exception:
            messages = []

        error_tools_used = _current_turn_tools_from_messages(
            messages
        )
        error_subagents_used = _current_turn_subagents_from_messages(
            messages
        )
        execution_events = _runtime_events(thread_id)
        _end_runtime_observability(runtime_observability_token)
        _deactivate_project_root(project_root_token)

        return {
            "response": (
                "The agent resumed the checkpoint, but execution stopped "
                "before completion:\n\n"
                f"{error}\n\n"
                f"Checkpoint thread: `{thread_id}`."
            ),
            "runtime_model": model,
            "selected_skills": _skills_used_from_tool_records(
                error_tools_used
            ),
            "rag_sources": state.get(
                "rag_sources",
                [],
            ),
            "tools_used": error_tools_used,
            "tools_enabled": True,
            "pending_approval": None,
            "execution_mode": "deep_agent",
            "request_mode": request_mode,
            "tool_engine": "deepagents",
            "thread_id": thread_id,
            "checkpoint_backend": backend,
            "subagent_count": len(error_subagents_used),
            "subagents_used": error_subagents_used,
            "execution_events": execution_events,
        }

    current_execution_events = _runtime_events(thread_id)
    _end_runtime_observability(runtime_observability_token)
    _deactivate_project_root(project_root_token)

    previous_execution_events = [
        dict(item)
        for item in list(state.get("execution_events", []) or [])
        if isinstance(item, dict)
    ]

    # Preserve runtime truth across multiple HITL resume segments. Each resume
    # starts a fresh in-memory event collector, so prior evidence must be carried
    # forward explicitly rather than discarded.
    execution_events = _merge_runtime_event_segments(
        previous_execution_events,
        current_execution_events,
    )

    snapshot = agent.get_state(
        config
    )

    messages = _state_messages(
        snapshot
    )

    if not messages:
        messages = _state_messages(
            result
        )

    full_tools_used = _tools_used_from_messages(
        messages
    )
    # Current-turn-only Deep Agents delegation evidence for the UI.
    # On HITL resume, the latest HumanMessage is still the user turn that
    # initiated the interrupted execution, so the same helper remains valid.
    full_subagents_used = _current_turn_subagents_from_messages(
        messages
    )

    tools_used = _delta_records(
        full_tools_used,
        state.get(
            "tools_used",
            [],
        ),
        _tool_record_identity,
    )
    subagents_used = _delta_records(
        full_subagents_used,
        state.get(
            "subagents_used",
            [],
        ),
        _subagent_record_identity,
    )

    interrupt_info = _snapshot_interrupt(
        snapshot
    )

    pending_approval = _build_pending_approval(
        interrupt_info=interrupt_info,
        thread_id=thread_id,
        backend=backend,
        # Resume-state baseline must be cumulative checkpoint evidence, not the
        # UI delta returned by this resume. Otherwise a second approval would
        # treat earlier workers/tools as newly surfaced and replay them.
        tools_used=full_tools_used,
        subagents_used=full_subagents_used,
        system_prompt=system_prompt,
        active_skills=list(
            dict.fromkeys(
                [
                    *list(
                        state.get(
                            "selected_skills",
                            [],
                        )
                        or []
                    ),
                    *_skills_used_from_tool_records(
                        full_tools_used
                    ),
                ]
            )
        ),
        rag_sources=state.get(
            "rag_sources",
            [],
        ),
        approved_workspaces=state.get(
            "approved_workspaces",
            [],
        ),
        enable_mcp_tools=enable_mcp_tools,
        artifact_requested=bool(
            state.get(
                "artifact_requested",
                False,
            )
        ),
        runtime_skills=runtime_skill_metadata,
        runtime_skill_context=runtime_skill_context,
        execution_events=execution_events,
        request_mode=request_mode,
    )

    last_ai = _last_ai_message(
        messages
    )

    artifact = None

    if not pending_approval:
        # Safe only after the interrupted transaction has fully resolved.
        # Never compact/update an active HITL checkpoint.
        _compact_thread_checkpoint(
            agent,
            config,
        )

        resume_project_root = str(
            state.get("project_root", "")
            or _load_task_metadata(thread_id).get("project_root", "")
            or ""
        ).strip()

        resume_response_text = _response_text(
            last_ai
        )

        resume_response_text = _reconcile_response_with_operational_summary(
            resume_response_text,
            _operational_summary_from_events(execution_events),
        )

        if (
            bool(
                state.get(
                    "artifact_requested",
                    False,
                )
            )
            and resume_project_root
        ):
            validation_status = (
                _project_current_validation_status(
                    resume_project_root
                )
            )

            if validation_status.get(
                "green"
            ) is True:
                packaged = _package_project_artifact(
                    resume_project_root
                )

                if packaged.get("success") is True:
                    artifact = packaged
                else:
                    package_error = str(
                        packaged.get("error", "")
                        or "Unknown packaging error."
                    ).strip()

                    resume_response_text = (
                        resume_response_text
                        + "\n\n"
                        + "Final validation is green, but ZIP packaging failed: "
                        + package_error
                    ).strip()
            else:
                resume_response_text = (
                    resume_response_text
                    + "\n\n"
                    + _artifact_validation_failure_message(
                        validation_status
                    )
                ).strip()

        if resume_project_root and resume_response_text:
            project_event = _project_memory_event_from_run(
                project_root=resume_project_root,
                response_text=resume_response_text,
                tools_used=full_tools_used,
            )
            if project_event:
                _append_project_memory_event(
                    resume_project_root,
                    project_event,
                )

    return {
        "response": (
            "The next terminal command requires explicit approval."
            if pending_approval
            else resume_response_text
        ),
        "runtime_model": _runtime_model(
            last_ai,
            model,
        ),
        "selected_skills": list(
            dict.fromkeys(
                [
                    *list(
                        state.get(
                            "selected_skills",
                            [],
                        )
                        or []
                    ),
                    *_skills_used_from_tool_records(
                        full_tools_used
                    ),
                ]
            )
        ),
        "rag_sources": state.get(
            "rag_sources",
            [],
        ),
        "tools_used": tools_used,
        "tools_enabled": True,
        "pending_approval": pending_approval,
        "execution_mode": "deep_agent",
        "request_mode": request_mode,
        "tool_engine": "deepagents",
        "thread_id": thread_id,
        "checkpoint_backend": backend,
        "subagent_count": len(subagents_used),
        "subagents_used": subagents_used,
        "execution_events": execution_events,
        "operational_summary": _operational_summary_from_events(
            execution_events
        ),
        "runtime_skills": runtime_skill_metadata,
        "runtime_skill_names": runtime_skill_names,
        "artifact": artifact,
    }
