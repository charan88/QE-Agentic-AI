from pathlib import Path


# =========================================================
# CONFIGURATION
# =========================================================

PROJECT_ROOT = Path.cwd().resolve()

# The accelerator repository is always an approved workspace.
# Additional workspaces must be explicitly approved by the UI/user
# before tools can read/write/execute inside them.
APPROVED_WORKSPACES = {
    PROJECT_ROOT,
}


BLOCKED_NAMES = {
    ".env",
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
}


BLOCKED_SUFFIXES = {
    ".pem",
    ".key",
    ".pfx",
    ".p12",
}


# =========================================================
# APPROVE EXTERNAL WORKSPACE
# IMPORTANT:
# Do not expose this function directly to the LLM tool registry.
# Call it only after explicit user approval from the UI/application.
# =========================================================

def approve_workspace(
    path,
):

    target = Path(
        path
    ).expanduser().resolve()

    target.mkdir(
        parents=True,
        exist_ok=True,
    )

    APPROVED_WORKSPACES.add(
        target
    )

    return {
        "approved": True,
        "workspace": str(
            target
        ),
    }


# =========================================================
# LIST APPROVED WORKSPACES
# =========================================================

def list_approved_workspaces():

    return [
        str(path)
        for path in sorted(
            APPROVED_WORKSPACES,
            key=lambda item: str(item).lower(),
        )
    ]


# =========================================================
# FIND APPROVED WORKSPACE
# =========================================================

def get_workspace_root(
    path,
):

    target = Path(
        path
    ).expanduser().resolve()

    matching_roots = [
        root
        for root in APPROVED_WORKSPACES
        if (
            target == root
            or root in target.parents
        )
    ]

    if not matching_roots:

        raise PermissionError(
            "Path is outside all approved workspaces. "
            "The user must explicitly approve the target "
            "workspace before access is allowed."
        )

    # Prefer the most specific approved root.
    return max(
        matching_roots,
        key=lambda item: len(
            item.parts
        ),
    )


# =========================================================
# SENSITIVE PATH CHECK
# =========================================================

def validate_sensitive_path(
    target,
):

    for part in target.parts:

        if part in BLOCKED_NAMES:

            raise PermissionError(
                f"Access blocked: {part}"
            )

    if target.suffix.lower() in (
        BLOCKED_SUFFIXES
    ):

        raise PermissionError(
            "Sensitive file type is blocked."
        )


# =========================================================
# SAFE PATH
# Supports both:
# - relative paths inside PROJECT_ROOT
# - absolute paths inside an explicitly approved workspace
# =========================================================

def get_safe_path(
    path=".",
):

    raw_path = Path(
        path
    ).expanduser()

    if raw_path.is_absolute():

        target = raw_path.resolve()

    else:

        target = (
            PROJECT_ROOT
            / raw_path
        ).resolve()

    get_workspace_root(
        target
    )

    validate_sensitive_path(
        target
    )

    return target


# =========================================================
# DISPLAY PATH
# =========================================================

def display_path(
    target,
):

    workspace_root = get_workspace_root(
        target
    )

    if target == workspace_root:

        return str(
            workspace_root
        )

    try:

        relative = target.relative_to(
            workspace_root
        )

        return (
            f"{workspace_root}"
            f" :: {relative}"
        )

    except ValueError:

        return str(
            target
        )


# =========================================================
# LIST DIRECTORY
# =========================================================

def list_directory(
    path=".",
):

    target = get_safe_path(
        path
    )

    if not target.exists():

        return {
            "error": (
                f"Path does not exist: {path}"
            )
        }

    if not target.is_dir():

        return {
            "error": (
                f"Not a directory: {path}"
            )
        }

    items = []

    for item in sorted(
        target.iterdir()
    ):

        if item.name in BLOCKED_NAMES:
            continue

        if item.suffix.lower() in (
            BLOCKED_SUFFIXES
        ):

            continue

        items.append(
            {
                "name": item.name,
                "type": (
                    "directory"
                    if item.is_dir()
                    else "file"
                ),
            }
        )

    return {
        "path": display_path(
            target
        ),
        "items": items,
    }


# =========================================================
# CREATE DIRECTORY
# =========================================================

def create_directory(
    path,
):

    target = get_safe_path(
        path
    )

    target.mkdir(
        parents=True,
        exist_ok=True,
    )

    return {
        "success": True,
        "path": display_path(
            target
        ),
    }


# =========================================================
# READ FILE
# =========================================================

def read_file(
    path,
    max_chars=30000,
):

    target = get_safe_path(
        path
    )

    if not target.exists():

        return {
            "error": (
                f"File does not exist: {path}"
            )
        }

    if not target.is_file():

        return {
            "error": (
                f"Not a file: {path}"
            )
        }

    try:

        content = target.read_text(
            encoding="utf-8"
        )

    except UnicodeDecodeError:

        return {
            "error": (
                "Binary/non-text file cannot "
                "be read using this tool."
            )
        }

    truncated = (
        len(content)
        > max_chars
    )

    if truncated:

        content = content[
            :max_chars
        ]

    return {
        "path": display_path(
            target
        ),
        "content": content,
        "truncated": truncated,
    }


# =========================================================
# WRITE FILE
# Creates or overwrites a text file.
# =========================================================

def write_file(
    path,
    content,
    overwrite=False,
):

    target = get_safe_path(
        path
    )

    if (
        target.exists()
        and not overwrite
    ):

        return {
            "success": False,
            "blocked": True,
            "error": (
                "File already exists. "
                "Set overwrite=true only after "
                "the user has approved replacing it."
            ),
            "path": display_path(
                target
            ),
        }

    existed_before = (
        target.exists()
    )

    target.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    target.write_text(
        str(content),
        encoding="utf-8",
    )

    return {
        "success": True,
        "path": display_path(
            target
        ),
        "characters_written": len(
            str(content)
        ),
        "overwritten": (
            existed_before
        ),
    }


# =========================================================
# REPLACE IN FILE
# Performs a targeted exact-text replacement.
# =========================================================

def replace_in_file(
    path,
    old_text,
    new_text,
    replace_all=False,
):

    target = get_safe_path(
        path
    )

    if not target.exists():

        return {
            "success": False,
            "error": (
                f"File does not exist: {path}"
            ),
        }

    if not target.is_file():

        return {
            "success": False,
            "error": (
                f"Not a file: {path}"
            ),
        }

    content = target.read_text(
        encoding="utf-8"
    )

    occurrences = content.count(
        old_text
    )

    if occurrences == 0:

        return {
            "success": False,
            "error": (
                "Target text was not found."
            ),
            "path": display_path(
                target
            ),
        }

    if (
        occurrences > 1
        and not replace_all
    ):

        return {
            "success": False,
            "blocked": True,
            "error": (
                f"Target text occurs {occurrences} times. "
                "Use a more specific target or explicitly "
                "set replace_all=true."
            ),
            "path": display_path(
                target
            ),
        }

    if replace_all:

        updated = content.replace(
            old_text,
            new_text,
        )

    else:

        updated = content.replace(
            old_text,
            new_text,
            1,
        )

    target.write_text(
        updated,
        encoding="utf-8",
    )

    return {
        "success": True,
        "path": display_path(
            target
        ),
        "replacements": (
            occurrences
            if replace_all
            else 1
        ),
    }


# =========================================================
# SEARCH FILES
# =========================================================

def search_files(
    query,
    path=".",
):

    target = get_safe_path(
        path
    )

    if not target.exists():

        return {
            "error": (
                f"Path does not exist: {path}"
            )
        }

    results = []

    for file_path in target.rglob(
        "*"
    ):

        if not file_path.is_file():
            continue

        try:

            workspace_root = (
                get_workspace_root(
                    file_path
                )
            )

            relative = (
                file_path.relative_to(
                    workspace_root
                )
            )

        except Exception:

            continue

        if any(
            part in BLOCKED_NAMES
            for part in relative.parts
        ):

            continue

        if file_path.suffix.lower() in (
            BLOCKED_SUFFIXES
        ):

            continue

        try:

            content = (
                file_path.read_text(
                    encoding="utf-8"
                )
            )

        except Exception:

            continue

        if query.lower() in content.lower():

            results.append(
                str(
                    file_path
                )
            )

        if len(results) >= 50:
            break

    return {
        "query": query,
        "matches": results,
    }


# =========================================================
# REPOSITORY / WORKSPACE TREE
# =========================================================

def repository_tree(
    max_depth=3,
    path=".",
):

    root = get_safe_path(
        path
    )

    if not root.exists():

        return {
            "error": (
                f"Path does not exist: {path}"
            )
        }

    if not root.is_dir():

        return {
            "error": (
                f"Not a directory: {path}"
            )
        }

    lines = []

    def walk(
        directory,
        depth,
    ):

        if depth > max_depth:
            return

        for item in sorted(
            directory.iterdir()
        ):

            if item.name in BLOCKED_NAMES:
                continue

            if item.suffix.lower() in (
                BLOCKED_SUFFIXES
            ):
                continue

            try:

                relative = (
                    item.relative_to(
                        root
                    )
                )

            except ValueError:

                relative = item

            lines.append(
                (
                    "  " * depth
                    + (
                        "📁 "
                        if item.is_dir()
                        else "📄 "
                    )
                    + str(relative)
                )
            )

            if item.is_dir():

                walk(
                    item,
                    depth + 1,
                )

    walk(
        root,
        0,
    )

    return {
        "root": str(
            root
        ),
        "tree": "\n".join(
            lines
        ),
    }
