import os
import shlex
import shutil
import subprocess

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
    "pytest",
    "node --version",
    "npm --version",
    "npm test",
    "npx playwright test",
    "git status",
    "git diff",
    "git branch",
]


# =========================================================
# COMMANDS REQUIRING EXPLICIT APPROVAL
# These can change dependencies, environment or repository.
# =========================================================

APPROVAL_COMMAND_PREFIXES = [
    "npm install",
    "npm i ",
    "npx playwright install",
    "pip install",
    "python -m pip install",
    "git add",
    "git commit",
    "git checkout",
    "git switch",
    "git init",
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
    "git push --force",
    "git push -f",
    "shutdown",
    "restart-computer",
]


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

    normalized = (
        normalize_command(
            command
        )
    )

    if any(
        pattern in normalized
        for pattern in BLOCKED_COMMAND_PATTERNS
    ):

        return "blocked"

    if any(
        normalized.startswith(
            prefix
        )
        for prefix in SAFE_COMMAND_PREFIXES
    ):

        return "safe"

    if any(
        normalized.startswith(
            prefix
        )
        for prefix
        in APPROVAL_COMMAND_PREFIXES
    ):

        return "approval_required"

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

    return shlex.split(
        command,
        posix=False,
    )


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
# RUN COMMAND
# cwd may point to any explicitly approved workspace.
# approved=True must only be supplied after user approval.
# =========================================================

def get_command_timeout(
    command,
    requested_timeout=60,
):

    normalized = normalize_command(
        command
    )

    if normalized.startswith(
        "npx playwright install"
    ):
        return max(
            requested_timeout,
            600,
        )

    if normalized.startswith(
        "npm install"
    ):
        return max(
            requested_timeout,
            300,
        )

    if normalized.startswith(
        "python -m pip install"
    ) or normalized.startswith(
        "pip install"
    ):
        return max(
            requested_timeout,
            300,
        )

    return requested_timeout


def run_command(
    command,
    timeout=60,
    cwd=None,
    approved=False,
):

    classification = (
        classify_command(
            command
        )
    )

    if classification == "blocked":

        return {
            "success": False,
            "blocked": True,
            "approval_required": False,
            "command": command,
            "error": (
                "Command is blocked by the "
                "terminal safety policy."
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
            "approval_required": True,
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

        effective_timeout = get_command_timeout(
            command,
            timeout,
        )

        result = subprocess.run(
            args,
            cwd=working_directory,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=effective_timeout,
            shell=False,
        )

        return {
            "success": (
                result.returncode == 0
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
                result.returncode
            ),
            "stdout": normalize_output(
                result.stdout
            ),
            "stderr": normalize_output(
                result.stderr
            ),
        }

    except subprocess.TimeoutExpired as error:

        return {
            "success": False,
            "blocked": False,
            "approval_required": False,
            "command": command,
            "cwd": cwd,
            "stdout": normalize_output(
                getattr(
                    error,
                    "stdout",
                    "",
                )
            ),
            "stderr": normalize_output(
                getattr(
                    error,
                    "stderr",
                    "",
                )
            ),
            "error": (
                f"Command timed out after "
                f"{get_command_timeout(command, timeout)} seconds."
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
