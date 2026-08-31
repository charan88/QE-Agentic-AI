from tools.registry import (
    execute_tool,
)


print(
    execute_tool(
        "repository_tree",
        {
            "max_depth": 2,
        },
    )
)


print(
    execute_tool(
        "list_directory",
        {
            "path": ".",
        },
    )
)


print(
    execute_tool(
        "read_file",
        {
            "path": "app.py",
        },
    )
)


print(
    execute_tool(
        "run_command",
        {
            "command": (
                "python --version"
            )
        },
    )
)


print(
    execute_tool(
        "run_command",
        {
            "command": (
                "git status"
            )
        },
    )
)