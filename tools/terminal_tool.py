import os
import shlex
import shutil
import subprocess
import re
from typing import Iterable


TERMINAL_POLICY_VERSION = "v37.6.4.15-playwright-noninteractive-boundary"

from tools.filesystem_tool import (
    PROJECT_ROOT,
    get_safe_path,
)


# =========================================================
# SAFE COMMANDS
# Read/test-oriented commands allowed without extra approval.
# =========================================================

SAFE_COMMAND_PREFIXES = [
    "python --version",
    "python -m py_compile",
    "python -m compileall",
    "pytest",
    "node --version",
    "npm --version",
    "npm test",
    "npm run test",
    "npm run typecheck",
    "npm run lint",
    "npm run build",
    "npx playwright test",
    "curl.exe",
    "git status",
    "git diff",
    "git branch",
    "git log",
]


# =========================================================
# COMMANDS REQUIRING EXPLICIT APPROVAL
# These can change dependencies, environment or repository.
# =========================================================

APPROVAL_COMMAND_PREFIXES = [
    "npm install",
    "npm i ",
    "npm ci",
    "npm update",
    "npx playwright install",
    "pnpm install",
    "pnpm add",
    "yarn install",
    "yarn add",
    "pip install",
    "python -m pip install",
    "py -m pip install",
    "winget ",
    "choco ",
    "scoop ",
    "git add",
    "git commit",
    "git checkout",
    "git switch",
    "git init",
    "git merge",
    "git rebase",
    "git pull",
    "git push",
]


# =========================================================
# ALWAYS BLOCKED COMMAND PATTERNS
# =========================================================

BLOCKED_COMMAND_PATTERNS = [
    "rm -rf",
    "del /s",
    "rmdir /s",
    "format ",
    "diskpart",
    "git reset --hard",
    "git clean -f",
    "git clean -d",
    "git push --force",
    "git push -f",
    "shutdown",
    "restart-computer",
    "stop-computer",
    "remove-item -recurse",
]

# File mutation belongs to workspace_* tools.  This second enforcement layer is
# intentional: Generic Agent wrappers may reject these first, but the terminal
# tool must remain safe when called by any parent/subagent/future caller.
TERMINAL_FILE_MUTATION_PATTERNS = [
    re.compile(r"(?is)(?<![<])>>?\s*['\"]?[A-Za-z0-9_.\\/:-]+"),
    re.compile(r"(?is)\bset-content\b"),
    re.compile(r"(?is)\badd-content\b"),
    re.compile(r"(?is)\bout-file\b"),
    re.compile(r"(?is)\btee(?:-object)?\b"),
    re.compile(r"(?is)\bcompress-archive\b"),
    re.compile(r"(?is)\bshutil\.make_archive\b"),
    re.compile(r"(?is)\bzipfile\.zipfile\s*\("),
]

WINDOWS_BLOCKED_SHELL_PREFIXES = (
    "bash",
    "bash.exe",
    "sh",
    "sh.exe",
    "zsh",
    "zsh.exe",
    "wsl",
    "wsl.exe",
)

WINDOWS_UNIX_INSPECTION_PREFIXES = (
    "cat",
    "head",
    "tail",
    "pwd",
    "ls",
)

# Shell metacharacters are not inherently unsafe, but a command that starts
# with a safe prefix and appends another command must not inherit "safe" status.
SHELL_CHAIN_RE = re.compile(r"(?<![<])(?:&&|\|\||[;&|])")


def _matches_prefix(command: str, prefixes: Iterable[str]) -> bool:
    value = normalize_command(command)
    return any(
        value == prefix.rstrip()
        or value.startswith(prefix)
        for prefix in prefixes
    )


def _terminal_file_mutation(command: str) -> bool:
    value = str(command or "")
    return any(pattern.search(value) for pattern in TERMINAL_FILE_MUTATION_PATTERNS)


def _windows_os_policy_error(command: str):
    if os.name != "nt":
        return None

    value = normalize_command(command)
    first = value.split(maxsplit=1)[0] if value else ""

    if first in WINDOWS_BLOCKED_SHELL_PREFIXES:
        return (
            "Unix/WSL shell execution is blocked by the Windows terminal policy. "
            "Use native Windows commands and workspace_* tools."
        )

    if first in WINDOWS_UNIX_INSPECTION_PREFIXES:
        return (
            "Unix-style filesystem inspection is blocked on Windows. "
            "Use workspace_tree/workspace_list_directory/workspace_read_file/"
            "workspace_search_files instead."
        )

    return None


def _strip_cmd_wrapper(command: str):
    """Return the body of a simple cmd /c wrapper, otherwise None."""

    value = str(command or "").strip()
    match = re.fullmatch(
        r'(?is)cmd(?:\.exe)?\s+/c\s+(?:"(?P<quoted>.*)"|(?P<plain>.+))',
        value,
    )
    if not match:
        return None

    return (match.group("quoted") or match.group("plain") or "").strip()


def _split_shell_chain(command: str):
    """Split a finite cmd-style chain while preserving conservative semantics."""

    value = str(command or "").strip()
    if not value:
        return []

    # Generic Agent emits simple fail-fast validator chains.  We deliberately
    # support only basic separators here; complicated quoting remains
    # approval-required rather than being guessed safe.
    parts = [
        part.strip()
        for part in re.split(r"\s*(?:&&|\|\||[;&|])\s*", value)
        if part.strip()
    ]
    return parts


def _force_noninteractive_playwright_reporter(command: str) -> str:
    """Force autonomous Playwright tests to return terminal output only.

    If the caller did not explicitly choose a reporter, append
    ``--reporter=line`` to each Playwright test command. This prevents a
    generated project's HTML reporter configuration from auto-opening an
    interactive Playwright report window during Generic Agent validation.
    """

    value = str(command or "").strip()
    if not value:
        return value

    playwright_test_re = re.compile(r"(?is)\bnpx(?:\.cmd)?\s+playwright\s+test\b")
    reporter_re = re.compile(r"(?is)(?:^|\s)--reporter(?:=|\s)")

    if not playwright_test_re.search(value):
        return value

    wrapped = _strip_cmd_wrapper(value)
    if wrapped is not None:
        parts = re.split(r"(\s*(?:&&|\|\||[;&|])\s*)", wrapped)
        for index in range(0, len(parts), 2):
            segment = parts[index].strip()
            if playwright_test_re.search(segment) and not reporter_re.search(segment):
                parts[index] = segment + " --reporter=line"
        rebuilt = "".join(parts).strip()
        return f'cmd /c "{rebuilt}"'

    if reporter_re.search(value):
        return value

    return value + " --reporter=line"


# =========================================================
# NORMALIZE COMMAND
# =========================================================

def normalize_command(
    command,
):

    return (
        str(command)
        .strip()
        .lower()
    )


# =========================================================
# COMMAND CLASSIFICATION
# =========================================================

def classify_command(
    command,
):
    """Classify the entire command, including simple chained cmd /c validators."""

    normalized = normalize_command(command)

    if not normalized:
        return "blocked"

    if any(pattern in normalized for pattern in BLOCKED_COMMAND_PATTERNS):
        return "blocked"

    if _terminal_file_mutation(command):
        return "blocked"

    if _windows_os_policy_error(command):
        return "blocked"

    wrapped = _strip_cmd_wrapper(command)

    if wrapped is not None:
        parts = _split_shell_chain(wrapped)

        if not parts:
            return "blocked"

        classifications = [classify_command(part) for part in parts]

        if "blocked" in classifications:
            return "blocked"

        if "approval_required" in classifications:
            return "approval_required"

        return "safe"

    # A non-wrapper shell chain must never become safe merely because its first
    # segment begins with a whitelisted prefix.
    if SHELL_CHAIN_RE.search(str(command or "")):
        return "approval_required"

    if _matches_prefix(normalized, SAFE_COMMAND_PREFIXES):
        return "safe"

    if _matches_prefix(normalized, APPROVAL_COMMAND_PREFIXES):
        return "approval_required"

    # Unknown commands require explicit approval by default.
    return "approval_required"


# =========================================================
# COMMAND VALIDATION
# =========================================================

def is_safe_command(
    command,
):

    return (
        classify_command(
            command
        )
        == "safe"
    )


# =========================================================
# RESOLVE WORKING DIRECTORY
# =========================================================

def resolve_working_directory(
    cwd=None,
):

    if not cwd:

        return PROJECT_ROOT

    return get_safe_path(
        cwd
    )


# =========================================================
# SPLIT COMMAND
# =========================================================

def split_command(
    command,
):
    """
    Split a command for subprocess(shell=False) on Windows.

    shlex.split(..., posix=False) preserves surrounding quote characters.
    When those tokens are passed directly as argv, programs such as curl can
    receive the quotes literally. Remove one matching pair of outer quotes
    from each token while preserving the token contents.
    """

    args = shlex.split(
        command,
        posix=False,
    )

    normalized_args = []

    for arg in args:

        arg = str(arg)

        if (
            len(arg) >= 2
            and arg[0] == arg[-1]
            and arg[0] in {'"', "'"}
        ):
            arg = arg[1:-1]

        normalized_args.append(
            arg
        )

    return normalized_args


# =========================================================
# RESOLVE WINDOWS EXECUTABLE
# =========================================================
# Windows package-manager commands such as npm and npx are
# commonly installed as .cmd launchers. PowerShell resolves
# those automatically, but subprocess(shell=False) may not.
# Resolve the actual executable/launcher explicitly.
# =========================================================

def resolve_executable(
    args,
):

    if not args:
        return args

    executable = str(
        args[0]
    ).strip()

    executable_lower = (
        executable.lower()
    )

    # -----------------------------------------------------
    # WINDOWS npm / npx
    # -----------------------------------------------------

    if os.name == "nt":

        windows_launchers = {
            "npm": "npm.cmd",
            "npx": "npx.cmd",
        }

        launcher_name = (
            windows_launchers.get(
                executable_lower
            )
        )

        if launcher_name:

            resolved = shutil.which(
                launcher_name
            )

            if resolved:

                args[0] = resolved

                return args

    # -----------------------------------------------------
    # GENERAL EXECUTABLE RESOLUTION
    # -----------------------------------------------------

    resolved = shutil.which(
        executable
    )

    if resolved:

        args[0] = resolved

    return args


# =========================================================
# NORMALIZE SUBPROCESS OUTPUT
# =========================================================
# A subprocess can occasionally return None for stdout/stderr,
# especially when lower-level reader threads fail. Always
# normalize those fields before slicing or returning them.
# =========================================================

def normalize_output(
    value,
    limit=15000,
):

    if value is None:
        return ""

    return str(
        value
    )[-limit:]


# =========================================================
# PROCESS-TREE TERMINATION
# =========================================================

def _terminate_process_tree(process):
    """Best-effort termination of a timed-out process and its descendants."""

    if process is None:
        return

    pid = getattr(process, "pid", None)

    if os.name == "nt" and pid:
        try:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
                shell=False,
            )
            return
        except Exception:
            pass

    try:
        process.kill()
    except Exception:
        pass


# =========================================================
# RUN COMMAND
# cwd may point to any explicitly approved workspace.
# approved=True must only be supplied after user approval.
# =========================================================

def run_command(
    command,
    timeout=60,
    cwd=None,
    approved=False,
):

    # Keep autonomous Playwright validation non-interactive even when a
    # generated project's playwright.config.ts selects the HTML reporter.
    command = _force_noninteractive_playwright_reporter(
        command
    )

    classification = (
        classify_command(
            command
        )
    )

    if classification == "blocked":

        return {
            "success": False,
            "blocked": True,
            "policy_blocked": True,
            "approval_required": False,
            "classification": classification,
            "command": command,
            "error": (
                _windows_os_policy_error(command)
                or "Command is blocked by the terminal safety policy."
            ),
        }

    if (
        classification
        == "approval_required"
        and not approved
    ):

        return {
            "success": False,
            "blocked": True,
            "policy_blocked": False,
            "approval_required": True,
            "classification": classification,
            "command": command,
            "cwd": cwd,
            "error": (
                "Command requires explicit user approval."
            ),
        }

    try:

        working_directory = (
            resolve_working_directory(
                cwd
            )
        )

        if not working_directory.exists():

            return {
                "success": False,
                "blocked": False,
                "approval_required": False,
                "command": command,
                "cwd": str(
                    working_directory
                ),
                "error": (
                    "Working directory does not exist."
                ),
            }

        if not working_directory.is_dir():

            return {
                "success": False,
                "blocked": False,
                "approval_required": False,
                "command": command,
                "cwd": str(
                    working_directory
                ),
                "error": (
                    "Working directory is not a directory."
                ),
            }

        args = split_command(
            command
        )

        args = resolve_executable(
            args
        )

        if not args:

            return {
                "success": False,
                "blocked": False,
                "approval_required": False,
                "command": command,
                "cwd": str(
                    working_directory
                ),
                "error": (
                    "No executable was found in the command."
                ),
            }

        # -------------------------------------------------
        # IMPORTANT WINDOWS OUTPUT FIX
        # -------------------------------------------------
        # Do not let Python use the local cp1252 default.
        # CLI tools such as Playwright can emit Unicode/UTF-8
        # output that cp1252 cannot decode. Explicit UTF-8 plus
        # errors="replace" prevents reader-thread crashes while
        # preserving as much terminal output as possible.
        # -------------------------------------------------

        creationflags = 0
        if os.name == "nt":
            creationflags = getattr(
                subprocess,
                "CREATE_NEW_PROCESS_GROUP",
                0,
            )

        process = subprocess.Popen(
            args,
            cwd=working_directory,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
            creationflags=creationflags,
        )

        try:
            stdout, stderr = process.communicate(
                timeout=timeout
            )
        except subprocess.TimeoutExpired as error:
            _terminate_process_tree(process)

            try:
                stdout, stderr = process.communicate(
                    timeout=5
                )
            except Exception:
                stdout = getattr(error, "stdout", "") or ""
                stderr = getattr(error, "stderr", "") or ""

            return {
                "success": False,
                "blocked": False,
                "approval_required": False,
                "timed_out": True,
                "command": command,
                "cwd": str(working_directory),
                "resolved_executable": str(args[0]),
                "stdout": normalize_output(stdout),
                "stderr": normalize_output(stderr),
                "error": (
                    f"Command timed out after {timeout} seconds. "
                    "The process tree was terminated."
                ),
            }

        return {
            "success": (
                process.returncode == 0
            ),
            "blocked": False,
            "approval_required": False,
            "command": command,
            "cwd": str(
                working_directory
            ),
            "resolved_executable": str(
                args[0]
            ),
            "return_code": (
                process.returncode
            ),
            "stdout": normalize_output(
                stdout
            ),
            "stderr": normalize_output(
                stderr
            ),
        }

    except UnicodeDecodeError as error:

        # This should be extremely unlikely because subprocess.run
        # uses errors="replace", but keep an explicit guard so the
        # terminal layer returns a controlled result rather than
        # leaking an unhandled decoding exception.
        return {
            "success": False,
            "blocked": False,
            "approval_required": False,
            "command": command,
            "cwd": cwd,
            "error": (
                "Terminal output could not be decoded safely. "
                f"Details: {error}"
            ),
        }

    except FileNotFoundError as error:

        return {
            "success": False,
            "blocked": False,
            "approval_required": False,
            "command": command,
            "cwd": cwd,
            "error": (
                "Executable could not be found. "
                f"Details: {error}"
            ),
        }

    except Exception as error:

        return {
            "success": False,
            "blocked": False,
            "approval_required": False,
            "command": command,
            "cwd": cwd,
            "error": str(
                error
            ),
        }
