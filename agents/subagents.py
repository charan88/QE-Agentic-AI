"""
Subagent policy for the QE Generic Agent.

Deep Agents owns:
    - task() tool
    - general-purpose subagent creation
    - isolated subagent context
    - parallel/sequential task execution

This module owns QE-specific policy:
    - maximum concurrency
    - when delegation should be used
    - capability sets for the same generic worker
    - writable-task ownership and concurrency rules
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


SUBAGENT_POLICY_VERSION = "v37.6.4.14-bounded-execution-policy"


MAX_CONCURRENT_SUBAGENTS = max(
    1,
    min(
        int(
            os.getenv(
                "QE_AGENT_MAX_SUBAGENTS",
                "3",
            )
        ),
        8,
    ),
)


# =========================================================
# GENERIC-WORKER CAPABILITY SETS
# =========================================================

CAPABILITY_READ_ONLY = "read_only"
CAPABILITY_WRITE = "write"
CAPABILITY_EXECUTE = "execute"
CAPABILITY_FULL = "full"


READ_ONLY_TOOLS = frozenset(
    {
        "workspace_tree",
        "workspace_list_directory",
        "workspace_read_file",
        "workspace_search_files",
    }
)


WRITE_TOOLS = frozenset(
    {
        *READ_ONLY_TOOLS,
        "workspace_create_directory",
        "workspace_write_file",
        "workspace_write_file_chunk",
        "workspace_replace_in_file",
    }
)


EXECUTE_TOOLS = frozenset(
    {
        *READ_ONLY_TOOLS,
        "run_command",
        "mcp_list_servers",
        "mcp_list_tools",
        "mcp_call_tool",
    }
)


FULL_TOOLS = frozenset(
    {
        *WRITE_TOOLS,
        *EXECUTE_TOOLS,
    }
)


CAPABILITY_TOOL_MAP = {
    CAPABILITY_READ_ONLY: READ_ONLY_TOOLS,
    CAPABILITY_WRITE: WRITE_TOOLS,
    CAPABILITY_EXECUTE: EXECUTE_TOOLS,
    CAPABILITY_FULL: FULL_TOOLS,
}


# Host execution is intentionally centralized behind one tool.  No capability
# profile receives a second/raw shell execution surface.
HOST_EXECUTION_TOOLS = frozenset({"run_command"})

# These tools are parent-only orchestration capabilities and must never leak
# into delegated worker surfaces.
PARENT_ONLY_TOOLS = frozenset({"register_subagent_write_scope"})


def _validate_capability_invariants() -> None:
    """Fail fast if a future edit weakens the subagent security boundary."""

    for profile_name, allowed_tools in CAPABILITY_TOOL_MAP.items():
        leaked_parent_tools = set(allowed_tools).intersection(PARENT_ONLY_TOOLS)
        if leaked_parent_tools:
            raise RuntimeError(
                f"Subagent profile {profile_name!r} exposes parent-only tools: "
                f"{sorted(leaked_parent_tools)}"
            )

        unexpected_execution_tools = {
            tool
            for tool in allowed_tools
            if tool in HOST_EXECUTION_TOOLS and tool != "run_command"
        }
        if unexpected_execution_tools:
            raise RuntimeError(
                f"Subagent profile {profile_name!r} exposes unsupported host "
                f"execution tools: {sorted(unexpected_execution_tools)}"
            )

    if "run_command" in READ_ONLY_TOOLS or "run_command" in WRITE_TOOLS:
        raise RuntimeError(
            "read_only/write profiles must not receive host execution capability."
        )

    if "run_command" not in EXECUTE_TOOLS or "run_command" not in FULL_TOOLS:
        raise RuntimeError(
            "execute/full profiles must use the centralized run_command boundary."
        )


_validate_capability_invariants()


@dataclass(frozen=True)
class SubagentCapabilityProfile:
    """Resolved capability set for one invocation of the generic worker."""

    name: str
    allowed_tools: frozenset[str]
    can_write: bool
    can_execute: bool


def get_subagent_capability_profile(
    profile_name: str | None,
) -> SubagentCapabilityProfile:
    """Return the normalized capability set for one generic-worker task."""

    normalized = str(
        profile_name
        or CAPABILITY_READ_ONLY
    ).strip().lower()

    if normalized not in CAPABILITY_TOOL_MAP:
        normalized = CAPABILITY_READ_ONLY

    allowed_tools = CAPABILITY_TOOL_MAP[
        normalized
    ]

    return SubagentCapabilityProfile(
        name=normalized,
        allowed_tools=allowed_tools,
        can_write=normalized in {
            CAPABILITY_WRITE,
            CAPABILITY_FULL,
        },
        can_execute=normalized in {
            CAPABILITY_EXECUTE,
            CAPABILITY_FULL,
        },
    )


def get_allowed_subagent_tools(
    profile_name: str | None,
) -> frozenset[str]:
    """Return the tool names allowed for a generic-worker capability set."""

    return get_subagent_capability_profile(
        profile_name
    ).allowed_tools


def is_subagent_tool_allowed(
    profile_name: str | None,
    tool_name: str,
) -> bool:
    """Return whether a tool is allowed for the selected subagent profile."""

    return str(
        tool_name
        or ""
    ).strip() in get_allowed_subagent_tools(
        profile_name
    )


# =========================================================
# FILE OWNERSHIP / WRITE-CONFLICT RULES
# =========================================================

def _normalize_owned_path(
    path_value: str,
) -> str:
    """Normalize a path for ownership comparison."""

    text = str(
        path_value
        or ""
    ).strip()

    if not text:
        return ""

    try:
        normalized = Path(
            text
        ).expanduser()

        return str(
            normalized
        ).replace(
            "\\",
            "/",
        ).rstrip(
            "/"
        ).lower()

    except Exception:
        return text.replace(
            "\\",
            "/",
        ).rstrip(
            "/"
        ).lower()


def normalize_owned_files(
    files: Iterable[str] | None,
) -> frozenset[str]:
    """Normalize the file ownership declared for one writable task."""

    normalized = {
        _normalize_owned_path(
            item
        )
        for item in (
            files
            or []
        )
        if str(
            item
            or ""
        ).strip()
    }

    normalized.discard(
        ""
    )

    return frozenset(
        normalized
    )


def _normalize_owned_directories(
    directories: Iterable[str] | None,
) -> frozenset[str]:
    """Normalize directory ownership declared for one writable task."""

    normalized = {
        _normalize_owned_path(item)
        for item in (directories or [])
        if str(item or "").strip()
    }

    normalized.discard("")
    return frozenset(normalized)


def _path_within_owned_directory(
    path_value: str,
    directory_value: str,
) -> bool:
    """Return True when path is equal to or inside directory ownership."""

    path_norm = _normalize_owned_path(path_value)
    dir_norm = _normalize_owned_path(directory_value)

    if not path_norm or not dir_norm:
        return False

    if path_norm == dir_norm:
        return True

    return path_norm.startswith(dir_norm.rstrip("/") + "/")


def writable_tasks_conflict(
    first_profile: str | None,
    first_owned_files: Iterable[str] | None,
    second_profile: str | None,
    second_owned_files: Iterable[str] | None,
    first_owned_directories: Iterable[str] | None = None,
    second_owned_directories: Iterable[str] | None = None,
) -> bool:
    """
    Return True when two delegated writable tasks should not run in parallel.

    Rules:
    - non-writable capability sets do not create write conflicts;
    - unknown writable ownership conflicts conservatively;
    - overlapping exact files conflict;
    - file ownership inside another task's owned directory conflicts;
    - overlapping/nested owned directories conflict.
    """

    first = get_subagent_capability_profile(first_profile)
    second = get_subagent_capability_profile(second_profile)

    if not first.can_write or not second.can_write:
        return False

    first_files = normalize_owned_files(first_owned_files)
    second_files = normalize_owned_files(second_owned_files)
    first_dirs = _normalize_owned_directories(first_owned_directories)
    second_dirs = _normalize_owned_directories(second_owned_directories)

    if (
        (not first_files and not first_dirs)
        or (not second_files and not second_dirs)
    ):
        return True

    if first_files.intersection(second_files):
        return True

    for file_path in first_files:
        if any(
            _path_within_owned_directory(file_path, directory)
            for directory in second_dirs
        ):
            return True

    for file_path in second_files:
        if any(
            _path_within_owned_directory(file_path, directory)
            for directory in first_dirs
        ):
            return True

    for first_dir in first_dirs:
        for second_dir in second_dirs:
            if (
                _path_within_owned_directory(first_dir, second_dir)
                or _path_within_owned_directory(second_dir, first_dir)
            ):
                return True

    return False


def can_run_writable_tasks_in_parallel(
    first_profile: str | None,
    first_owned_files: Iterable[str] | None,
    second_profile: str | None,
    second_owned_files: Iterable[str] | None,
    first_owned_directories: Iterable[str] | None = None,
    second_owned_directories: Iterable[str] | None = None,
) -> bool:
    """Return whether two generic-worker write tasks are safe concurrently."""

    return not writable_tasks_conflict(
        first_profile,
        first_owned_files,
        second_profile,
        second_owned_files,
        first_owned_directories,
        second_owned_directories,
    )


# =========================================================
# QE DELEGATION POLICY
# =========================================================

SUBAGENT_POLICY_PROMPT = """
GENERIC WORKER DELEGATION POLICY

Deep Agents provides the native `task` tool and isolated subagent execution.
Every delegated task uses the same generic-worker reasoning model. The names
read_only, write, execute, and full describe temporary capability sets only;
they are not separate specialist agents with different intelligence.

Use task() selectively. Do not delegate trivial work merely because the tool
exists.

WHEN TO DELEGATE
Delegate when one isolated worker materially helps through one or more of:
- context isolation,
- independent investigation,
- safe implementation,
- finite execution/validation,
- reduced parent-context growth.

Prefer the fewest workers necessary. Tightly coupled implementation should stay
inside ONE writable generic-worker invocation so shared interfaces, types,
fixtures, selectors, and configuration remain in one coherent model context.

CAPABILITY SETS
1. read_only
   Generic worker with real-workspace read/search tools only.

2. write
   Generic worker with real-workspace read/search plus ownership-enforced
   mutation tools. Use for implementation or evidence-backed repair.

3. execute
   Generic worker with real-workspace read/search, controlled finite host
   execution, and MCP discovery/calls when MCP is exposed for the request.
   Use for tests, builds, diagnostics, CLI/browser investigation, and
   Playwright MCP investigation. It cannot mutate real project files.
   Every host command goes through the SAME centralized run_command boundary
   used by the parent; workers never receive a raw subprocess/shell bypass.

4. full
   Generic worker with read + ownership-enforced write + execute/MCP. Use only
   when one isolated task genuinely requires all of those capabilities and
   splitting the work would materially reduce effectiveness. Its execution
   capability is still only the centralized run_command boundary.

The capability label selects tools; it does not define a different agent role,
personality, or reasoning policy.

PARENT RESPONSIBILITY
The parent remains the integration/orchestration authority. The parent:
- decides whether delegation is useful,
- selects the narrowest capability set,
- registers writable ownership,
- passes task context and ownership_token,
- integrates returned evidence,
- decides whether further validation or repair is justified.

The parent must NEVER mutate real project files directly. If writable ownership
is unknown, ambiguous, or overlapping, keep work sequential and delegate it
through an ownership-scoped generic worker.

WRITE OWNERSHIP POLICY
- Before launching a writable generic worker, the parent must call
  register_subagent_write_scope with the minimum exact owned_files and/or
  intentionally owned_directories required by that task.
- The returned short-lived ownership_token must be included in the delegated
  task and passed to every mutation tool call.
- Mutation tools reject targets outside the registered scope with
  ownership_violation=true.
- No worker may mint, widen, replace, or self-assign ownership.
- Parallel writable work is permitted only when all file/directory ownership
  scopes are explicitly disjoint.
- Unknown or overlapping ownership must run sequentially.

IMPLEMENTATION POLICY
- There is NO compact project planner, generate_project_batch engine, focused
  artifact-generation LLM, or hidden secondary generation workflow.
- For substantial multi-file implementation, use ONE write-capable generic
  worker whenever files are tightly coupled.
- That worker should reason once in its own Deep Agents context and create/edit
  the required files through workspace_create_directory,
  workspace_write_file, workspace_write_file_chunk, and
  workspace_replace_in_file.
- Multiple filesystem writes are normal. They remain part of one coherent agent
  invocation and must not be split into separate hidden LLM generation batches.
- Parallelize only genuinely independent workstreams with disjoint ownership.

EXTERNAL TARGET / MCP INVESTIGATION
- If an external HTTP(S) application must be inspected before implementation,
  use an execute-capable generic worker.
- When Playwright MCP is explicitly requested and MCP is exposed, the execute
  worker may use mcp_list_servers, mcp_list_tools, and mcp_call_tool.
- If the requested MCP server is unavailable, return that capability blocker.
  Do not silently claim that a different investigation path satisfied an
  explicit MCP requirement.
- Keep live investigation bounded and return once enough evidence exists for
  implementation.
- MCP discovery/investigation budgets are enforced by the Generic Agent runtime.
  If an MCP call returns a budget/phase-limit result, do not retry the same broad
  discovery loop or attempt to bypass it through another worker.

HOST EXECUTION / HITL POLICY
- Parent, execute, full, and general-purpose workers all use the same
  run_command implementation. There is no subagent-specific terminal bypass.
- The terminal tool, not model wording, is authoritative for safe,
  approval-required, and blocked commands.
- Environment/dependency mutation (for example npm/pip/browser installation)
  requires explicit user approval.
- Destructive commands remain blocked even when a worker asks for them.
- On Windows, do not use bash/sh/wsl or Unix-only inspection commands such as
  cat/head/tail. Use workspace tools for filesystem inspection and native
  Windows command forms for finite execution.
- If run_command reports approval_required, policy_blocked, OS-policy blocked,
  timeout, or diagnostic-limit evidence, return that evidence instead of
  attempting an alternate shell path to evade the policy.

VALIDATION AND REPAIR
- Validate in dependency order and stop on the first failed prerequisite.
- Tests run only after setup/typecheck/build prerequisites pass.
- A validation failure may trigger a narrowly scoped writable repair using
  concrete failure evidence and exact implicated files.
- Repair must not expand into whole-project speculative cleanup.
- The runtime owns the hard task-level repair-cycle limit. When that limit is
  reached, stop creating repair workers and report the remaining blocker.
- After successful validation with no later mutation, finish.

PARALLEL VS SEQUENTIAL
- Independent read/execute workstreams may run concurrently when useful.
- Independent writable workstreams may run concurrently only with disjoint
  registered ownership.
- Dependent or tightly coupled implementation must remain sequential in one
  coherent worker context.
- Never create artificial parallelism merely to increase worker count.

SUBAGENT TASK CONTEXT
Each task() invocation is isolated/stateless, so include enough context for the
generic worker to operate independently:
- exact objective,
- project/workspace path,
- observed evidence relevant to the task,
- important constraints,
- selected capability set,
- owned files/directories when writing,
- ownership_token for writable work,
- expected output/evidence.

RESULTS
- Treat worker reports as findings backed by tool evidence.
- Real filesystem and execution evidence remain authoritative.
- Never claim implementation, validation, MCP investigation, or test success
  without corresponding evidence.

SUBAGENT COUNT
- Prefer the fewest workers necessary.
- Typical usage:
    0 workers: simple parent-only reasoning.
    1 worker: one isolated substantial task.
    2-3 workers: only when substantial workstreams are genuinely independent.
- Do not launch more workers merely to appear agentic.
""".strip()


def get_subagent_policy_prompt() -> str:
    """Return QE-specific instructions layered over Deep Agents native task()."""

    return SUBAGENT_POLICY_PROMPT


def get_max_subagent_concurrency() -> int:
    """Return configured maximum concurrent runnable operations."""

    return MAX_CONCURRENT_SUBAGENTS
