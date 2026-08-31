from tools.filesystem_tool import (
    create_directory,
    list_directory,
    read_file,
    replace_in_file,
    repository_tree,
    search_files,
    write_file,
)

from tools.terminal_tool import (
    run_command,
)


# =========================================================
# TOOL REGISTRY
# IMPORTANT:
# approve_workspace() is intentionally NOT exposed here.
# External workspaces must be approved by the application/UI,
# not autonomously by the LLM.
# =========================================================

TOOLS = {
    "list_directory": (
        list_directory
    ),
    "create_directory": (
        create_directory
    ),
    "read_file": (
        read_file
    ),
    "write_file": (
        write_file
    ),
    "replace_in_file": (
        replace_in_file
    ),
    "search_files": (
        search_files
    ),
    "repository_tree": (
        repository_tree
    ),
    "run_command": (
        run_command
    ),
        # Backward-compatible alias
    "repo_tree": repository_tree,
}


# =========================================================
# GET TOOL
# =========================================================

def get_tool(
    tool_name,
):

    return TOOLS.get(
        tool_name
    )


# =========================================================
# LIST AVAILABLE TOOLS
# =========================================================

def list_tools():

    return list(
        TOOLS.keys()
    )


# =========================================================
# EXECUTE TOOL
# =========================================================

def execute_tool(
    tool_name,
    arguments=None,
):

    arguments = (
        arguments
        or {}
    )

    tool = get_tool(
        tool_name
    )

    if tool is None:

        return {
            "error": (
                f"Unknown tool: "
                f"{tool_name}"
            )
        }

    try:

        return tool(
            **arguments
        )

    except Exception as error:

        return {
            "error": str(
                error
            )
        }
