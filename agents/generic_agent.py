"""
Simplified Generic Agent
========================

Architecture:
    user -> LangChain create_agent() -> tools -> create_agent() -> ... -> answer

State:
    - LangGraph checkpointer stores conversation/agent state by thread_id.
    - The real filesystem is the source of truth for project files.
    - No _qe_generation_state.json, persistent generation manifest, bulk-debug
      engine, or custom coding state machine is used.
    - A small generic generate_project_batch tool reuses only the useful bounded
      generation ideas from the old implementation: compact plan, grouped file
      outputs, immediate safe writes, filesystem-based resume, bounded
      provider calls, one-shot truncation continuation, and evidence-based
      completion.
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
import queue
import time
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel, Field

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


GENERIC_AGENT_VERSION = "v37.6.2.3-paid-context-safe"

# One graph step is normally either a model step or a tool step.
# This is a resource/safety bound, not a project-generation workflow.
MAX_GRAPH_STEPS = 60
GRAPH_STEP_TIMEOUT_SECONDS = 300

LLM_INVOKE_TIMEOUT_SECONDS = int(
    os.getenv("QE_ARTIFACT_LLM_TIMEOUT_SECONDS", "120")
)
LLM_HEARTBEAT_SECONDS = int(
    os.getenv("QE_ARTIFACT_HEARTBEAT_SECONDS", "10")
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
    os.getenv("QE_AGENT_RECENT_MESSAGES", "32")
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

# Focused generation workers receive only bounded dependency excerpts.
MAX_ARTIFACT_CONTEXT_CHARS = 9000
MAX_ARTIFACT_CONTEXT_PER_FILE_CHARS = 3000
MAX_ARTIFACT_OUTPUT_CHARS = MAX_FILE_CHARS

# One generic bounded project-generation call can plan many files, then ask the
# focused worker for small groups. This reuses the useful v22-v25 idea (small
# plan + immediate persistence + bounded recovery) without restoring the old
# custom generation state machine or _qe_generation_state.json.
MAX_BULK_FILES = 40
DEFAULT_BULK_BATCH_SIZE = 3
MAX_BULK_BATCH_SIZE = 5
MAX_BULK_OBJECTIVE_CHARS = 6000
MAX_BULK_TREE_CHARS = 3500
MAX_BULK_PLAN_CHARS = 9000
MAX_BULK_DEPENDENCY_CONTEXT_CHARS = 5000
MAX_BULK_SINGLE_DEPENDENCY_CHARS = 1600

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
    path = _extract_windows_path(
        user_prompt
    )

    if path:
        return path

    for item in reversed(
        list(chat_history or [])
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

    return ""


def resolve_thread_id(
    user_prompt: str,
    chat_history=None,
    thread_id: Optional[str] = None,
) -> str:
    """Resolve a stable LangGraph thread.

    Priority:
      1. Explicit thread_id supplied by the UI/caller.
      2. A thread/conversation id already present in chat-history metadata.
      3. Stable hash of an explicit Windows project path.
      4. Stable hash of the first user turn available in chat history.
      5. Stable hash of the current request.

    For project creation/debugging this means the same project path naturally
    reuses the same persisted checkpoint after an interruption/restart.
    """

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

    project_path = _project_path_from_request_or_history(
        user_prompt,
        chat_history,
    )

    if project_path:
        identity = (
            "project:"
            + ntpath.normcase(
                ntpath.normpath(
                    project_path
                )
            )
        )
        prefix = "project"
    else:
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
        prefix = "chat"

    digest = hashlib.sha256(
        identity.encode(
            "utf-8"
        )
    ).hexdigest()[:24]

    return f"{prefix}-{digest}"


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


class WriteFileChunkArgs(
    BaseModel
):
    path: str
    content: str = Field(
        min_length=1,
        max_length=MAX_WRITE_CHARS,
    )
    append: bool = False


class ReplaceInFileArgs(
    BaseModel
):
    path: str
    old_text: str
    new_text: str
    replace_all: bool = False


class SearchFilesArgs(
    BaseModel
):
    query: str
    path: str = "."


class GenerateProjectFileArgs(
    BaseModel
):
    path: str
    instruction: str = Field(
        min_length=10,
        max_length=6000,
    )
    context_paths: list[str] = Field(
        default_factory=list,
        max_length=6,
    )


class GenerateProjectBatchArgs(
    BaseModel
):
    project_root: str
    objective: str = Field(
        min_length=20,
        max_length=MAX_BULK_OBJECTIVE_CHARS,
    )
    preserve_existing: bool = True
    max_files: int = Field(
        default=30,
        ge=1,
        le=MAX_BULK_FILES,
    )
    batch_size: int = Field(
        default=DEFAULT_BULK_BATCH_SIZE,
        ge=1,
        le=MAX_BULK_BATCH_SIZE,
    )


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
    normalized = _normalize_tool_path(
        path
    )

    if not normalized:
        return None, {
            "success": False,
            "error": f"{operation} path is empty.",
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
    """Expose MCP only when the user actually asks for MCP/a named server.

    This keeps unrelated servers out of ordinary local coding tasks while
    preserving normal MCP use for requests that explicitly reference it.
    """

    value = str(
        user_prompt
        or ""
    ).lower()

    if "mcp" in value:
        return True

    try:
        aliases = list(
            get_enabled_mcp_aliases()
            or []
        )
    except Exception:
        aliases = []

    return any(
        str(alias).strip().lower() in value
        for alias in aliases
        if str(alias).strip()
    )




# =========================================================
# BOUNDED FOCUSED-MODEL INVOCATION
# =========================================================

class LLMInvocationTimeoutError(TimeoutError):
    """A focused worker exceeded its wall-clock budget."""


def _invoke_llm_with_timeout(
    llm,
    payload,
    timeout_seconds=LLM_INVOKE_TIMEOUT_SECONDS,
    operation_label="Focused LLM call",
):
    """Bound one focused provider call; never auto-spend a duplicate retry."""

    result_queue = queue.Queue(maxsize=1)

    def _worker():
        try:
            result_queue.put(("result", llm.invoke(payload)))
        except BaseException as error:
            result_queue.put(("error", error))

    worker = threading.Thread(
        target=_worker,
        name="qe-focused-llm",
        daemon=True,
    )
    worker.start()

    started = time.monotonic()
    timeout_seconds = float(timeout_seconds)
    heartbeat = max(1.0, float(LLM_HEARTBEAT_SECONDS))
    next_heartbeat = heartbeat

    print(f"{operation_label} started | timeout={int(timeout_seconds)}s")

    while True:
        elapsed = time.monotonic() - started
        remaining = timeout_seconds - elapsed

        if remaining <= 0:
            raise LLMInvocationTimeoutError(
                f"{operation_label} exceeded {int(timeout_seconds)} seconds. "
                "Filesystem progress is preserved; no automatic retry was started."
            )

        try:
            kind, value = result_queue.get(
                timeout=min(max(0.05, next_heartbeat - elapsed), remaining)
            )
            break
        except queue.Empty:
            elapsed = time.monotonic() - started
            if elapsed + 0.05 >= next_heartbeat:
                print(f"{operation_label} still waiting... {int(elapsed)}s elapsed")
                next_heartbeat += heartbeat

    if kind == "error":
        raise value

    return value


def _merge_continuation_without_duplicate_overlap(prefix, suffix, max_overlap=2000):
    prefix = str(prefix or "").rstrip("\n")
    suffix = str(suffix or "").lstrip("\n")

    if not prefix:
        return suffix
    if not suffix:
        return prefix

    upper = min(len(prefix), len(suffix), int(max_overlap))
    for overlap in range(upper, 0, -1):
        if prefix[-overlap:] == suffix[:overlap]:
            return prefix + suffix[overlap:]

    return prefix + "\n" + suffix


def _provider_reported_truncation(message):
    metadata = getattr(message, "response_metadata", {}) or {}
    values = [
        metadata.get("finish_reason"),
        metadata.get("stop_reason"),
        metadata.get("finishReason"),
    ]
    return any(
        str(value or "").lower()
        in {"length", "max_tokens", "max_output_tokens", "max_tokens_reached"}
        for value in values
    )


def _continue_truncated_artifact_once(worker, path, instruction, partial_content):
    partial = str(partial_content or "")
    tail = partial[-2600:]

    response = _invoke_llm_with_timeout(
        worker,
        [
            SystemMessage(
                content=(
                    "Continue exactly ONE truncated source file. Return ONLY "
                    "the missing continuation text. Do not repeat the prefix, "
                    "use Markdown fences, or explain."
                )
            ),
            HumanMessage(
                content=(
                    f"TARGET FILE: {path}\n\n"
                    f"ORIGINAL REQUIREMENT:\n{str(instruction)[:2500]}\n\n"
                    f"EXACT TAIL ALREADY GENERATED:\n{tail}"
                )
            ),
        ],
        operation_label=f"Artifact continuation: {path}",
    )

    suffix = _strip_artifact_code_fence(_artifact_response_text(response))
    return _merge_continuation_without_duplicate_overlap(partial, suffix)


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
    """Keep verbose test/build output from flooding subsequent model calls."""

    if not isinstance(result, dict):
        return result

    bounded = dict(result)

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


_VALIDATION_STATE = {"mutation_generation": 0, "successful": {}, "failures": {}}
MAX_VALIDATION_REPAIR_ATTEMPTS = max(1, int(os.getenv("QE_AGENT_MAX_VALIDATION_REPAIRS", "2")))

def _reset_validation_state():
    _VALIDATION_STATE["mutation_generation"] = 0
    _VALIDATION_STATE["successful"] = {}
    _VALIDATION_STATE["failures"] = {}

def _mark_workspace_mutation():
    _VALIDATION_STATE["mutation_generation"] += 1

def _validator_key(command, cwd):
    return str(cwd or "").replace("/", "\\").lower().strip() + "::" + re.sub(r"\s+", " ", str(command or "").strip())

def _cached_validator_success(command, cwd):
    r = _VALIDATION_STATE["successful"].get(_validator_key(command, cwd))
    return r if r and r.get("generation") == _VALIDATION_STATE["mutation_generation"] else None

def _record_validator(command, cwd, result):
    key = _validator_key(command, cwd)
    if isinstance(result, dict) and result.get("success"):
        _VALIDATION_STATE["successful"][key] = {"generation": _VALIDATION_STATE["mutation_generation"]}
        _VALIDATION_STATE["failures"][key] = 0
    else:
        _VALIDATION_STATE["failures"][key] = int(_VALIDATION_STATE["failures"].get(key, 0)) + 1

def _validator_limit_reached(command, cwd):
    return int(_VALIDATION_STATE["failures"].get(_validator_key(command, cwd), 0)) >= MAX_VALIDATION_REPAIR_ATTEMPTS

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

    return bounded


def native_write_file(
    path,
    content,
    overwrite=False,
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
    result = execute_tool(
        "write_file",
        {
            "path": path,
            "content": content,
            "overwrite": overwrite,
        },
    )
    if isinstance(result, dict) and result.get("success"):
        _mark_workspace_mutation()
    return result
def native_write_file_chunk(
    path,
    content,
    append=False,
):
    """Provider-safe bounded source-file writer.

    The LLM emits <= 5000 characters per call. Python performs the physical
    append/rewrite through the existing safe filesystem tools.
    """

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

    if not append:
        return execute_tool(
            "write_file",
            {
                "path": path,
                "content": content,
                "overwrite": True,
            },
        )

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
    if isinstance(result, dict) and result.get("success"):
        _mark_workspace_mutation()
    return result
def native_replace_in_file(
    path,
    old_text,
    new_text,
    replace_all=False,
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
    result = execute_tool(
        "replace_in_file",
        {
            "path": path,
            "old_text": old_text,
            "new_text": new_text,
            "replace_all": replace_all,
        },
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
# FOCUSED ARTIFACT GENERATION WORKER
# =========================================================

def _artifact_response_text(message):
    """Extract plain text from a focused generation-model response."""

    content = getattr(message, "content", message)

    if isinstance(content, str):
        return content

    if isinstance(content, list):
        parts = []

        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                value = (
                    item.get("text")
                    or item.get("content")
                    or item.get("output_text")
                )
                if value:
                    parts.append(str(value))

        return "\n".join(parts)

    return str(content or "")


def _strip_artifact_code_fence(content):
    """Remove one outer Markdown code fence if the model added it."""

    value = str(content or "").strip()

    match = re.fullmatch(
        r"```(?:[A-Za-z0-9_+.-]+)?\s*\n?(.*?)\n?```",
        value,
        flags=re.S,
    )

    if match:
        return match.group(1)

    return value


def _load_artifact_context(context_paths):
    """Read a very small bounded set of REAL workspace dependency excerpts."""

    sections = []
    remaining = MAX_ARTIFACT_CONTEXT_CHARS

    for raw_path in list(context_paths or [])[:6]:
        path, blocked = _guard_project_path(
            raw_path,
            "generate_project_file context",
        )

        if blocked:
            continue

        per_file = min(
            MAX_ARTIFACT_CONTEXT_PER_FILE_CHARS,
            remaining,
        )

        result = execute_tool(
            "read_file",
            {
                "path": path,
                "max_chars": per_file,
            },
        )

        if not isinstance(result, dict):
            continue

        content = str(
            result.get("content", "")
            or ""
        )

        if not content:
            continue

        snippet = content[:per_file]
        sections.append(
            f"CONTEXT FILE: {path}\n{snippet}"
        )
        remaining -= len(snippet)

        if remaining <= 0:
            break

    return "\n\n".join(sections)


def _make_artifact_generator(
    provider,
    model,
):
    """Create one focused file-generation function for this agent run.

    The Deep Agent emits only a small path + instruction tool call. This worker
    performs the large source-code generation in a separate LLM invocation,
    outside the agent's native tool-call arguments, then writes the completed
    artifact through the existing protected filesystem layer.
    """

    configured_provider = str(
        os.getenv("QE_ARTIFACT_PROVIDER", "")
        or provider
        or ""
    ).strip()

    configured_model = str(
        os.getenv("QE_ARTIFACT_MODEL", "")
        or model
        or ""
    ).strip()

    def generate_project_file(
        path,
        instruction,
        context_paths=None,
    ):
        path, blocked = _guard_project_path(
            path,
            "generate_project_file",
        )

        if blocked:
            return blocked

        instruction_text = str(
            instruction
            or ""
        ).strip()

        if not instruction_text:
            return {
                "success": False,
                "error": "Artifact generation instruction is empty.",
                "path": path,
            }

        _print_tool(
            "generate_project_file",
            path,
        )

        context = _load_artifact_context(
            context_paths
            or []
        )

        worker = get_llm(
            provider=configured_provider,
            model=configured_model,
        )

        system = (
            "You are a focused source-file generation worker. "
            "Generate exactly ONE complete file for the requested path. "
            "Return ONLY the raw file contents: no Markdown fences, no "
            "explanation, no preamble, no trailing commentary. "
            "Do not call tools. Do not describe what you would do. "
            "Produce production-quality code/content that satisfies the "
            "instruction and is consistent with any supplied context files. "
            "The parent Deep Agent owns planning and validation; your only "
            "job is to produce this one artifact."
        )

        user = (
            f"TARGET FILE:\n{path}\n\n"
            f"INSTRUCTION:\n{instruction_text}"
        )

        if context:
            user += (
                "\n\nRELATED REAL PROJECT CONTEXT:\n"
                + context
            )

        try:
            response = _invoke_llm_with_timeout(
                worker,
                [
                    SystemMessage(
                        content=system
                    ),
                    HumanMessage(
                        content=user
                    ),
                ],
                operation_label=f"Artifact generation: {path}",
            )
        except Exception as error:
            return {
                "success": False,
                "path": path,
                "error": str(error),
                "error_kind": _provider_error_kind(error),
                "artifact_provider": configured_provider,
                "artifact_model": configured_model,
                "retry_recommended": False,
            }

        content = _strip_artifact_code_fence(
            _artifact_response_text(
                response
            )
        )

        if content.strip() and _provider_reported_truncation(response):
            try:
                content = _continue_truncated_artifact_once(
                    worker,
                    path,
                    instruction_text,
                    content,
                )
            except Exception as continuation_error:
                return {
                    "success": False,
                    "path": path,
                    "error": str(continuation_error),
                    "error_kind": _provider_error_kind(continuation_error),
                    "partial_generated_chars": len(content),
                    "artifact_provider": configured_provider,
                    "artifact_model": configured_model,
                    "retry_recommended": False,
                }

        if not content.strip():
            return {
                "success": False,
                "error": "The artifact generation model returned empty content.",
                "path": path,
                "provider": configured_provider,
                "model": configured_model,
            }

        if len(content) > MAX_ARTIFACT_OUTPUT_CHARS:
            return {
                "success": False,
                "error": (
                    "Generated artifact exceeds the configured maximum size "
                    f"of {MAX_ARTIFACT_OUTPUT_CHARS} characters."
                ),
                "path": path,
                "generated_chars": len(content),
            }

        result = execute_tool(
            "write_file",
            {
                "path": path,
                "content": content,
                "overwrite": True,
            },
        )

        if not isinstance(result, dict):
            result = {
                "success": True,
                "result": result,
            }

        result = dict(result)
        result.setdefault(
            "success",
            not bool(result.get("error")),
        )
        result["path"] = path
        result["generated_chars"] = len(content)
        result["artifact_provider"] = configured_provider
        result["artifact_model"] = configured_model

        return result

    return generate_project_file



# =========================================================
# BOUNDED PROJECT GENERATION
# =========================================================

class _ProjectPlanFile(BaseModel):
    path: str
    purpose: str = ""
    depends_on: list[str] = Field(
        default_factory=list,
        max_length=12,
    )


class _ProjectPlan(BaseModel):
    architecture: str = ""
    files: list[_ProjectPlanFile] = Field(
        default_factory=list,
        max_length=MAX_BULK_FILES,
    )


def _extract_json_object(text):
    value = str(text or "").strip()

    if value.startswith("```"):
        value = re.sub(
            r"^```(?:json)?\s*",
            "",
            value,
            flags=re.I,
        )
        value = re.sub(
            r"\s*```$",
            "",
            value,
        )

    try:
        parsed = json.loads(value)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass

    start = value.find("{")
    end = value.rfind("}")

    if start >= 0 and end > start:
        return json.loads(value[start:end + 1])

    raise ValueError("The project planner did not return a JSON object.")


def _plan_project_files(
    worker,
    project_root,
    objective,
    tree,
    preserve_existing,
    max_files,
):
    """One compact architecture call: paths/purposes/dependencies only."""

    system = (
        "You are a compact software-project planner. Return ONLY valid JSON. "
        "Do not generate source-code contents. Plan the minimum coherent set "
        "of files required to satisfy the objective. Keep paths relative to "
        "project_root. Avoid unnecessary boilerplate. Dependencies must name "
        "other relative file paths from the same plan."
    )

    user = (
        f"PROJECT ROOT:\n{project_root}\n\n"
        f"OBJECTIVE:\n{str(objective)[:MAX_BULK_OBJECTIVE_CHARS]}\n\n"
        "CURRENT REAL FILESYSTEM TREE (may be empty/partial):\n"
        f"{str(tree or '')[:MAX_BULK_TREE_CHARS]}\n\n"
        f"PRESERVE EXISTING FILES: {bool(preserve_existing)}\n"
        f"MAXIMUM FILES: {int(max_files)}\n\n"
        "Return exactly this JSON shape:\n"
        "{\n"
        '  "architecture": "short implementation summary",\n'
        '  "files": [\n'
        '    {"path": "relative/path.ext", "purpose": "what this file must do", '
        '"depends_on": ["relative/dependency.ext"]}\n'
        "  ]\n"
        "}"
    )

    response = _invoke_llm_with_timeout(
        worker,
        [
            SystemMessage(content=system),
            HumanMessage(content=user),
        ],
        operation_label="Compact project planning",
    )

    payload = _extract_json_object(
        _artifact_response_text(response)
    )

    plan = _ProjectPlan.model_validate(payload)

    normalized_files = []
    seen = set()

    for item in plan.files[:max_files]:
        relative = _safe_relative_project_path(item.path)
        key = relative.lower()

        if key in seen:
            continue

        seen.add(key)

        dependencies = []
        for dep in list(item.depends_on or [])[:12]:
            try:
                dependencies.append(
                    _safe_relative_project_path(dep)
                )
            except Exception:
                continue

        normalized_files.append(
            {
                "path": relative,
                "purpose": str(item.purpose or "").strip(),
                "depends_on": dependencies,
            }
        )

    if not normalized_files:
        raise ValueError("The project planner returned no usable files.")

    return {
        "architecture": str(plan.architecture or "").strip()[:3000],
        "files": normalized_files,
    }


def _dependency_context_for_batch(
    project_root,
    entries,
):
    """Read only direct dependency excerpts for the current generation batch."""

    dependencies = []
    seen = set()

    for entry in entries:
        for dep in list(entry.get("depends_on", []) or []):
            key = str(dep).lower()
            if key and key not in seen:
                seen.add(key)
                dependencies.append(dep)

    sections = []
    remaining = MAX_BULK_DEPENDENCY_CONTEXT_CHARS

    for relative in dependencies:
        if remaining <= 0:
            break

        full_path = _join_project_root(
            project_root,
            relative,
        )

        per_file = min(
            MAX_BULK_SINGLE_DEPENDENCY_CHARS,
            remaining,
        )

        result = execute_tool(
            "read_file",
            {
                "path": full_path,
                "max_chars": per_file,
            },
        )

        if _result_is_missing_file(result):
            continue

        content = str(
            result.get("content", "")
            or ""
        )[:per_file]

        if not content:
            continue

        sections.append(
            f"DEPENDENCY: {relative}\n{content}"
        )
        remaining -= len(content)

    return "\n\n".join(sections)


def _parse_complete_file_blocks(text):
    """Salvage every COMPLETE file block; ignore any truncated tail."""

    value = str(text or "")
    pattern = re.compile(
        r"(?ms)^<<<FILE:(?P<path>[^\r\n>]+)>>>\s*\n"
        r"(?P<content>.*?)"
        r"\n?^<<<END_FILE>>>\s*$"
    )

    files = []

    for match in pattern.finditer(value):
        try:
            relative = _safe_relative_project_path(
                match.group("path").strip()
            )
        except Exception:
            continue

        content = match.group("content")

        files.append(
            {
                "path": relative,
                "content": content,
            }
        )

    return files


def _write_generated_file(
    project_root,
    relative_path,
    content,
    overwrite=True,
):
    full_path = _join_project_root(
        project_root,
        relative_path,
    )

    parent = (
        ntpath.dirname(full_path)
        if re.match(r"^[A-Za-z]:[\\/]", full_path)
        else str(Path(full_path).parent)
    )

    if parent:
        execute_tool(
            "create_directory",
            {"path": parent},
        )

    return execute_tool(
        "write_file",
        {
            "path": full_path,
            "content": str(content or ""),
            "overwrite": bool(overwrite),
        },
    )


def _generate_project_batch_call(
    worker,
    project_root,
    objective,
    architecture,
    entries,
):
    """Generate a small group of complete files in one focused model call."""

    dependency_context = _dependency_context_for_batch(
        project_root,
        entries,
    )

    file_contract = "\n".join(
        (
            f"- {entry['path']}: {entry.get('purpose', '')}"
            + (
                f" | depends_on={entry.get('depends_on', [])}"
                if entry.get("depends_on")
                else ""
            )
        )
        for entry in entries
    )

    system = (
        "You are a focused multi-file software artifact worker. Generate only "
        "the requested files. Do not call tools. Do not explain. Every file "
        "must be complete and production-quality. Return file blocks exactly "
        "using <<<FILE:relative/path>>> followed by raw contents and "
        "<<<END_FILE>>>. Do not use Markdown fences. If output capacity is "
        "tight, finish fewer COMPLETE blocks rather than starting a block you "
        "cannot finish."
    )

    user = (
        f"PRODUCT OBJECTIVE:\n{str(objective)[:MAX_BULK_OBJECTIVE_CHARS]}\n\n"
        f"ARCHITECTURE:\n{str(architecture or '')[:2500]}\n\n"
        "FILES FOR THIS BATCH:\n"
        f"{file_contract[:4000]}\n"
    )

    if dependency_context:
        user += (
            "\nDIRECT DEPENDENCY EXCERPTS:\n"
            + dependency_context
        )

    response = _invoke_llm_with_timeout(
        worker,
        [
            SystemMessage(content=system),
            HumanMessage(content=user),
        ],
        operation_label="Bounded project file batch",
    )

    return _parse_complete_file_blocks(
        _artifact_response_text(response)
    )


def _make_project_batch_generator(
    provider,
    model,
):
    """Create a generic bounded bulk generator.

    The parent Deep Agent performs ONE small tool call. Python then:
      1. asks a focused worker for a compact path/purpose plan,
      2. generates small groups of files per model call,
      3. writes each complete file immediately,
      4. returns only a compact summary to the parent.

    No custom generation-state file is used; the real filesystem is the
    continuation source of truth.
    """

    configured_provider = str(
        os.getenv("QE_ARTIFACT_PROVIDER", "")
        or provider
        or ""
    ).strip()

    configured_model = str(
        os.getenv("QE_ARTIFACT_MODEL", "")
        or model
        or ""
    ).strip()

    def generate_project_batch(
        project_root,
        objective,
        preserve_existing=True,
        max_files=30,
        batch_size=DEFAULT_BULK_BATCH_SIZE,
    ):
        project_root, blocked = _guard_project_path(
            project_root,
            "generate_project_batch",
        )

        if blocked:
            return blocked

        _print_tool(
            "generate_project_batch",
            project_root,
        )

        objective_text = str(
            objective
            or ""
        ).strip()[:MAX_BULK_OBJECTIVE_CHARS]

        if not objective_text:
            return {
                "success": False,
                "error": "Project generation objective is empty.",
                "project_root": project_root,
            }

        max_files = max(
            1,
            min(
                int(max_files or 30),
                MAX_BULK_FILES,
            ),
        )

        batch_size = max(
            1,
            min(
                int(batch_size or DEFAULT_BULK_BATCH_SIZE),
                MAX_BULK_BATCH_SIZE,
            ),
        )

        root_result = execute_tool(
            "create_directory",
            {"path": project_root},
        )

        if _result_is_missing_file(root_result):
            return {
                "success": False,
                "error": "Could not create/access project root.",
                "project_root": project_root,
                "root_result": root_result,
            }

        tree_result = execute_tool(
            "repository_tree",
            {
                "path": project_root,
                "max_depth": 5,
            },
        )

        tree = ""
        if isinstance(tree_result, dict):
            tree = str(
                tree_result.get("tree", "")
                or ""
            )[:MAX_BULK_TREE_CHARS]

        worker = get_llm(
            provider=configured_provider,
            model=configured_model,
        )

        try:
            plan = _plan_project_files(
                worker=worker,
                project_root=project_root,
                objective=objective_text,
                tree=tree,
                preserve_existing=bool(preserve_existing),
                max_files=max_files,
            )
        except Exception as error:
            return {
                "success": False,
                "project_root": project_root,
                "error": str(error),
                "error_kind": _provider_error_kind(error),
                "stage": "planning",
                "artifact_provider": configured_provider,
                "artifact_model": configured_model,
                "retry_recommended": False,
            }

        planned = list(plan.get("files", []) or [])
        pending = []
        preserved = []

        for entry in planned:
            full_path = _join_project_root(
                project_root,
                entry["path"],
            )

            if (
                preserve_existing
                and _workspace_file_exists(full_path)
            ):
                preserved.append(entry["path"])
                continue

            pending.append(entry)

        written = []
        failed = []
        provider_error = None

        # Generate only small groups. Complete files are persisted before the
        # next provider call, so an interruption never loses prior work.
        for index in range(
            0,
            len(pending),
            batch_size,
        ):
            entries = pending[
                index:index + batch_size
            ]

            try:
                generated = _generate_project_batch_call(
                    worker=worker,
                    project_root=project_root,
                    objective=objective_text,
                    architecture=plan.get("architecture", ""),
                    entries=entries,
                )
            except Exception as error:
                provider_error = {
                    "error": str(error),
                    "error_kind": _provider_error_kind(error),
                    "stage": "generation",
                }
                break

            returned_by_path = {
                item["path"].lower(): item
                for item in generated
            }

            for entry in entries:
                relative = entry["path"]
                item = returned_by_path.get(
                    relative.lower()
                )

                if item is None:
                    failed.append(
                        {
                            "path": relative,
                            "error": (
                                "The batch worker did not return a complete "
                                "file block; likely output truncation."
                            ),
                        }
                    )
                    continue

                content = str(
                    item.get("content", "")
                    or ""
                )

                if not content.strip():
                    failed.append(
                        {
                            "path": relative,
                            "error": "Generated file content was empty.",
                        }
                    )
                    continue

                if len(content) > MAX_ARTIFACT_OUTPUT_CHARS:
                    failed.append(
                        {
                            "path": relative,
                            "error": (
                                "Generated file exceeded the configured "
                                "maximum artifact size."
                            ),
                        }
                    )
                    continue

                write_result = _write_generated_file(
                    project_root=project_root,
                    relative_path=relative,
                    content=content,
                    overwrite=True,
                )

                if (
                    isinstance(write_result, dict)
                    and write_result.get("success") is False
                ):
                    failed.append(
                        {
                            "path": relative,
                            "error": str(
                                write_result.get(
                                    "error",
                                    "write failed",
                                )
                            ),
                        }
                    )
                else:
                    written.append(relative)

        remaining_paths = {
            entry["path"]
            for entry in pending
        } - set(written)

        for item in failed:
            remaining_paths.add(
                item.get("path", "")
            )

        remaining_paths.discard("")

        success = (
            provider_error is None
            and not remaining_paths
        )

        completion_status = (
            "complete"
            if success
            else ("blocked" if provider_error is not None else "partial")
        )

        return {
            "success": success,
            "completion_status": completion_status,
            "completion_evidence": {
                "planned_count": len(planned),
                "preserved_count": len(preserved),
                "written_count": len(written),
                "remaining_count": len(remaining_paths),
                "provider_blocked": provider_error is not None,
            },
            "project_root": project_root,
            "architecture": str(
                plan.get("architecture", "")
                or ""
            )[:1200],
            "planned_files": len(planned),
            "preserved_existing": preserved,
            "written_files": written,
            "remaining_files": sorted(remaining_paths),
            "failed_files": failed[:10],
            "provider_error": provider_error,
            "artifact_provider": configured_provider,
            "artifact_model": configured_model,
            "continuation": (
                "Real filesystem is authoritative. On a later run, call this "
                "tool again with preserve_existing=true to skip completed files."
                if not success
                else "Project generation batch completed."
            ),
            "post_generation_guidance": (
                "Generation evidence is complete. Do not reread every generated "
                "file. Inspect the tree at most once if needed, run one relevant "
                "finite validator, and read only files implicated by validation."
                if success
                else "Preserve existing files and continue only the remaining work."
            ),
        }

    return generate_project_batch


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

    original_command = str(
        command
        or ""
    ).strip()

    if not original_command:
        return {
            "success": False,
            "error": "Command is empty.",
        }

    cached = _cached_validator_success(original_command, cwd)
    if cached is not None:
        return {
            "success": True,
            "cached_validation": True,
            "command": original_command,
            "cwd": str(cwd or "").strip(),
            "message": "Identical validator already passed after the latest filesystem mutation; command not executed again.",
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

    preview = execute_tool(
        "run_command",
        {
            "command": executed_command,
            "timeout": timeout,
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
        return bounded

    # This pauses the Deep Agents LangGraph at the tool node. The checkpoint contains the
    # conversation and the pending tool call.
    resume_value = interrupt(
        {
            "type": "command_approval",
            "command": executed_command,
            "original_command": original_command,
            "cwd": effective_cwd,
            "timeout": timeout,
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
            _record_validator(original_command, effective_cwd, supplied_result)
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
        return {
            "success": False,
            "approved": False,
            "error": "The user declined command execution.",
            "command": executed_command,
            "cwd": effective_cwd,
        }

    # Future UI path: if the UI only returns approval=True, execute exactly
    # once here through the same Python terminal policy.
    return _bound_command_result(
        execute_tool(
            "run_command",
            {
                "command": executed_command,
                "timeout": timeout,
                "cwd": effective_cwd,
                "approved": True,
            },
        )
    )


# =========================================================
# MCP
# =========================================================

def native_mcp_list_servers():
    _print_tool(
        "mcp_list_servers"
    )
    return execute_tool(
        "mcp_list_servers",
        {},
    )


def native_mcp_list_tools(
    server_name,
):
    _print_tool(
        "mcp_list_tools",
        server_name,
    )
    return execute_tool(
        "mcp_list_tools",
        {
            "server_name": server_name,
        },
    )


def native_mcp_call_tool(
    server_name,
    tool_name,
    arguments=None,
):
    _print_tool(
        "mcp_call_tool",
        f"{server_name}:{tool_name}",
    )
    return execute_tool(
        "mcp_call_tool",
        {
            "server_name": server_name,
            "tool_name": tool_name,
            "arguments": (
                arguments
                or {}
            ),
        },
    )


# =========================================================
# LANGCHAIN TOOL LIST
# =========================================================

def build_native_tools(
    enable_mcp=True,
    artifact_provider=None,
    artifact_model=None,
):
    """Return the controlled QE capability surface for Deep Agents."""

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
                "Read a bounded excerpt of a real project file. Use offset_chars to continue; do not pull an entire large file into model context."
            ),
            args_schema=ReadFileArgs,
        ),
        StructuredTool.from_function(
            func=native_write_file,
            name="workspace_write_file",
            description=(
                f"Create/replace a SMALL text file up to {MAX_WRITE_CHARS} "
                "characters. PATH MUST be one normal absolute filesystem path "
                "when working outside the repository, e.g. "
                r"D:\QE Accelerator\project\app.py. Never use visual "
                "separators such as '::' between path components. Use "
                "write_file_chunk for larger files."
            ),
            args_schema=WriteFileArgs,
        ),
        StructuredTool.from_function(
            func=native_write_file_chunk,
            name="workspace_write_file_chunk",
            description=(
                f"Manual fallback only: write a large source file in chunks of at most "
                f"{MAX_WRITE_CHARS} characters. Start with append=false, then "
                "continue the same path with append=true."
            ),
            args_schema=WriteFileChunkArgs,
        ),
        StructuredTool.from_function(
            func=native_replace_in_file,
            name="workspace_replace_in_file",
            description=(
                "Make a small exact replacement in an existing text/source file."
            ),
            args_schema=ReplaceInFileArgs,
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
            func=_make_artifact_generator(
                provider=artifact_provider,
                model=artifact_model,
            ),
            name="generate_project_file",
            description=(
                "Generate ONE substantial real project file using a separate "
                "focused LLM call, then persist it through the protected "
                "filesystem layer. Prefer this for large HTML/CSS/JS/source "
                "files that would otherwise require a huge native tool-call "
                "argument. Keep instruction concise and specific. Supply up to "
                "6 related real project files in context_paths when consistency "
                "with existing code/styles is useful."
            ),
            args_schema=GenerateProjectFileArgs,
        ),
        StructuredTool.from_function(
            func=_make_project_batch_generator(
                provider=artifact_provider,
                model=artifact_model,
            ),
            name="generate_project_batch",
            description=(
                "Generate or resume a substantial MULTI-FILE real project with "
                "one small parent-agent tool call. Internally performs one "
                "compact architecture plan, bounded multi-file generation "
                "batches, immediate safe writes, and filesystem-based resume. "
                "Prefer this over repeated generate_project_file calls when the "
                "user asks for a complete app/site/framework or several related "
                "files. Use preserve_existing=true on continuation."
            ),
            args_schema=GenerateProjectBatchArgs,
        ),
        StructuredTool.from_function(
            func=native_run_command,
            name="run_command",
            description=(
                "Run a controlled FINITE program/test/build command. Use cwd "
                "for the project directory instead of cd. This is Windows "
                "PowerShell: do not use Linux inspection commands such as ls "
                "or pwd. Never create/edit files through the terminal; use the "
                "filesystem tools. Python policy decides whether human approval "
                "is required."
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
    """Infer actual skill use from native progressive-disclosure read_file calls."""

    used = []

    for record in list(tools_used or []):
        if not isinstance(record, dict):
            continue

        tool_name = str(
            record.get("tool_name", "")
            or ""
        ).strip()

        if tool_name not in {
            "read_file",
            "ls",
            "glob",
            "grep",
        }:
            continue

        arguments = record.get(
            "arguments",
            {},
        ) or {}

        if not isinstance(arguments, dict):
            continue

        path = str(
            arguments.get("path", "")
            or arguments.get("file_path", "")
            or ""
        ).replace("\\", "/")

        match = re.search(
            r"(?:^|/)(?:skills)/([^/]+)/SKILL\.md$",
            path,
            flags=re.I,
        )

        if not match:
            continue

        name = _slugify_skill_name(
            match.group(1)
        )

        if name not in used:
            used.append(name)

    return used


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
# SYSTEM PROMPT
# =========================================================

def _build_system_prompt(
    document_context="",
    approved_workspaces=None,
):
    enabled_mcp = []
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
- Skills are provided through Deep Agents' NATIVE SkillsMiddleware. There is no
  custom QE skill router and no extra LLM classification call.
- Native skills use progressive disclosure: first inspect the compact skill
  metadata supplied by Deep Agents; read a skill's /skills/<name>/SKILL.md only
  when its description directly matches the current task.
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
- workspace_write_file: create/replace a small real project file.
- workspace_write_file_chunk: create a large real project file incrementally.
- workspace_replace_in_file: make a targeted real project edit.
- workspace_search_files: search real project contents.
- generate_project_file: generate ONE substantial real project file through a
  separate focused LLM call and persist it safely.
- generate_project_batch: preferred for a substantial MULTI-FILE project. One
  small parent tool call performs a compact plan, bounded grouped generation,
  immediate persistence, and filesystem-based continuation.
- run_command: execute controlled finite tests/builds/programs on the host.

Never claim that a file exists in the real project merely because it exists in
Deep Agents scratch StateBackend. The REAL filesystem is authoritative.

VALIDATION / COMPLETION DISCIPLINE
- Every successful real-workspace mutation makes earlier validation stale.
- After the final mutation, run the smallest relevant validator exactly once.
- If it passes and no later mutation occurs, FINISH.
- Never rerun an identical successful validator without an intervening mutation;
  the tool layer returns cached success evidence instead.
- If validation fails, make a targeted repair and validate once again.
- Repair/validation cycles are bounded. If the same validator keeps failing,
  report the blocker instead of looping.
- Never edit already-correct files merely to continue after a successful final validation.
- Required completion order: final mutation -> validation -> PASS -> no more mutation -> DONE.

CORE BEHAVIOR
- For normal questions, answer normally without unnecessary tools.
- For existing projects, inspect the real workspace before editing.
- For a new substantial multi-file app/site/framework/project, prefer ONE
  generate_project_batch call instead of alternating model->read->model->write
  for every file. This is the low-turn/low-context path.
- For one substantial file, prefer generate_project_file. Your call should
  contain only the path, concise file-specific instruction, and optional small
  context_paths. Never place the full file contents in your own tool arguments.
- Keep the parent context lean: use bounded workspace_read_file excerpts and
  offsets. Do not read a whole large file unless the user explicitly needs it.
- Do not repeatedly call tree/list/read after successful generation. Inspect
  once, repair only evidence-backed gaps, then validate once.
- Treat completion as an evidence contract: planned/preserved/written/remaining
  files plus validation evidence determine completion, not model confidence.
- If a focused provider call times out, preserve disk progress and stop; never
  automatically issue the same expensive request again.
- Use workspace_write_file directly for small files and
  workspace_replace_in_file for targeted repairs.
- If an earlier run stopped, the real project on disk is authoritative.
  For multi-file generation continuation, call generate_project_batch with
  preserve_existing=true so completed files are skipped without replaying the
  old checkpoint's large tool history.
- workspace_write_file_chunk remains available as a bounded manual fallback,
  but prefer generate_project_file for a new substantial file because it keeps
  large source generation outside the Deep Agent's native tool-call payload.
- After coding, run relevant finite tests/build/validation when needed to support
  a completion claim. If validation fails, inspect evidence, repair minimally,
  and validate again.
- Never invent files, command output, test results, MCP data, or success.
- If a generation tool returns quota/rate-limit/context/provider failure, do not
  immediately retry the same expensive operation. Preserve filesystem progress
  and report the blocker so the user can resume or switch model/provider.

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
- Use normal Windows paths such as D:\\QE Accelerator\\project\\src\\app.py.
- Pass project directories via run_command.cwd rather than cd.
- Never inspect or modify .qe_agent as project content.
- Use MCP only when the request actually requires MCP or a named enabled server.

ARTIFACT GENERATION
- The focused artifact worker normally uses the same provider/model selected
  for the parent agent.
- QE_ARTIFACT_PROVIDER and QE_ARTIFACT_MODEL may override that worker model
  without changing the parent Deep Agent model.

STATE AND CONTINUATION
- LangGraph SQLite checkpointing preserves the Deep Agent thread.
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
- After generate_project_batch returns completion_status=complete, do NOT reread
  all generated files. Use completion_evidence as generation evidence, inspect
  the tree at most once if needed, run one relevant finite validator, and read
  only a file implicated by failed validation or a concrete gap.
- No _qe_generation_state.json, custom generation manifest, FILE protocol, bulk
  generation/debug engine, or custom coding state machine is used.
""".strip()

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

    if document_context:
        prompt += (
            "\n\nDOCUMENT KNOWLEDGE\n"
            + str(document_context)
            + "\nGround document-dependent claims in this supplied knowledge. "
              "If it is insufficient, say so rather than inventing facts."
        )

    return prompt


# =========================================================
# CREATE AGENT
# =========================================================

def _build_agent(
    llm,
    system_prompt,
    enable_tools=True,
    enable_mcp_tools=True,
    artifact_provider=None,
    artifact_model=None,
    enable_native_skills=True,
):
    """Build the Deep Agents harness around our controlled QE tools."""

    checkpointer, checkpoint_backend = _get_checkpointer()

    tools = (
        build_native_tools(
            enable_mcp=bool(enable_mcp_tools),
            artifact_provider=artifact_provider,
            artifact_model=artifact_model,
        )
        if enable_tools
        else []
    )

    backend = (
        StateBackend()
        if StateBackend is not None
        else None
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

    if enable_native_skills and backend is not None:
        # This activates Deep Agents' built-in SkillsMiddleware. Skill contents
        # themselves are seeded into StateBackend via invoke(files=...).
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

    if (
        not force
        and not unsafe_tool_calls
        and not broken_tool_protocol
        and len(messages) <= MAX_RECENT_MESSAGES
        and before_chars <= MAX_MODEL_CONTEXT_CHARS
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

    if (
        len(messages) > MAX_RECENT_MESSAGES
        or before_chars > MAX_MODEL_CONTEXT_CHARS
    ):
        reasons.append("context-bound")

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
    system_prompt,
    active_skills,
    rag_sources,
    approved_workspaces,
    enable_mcp_tools=True,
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
            "tools_used": list(
                tools_used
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

    _reset_validation_state()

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
            "tools_enabled": bool(
                enable_tools
            ),
            "pending_approval": None,
            "execution_mode": "deep_agent",
            "tool_engine": "deepagents",
            "thread_id": "",
            "checkpoint_backend": "",
        }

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

    document_context, rag_sources = _build_document_context(
        user_prompt=user_prompt,
        documents=documents,
        use_rag=bool(
            use_rag
        ),
    )

    system_prompt = _build_system_prompt(
        document_context=document_context,
        approved_workspaces=approved_workspaces,
    )

    llm = get_llm(
        provider=provider,
        model=model,
    )

    enable_mcp_tools = _should_expose_mcp_tools(
        user_prompt
    )

    agent, backend = _build_agent(
        llm=llm,
        system_prompt=system_prompt,
        enable_tools=bool(
            enable_tools
        ),
        enable_mcp_tools=enable_mcp_tools,
        artifact_provider=provider,
        artifact_model=model,
        enable_native_skills=bool(native_skill_files),
    )

    config = {
        "configurable": {
            "thread_id": resolved_thread_id,
        },
        "recursion_limit": MAX_GRAPH_STEPS,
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
        "Thread:",
        resolved_thread_id,
    )
    print(
        "Checkpoint:",
        backend,
    )
    print(
        "Tools enabled:",
        bool(enable_tools),
    )
    print(
        "MCP tools exposed:",
        bool(
            enable_tools
            and enable_mcp_tools
        ),
    )

    # Resolve durable task metadata BEFORE message compaction. Objective/project
    # root live outside messages and therefore survive summarization.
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
        input_messages = _history_to_messages(
            chat_history
        )
        input_messages.append(
            HumanMessage(
                content=user_prompt
            )
        )

    try:
        invoke_payload = {
            "messages": input_messages,
        }

        if native_skill_files:
            # Required by StateBackend-backed native Deep Agents skills.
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

        return {
            "response": (
                "The agent run stopped before completion:\n\n"
                f"{error}\n\n"
                "Completed tool/file work remains on disk and the latest "
                "successful LangGraph state is checkpointed. Retry/continue "
                f"using thread `{resolved_thread_id}`."
            ),
            "runtime_model": model,
            "selected_skills": _skills_used_from_tool_records(
                _tools_used_from_messages(checkpoint_messages)
            ),
            "rag_sources": rag_sources,
            "tools_used": _tools_used_from_messages(
                checkpoint_messages
            ),
            "tools_enabled": bool(
                enable_tools
            ),
            "pending_approval": None,
            "execution_mode": "deep_agent",
            "tool_engine": "deepagents",
            "thread_id": resolved_thread_id,
            "checkpoint_backend": backend,
        }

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

    tools_used = _tools_used_from_messages(
        messages
    )

    interrupt_info = _snapshot_interrupt(
        snapshot
    )

    pending_approval = _build_pending_approval(
        interrupt_info=interrupt_info,
        thread_id=resolved_thread_id,
        backend=backend,
        tools_used=tools_used,
        system_prompt=system_prompt,
        active_skills=_skills_used_from_tool_records(
            tools_used
        ),
        rag_sources=rag_sources,
        approved_workspaces=approved_workspaces,
        enable_mcp_tools=enable_mcp_tools,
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

        # Keep the next turn small without touching an active HITL interrupt.
        _compact_thread_checkpoint(
            agent,
            config,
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
            enable_tools
        ),
        "pending_approval": pending_approval,
        "execution_mode": "deep_agent",
        "tool_engine": "deepagents",
        "thread_id": resolved_thread_id,
        "checkpoint_backend": backend,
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

    if not system_prompt:
        system_prompt = _build_system_prompt(
            approved_workspaces=state.get(
                "approved_workspaces",
                [],
            )
        )

    llm = get_llm(
        provider=provider,
        model=model,
    )

    enable_mcp_tools = bool(
        state.get(
            "enable_mcp_tools",
            True,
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
        artifact_provider=provider,
        artifact_model=model,
        enable_native_skills=bool(native_skill_files),
    )

    config = {
        "configurable": {
            "thread_id": thread_id,
        },
        "recursion_limit": MAX_GRAPH_STEPS,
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

        return {
            "response": (
                "The agent resumed the checkpoint, but execution stopped "
                "before completion:\n\n"
                f"{error}\n\n"
                f"Checkpoint thread: `{thread_id}`."
            ),
            "runtime_model": model,
            "selected_skills": _skills_used_from_tool_records(
                _tools_used_from_messages(messages)
            ),
            "rag_sources": state.get(
                "rag_sources",
                [],
            ),
            "tools_used": _tools_used_from_messages(
                messages
            ),
            "tools_enabled": True,
            "pending_approval": None,
            "execution_mode": "deep_agent",
            "tool_engine": "deepagents",
            "thread_id": thread_id,
            "checkpoint_backend": backend,
        }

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

    tools_used = _tools_used_from_messages(
        messages
    )

    interrupt_info = _snapshot_interrupt(
        snapshot
    )

    pending_approval = _build_pending_approval(
        interrupt_info=interrupt_info,
        thread_id=thread_id,
        backend=backend,
        tools_used=tools_used,
        system_prompt=system_prompt,
        active_skills=state.get(
            "selected_skills",
            [],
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
    )

    last_ai = _last_ai_message(
        messages
    )

    return {
        "response": (
            "The next terminal command requires explicit approval."
            if pending_approval
            else _response_text(
                last_ai
            )
        ),
        "runtime_model": _runtime_model(
            last_ai,
            model,
        ),
        "selected_skills": _skills_used_from_tool_records(
            tools_used
        ),
        "rag_sources": state.get(
            "rag_sources",
            [],
        ),
        "tools_used": tools_used,
        "tools_enabled": True,
        "pending_approval": pending_approval,
        "execution_mode": "deep_agent",
        "tool_engine": "deepagents",
        "thread_id": thread_id,
        "checkpoint_backend": backend,
    }
