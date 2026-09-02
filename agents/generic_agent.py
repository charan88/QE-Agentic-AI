import json
import re
import ntpath
from typing import Optional
from pathlib import Path

from pydantic import (
    BaseModel,
    Field,
)

from langchain_core.messages import (
    SystemMessage,
    HumanMessage,
    AIMessage,
    ToolMessage,
)

from langchain_core.tools import (
    StructuredTool,
)

from agents.skill_router import (
    route_skills,
)

from rag.retriever import (
    build_rag_context,
)

from llm import get_llm

from tools.registry import (
    execute_tool,
    list_tools,
)

from tools.mcp_tool import (
    get_enabled_mcp_aliases,
)

GENERIC_AGENT_VERSION = "v21.3-http-status-parser-fix"

def extract_response_text(
    response,
):

    content = response.content

    # ---------------------------------------------
    # Normal text response
    # OpenRouter and many other models
    # ---------------------------------------------

    if isinstance(
        content,
        str,
    ):

        return content


    # ---------------------------------------------
    # Structured content blocks
    # Gemini and some multimodal models
    # ---------------------------------------------

    if isinstance(
        content,
        list,
    ):

        text_parts = []

        for item in content:

            # Plain string block

            if isinstance(
                item,
                str,
            ):

                text_parts.append(
                    item
                )

                continue


            # Dictionary content block

            if isinstance(
                item,
                dict,
            ):

                text = item.get(
                    "text"
                )

                if text:

                    text_parts.append(
                        str(text)
                    )

        return "\n".join(
            text_parts
        )


    # ---------------------------------------------
    # Fallback
    # ---------------------------------------------

    return str(
        content
    )



# =========================================================
# DIRECT FILESYSTEM ACTION ROUTER
# =========================================================
# Simple, explicit filesystem operations are executed
# directly by Python instead of asking the LLM to decide
# whether it should call a tool.
#
# Supported direct actions:
# - create directory
# - create/write file
# - read file
# - list directory
# - search files
# - repository/workspace tree
# =========================================================


# =========================================================
# CLEAN USER PATH
# =========================================================

def clean_user_path(
    value,
):

    value = str(
        value
        or ""
    ).strip()

    # Remove surrounding quotes.
    value = value.strip(
        '"'
    ).strip(
        "'"
    )

    # Remove trailing sentence punctuation only.
    value = value.rstrip(
        " \t\r\n."
    )

    return value


# =========================================================
# BUILD DIRECT TOOL RESULT
# =========================================================

def build_direct_result(
    response,
    tools_used,
):

    return {
        "handled": True,
        "response": response,
        "tools_used": tools_used,
    }


# =========================================================
# RECORD DIRECT TOOL CALL
# =========================================================

def record_direct_tool(
    tools_used,
    tool_name,
    arguments,
    result,
):

    tools_used.append(
        {
            "tool_name": tool_name,
            "arguments": arguments,
            "result": result,
            "tool_engine": "direct",
        }
    )


# =========================================================
# EXTRACT WINDOWS PATH
# =========================================================

def extract_windows_path(
    text,
):

    if not text:
        return None

    # Handles examples such as:
    # C:\Users\name\file.txt
    # D:\Automation\Project
    match = re.search(
        r'(?P<path>[A-Za-z]:\\[^\n\r"]+)',
        str(text),
    )

    if not match:
        return None

    path = match.group(
        "path"
    ).strip()

    # Stop at common natural-language separators.
    separators = [
        " and tell ",
        " and show ",
        " and create ",
        " and analyze ",
        " and analyse ",
        " and diagnose ",
        " containing ",
        " inside it ",
        " for ",
        " with ",
        " using ",
        " do not ",
        " don't ",
        " without ",
        " then ",
    ]

    lower_path = path.lower()

    cut_positions = []

    for separator in separators:

        index = lower_path.find(
            separator
        )

        if index != -1:

            cut_positions.append(
                index
            )

    if cut_positions:

        path = path[
            :min(cut_positions)
        ]

    return clean_user_path(
        path
    )


# =========================================================
# DIRECT CREATE DIRECTORY + FILE
# =========================================================

def try_direct_create_folder_and_file(
    prompt,
):

    lower_prompt = prompt.lower()

    folder_prefixes = [
        "create a folder called ",
        "create folder called ",
        "create a directory called ",
        "create directory called ",
        "create a folder at ",
        "create folder at ",
        "create a directory at ",
        "create directory at ",
    ]

    folder_start = None

    for prefix in folder_prefixes:

        index = lower_prompt.find(
            prefix
        )

        if index != -1:

            folder_start = (
                index
                + len(prefix)
            )

            break

    if folder_start is None:
        return None

    remainder = prompt[
        folder_start:
    ]

    separator_match = re.search(
        r"\s+and\s+create\s+",
        remainder,
        flags=re.IGNORECASE,
    )

    if not separator_match:
        return None

    folder_path = clean_user_path(
        remainder[
            :separator_match.start()
        ]
    )

    file_clause = remainder[
        separator_match.end():
    ].strip()

    file_match = re.match(
        (
            r'(?:a\s+)?(?:file\s+)?'
            r'(?P<filename>[^"\']+?\.[A-Za-z0-9_-]+)'
            r'\s+inside\s+it\s+containing\s+'
            r'(?P<content>.+)$'
        ),
        file_clause,
        flags=(
            re.IGNORECASE
            | re.DOTALL
        ),
    )

    if not file_match:
        return None

    filename = clean_user_path(
        file_match.group(
            "filename"
        )
    )

    content = (
        file_match.group(
            "content"
        )
        .strip()
        .strip('"')
        .strip("'")
    )

    # ntpath keeps Windows path behavior deterministic.
    file_path = ntpath.join(
        folder_path,
        filename,
    )

    tools_used = []

    directory_arguments = {
        "path": folder_path,
    }

    directory_result = execute_tool(
        "create_directory",
        directory_arguments,
    )

    record_direct_tool(
        tools_used,
        "create_directory",
        directory_arguments,
        directory_result,
    )

    if not directory_result.get(
        "success"
    ):

        return build_direct_result(
            (
                "I tried to create the requested folder, "
                "but the filesystem tool returned:\n\n"
                f"{serialize_tool_result(directory_result)}"
            ),
            tools_used,
        )

    file_arguments = {
        "path": file_path,
        "content": content,
        "overwrite": False,
    }

    file_result = execute_tool(
        "write_file",
        file_arguments,
    )

    record_direct_tool(
        tools_used,
        "write_file",
        file_arguments,
        file_result,
    )

    if file_result.get(
        "success"
    ):

        return build_direct_result(
            (
                "Created the folder and file successfully.\n\n"
                f"Folder: `{folder_path}`\n\n"
                f"File: `{file_path}`"
            ),
            tools_used,
        )

    return build_direct_result(
        (
            "The folder was created, but the file "
            "could not be written:\n\n"
            f"{serialize_tool_result(file_result)}"
        ),
        tools_used,
    )


# =========================================================
# DIRECT CREATE FILE
# =========================================================

def try_direct_create_file(
    prompt,
):

    file_match = re.search(
        (
            r'create\s+(?:a\s+)?(?:file\s+)?'
            r'(?P<path>[A-Za-z]:\\.+?\.[A-Za-z0-9_-]+)'
            r'\s+containing\s+'
            r'(?P<content>.+)$'
        ),
        prompt,
        flags=(
            re.IGNORECASE
            | re.DOTALL
        ),
    )

    if not file_match:
        return None

    file_path = clean_user_path(
        file_match.group(
            "path"
        )
    )

    content = (
        file_match.group(
            "content"
        )
        .strip()
        .strip('"')
        .strip("'")
    )

    parent_path = ntpath.dirname(
        file_path
    )

    tools_used = []

    if parent_path:

        directory_arguments = {
            "path": parent_path,
        }

        directory_result = execute_tool(
            "create_directory",
            directory_arguments,
        )

        record_direct_tool(
            tools_used,
            "create_directory",
            directory_arguments,
            directory_result,
        )

        if not directory_result.get(
            "success"
        ):

            return build_direct_result(
                (
                    "I could not prepare the target directory:\n\n"
                    f"{serialize_tool_result(directory_result)}"
                ),
                tools_used,
            )

    file_arguments = {
        "path": file_path,
        "content": content,
        "overwrite": False,
    }

    file_result = execute_tool(
        "write_file",
        file_arguments,
    )

    record_direct_tool(
        tools_used,
        "write_file",
        file_arguments,
        file_result,
    )

    if file_result.get(
        "success"
    ):

        return build_direct_result(
            (
                "Created the file successfully:\n\n"
                f"`{file_path}`"
            ),
            tools_used,
        )

    return build_direct_result(
        (
            "The filesystem tool could not write the file:\n\n"
            f"{serialize_tool_result(file_result)}"
        ),
        tools_used,
    )


# =========================================================
# DIRECT READ FILE
# =========================================================

def try_direct_read_file(
    prompt,
):

    lower_prompt = prompt.lower()

    read_phrases = [
        "read ",
        "read file ",
        "read the file ",
        "open file ",
        "open the file ",
    ]

    if not any(
        lower_prompt.startswith(
            phrase
        )
        for phrase in read_phrases
    ):

        return None

    path = extract_windows_path(
        prompt
    )

    if not path:
        return None

    arguments = {
        "path": path,
    }

    result = execute_tool(
        "read_file",
        arguments,
    )

    tools_used = []

    record_direct_tool(
        tools_used,
        "read_file",
        arguments,
        result,
    )

    if result.get(
        "error"
    ):

        return build_direct_result(
            (
                "The file could not be read:\n\n"
                f"{serialize_tool_result(result)}"
            ),
            tools_used,
        )

    content = result.get(
        "content",
        "",
    )

    return build_direct_result(
        (
            f"Exact content of `{path}`:\n\n"
            f"```text\n{content}\n```"
        ),
        tools_used,
    )


# =========================================================
# DIRECT LIST DIRECTORY
# =========================================================

def try_direct_list_directory(
    prompt,
):

    lower_prompt = prompt.lower()

    list_phrases = [
        "list the files inside ",
        "list files inside ",
        "list the files in ",
        "list files in ",
        "list directory ",
        "list folder ",
        "show files inside ",
        "show files in ",
        "show the files inside ",
        "show the files in ",
    ]

    if not any(
        lower_prompt.startswith(
            phrase
        )
        for phrase in list_phrases
    ):

        return None

    path = extract_windows_path(
        prompt
    )

    if not path:
        return None

    arguments = {
        "path": path,
    }

    result = execute_tool(
        "list_directory",
        arguments,
    )

    tools_used = []

    record_direct_tool(
        tools_used,
        "list_directory",
        arguments,
        result,
    )

    if result.get(
        "error"
    ):

        return build_direct_result(
            (
                "The directory could not be listed:\n\n"
                f"{serialize_tool_result(result)}"
            ),
            tools_used,
        )

    items = result.get(
        "items",
        [],
    )

    if not items:

        response = (
            f"`{path}` is empty."
        )

    else:

        lines = []

        for item in items:

            item_type = item.get(
                "type",
                "file",
            )

            icon = (
                "📁"
                if item_type == "directory"
                else "📄"
            )

            lines.append(
                f"{icon} {item.get('name', '')}"
            )

        response = (
            f"Contents of `{path}`:\n\n"
            + "\n".join(
                lines
            )
        )

    return build_direct_result(
        response,
        tools_used,
    )


# =========================================================
# DIRECT SEARCH FILES
# =========================================================

def try_direct_search_files(
    prompt,
):
    """
    Execute explicit repository text searches directly with Python.

    Supported examples include both:

        Search files for playwright inside D:\\Project

    and natural path-first phrasing:

        Search "D:\\Project" for all references to playwright and summarize
        where it is used. Do not modify anything.
    """

    prompt_text = str(
        prompt
        or ""
    ).strip()

    if not prompt_text:
        return None

    path = None
    query = None

    # -----------------------------------------------------
    # PATH-FIRST FORM
    # -----------------------------------------------------
    # Search "D:\Project" for all references to playwright ...
    # -----------------------------------------------------

    path_first = re.search(
        (
            r'^\s*(?:search|find)\s+'
            r'["\'](?P<path>[A-Za-z]:\\[^"\']+)["\']'
            r'\s+(?:for\s+)?'
            r'(?:all\s+)?'
            r'(?:(?:references?|occurrences?|mentions?)\s+'
            r'(?:to|of)\s+|containing\s+)?'
            r'["\']?(?P<query>[^"\',.;]+?)["\']?'
            r'(?=\s+(?:and|then|do\s+not|don[\'’]?t|without)\b|[.,;]|$)'
        ),
        prompt_text,
        flags=(
            re.IGNORECASE
            | re.DOTALL
        ),
    )

    if path_first:

        path = clean_user_path(
            path_first.group(
                "path"
            )
        )

        query = (
            path_first.group(
                "query"
            )
            .strip()
            .strip('"')
            .strip("'")
        )

    # -----------------------------------------------------
    # QUERY-FIRST FORM
    # -----------------------------------------------------
    # Search files for playwright inside D:\Project
    # -----------------------------------------------------

    if not path or not query:

        query_first = re.search(
            (
                r'^\s*(?:search|find)\s+'
                r'(?:the\s+)?(?:files|code|workspace|folder)?'
                r'\s*(?:for|containing)\s+'
                r'["\']?(?P<query>.+?)["\']?'
                r'\s+(?:inside|in)\s+'
                r'["\']?(?P<path>[A-Za-z]:\\.+?)["\']?'
                r'(?=\s+(?:and|then|do\s+not|don[\'’]?t|without)\b|[.;]|$)'
            ),
            prompt_text,
            flags=(
                re.IGNORECASE
                | re.DOTALL
            ),
        )

        if not query_first:
            return None

        query = (
            query_first.group(
                "query"
            )
            .strip()
            .strip('"')
            .strip("'")
        )

        path = clean_user_path(
            query_first.group(
                "path"
            )
        )

    if not path or not query:
        return None

    arguments = {
        "query": query,
        "path": path,
    }

    result = execute_tool(
        "search_files",
        arguments,
    )

    tools_used = []

    record_direct_tool(
        tools_used,
        "search_files",
        arguments,
        result,
    )

    if (
        not isinstance(result, dict)
        or result.get("error")
        or result.get("success") is False
    ):

        return build_direct_result(
            (
                "The file search could not be completed:\n\n"
                f"{serialize_tool_result(result)}"
            ),
            tools_used,
        )

    matches = (
        result.get(
            "matches",
            [],
        )
        or []
    )

    if not matches:

        return build_direct_result(
            (
                f"No references to `{query}` were found "
                f"inside `{path}`."
            ),
            tools_used,
        )

    lines = []

    for item in matches:

        if isinstance(
            item,
            dict,
        ):

            match_path = (
                item.get("path")
                or item.get("file")
                or item.get("filename")
                or ""
            )

            line_number = (
                item.get("line")
                or item.get("line_number")
            )

            snippet = (
                item.get("content")
                or item.get("text")
                or item.get("snippet")
                or ""
            )

            location = str(
                match_path
                or "Unknown file"
            )

            if line_number:
                location += (
                    f":{line_number}"
                )

            if snippet:
                lines.append(
                    f"- `{location}` — {str(snippet).strip()}"
                )
            else:
                lines.append(
                    f"- `{location}`"
                )

        else:

            lines.append(
                f"- `{item}`"
            )

    return build_direct_result(
        (
            f"Search completed for `{query}` inside `{path}`.\n\n"
            "References were found in:\n\n"
            + "\n".join(
                lines
            )
        ),
        tools_used,
    )

# =========================================================
# DIRECT REPOSITORY / WORKSPACE TREE
# =========================================================

def try_direct_repository_tree(
    prompt,
):

    lower_prompt = prompt.lower()

    tree_terms = [
        "repository tree",
        "repo tree",
        "workspace tree",
        "directory tree",
        "folder tree",
        "show project structure",
        "show repository structure",
        "show workspace structure",
        "inspect repository",
        "inspect my repository",
    ]

    if not any(
        term in lower_prompt
        for term in tree_terms
    ):

        return None

    path = extract_windows_path(
        prompt
    )

    if not path:

        path = "."

    depth_match = re.search(
        r'(?:depth|max depth)\s*(?:of|=|:)?\s*(\d+)',
        prompt,
        flags=re.IGNORECASE,
    )

    max_depth = 3

    if depth_match:

        max_depth = min(
            max(
                int(
                    depth_match.group(
                        1
                    )
                ),
                1,
            ),
            8,
        )

    arguments = {
        "path": path,
        "max_depth": max_depth,
    }

    result = execute_tool(
        "repository_tree",
        arguments,
    )

    tools_used = []

    record_direct_tool(
        tools_used,
        "repository_tree",
        arguments,
        result,
    )

    if result.get(
        "error"
    ):

        return build_direct_result(
            (
                "The workspace tree could not be inspected:\n\n"
                f"{serialize_tool_result(result)}"
            ),
            tools_used,
        )

    tree = result.get(
        "tree",
        "",
    )

    root = result.get(
        "root",
        path,
    )

    return build_direct_result(
        (
            f"Workspace tree for `{root}`:\n\n"
            f"```text\n{tree}\n```"
        ),
        tools_used,
    )


# =========================================================
# MAIN DIRECT FILESYSTEM ROUTER
# =========================================================

def try_direct_filesystem_action(
    user_prompt,
):

    prompt = str(
        user_prompt
        or ""
    ).strip()

    if not prompt:
        return None

    handlers = [
        try_direct_create_folder_and_file,
        try_direct_create_file,
        try_direct_read_file,
        try_direct_list_directory,
        try_direct_search_files,
        try_direct_repository_tree,
    ]

    for handler in handlers:

        result = handler(
            prompt
        )

        if result:
            return result

    return None


# =========================================================
# NATIVE TOOL ARGUMENT SCHEMAS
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

    max_chars: int = Field(
        default=30000,
        ge=1,
        le=100000,
    )


class WriteFileArgs(
    BaseModel
):

    path: str

    content: str

    overwrite: bool = False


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
# NATIVE TOOL WRAPPERS
# =========================================================

def native_repository_tree(
    max_depth=3,
    path=".",
):

    return execute_tool(
        "repository_tree",
        {
            "max_depth": max_depth,
            "path": path,
        },
    )


def native_list_directory(
    path=".",
):

    return execute_tool(
        "list_directory",
        {
            "path": path,
        },
    )


def native_create_directory(
    path,
):

    return execute_tool(
        "create_directory",
        {
            "path": path,
        },
    )


def native_read_file(
    path,
    max_chars=30000,
):

    return execute_tool(
        "read_file",
        {
            "path": path,
            "max_chars": max_chars,
        },
    )


def native_write_file(
    path,
    content,
    overwrite=False,
):

    return execute_tool(
        "write_file",
        {
            "path": path,
            "content": content,
            "overwrite": overwrite,
        },
    )


def native_replace_in_file(
    path,
    old_text,
    new_text,
    replace_all=False,
):

    return execute_tool(
        "replace_in_file",
        {
            "path": path,
            "old_text": old_text,
            "new_text": new_text,
            "replace_all": replace_all,
        },
    )


def native_search_files(
    query,
    path=".",
):

    return execute_tool(
        "search_files",
        {
            "query": query,
            "path": path,
        },
    )


def native_run_command(
    command,
    timeout=60,
    cwd=None,
):

    # The model can never self-approve a protected command.
    # Explicit approval remains in the Streamlit UI.
    return execute_tool(
        "run_command",
        {
            "command": command,
            "timeout": timeout,
            "cwd": cwd,
            "approved": False,
        },
    )


def native_mcp_list_servers():

    return execute_tool(
        "mcp_list_servers",
        {},
    )


def native_mcp_list_tools(
    server_name,
):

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

    return execute_tool(
        "mcp_call_tool",
        {
            "server_name": server_name,
            "tool_name": tool_name,
            "arguments": arguments or {},
        },
    )


# =========================================================
# BUILD NATIVE LANGCHAIN TOOLS
# =========================================================

def build_native_tools():

    return [
        StructuredTool.from_function(
            func=native_repository_tree,
            name="repository_tree",
            description=(
                "Inspect the real directory tree of the accelerator "
                "workspace or an explicitly approved external workspace."
            ),
            args_schema=RepositoryTreeArgs,
        ),
        StructuredTool.from_function(
           func=native_repository_tree,
           name="repo_tree",
          description=(
             "Alias for repository_tree. Inspect the real directory tree "
             "of the accelerator workspace or an explicitly approved "
             "external workspace."
    ),
    args_schema=RepositoryTreeArgs,
),
        StructuredTool.from_function(
            func=native_list_directory,
            name="list_directory",
            description=(
                "List files and directories inside the accelerator "
                "workspace or an explicitly approved external workspace."
            ),
            args_schema=ListDirectoryArgs,
        ),
        StructuredTool.from_function(
            func=native_create_directory,
            name="create_directory",
            description=(
                "Create a directory inside the accelerator workspace "
                "or an explicitly approved external workspace."
            ),
            args_schema=CreateDirectoryArgs,
        ),
        StructuredTool.from_function(
            func=native_read_file,
            name="read_file",
            description=(
                "Read a text file from the accelerator workspace "
                "or an explicitly approved external workspace."
            ),
            args_schema=ReadFileArgs,
        ),
        StructuredTool.from_function(
            func=native_write_file,
            name="write_file",
            description=(
                "Create a new text file or overwrite an existing text "
                "file inside an approved workspace. Existing files are "
                "not overwritten unless overwrite=true."
            ),
            args_schema=WriteFileArgs,
        ),
        StructuredTool.from_function(
            func=native_replace_in_file,
            name="replace_in_file",
            description=(
                "Perform an exact targeted replacement in an existing "
                "text file inside an approved workspace."
            ),
            args_schema=ReplaceInFileArgs,
        ),
        StructuredTool.from_function(
            func=native_search_files,
            name="search_files",
            description=(
                "Search text contents across files inside an approved "
                "workspace."
            ),
            args_schema=SearchFilesArgs,
        ),
        StructuredTool.from_function(
            func=native_run_command,
            name="run_command",
            description=(
                "Run a controlled terminal command in an approved "
                "workspace. Protected commands may return "
                "approval_required=true and must wait for the UI."
            ),
            args_schema=RunCommandArgs,
        ),
        StructuredTool.from_function(
            func=native_mcp_list_servers,
            name="mcp_list_servers",
            description=(
                "List MCP servers configured in config/mcp.json that are currently enabled. "
                "Use this before choosing a connected external service when the server name is unclear."
            ),
        ),
        StructuredTool.from_function(
            func=native_mcp_list_tools,
            name="mcp_list_tools",
            description=(
                "Connect to one enabled MCP server and discover its live tool names, descriptions, "
                "and input schemas. Server-level read-only restrictions are enforced in Python."
            ),
            args_schema=MCPListToolsArgs,
        ),
        StructuredTool.from_function(
            func=native_mcp_call_tool,
            name="mcp_call_tool",
            description=(
                "Call one live tool on an enabled MCP server by exact server and tool name. "
                "First call mcp_list_tools for that server. Any server-level blocked tool patterns "
                "configured in mcp.json are enforced before the remote call is made."
            ),
            args_schema=MCPCallToolArgs,
        ),
    ]


# =========================================================
# BUILD NATIVE TOOL MAP
# =========================================================

def build_native_tool_map(
    native_tools,
):

    return {
        tool.name: tool
        for tool in native_tools
    }


# =========================================================
# TOOL CONFIGURATION
# =========================================================

MAX_TOOL_ITERATIONS = 10


# =========================================================
# EXECUTION MODES
# =========================================================

EXECUTION_MODE_CHAT = "chat"
EXECUTION_MODE_BULK_GENERATION = "bulk_generation"
EXECUTION_MODE_BULK_COMPLETION = "bulk_completion"
EXECUTION_MODE_BULK_INSPECTION = "bulk_inspection"
EXECUTION_MODE_DIRECT_EXECUTION = "direct_execution"
EXECUTION_MODE_TOOL_LOOP = "tool_loop"



# =========================================================
# GENERIC EXECUTION MODE ROUTER
# =========================================================


def select_execution_mode(
    user_prompt,
    enable_tools=True,
):
    """
    Select the lightest execution mode that can satisfy the request.

    Generation routing is intentionally semantic rather than tied to a short
    list of nouns. If the user asks to create/build/generate a complete
    multi-file software artifact, bulk generation wins even when later clauses
    also request install, launch, test, inspect, or analysis.
    """

    prompt = str(user_prompt or "").strip().lower()

    if not prompt:
        return EXECUTION_MODE_CHAT

    action_prompt = prompt

    grouped_negation_patterns = [
        (
            r"\bdo\s+not\s+"
            r"(?:install|modify|change|edit|write|delete)"
            r"(?:\s+or\s+(?:install|modify|change|edit|write|delete))*"
        ),
        (
            r"\bdon['’]?t\s+"
            r"(?:install|modify|change|edit|write|delete)"
            r"(?:\s+or\s+(?:install|modify|change|edit|write|delete))*"
        ),
        (
            r"\bwithout\s+"
            r"(?:installing|modifying|changing|editing|writing|deleting)"
        ),
        r"\bno\s+(?:installation|install)\b",
    ]

    for pattern in grouped_negation_patterns:
        action_prompt = re.sub(
            pattern,
            " ",
            action_prompt,
            flags=re.IGNORECASE,
        )

    action_prompt = re.sub(r"\s+", " ", action_prompt).strip()

    generation_verbs = [
        "generate",
        "create",
        "build",
        "scaffold",
        "develop",
        "set up",
        "setup",
    ]

    # Broad software-artifact vocabulary. This is deliberately wider than v15,
    # but the router no longer depends on this list alone.
    software_artifact_targets = [
        "framework",
        "project",
        "boilerplate",
        "starter project",
        "template project",
        "codebase",
        "application",
        "app",
        "repository",
        "repo",
        "website",
        "web site",
        "webpage",
        "web page",
        "frontend",
        "front end",
        "backend",
        "back end",
        "dashboard",
        "portal",
        "service",
        "api",
        "rest api",
        "web app",
        "web application",
        "mobile app",
        "desktop app",
        "game",
        "cli",
        "command line tool",
        "library",
        "package",
        "microservice",
        "plugin",
        "extension",
    ]

    has_generation_verb = any(
        re.search(rf"\b{re.escape(verb)}\b", action_prompt)
        for verb in generation_verbs
    )

    has_artifact_target = any(
        re.search(rf"\b{re.escape(target)}\b", action_prompt)
        for target in software_artifact_targets
    )

    # Structural signals let unseen artifact nouns still route correctly.
    structural_generation_signals = [
        "from scratch",
        "complete project",
        "complete application",
        "complete website",
        "complete codebase",
        "project structure",
        "folder structure",
        "directory structure",
        "generate the complete",
        "generate complete",
        "write the complete",
        "write all files",
        "write the full",
        "write it to disk",
        "write files to disk",
        "all required files",
        "requirements.txt",
        "package.json",
        "tsconfig.json",
        "readme.md",
        ".gitignore",
    ]

    has_structural_signal = any(
        signal in action_prompt
        for signal in structural_generation_signals
    )

    has_explicit_target_path = bool(
        re.search(r"[a-z]:\\", action_prompt, flags=re.IGNORECASE)
    )

    # A create/build request with an explicit filesystem target and evidence of
    # several requested files is also strong multi-file generation intent.
    file_like_mentions = len(
        re.findall(
            r"\b[\w.-]+\.(?:py|ts|tsx|js|jsx|html|css|json|md|toml|ini|yaml|yml|xml)\b",
            action_prompt,
            flags=re.IGNORECASE,
        )
    )

    has_generation_intent = (
        has_generation_verb
        and (
            has_artifact_target
            or has_structural_signal
            or (has_explicit_target_path and file_like_mentions >= 2)
        )
    )

    completion_patterns = [
        "continue the existing",
        "continue existing",
        "continue the framework",
        "continue the project",
        "continue the website",
        "continue the application",
        "continue from where",
        "complete the existing",
        "complete existing",
        "complete the framework",
        "complete the project",
        "complete the website",
        "complete the application",
        "complete all remaining",
        "complete remaining",
        "finish the existing",
        "finish existing",
        "finish the framework",
        "finish the project",
        "finish the website",
        "finish the application",
        "finish remaining",
        "remaining files",
        "missing files",
        "resume generation",
        "resume the generation",
        "continue generation",
        "continue the generation",
        "pick up where",
    ]

    has_completion_intent = any(
        pattern in action_prompt
        for pattern in completion_patterns
    )

    # Requests mentioning any configured MCP server/alias must use the live
    # MCP tool loop instead of being misclassified as local project inspection.
    if enable_tools:
        configured_mcp_aliases = get_enabled_mcp_aliases()
        if any(alias in action_prompt for alias in configured_mcp_aliases):
            return EXECUTION_MODE_TOOL_LOOP

    if enable_tools and has_completion_intent:
        return EXECUTION_MODE_BULK_COMPLETION

    if enable_tools and has_generation_intent:
        return EXECUTION_MODE_BULK_GENERATION

    iterative_patterns = [
        "debug ",
        "fix ",
        "repair ",
        "heal ",
        "modify ",
        "update ",
        "edit ",
        "replace ",
        "install ",
        "npm install",
        "pip install",
        "playwright install",
        "git commit",
        "git switch",
        "git checkout",
        "create file",
        "write file",
        "create folder",
        "create directory",
        "delete ",
        "remove ",
    ]

    has_iterative_intent = any(
        pattern in action_prompt
        for pattern in iterative_patterns
    )

    has_direct_execution_intent = bool(
        re.search(
            r"^\s*(?:run|execute|start|launch|open|serve)\b",
            action_prompt,
            flags=re.IGNORECASE,
        )
    ) or bool(
        re.search(
            r"\bthen\s+(?:run|execute|start|launch|open|serve)\b",
            action_prompt,
            flags=re.IGNORECASE,
        )
    )

    if (
        enable_tools
        and has_direct_execution_intent
        and not has_iterative_intent
    ):
        return EXECUTION_MODE_DIRECT_EXECUTION

    if (
        enable_tools
        and has_direct_execution_intent
        and has_iterative_intent
    ):
        return EXECUTION_MODE_TOOL_LOOP

    inspection_patterns = [
        "inspect ",
        "review ",
        "analyze ",
        "analyse ",
        "check ",
        "look at ",
        "tell me whether",
        "tell me if",
        "ready to execute",
        "ready to run",
        "project structure",
        "repository structure",
        "repo structure",
        "codebase structure",
        "diagnose ",
        "determine why",
    ]

    has_inspection_intent = any(
        pattern in prompt
        for pattern in inspection_patterns
    )

    if (
        enable_tools
        and has_inspection_intent
        and not has_iterative_intent
    ):
        return EXECUTION_MODE_BULK_INSPECTION

    if enable_tools and has_iterative_intent:
        return EXECUTION_MODE_TOOL_LOOP

    return EXECUTION_MODE_CHAT

def extract_inspection_target(
    user_prompt,
):
    """
    Infer a project/repository path from a read-only inspection request.

    This remains technology-independent. It first prefers quoted paths,
    then Windows paths, then a simple project name following common
    inspection phrases. If nothing can be inferred, inspect the current
    accelerator workspace.
    """

    prompt = str(
        user_prompt
        or ""
    ).strip()

    quoted = re.search(
        r'["\']([^"\']+)["\']',
        prompt,
    )

    if quoted:
        return clean_user_path(
            quoted.group(1)
        )

    windows_path = extract_windows_path(
        prompt
    )

    if windows_path:
        return windows_path

    patterns = [
        r"(?i)inspect\s+(?:the\s+|my\s+|this\s+)?([^\n,.]+?)(?:\s+(?:framework|project|repository|repo|codebase))?(?:\s+and\s+|\s+to\s+|$)",
        r"(?i)review\s+(?:the\s+|my\s+|this\s+)?([^\n,.]+?)(?:\s+(?:framework|project|repository|repo|codebase))?(?:\s+and\s+|\s+to\s+|$)",
        r"(?i)check\s+(?:the\s+|my\s+|this\s+)?([^\n,.]+?)(?:\s+(?:framework|project|repository|repo|codebase))?(?:\s+and\s+|\s+to\s+|$)",
    ]

    for pattern in patterns:
        match = re.search(
            pattern,
            prompt,
        )

        if not match:
            continue

        candidate = clean_user_path(
            match.group(1)
        )

        # Remove trailing generic nouns if the regex captured them.
        candidate = re.sub(
            r"(?i)\s+(framework|project|repository|repo|codebase)$",
            "",
            candidate,
        ).strip()

        if candidate:
            return candidate

    return "."


def collect_project_inspection(
    project_path,
    max_files=20,
    max_chars_per_file=5000,
    max_total_chars=18000,
):
    """
    Collect repository evidence deterministically with Python tools.

    This implementation does NOT parse repository_tree display text to
    reconstruct paths. It recursively walks the real workspace using
    list_directory and reads relevant text/config/source files directly.
    """

    tools_used = []

    # -----------------------------------------------------
    # FIRST: verify the requested path and collect a tree
    # -----------------------------------------------------

    tree_arguments = {
        "path": project_path,
        "max_depth": 5,
    }

    tree_result = execute_tool(
        "repository_tree",
        tree_arguments,
    )

    tools_used.append(
        {
            "tool_name": "repository_tree",
            "arguments": tree_arguments,
            "result": tree_result,
            "tool_engine": "python_bulk_inspector",
        }
    )

    if not isinstance(
        tree_result,
        dict,
    ):
        raise ValueError(
            "repository_tree returned an unexpected result: "
            f"{serialize_tool_result(tree_result)}"
        )

    if (
        tree_result.get("error")
        or tree_result.get("success") is False
    ):
        raise ValueError(
            "The requested project path could not be inspected: "
            f"{serialize_tool_result(tree_result)}"
        )

    tree_text = str(
        tree_result.get(
            "tree",
            "",
        )
        or ""
    )[:6000]

    # -----------------------------------------------------
    # FILE SELECTION RULES
    # -----------------------------------------------------

    useful_names = {
        "package.json",
        "playwright.config.ts",
        "playwright.config.js",
        "playwright.config.mts",
        "tsconfig.json",
        "requirements.txt",
        "pyproject.toml",
        "setup.py",
        "pom.xml",
        "build.gradle",
        "build.gradle.kts",
        "readme.md",
        ".gitignore",
        ".npmrc",
    }

    useful_suffixes = {
        ".py",
        ".ts",
        ".tsx",
        ".js",
        ".jsx",
        ".mjs",
        ".cjs",
        ".json",
        ".yaml",
        ".yml",
        ".toml",
        ".md",
        ".xml",
        ".properties",
        ".ini",
        ".cfg",
    }

    blocked_names = {
        ".git",
        ".venv",
        "venv",
        "env",
        "node_modules",
        "dist",
        "build",
        "coverage",
        "test-results",
        "playwright-report",
        "__pycache__",
    }

    # -----------------------------------------------------
    # WALK THE REAL PROJECT WITH list_directory
    # -----------------------------------------------------

    discovered_files = []
    directories_to_visit = [
        str(project_path)
    ]
    visited_directories = set()

    while (
        directories_to_visit
        and len(discovered_files) < max_files * 4
    ):

        current_directory = (
            directories_to_visit.pop(0)
        )

        normalized_directory = str(
            current_directory
        )

        if normalized_directory in visited_directories:
            continue

        visited_directories.add(
            normalized_directory
        )

        list_arguments = {
            "path": current_directory,
        }

        list_result = execute_tool(
            "list_directory",
            list_arguments,
        )

        tools_used.append(
            {
                "tool_name": "list_directory",
                "arguments": list_arguments,
                "result": list_result,
                "tool_engine": "python_bulk_inspector",
            }
        )

        if (
            not isinstance(list_result, dict)
            or list_result.get("error")
            or list_result.get("success") is False
        ):
            # Root failure is fatal; nested inaccessible folders are skipped.
            if current_directory == str(project_path):
                raise ValueError(
                    "The requested project directory could not be listed: "
                    f"{serialize_tool_result(list_result)}"
                )
            continue

        items = (
            list_result.get(
                "items",
                [],
            )
            or []
        )

        for item in items:

            if not isinstance(
                item,
                dict,
            ):
                continue

            name = str(
                item.get(
                    "name",
                    "",
                )
            ).strip()

            if not name:
                continue

            item_type = str(
                item.get(
                    "type",
                    "",
                )
            ).lower()

            item_path = (
                item.get("path")
                or str(
                    Path(current_directory)
                    / name
                )
            )

            if name.lower() in blocked_names:
                continue

            if item_type in {
                "directory",
                "dir",
                "folder",
            }:
                directories_to_visit.append(
                    str(item_path)
                )
                continue

            name_lower = name.lower()
            suffix_lower = Path(
                name
            ).suffix.lower()

            if (
                name_lower in useful_names
                or suffix_lower in useful_suffixes
            ):
                discovered_files.append(
                    str(item_path)
                )

    # Prefer root configuration files first.
    priority_order = {
        "package.json": 0,
        "playwright.config.ts": 1,
        "playwright.config.js": 2,
        "playwright.config.mts": 3,
        "tsconfig.json": 4,
        "readme.md": 5,
    }

    discovered_files = sorted(
        dict.fromkeys(
            discovered_files
        ),
        key=lambda p: (
            priority_order.get(
                Path(p).name.lower(),
                50,
            ),
            len(Path(p).parts),
            p.lower(),
        ),
    )

    # -----------------------------------------------------
    # READ THE DISCOVERED FILES
    # -----------------------------------------------------

    collected_files = []
    total_chars = 0

    for candidate in discovered_files:

        if len(
            collected_files
        ) >= max_files:
            break

        if total_chars >= max_total_chars:
            break

        read_arguments = {
            "path": candidate,
            "max_chars": max_chars_per_file,
        }

        result = execute_tool(
            "read_file",
            read_arguments,
        )

        if (
            not isinstance(result, dict)
            or result.get("error")
            or result.get("success") is False
        ):
            continue

        content = str(
            result.get(
                "content",
                "",
            )
            or ""
        )

        remaining = (
            max_total_chars
            - total_chars
        )

        if remaining <= 0:
            break

        content = content[
            :remaining
        ]

        total_chars += len(
            content
        )

        collected_files.append(
            {
                "path": candidate,
                "content": content,
            }
        )

        tools_used.append(
            {
                "tool_name": "read_file",
                "arguments": read_arguments,
                "result": {
                    "success": True,
                    "path": candidate,
                    "chars_collected": len(content),
                },
                "tool_engine": "python_bulk_inspector",
            }
        )

    # -----------------------------------------------------
    # FAIL CLOSED INSTEAD OF LETTING THE LLM HALLUCINATE
    # -----------------------------------------------------

    if not collected_files:
        raise ValueError(
            "The project path was reached, but no readable project files "
            "were collected. Check the filesystem tool result, workspace "
            "approval, and the actual contents of the directory. "
            f"Project path: {project_path}"
        )

    return {
        "project_path": project_path,
        "tree": tree_text,
        "files": collected_files,
        "tools_used": tools_used,
    }


def inspect_project_once(
    llm,
    user_prompt,
    inspection_data,
    skill_context="",
    document_context="",
):
    """
    Analyze already-collected read-only project evidence in ONE LLM call.
    """

    file_sections = []

    for item in inspection_data.get(
        "files",
        [],
    ):
        file_sections.append(
            (
                f"\n===== FILE: {item.get('path', '')} =====\n"
                f"{item.get('content', '')}\n"
                "===== END FILE =====\n"
            )
        )

    evidence = (
        "PROJECT TREE:\n"
        f"{inspection_data.get('tree', '')}\n\n"
        "COLLECTED FILE CONTENTS:\n"
        + "".join(file_sections)
    )

    analysis_prompt = f"""
You are performing a READ-ONLY inspection of an existing software project.

ORIGINAL USER REQUEST:

{user_prompt}

SELECTED SKILL INSTRUCTIONS:

{skill_context or "None"}

SUPPLIED DOCUMENT CONTEXT:

{document_context or "None"}

ACTUAL PROJECT EVIDENCE COLLECTED BY PYTHON:

{evidence}

RULES:

1. Answer the original user request using only the actual project evidence
   supplied above plus relevant selected skill/document instructions.
2. Do not claim that commands, builds, installations, tests, or runtime checks
   were executed unless the evidence explicitly contains those results.
3. Distinguish structural/static readiness from runtime-verified readiness.
4. Identify missing or inconsistent files/configuration when supported by the
   evidence.
5. Do not request or call tools. This is a single analysis call.
6. Do not modify anything.
7. The project evidence below was already read from the user's local
   workspace by the application's Python filesystem layer. Never claim that
   you cannot access the user's local machine or ask the user to upload the
   same project files.
8. A dependency declared in a manifest is not proof that it is currently
   installed, and an ignored or omitted runtime directory is not proof that
   it is absent. Distinguish declared configuration from observed runtime
   state.
9. Do not infer package-to-binary relationships, installation state, PATH
   state, browser/runtime availability, or command behavior unless the
   supplied evidence actually establishes it.
10. When explaining a likely cause, label it as a hypothesis unless the
    evidence proves the cause.
11. Be concise but specific.
"""

    response = llm.invoke(
        analysis_prompt
    )

    return response


# =========================================================
# FAST DIRECT EXECUTION
# =========================================================

def extract_explicit_command(
    user_prompt,
):
    """
    Extract a command that the user explicitly asked to run.

    Examples:
        Run npm --version in "D:\\Project"
        Execute pytest -q inside "D:\\Project"

    A project path by itself is NOT treated as a command:
        Run "D:\\Project"
    """

    prompt = str(
        user_prompt
        or ""
    ).strip()

    if not prompt:
        return None

    # Prefer a command followed by an explicit working-directory phrase.
    match = re.search(
        (
            r'^\s*(?:run|execute)\s+'
            r'(?P<command>.+?)'
            r'\s+(?:in|inside|at)\s+'
            r'["\']?[A-Za-z]:\\'
        ),
        prompt,
        flags=(
            re.IGNORECASE
            | re.DOTALL
        ),
    )

    if match:

        command = str(
            match.group(
                "command"
            )
        ).strip()

    else:

        # Support a command without an explicit cwd, but stop before common
        # result-analysis/safety clauses.
        match = re.search(
            (
                r'^\s*(?:run|execute)\s+'
                r'(?P<command>.+?)'
                r'(?='
                r'\s+(?:and\s+analy[sz]e|and\s+review|and\s+diagnose|'
                r'using\s+the\s+existing\s+environment|'
                r'do\s+not|don[\'’]?t|without)\b'
                r'|[.;]|$)'
            ),
            prompt,
            flags=(
                re.IGNORECASE
                | re.DOTALL
            ),
        )

        if not match:
            return None

        command = str(
            match.group(
                "command"
            )
        ).strip()

    command = (
        command
        .strip()
        .strip('"')
        .strip("'")
        .strip()
    )

    if not command:
        return None

    # A Windows project path is a target, not a shell command.
    if re.fullmatch(
        r"[A-Za-z]:\\.+",
        command,
    ):
        return None

    # Also reject quoted/unquoted relative project-like paths as explicit
    # commands when no executable token is present.
    if (
        "\\" in command
        and " " not in command
        and not re.search(
            r"\.(?:exe|cmd|bat|ps1)$",
            command,
            flags=re.IGNORECASE,
        )
    ):
        return None

    return command


def validate_direct_execution_command(
    command,
):
    """
    Fail closed for compound shell expressions in direct execution.

    Environment-changing commands are routed to TOOL_LOOP/approval by the
    execution router. This guard prevents an explicit command from smuggling
    multiple operations into the fast path.
    """

    command = str(
        command
        or ""
    ).strip()

    if not command:
        raise ValueError(
            "Execution command is empty."
        )

    forbidden = [
        "&&",
        "||",
        "\n",
        "\r",
        ";",
        "|",
        ">",
        "<",
    ]

    for token in forbidden:

        if token in command:

            raise ValueError(
                "Direct execution accepts one command only. "
                f"Rejected compound shell token: {token}"
            )

    return command


def extract_execution_target(
    user_prompt,
):
    """
    Resolve the target workspace/project from an explicit run request.
    """

    prompt = str(
        user_prompt
        or ""
    ).strip()

    windows_path = extract_windows_path(
        prompt
    )

    if windows_path:
        return windows_path

    quoted = re.search(
        r'["\']([^"\']+)["\']',
        prompt,
    )

    if quoted:
        return clean_user_path(
            quoted.group(1)
        )

    return "."


def collect_execution_context(
    project_path,
):
    """
    Gather only minimal project evidence required to choose a run command.
    This uses deterministic Python tool calls, not an LLM tool loop.
    """

    tools_used = []

    tree_arguments = {
        "path": project_path,
        "max_depth": 2,
    }

    tree_result = execute_tool(
        "repository_tree",
        tree_arguments,
    )

    tools_used.append(
        {
            "tool_name": "repository_tree",
            "arguments": tree_arguments,
            "result": tree_result,
            "tool_engine": "python_direct_executor",
        }
    )

    if (
        not isinstance(tree_result, dict)
        or tree_result.get("error")
        or tree_result.get("success") is False
    ):
        raise ValueError(
            "The execution target could not be inspected: "
            f"{serialize_tool_result(tree_result)}"
        )

    candidate_names = [
        "package.json",
        "pyproject.toml",
        "requirements.txt",
        "pytest.ini",
        "tox.ini",
        "setup.cfg",
        "pom.xml",
        "build.gradle",
        "build.gradle.kts",
        "Makefile",
        "README.md",
        "readme.md",
        # Common application entry points. Reading these makes direct
        # execution evidence-based instead of assuming every Python project
        # is a pytest project.
        "main.py",
        "app.py",
        "run.py",
        "server.py",
        "manage.py",
    ]

    files = []

    for name in candidate_names:

        if re.match(
            r"^[A-Za-z]:\\",
            str(project_path),
        ):
            candidate_path = ntpath.join(
                str(project_path),
                name,
            )
        else:
            candidate_path = str(
                Path(project_path)
                / name
            )

        arguments = {
            "path": candidate_path,
            "max_chars": 8000,
        }

        result = execute_tool(
            "read_file",
            arguments,
        )

        if (
            not isinstance(result, dict)
            or result.get("error")
            or result.get("success") is False
        ):
            continue

        content = str(
            result.get(
                "content",
                "",
            )
            or ""
        )

        if not content:
            continue

        files.append(
            {
                "path": candidate_path,
                "content": content,
            }
        )

        tools_used.append(
            {
                "tool_name": "read_file",
                "arguments": arguments,
                "result": {
                    "success": True,
                    "path": candidate_path,
                    "chars_collected": len(content),
                },
                "tool_engine": "python_direct_executor",
            }
        )

    return {
        "project_path": project_path,
        "tree": str(
            tree_result.get(
                "tree",
                "",
            )
            or ""
        ),
        "files": files,
        "tools_used": tools_used,
    }


def plan_execution_once(
    llm,
    user_prompt,
    execution_context,
):
    """
    Choose ONE safe command from the user's intent and actual project evidence.

    Important: a Python manifest alone is not proof that pytest is the right
    command. Tests are selected only when the request/evidence supports tests;
    application entry points are preferred for run/start/launch requests.
    """

    files = execution_context.get("files", []) or []
    by_name = {}

    for item in files:
        path = str(item.get("path", ""))
        name = (ntpath.basename(path) or Path(path).name).lower()
        by_name[name] = str(item.get("content", "") or "")

    project_path = execution_context.get("project_path", ".")
    prompt = str(user_prompt or "").lower()
    tree = str(execution_context.get("tree", "") or "").lower()

    # -----------------------------------------------------
    # EXPLICIT USER COMMAND ALWAYS WINS
    # -----------------------------------------------------
    explicit_command = extract_explicit_command(user_prompt)

    if explicit_command:
        explicit_command = validate_direct_execution_command(explicit_command)
        return {
            "command": explicit_command,
            "cwd": project_path,
            "reason": "The user explicitly requested this exact command.",
            "response": None,
            "planner": "user_explicit_command",
        }

    wants_tests = any(
        phrase in prompt
        for phrase in [
            "run tests", "execute tests", "run the tests", "execute the tests",
            "test suite", "pytest", "unit tests", "integration tests",
        ]
    )

    wants_validation = any(
        phrase in prompt
        for phrase in [
            "validate", "validation", "syntax check", "syntax validation",
            "compile check", "py_compile", "compileall",
        ]
    )

    wants_launch = any(
        phrase in prompt
        for phrase in [
            "launch", "start the", "run the app", "run the application",
            "run the game", "start the app", "start the application",
            "start the game", "execute the app", "execute the application",
        ]
    )

    # -----------------------------------------------------
    # NODE / NPM
    # -----------------------------------------------------
    package_text = by_name.get("package.json")

    if package_text:
        try:
            package_data = json.loads(package_text)
            scripts = package_data.get("scripts", {}) or {}

            if isinstance(scripts, dict):
                if wants_tests and str(scripts.get("test", "") or "").strip():
                    return {
                        "command": "npm test",
                        "cwd": project_path,
                        "reason": "The request asks for tests and package.json defines a test script.",
                        "response": None,
                        "planner": "python_manifest",
                    }

                if wants_launch:
                    for script_name in ["start", "dev", "run"]:
                        if str(scripts.get(script_name, "") or "").strip():
                            return {
                                "command": f"npm run {script_name}",
                                "cwd": project_path,
                                "reason": f"The request asks to run/start the project and package.json defines {script_name}.",
                                "response": None,
                                "planner": "python_manifest",
                            }

                # Backward-compatible default for Node projects when the user
                # simply asks to run the project and a conventional test script
                # is the only executable script available.
                if str(scripts.get("test", "") or "").strip():
                    return {
                        "command": "npm test",
                        "cwd": project_path,
                        "reason": "package.json defines an existing test script.",
                        "response": None,
                        "planner": "python_manifest",
                    }
        except Exception:
            pass

    # -----------------------------------------------------
    # PYTHON
    # -----------------------------------------------------
    python_project = (
        "pyproject.toml" in by_name
        or "requirements.txt" in by_name
        or any(name.endswith(".py") for name in by_name)
        or ".py" in tree
    )

    if python_project:
        # Explicit validation intent gets a non-installing syntax validation.
        if wants_validation and not wants_launch and not wants_tests:
            return {
                "command": "python -m compileall -q .",
                "cwd": project_path,
                "reason": "The request asks for non-interactive Python validation.",
                "response": None,
                "planner": "python_manifest",
            }

        # Only choose pytest when tests are actually requested and there is
        # evidence of a pytest/test layout. Use `python -m pytest` so PATH does
        # not need a standalone pytest executable.
        pytest_evidence = any(
            name in by_name
            for name in ["pytest.ini", "tox.ini"]
        ) or "pytest" in by_name.get("pyproject.toml", "").lower() \
          or "pytest" in by_name.get("requirements.txt", "").lower() \
          or "test_" in tree \
          or "tests" in tree

        if wants_tests and pytest_evidence:
            return {
                "command": "python -m pytest",
                "cwd": project_path,
                "reason": "The user asked to run tests and the project contains pytest/test evidence.",
                "response": None,
                "planner": "python_manifest",
            }

        # For application launch/run intent, prefer a real observed entry point.
        if wants_launch or not wants_tests:
            for entrypoint in ["main.py", "app.py", "run.py", "server.py"]:
                if entrypoint in by_name or entrypoint in tree:
                    return {
                        "command": f"python {entrypoint}",
                        "cwd": project_path,
                        "reason": f"The project contains the application entry point {entrypoint}.",
                        "response": None,
                        "planner": "python_manifest",
                    }

        # If tests were requested but no test evidence exists, fail closed and
        # let the LLM fallback reason from the actual files instead of guessing.

    # -----------------------------------------------------
    # MAVEN / GRADLE
    # -----------------------------------------------------
    if "pom.xml" in by_name and wants_tests:
        return {
            "command": "mvn test",
            "cwd": project_path,
            "reason": "The request asks for tests and pom.xml was found.",
            "response": None,
            "planner": "python_manifest",
        }

    if ("build.gradle" in by_name or "build.gradle.kts" in by_name) and wants_tests:
        return {
            "command": "gradle test",
            "cwd": project_path,
            "reason": "The request asks for tests and Gradle build metadata was found.",
            "response": None,
            "planner": "python_manifest",
        }

    # -----------------------------------------------------
    # LLM FALLBACK ONLY WHEN DETERMINISTIC PLANNING FAILS
    # -----------------------------------------------------
    file_sections = []
    for item in files:
        file_sections.append(
            f"\n===== FILE: {item.get('path', '')} =====\n"
            f"{item.get('content', '')}\n"
            "===== END FILE =====\n"
        )

    planning_prompt = f"""
You are a lightweight software execution planner.

ORIGINAL USER REQUEST:
{user_prompt}

TARGET PROJECT:
{project_path}

PROJECT TREE:
{execution_context.get('tree', '')}

ROOT EXECUTION FILES:
{''.join(file_sections) or 'None were readable.'}

Choose exactly ONE command that best satisfies the user's request using the
project's existing environment.

RULES:
1. Do not install anything unless explicitly requested.
2. Do not create, edit, delete, or modify files.
3. Infer the command from BOTH user intent and actual project evidence.
4. Never assume a Python project should use pytest merely because
   requirements.txt or pyproject.toml exists.
5. For Python test execution, prefer `python -m pytest` only when tests are
   requested and test/pytest evidence exists.
6. For Python application execution, prefer an observed entry point such as
   main.py/app.py when the user asks to run/start/launch the application.
7. For Python syntax validation, prefer `python -m compileall -q .`.
8. Do not use cd; cwd is supplied separately. Do not chain commands.
9. If evidence is insufficient, return an empty command.
10. Return ONLY valid JSON:
{{
  "command": "single command here",
  "cwd": "{project_path}",
  "reason": "short reason"
}}
"""

    response = llm.invoke(planning_prompt)
    response_text = clean_possible_json(extract_response_text(response))

    try:
        plan = json.loads(response_text)
    except Exception as error:
        raise ValueError(f"Execution planner returned invalid JSON: {error}")

    return {
        "command": str(plan.get("command", "") or "").strip(),
        "cwd": str(plan.get("cwd", project_path) or project_path).strip(),
        "reason": str(plan.get("reason", "") or "").strip(),
        "response": response,
        "planner": "llm_fallback",
    }


def summarize_execution_once(
    llm,
    user_prompt,
    execution_plan,
    command_result,
):
    """
    Summarize one actual command result with one compact unbound LLM call.

    Large terminal output is truncated before being sent to the model so a
    normal test run cannot accidentally exceed a provider's prompt/TPM limit.
    """

    terminal_text = serialize_tool_result(
        command_result
    )

    max_terminal_chars = 14000

    if len(
        terminal_text
    ) > max_terminal_chars:

        terminal_text = (
            terminal_text[:9000]
            + "\n\n...[terminal output truncated]...\n\n"
            + terminal_text[-4000:]
        )

    summary_prompt = f"""
You are summarizing the result of a real local project execution.

ORIGINAL USER REQUEST:

{user_prompt}

EXECUTION PLAN:

Command: {execution_plan.get("command", "")}
Working directory: {execution_plan.get("cwd", "")}
Reason: {execution_plan.get("reason", "")}

ACTUAL TERMINAL RESULT:

{terminal_text}

RULES:

1. Report only what the actual terminal result proves.
2. Do not claim success if the command failed, timed out, was blocked,
   or returned approval_required=true.
3. Separate observed facts from likely causes.
4. Do not claim that a dependency, executable, browser, runtime, PATH entry,
   or environment component is missing unless the terminal result proves it.
   If the result only suggests a cause, label it as likely or possible.
5. Do not say you lack local-machine access; the application already executed
   the command through its controlled terminal tool.
6. Do not request another tool or command.
7. If the user asked for diagnosis, diagnose from this terminal evidence only.
8. Be concise and actionable.
"""

    return llm.invoke(
        summary_prompt
    )

def execute_direct_once(
    llm,
    user_prompt,
):
    """
    Fast execution path.

    Explicit command:
        parse exact user command
        -> Python run_command
        -> one compact LLM summary

    Project execution without an explicit command:
        collect minimal project metadata
        -> deterministic manifest planner when possible
        -> Python run_command
        -> one compact LLM summary

    No native tool schemas and no iterative LLM tool loop.
    """

    project_path = extract_execution_target(
        user_prompt
    )

    print(
        "Direct execution target:",
        project_path,
    )

    explicit_command = extract_explicit_command(
        user_prompt
    )

    if explicit_command:

        explicit_command = validate_direct_execution_command(
            explicit_command
        )

        execution_context = {
            "project_path": project_path,
            "tree": "",
            "files": [],
            "tools_used": [],
        }

        execution_plan = {
            "command": explicit_command,
            "cwd": project_path,
            "reason": (
                "The user explicitly requested this exact command."
            ),
            "response": None,
            "planner": "user_explicit_command",
        }

        print(
            "Explicit command detected; "
            "skipping project-manifest inspection."
        )

    else:

        execution_context = collect_execution_context(
            project_path
        )

        print(
            "Direct execution context collected."
        )

        execution_plan = plan_execution_once(
            llm=llm,
            user_prompt=user_prompt,
            execution_context=execution_context,
        )

    print(
        "Execution planner:",
        execution_plan.get(
            "planner",
            "unknown",
        ),
    )

    command = execution_plan.get(
        "command",
        "",
    )

    cwd = execution_plan.get(
        "cwd",
        project_path,
    )

    if not command:

        return {
            "response": (
                "I could not determine a safe execution command from the "
                "project evidence. "
                f"{execution_plan.get('reason', '')}"
            ).strip(),
            "tools_used": execution_context.get(
                "tools_used",
                [],
            ),
            "pending_approval": None,
            "tool_engine": "python_direct_executor",
            "planning_response": execution_plan.get(
                "response"
            ),
        }

    command = validate_direct_execution_command(
        command
    )

    command_arguments = {
        "command": command,
        "cwd": cwd,
        "timeout": 120,
        "approved": False,
    }

    print(
        "Executing command:",
        command,
    )

    command_result = execute_tool(
        "run_command",
        command_arguments,
    )

    print(
        "Command execution returned."
    )

    tools_used = list(
        execution_context.get(
            "tools_used",
            [],
        )
    )

    tools_used.append(
        {
            "tool_name": "run_command",
            "arguments": {
                "command": command,
                "cwd": cwd,
                "timeout": 120,
            },
            "result": command_result,
            "tool_engine": "python_direct_executor",
        }
    )

    if (
        isinstance(command_result, dict)
        and command_result.get(
            "approval_required"
        ) is True
    ):

        return {
            "response": (
                "The selected execution command requires explicit approval."
            ),
            "tools_used": tools_used,
            "pending_approval": {
                "type": "command",
                "command": command,
                "cwd": cwd,
                "resume_state": {
                    "mode": "direct_execution",
                    "user_prompt": user_prompt,
                    "execution_plan": {
                        "command": command,
                        "cwd": cwd,
                        "reason": execution_plan.get(
                            "reason",
                            "",
                        ),
                    },
                    "tools_used": tools_used,
                },
            },
            "tool_engine": "python_direct_executor",
            "planning_response": execution_plan.get(
                "response"
            ),
        }

    summary_response = summarize_execution_once(
        llm=llm,
        user_prompt=user_prompt,
        execution_plan=execution_plan,
        command_result=command_result,
    )

    return {
        "response": extract_response_text(
            summary_response
        ),
        "tools_used": tools_used,
        "pending_approval": None,
        "tool_engine": "python_direct_executor",
        "summary_response": summary_response,
        "planning_response": execution_plan.get(
            "response"
        ),
    }

# =========================================================
# BULK GENERATION / COMPLETION HELPERS
# =========================================================

def extract_generation_target(
    user_prompt,
):
    """Prefer an explicit Windows target path from the user's request."""

    path = extract_windows_path(
        user_prompt
    )

    if path:
        return path

    quoted = re.search(
        r'["\']([^"\']+)["\']',
        str(user_prompt or ""),
    )

    if quoted:
        candidate = clean_user_path(
            quoted.group(1)
        )

        if candidate:
            return candidate

    return None



def find_original_generation_request(
    chat_history,
    current_prompt,
):
    """Recover the most recent multi-file generation request for completion."""

    candidates = []

    generation_verbs = [
        "generate",
        "create",
        "build",
        "scaffold",
        "develop",
        "set up",
        "setup",
    ]

    generation_signals = [
        "framework",
        "project",
        "boilerplate",
        "codebase",
        "application",
        "app",
        "website",
        "webpage",
        "frontend",
        "backend",
        "dashboard",
        "portal",
        "service",
        "api",
        "game",
        "from scratch",
        "project structure",
        "write all files",
        "write it to disk",
    ]

    for item in (chat_history or []):
        if item.get("role") != "user":
            continue

        content = str(item.get("content", "") or "").strip()
        lower = content.lower()

        if (
            any(v in lower for v in generation_verbs)
            and any(t in lower for t in generation_signals)
        ):
            candidates.append(content)

    if candidates:
        return candidates[-1]

    return str(current_prompt or "")

def verify_generated_project(
    project_root,
    expected_files,
):
    """Verify the generated structure using deterministic filesystem tools."""

    tools_used = []

    tree_arguments = {
        "path": project_root,
        "max_depth": 6,
    }

    tree_result = execute_tool(
        "repository_tree",
        tree_arguments,
    )

    tools_used.append(
        {
            "tool_name": "repository_tree",
            "arguments": tree_arguments,
            "result": tree_result,
            "tool_engine": "python_bulk_verifier",
        }
    )

    if (
        not isinstance(tree_result, dict)
        or tree_result.get("error")
        or tree_result.get("success") is False
    ):
        return {
            "success": False,
            "tree": "",
            "missing_files": list(expected_files or []),
            "tools_used": tools_used,
            "error": serialize_tool_result(tree_result),
        }

    missing_files = []

    for relative_path in (
        expected_files
        or []
    ):
        if re.match(
            r"^[A-Za-z]:\\",
            str(project_root),
        ):
            full_path = ntpath.join(
                str(project_root),
                str(relative_path),
            )
        else:
            full_path = str(
                Path(project_root)
                / str(relative_path)
            )

        read_arguments = {
            "path": full_path,
            "max_chars": 1,
        }

        result = execute_tool(
            "read_file",
            read_arguments,
        )

        tools_used.append(
            {
                "tool_name": "read_file",
                "arguments": read_arguments,
                "result": {
                    "success": (
                        isinstance(result, dict)
                        and not result.get("error")
                        and result.get("success") is not False
                    ),
                    "path": full_path,
                },
                "tool_engine": "python_bulk_verifier",
            }
        )

        if (
            not isinstance(result, dict)
            or result.get("error")
            or result.get("success") is False
        ):
            missing_files.append(
                str(relative_path)
            )

    return {
        "success": not missing_files,
        "tree": str(tree_result.get("tree", "") or ""),
        "missing_files": missing_files,
        "tools_used": tools_used,
        "error": "",
    }



def infer_generated_project_run_command(
    manifest,
    user_prompt="",
):
    """Infer a safe command from generated files AND the user's intent."""

    files = manifest.get("files", []) or []
    by_name = {}
    relative_paths = []

    for item in files:
        raw_path = str(item.get("path", ""))
        name = (ntpath.basename(raw_path) or Path(raw_path).name).lower()
        by_name[name] = str(item.get("content", "") or "")
        relative_paths.append(raw_path.replace("\\", "/").lower())

    prompt = str(user_prompt or "").lower()
    names = set(by_name)

    wants_tests = any(
        phrase in prompt
        for phrase in [
            "run tests", "execute tests", "run the tests", "execute the tests",
            "test suite", "pytest", "unit tests", "integration tests",
        ]
    )

    wants_launch = any(
        phrase in prompt
        for phrase in [
            "launch the game", "start the game", "run the game",
            "launch the app", "start the app", "run the app",
            "launch the application", "start the application", "run the application",
            "launch the generated", "start the generated", "run the generated",
            "start the server", "launch the server", "run the server",
            "start the flask server", "start flask", "run flask",
            "start the web server", "launch the web server", "run the web server",
            "launch the website", "open the website", "serve the website",
            "start the website", "run the website",
            "launch it", "start it", "run it", "open it", "serve it",
            "launch if possible", "start if possible", "run if possible",
        ]
    )

    package_text = by_name.get("package.json")
    if package_text:
        try:
            package_data = json.loads(package_text)
            scripts = package_data.get("scripts", {}) or {}
            if isinstance(scripts, dict):
                if wants_tests and str(scripts.get("test", "") or "").strip():
                    return "npm test"
                if wants_launch:
                    for script_name in ["start", "dev", "serve", "preview", "run"]:
                        if str(scripts.get(script_name, "") or "").strip():
                            return f"npm run {script_name}"
                if str(scripts.get("test", "") or "").strip() and wants_tests:
                    return "npm test"
        except Exception:
            pass

    if "pom.xml" in names and wants_tests:
        return "mvn test"

    if ("build.gradle" in names or "build.gradle.kts" in names) and wants_tests:
        return "gradle test"

    python_project = (
        "pyproject.toml" in names
        or "requirements.txt" in names
        or any(path.endswith(".py") for path in relative_paths)
    )

    if python_project:
        pytest_evidence = (
            "pytest.ini" in names
            or "pytest" in by_name.get("pyproject.toml", "").lower()
            or "pytest" in by_name.get("requirements.txt", "").lower()
            or any(
                "/tests/" in f"/{path}/"
                or Path(path).name.startswith("test_")
                or Path(path).name.endswith("_test.py")
                for path in relative_paths
            )
        )

        if wants_tests and pytest_evidence:
            return "python -m pytest"

        if wants_launch or not wants_tests:
            for entrypoint in ["main.py", "app.py", "run.py", "server.py", "manage.py"]:
                if entrypoint in names:
                    if entrypoint == "manage.py" and (
                        "runserver" in prompt or "django" in prompt
                    ):
                        return "python manage.py runserver"
                    return f"python {entrypoint}"

    # Static website. Always use a local HTTP server for launch/open requests.
    # This avoids fragile Windows file-association / `cmd start` behavior and
    # gives the runtime verifier a real localhost endpoint to probe.
    if "index.html" in names and wants_launch:
        return "python -m http.server 8000"

    return ""

def infer_python_validation_command(
    manifest,
    user_prompt="",
):
    """Return a safe non-interactive Python validation command when requested."""

    prompt = str(user_prompt or "").lower()
    wants_validation = any(
        phrase in prompt
        for phrase in [
            "validate", "validation", "syntax check", "syntax validation",
            "non-interactive validation", "py_compile", "compileall",
        ]
    )

    if not wants_validation:
        return ""

    files = manifest.get("files", []) or []
    has_python = any(
        str(item.get("path", "")).lower().endswith(".py")
        for item in files
        if isinstance(item, dict)
    )

    if has_python:
        return "python -m compileall -q ."

    return ""



def infer_node_validation_command(
    manifest,
    user_prompt="",
):
    """Infer a finite Node validation/build command from package.json."""

    prompt = str(user_prompt or "").lower()
    wants_validation = any(
        phrase in prompt
        for phrase in [
            "validate", "validation", "build", "non-interactive validation",
            "appropriate non-interactive validation", "appropriate validation",
            "perform a build", "run a build", "build the project",
        ]
    )

    if not wants_validation:
        return ""

    files = manifest.get("files", []) or []
    package_text = ""

    for item in files:
        if not isinstance(item, dict):
            continue
        raw_path = str(item.get("path", ""))
        name = (ntpath.basename(raw_path) or Path(raw_path).name).lower()
        if name == "package.json":
            package_text = str(item.get("content", "") or "")
            break

    if not package_text:
        return ""

    try:
        package_data = json.loads(package_text)
    except Exception:
        return ""

    scripts = package_data.get("scripts", {}) or {}
    if not isinstance(scripts, dict):
        return ""

    # Prefer a build because it is finite and catches import/config/compiler
    # errors without leaving an application process running.
    if str(scripts.get("build", "") or "").strip():
        return "npm run build"

    for script_name in ["typecheck", "check", "lint"]:
        if str(scripts.get(script_name, "") or "").strip():
            return f"npm run {script_name}"

    return ""


def infer_runtime_http_url(
    manifest,
    launch_command,
):
    """Infer a localhost URL from the generated runtime command/config."""

    command = str(launch_command or "").strip().lower()
    files = manifest.get("files", []) or []
    combined_content = "\
".join(
        str(item.get("content", "") or "")
        for item in files
        if isinstance(item, dict)
    )

    # Explicit command-line port wins.
    command_port = re.search(
        r"(?:--port(?:=|\s+)|http\.server\s+)(\d{2,5})",
        command,
        flags=re.IGNORECASE,
    )
    if command_port:
        return f"http://127.0.0.1:{command_port.group(1)}/"

    # Common Python app.run()/uvicorn declarations.
    content_port = re.search(
        r"\bport\s*=\s*(\d{2,5})",
        combined_content,
        flags=re.IGNORECASE,
    )
    if content_port:
        return f"http://127.0.0.1:{content_port.group(1)}/"

    # Framework defaults are used only when the generated evidence identifies
    # the framework/runtime. They are verification candidates, not proof.
    lowered_content = combined_content.lower()

    if "vite" in command or "vite" in lowered_content:
        return "http://127.0.0.1:5173/"

    if "streamlit run" in command:
        return "http://127.0.0.1:8501/"

    if (
        "flask run" in command
        or "from flask import" in lowered_content
        or "flask(" in lowered_content
    ):
        return "http://127.0.0.1:5000/"

    if (
        "uvicorn " in command
        or "fastapi(" in lowered_content
        or "manage.py runserver" in command
        or "python -m http.server" in command
    ):
        return "http://127.0.0.1:8000/"

    return ""


def command_exposes_http_service(
    command,
    manifest=None,
):
    """Return True when the launch appears to expose a local HTTP service."""

    manifest = manifest or {}
    return bool(
        infer_runtime_http_url(
            manifest=manifest,
            launch_command=command,
        )
    )


def verify_runtime_http_once(
    project_root,
    url,
):
    """Perform a finite real HTTP probe without another LLM request."""

    url = str(url or "").strip()
    if not url:
        return {
            "success": False,
            "url": "",
            "status_code": None,
            "result": {},
            "tool_record": None,
            "error": "No runtime URL could be inferred from project evidence.",
        }

    # curl.exe ships with current Windows versions. Retry connection-refused
    # briefly because a detached dev server may need a moment to become ready.
    # The controlled terminal passes an argv list directly to subprocess.
    # Keep simple curl arguments unquoted so Windows curl does not receive
    # literal quote characters around the write-out format or URL.
    command = (
        'curl.exe --retry 8 --retry-delay 1 --retry-connrefused '
        '-sS -o NUL -w %{http_code} '
        f'{url}'
    )

    arguments = {
        "command": command,
        "cwd": project_root,
        "timeout": 30,
        "approved": False,
    }

    result = execute_tool(
        "run_command",
        arguments,
    )

    tool_record = {
        "tool_name": "run_command",
        "arguments": {
            "command": command,
            "cwd": project_root,
            "timeout": 30,
            "stage_kind": "runtime_verification",
            "runtime_url": url,
        },
        "result": result,
        "tool_engine": "python_runtime_verifier",
    }

    if (
        isinstance(result, dict)
        and result.get("approval_required") is True
    ):
        return {
            "success": False,
            "url": url,
            "status_code": None,
            "result": result,
            "tool_record": tool_record,
            "approval_required": True,
            "command": command,
            "error": "Runtime HTTP probe requires approval.",
        }

    stdout = ""
    if isinstance(result, dict):
        stdout = str(result.get("stdout", "") or "").strip()

    status_match = re.search(r"(?<!\d)([1-5]\d{2})(?!\d)", stdout)
    status_code = int(status_match.group(1)) if status_match else None

    success = bool(
        isinstance(result, dict)
        and result.get("success") is True
        and status_code is not None
        and 200 <= status_code < 400
    )

    if success:
        error = ""
    elif isinstance(result, dict):
        error = str(
            result.get("stderr")
            or result.get("error")
            or result.get("message")
            or f"HTTP probe did not return a 2xx/3xx status. stdout={stdout!r}"
        )
    else:
        error = "Runtime HTTP probe returned an unexpected result."

    return {
        "success": success,
        "url": url,
        "status_code": status_code,
        "result": result,
        "tool_record": tool_record,
        "approval_required": False,
        "command": command,
        "error": error,
    }


def is_long_running_command(
    command,
    manifest=None,
    user_prompt="",
):
    """
    Identify application/server/game commands that are expected to stay alive.

    A long-running process must not be treated like a finite validation/test
    command whose success requires a normal process exit.
    """

    command_text = str(command or "").strip().lower()
    prompt = str(user_prompt or "").lower()
    manifest = manifest or {}

    files = manifest.get("files", []) or []
    combined_content = "\n".join(
        str(item.get("content", "") or "")
        for item in files
        if isinstance(item, dict)
    ).lower()

    prompt_signals = [
        "launch the game",
        "start the game",
        "run the game",
        "start the server",
        "launch the server",
        "run the server",
        "start the flask server",
        "start the web server",
        "launch the web server",
        "launch the application",
        "start the application",
        "run the application",
        "launch the app",
        "start the app",
        "run the app",
        "serve the website",
    ]

    command_signals = [
        "flask run",
        "uvicorn ",
        "gunicorn ",
        "streamlit run",
        "python -m http.server",
        "http.server",
        "manage.py runserver",
        "npm run dev",
        "npm run start",
        "npm start",
    ]

    framework_signals = [
        "from flask import",
        "flask(",
        "fastapi(",
        "uvicorn.run",
        "pygame.init",
        "while running",
        "while True:",
    ]

    return (
        any(signal in prompt for signal in prompt_signals)
        or any(signal in command_text for signal in command_signals)
        or any(signal in combined_content for signal in framework_signals)
    )


def build_detached_windows_command(
    command,
    project_root,
):
    """
    Convert a long-running command into a Windows detached launch.

    The current terminal tool is synchronous. Starting a child through
    PowerShell Start-Process lets the terminal command return while the actual
    application/server continues running.
    """

    command = str(command or "").strip()
    project_root = str(project_root or ".").strip()

    if not command:
        return ""

    # Static browser launch already returns immediately.
    if command.lower().startswith("cmd /c start "):
        return command

    # Quote values for PowerShell single-quoted literals.
    def ps_quote(value):
        return str(value).replace("'", "''")

    parts = command.split()
    executable = parts[0]
    args = parts[1:]

    # `npm` is commonly a .cmd shim on Windows. Launch it through cmd.exe.
    if executable.lower() in {"npm", "npx"}:
        argument_text = "/c " + command
        return (
            'powershell -NoProfile -Command '
            f'"Start-Process -FilePath \'cmd.exe\' '
            f'-ArgumentList \'{ps_quote(argument_text)}\' '
            f'-WorkingDirectory \'{ps_quote(project_root)}\'"'
        )

    argument_list = " ".join(args)

    if argument_list:
        return (
            'powershell -NoProfile -Command '
            f'"Start-Process -FilePath \'{ps_quote(executable)}\' '
            f'-ArgumentList \'{ps_quote(argument_list)}\' '
            f'-WorkingDirectory \'{ps_quote(project_root)}\'"'
        )

    return (
        'powershell -NoProfile -Command '
        f'"Start-Process -FilePath \'{ps_quote(executable)}\' '
        f'-WorkingDirectory \'{ps_quote(project_root)}\'"'
    )


def request_requires_runtime_verification(
    user_prompt,
):
    """Detect explicit requests for real post-launch HTTP/runtime checks."""

    prompt = str(user_prompt or "").lower()

    runtime_terms = [
        "make real http requests",
        "real http requests",
        "verify the api",
        "verify api",
        "api request results",
        "http status codes",
        "health check",
        "once the server is available",
        "against it and verify",
        "curl request",
        "curl requests",
        "post /",
        "get /",
        "put /",
        "delete /",
        "report the actual localhost url",
        "actual localhost url",
        "localhost url",
        "report localhost",
        "runtime evidence",
        "verify the running application",
        "verify the application is running",
        "verify the server is running",
        "confirm the application is running",
        "confirm the server is running",
    ]

    return any(term in prompt for term in runtime_terms)


def run_runtime_verification_with_tools(
    llm,
    user_prompt,
    project_root,
    initial_tools_used=None,
):
    """
    Let the LLM perform the requested post-launch runtime checks using actual
    controlled tools. This is intentionally used only AFTER deterministic bulk
    generation/validation/launch stages have completed.
    """

    messages = [
        SystemMessage(
            content=(
                "You are completing the runtime-verification stage of a "
                "software-generation workflow. The application/server has "
                "already been launched as a detached background process in "
                f"the approved project directory: {project_root}\n\n"
                "Use the available controlled tools to perform the ORIGINAL "
                "user's requested real runtime checks. Prefer run_command for "
                "an actual finite HTTP request to localhost and read_file only "
                "when needed to determine an endpoint/port. A successful launch "
                "command by itself is NOT runtime verification. Do not modify "
                "files. Do not install dependencies. Do not simulate results. "
                "Report only actual tool evidence. If the service is still "
                "starting, use a finite retrying probe rather than treating the "
                "background process as a failed command. Include the actual URL "
                "and observed HTTP status when verified. Continue until all "
                "explicitly requested runtime checks are completed or a real "
                "failure blocks progress."
            )
        ),
        HumanMessage(
            content=(
                "ORIGINAL USER REQUEST:\n\n"
                f"{user_prompt}\n\n"
                "The background application launch has already returned "
                "successfully. Perform the remaining real runtime verification "
                "steps now."
            )
        ),
    ]

    return invoke_with_tool_engine(
        llm=llm,
        messages=messages,
        tools_enabled=True,
        initial_tools_used=initial_tools_used,
        require_initial_tool=True,
    )



def normalize_manifest_relative_path(
    value,
):
    """Normalize a generated manifest path without touching the filesystem."""

    return str(value or "").replace("\\", "/").lstrip("./")


def component_absolute_cwd(
    project_root,
    relative_dir,
):
    """Resolve a component directory beneath project_root."""

    relative_dir = normalize_manifest_relative_path(relative_dir).strip("/")

    if not relative_dir:
        return str(project_root or ".")

    if re.match(r"^[A-Za-z]:\\", str(project_root or "")):
        return ntpath.join(
            str(project_root),
            *relative_dir.split("/"),
        )

    return str(
        Path(project_root)
        / Path(relative_dir)
    )


def manifest_files_for_component(
    manifest,
    relative_dir,
):
    """Return manifest files that belong to one component directory."""

    relative_dir = normalize_manifest_relative_path(relative_dir).strip("/")
    prefix = f"{relative_dir}/" if relative_dir else ""
    selected = []

    for item in manifest.get("files", []) or []:
        if not isinstance(item, dict):
            continue

        path = normalize_manifest_relative_path(item.get("path", ""))

        if relative_dir:
            if not path.startswith(prefix):
                continue
            component_path = path[len(prefix):]
        else:
            # Root component owns only root-level files. Nested manifests are
            # discovered as separate execution units and must not contaminate it.
            if "/" in path:
                continue
            component_path = path

        selected.append({
            "path": component_path,
            "content": str(item.get("content", "") or ""),
        })

    return selected


def discover_project_components(
    manifest,
):
    """
    Discover independently executable components from generated manifest files.

    A full-stack/monorepo project may contain multiple package managers and
    runtime roots. Each directory containing package.json, requirements.txt,
    pyproject.toml, pom.xml, or Gradle metadata becomes an execution unit with
    its own cwd. This removes the old assumption that project_root is always the
    correct working directory for every command.
    """

    project_root = str(manifest.get("project_root", ".") or ".")
    files = manifest.get("files", []) or []
    component_map = {}

    manifest_names = {
        "package.json": "node",
        "requirements.txt": "python",
        "pyproject.toml": "python",
        "pom.xml": "maven",
        "build.gradle": "gradle",
        "build.gradle.kts": "gradle",
    }

    for item in files:
        if not isinstance(item, dict):
            continue

        path = normalize_manifest_relative_path(item.get("path", ""))
        if not path:
            continue

        name = path.rsplit("/", 1)[-1].lower()
        if name not in manifest_names:
            continue

        relative_dir = path.rsplit("/", 1)[0] if "/" in path else ""
        key = (relative_dir.lower(), manifest_names[name])
        component = component_map.setdefault(
            key,
            {
                "type": manifest_names[name],
                "relative_dir": relative_dir,
                "cwd": component_absolute_cwd(project_root, relative_dir),
                "manifest_names": set(),
            },
        )
        component["manifest_names"].add(name)

    # Python projects sometimes omit requirements/pyproject but still have a
    # clear backend directory with Python entry points. Add such a component
    # only when no Python manifest component already owns that directory.
    python_dirs_with_entrypoints = set()
    for item in files:
        if not isinstance(item, dict):
            continue
        path = normalize_manifest_relative_path(item.get("path", ""))
        name = path.rsplit("/", 1)[-1].lower()
        if name not in {"main.py", "app.py", "run.py", "server.py", "manage.py"}:
            continue
        relative_dir = path.rsplit("/", 1)[0] if "/" in path else ""
        python_dirs_with_entrypoints.add(relative_dir)

    existing_python_dirs = {
        item["relative_dir"].lower()
        for item in component_map.values()
        if item["type"] == "python"
    }

    for relative_dir in python_dirs_with_entrypoints:
        if relative_dir.lower() in existing_python_dirs:
            continue
        key = (relative_dir.lower(), "python")
        component_map[key] = {
            "type": "python",
            "relative_dir": relative_dir,
            "cwd": component_absolute_cwd(project_root, relative_dir),
            "manifest_names": set(),
        }

    components = []
    for component in component_map.values():
        component_manifest = {
            "project_root": component["cwd"],
            "files": manifest_files_for_component(
                manifest,
                component["relative_dir"],
            ),
        }
        component["manifest"] = component_manifest
        component["name"] = (
            component["relative_dir"].replace("/", "\\")
            or "root"
        )
        components.append(component)

    # Backend/service components before frontend components makes full-stack
    # startup deterministic: API first, then UI.
    def sort_key(component):
        relative = component.get("relative_dir", "").lower()
        ctype = component.get("type", "")
        backend_hint = any(token in relative for token in ["backend", "server", "api"])
        frontend_hint = any(token in relative for token in ["frontend", "client", "web", "ui"])
        if backend_hint:
            priority = 0
        elif ctype == "python":
            priority = 1
        elif frontend_hint:
            priority = 3
        else:
            priority = 2
        return (priority, relative, ctype)

    return sorted(components, key=sort_key)


def infer_component_node_scripts(
    component,
):
    """Parse package.json scripts for a discovered Node component."""

    for item in component.get("manifest", {}).get("files", []) or []:
        if normalize_manifest_relative_path(item.get("path", "")).lower() != "package.json":
            continue
        try:
            payload = json.loads(str(item.get("content", "") or ""))
        except Exception:
            return {}
        scripts = payload.get("scripts", {}) or {}
        return scripts if isinstance(scripts, dict) else {}

    return {}


def infer_python_component_launch_command(
    component,
    user_prompt="",
):
    """Infer a Python application command from files inside one component."""

    files = component.get("manifest", {}).get("files", []) or []
    by_path = {
        normalize_manifest_relative_path(item.get("path", "")): str(item.get("content", "") or "")
        for item in files
        if isinstance(item, dict)
    }

    # FastAPI: find the actual module that defines a FastAPI object and launch
    # it with uvicorn. This works for app.py, main.py, app/main.py, etc.
    for path, content in by_path.items():
        if not path.lower().endswith(".py"):
            continue
        if "fastapi(" not in content.lower():
            continue
        app_match = re.search(r"(?m)^\s*([A-Za-z_]\w*)\s*=\s*FastAPI\s*\(", content)
        if not app_match:
            continue
        module = path[:-3].replace("/", ".")
        return f"python -m uvicorn {module}:{app_match.group(1)} --host 127.0.0.1 --port 8000"

    # Flask projects commonly launch their observed app entry point directly.
    for preferred in ["app.py", "main.py", "run.py", "server.py"]:
        content = by_path.get(preferred)
        if content and ("flask(" in content.lower() or "from flask import" in content.lower()):
            return f"python {preferred}"

    if "manage.py" in by_path:
        return "python manage.py runserver 127.0.0.1:8000"

    for preferred in ["main.py", "app.py", "run.py", "server.py"]:
        if preferred in by_path:
            return f"python {preferred}"

    return ""


def infer_component_launch_command(
    component,
    user_prompt="",
):
    """Infer the launch command for one independently executable component."""

    ctype = component.get("type")

    if ctype == "node":
        scripts = infer_component_node_scripts(component)
        for script_name in ["dev", "start", "serve", "preview", "run"]:
            if str(scripts.get(script_name, "") or "").strip():
                return f"npm run {script_name}"
        return ""

    if ctype == "python":
        return infer_python_component_launch_command(component, user_prompt)

    return ""


def infer_component_validation_commands(
    component,
    user_prompt="",
):
    """Return finite validation commands for one component."""

    prompt = str(user_prompt or "").lower()
    commands = []
    wants_validation = any(
        phrase in prompt
        for phrase in [
            "validate", "validation", "build", "non-interactive validation",
            "appropriate non-interactive validation", "appropriate validation",
            "build the react frontend", "perform a build", "run a build",
        ]
    )

    if not wants_validation:
        return commands

    if component.get("type") == "python":
        if any(
            str(item.get("path", "")).lower().endswith(".py")
            for item in component.get("manifest", {}).get("files", []) or []
            if isinstance(item, dict)
        ):
            commands.append("python -m compileall -q .")
        return commands

    if component.get("type") == "node":
        scripts = infer_component_node_scripts(component)
        if str(scripts.get("build", "") or "").strip():
            commands.append("npm run build")
        else:
            for script_name in ["typecheck", "check", "lint"]:
                if str(scripts.get(script_name, "") or "").strip():
                    commands.append(f"npm run {script_name}")
                    break

    return commands


def infer_component_health_url(
    component,
    launch_command,
    user_prompt="",
):
    """Infer the best health URL for a specific running component."""

    base_url = infer_runtime_http_url(
        manifest=component.get("manifest", {}),
        launch_command=launch_command,
    )

    if not base_url:
        return ""

    prompt = str(user_prompt or "")
    ctype = component.get("type", "")
    relative = str(component.get("relative_dir", "") or "").lower()

    # Prefer an explicitly requested health endpoint for backend/API services.
    backend_like = (
        ctype == "python"
        or any(token in relative for token in ["backend", "server", "api"])
    )

    if backend_like:
        health_match = re.search(
            r"(?i)(?:GET\s+)?(?P<path>/[A-Za-z0-9_./{}-]*health[A-Za-z0-9_./{}-]*)",
            prompt,
        )
        if health_match:
            health_path = health_match.group("path").rstrip(".,;:)")
            return base_url.rstrip("/") + health_path

    return base_url


def request_has_extended_runtime_checks(
    user_prompt,
):
    """Detect integration/API checks that go beyond simple reachability."""

    prompt = str(user_prompt or "").lower()
    signals = [
        "perform real api requests",
        "make real http requests",
        "create an issue",
        "list issues",
        "update the issue",
        "delete the issue",
        "verify the deleted",
        "crud",
        "post /",
        "put /",
        "delete /",
    ]
    return any(signal in prompt for signal in signals)


def build_compound_post_generation_stages(
    user_prompt,
    manifest,
):
    """
    Build an evidence-based multi-component execution plan.

    v19 treats each nested package/runtime manifest as its own execution unit.
    Every stage carries an explicit cwd, so monorepos/full-stack projects no
    longer attempt Node/Python commands from the repository root by default.
    """

    prompt = str(user_prompt or "").lower()
    project_root = str(manifest.get("project_root", ".") or ".")
    stages = []
    components = discover_project_components(manifest)

    wants_dependency_install = any(
        phrase in prompt
        for phrase in [
            "install dependencies",
            "install the dependencies",
            "install project's existing npm dependencies",
            "install the project's existing npm dependencies",
            "install npm dependencies",
            "install existing dependencies",
            "dependency installation is required",
            "dependencies need installation",
            "if dependency installation is required",
            "frontend dependencies require installation",
            "backend dependencies require installation",
            "install required frontend dependencies",
            "install required backend dependencies",
        ]
    )

    # -----------------------------------------------------
    # DEPENDENCIES: one install stage per component
    # -----------------------------------------------------
    if wants_dependency_install:
        for component in components:
            ctype = component.get("type")
            cwd = component.get("cwd", project_root)
            manifests = component.get("manifest_names", set())

            if ctype == "node" and "package.json" in manifests:
                stages.append({
                    "kind": "command",
                    "command": "npm install",
                    "cwd": cwd,
                    "component": component.get("name", "node"),
                    "reason": "Install dependencies declared by this component's package.json.",
                })

            elif ctype == "python":
                if "requirements.txt" in manifests:
                    stages.append({
                        "kind": "command",
                        "command": "python -m pip install -r requirements.txt",
                        "cwd": cwd,
                        "component": component.get("name", "python"),
                        "reason": "Install dependencies declared by this component's requirements.txt.",
                    })
                elif "pyproject.toml" in manifests:
                    stages.append({
                        "kind": "command",
                        "command": "python -m pip install .",
                        "cwd": cwd,
                        "component": component.get("name", "python"),
                        "reason": "Install dependencies declared by this component's pyproject.toml.",
                    })

    wants_playwright_browsers = (
        "playwright" in prompt
        and "browser" in prompt
        and "install" in prompt
    )

    if wants_playwright_browsers:
        playwright_component = next(
            (
                component
                for component in components
                if component.get("type") == "node"
                and "playwright" in "\n".join(
                    str(item.get("content", "") or "").lower()
                    for item in component.get("manifest", {}).get("files", []) or []
                    if isinstance(item, dict)
                )
            ),
            None,
        )
        stages.append({
            "kind": "command",
            "command": "npx playwright install",
            "cwd": (playwright_component or {}).get("cwd", project_root),
            "component": (playwright_component or {}).get("name", "root"),
            "reason": "Install the Playwright browsers explicitly requested by the user.",
        })

    # -----------------------------------------------------
    # FINITE VALIDATION/BUILD PER COMPONENT
    # -----------------------------------------------------
    for component in components:
        for validation_command in infer_component_validation_commands(
            component,
            user_prompt,
        ):
            stages.append({
                "kind": "validation",
                "command": validation_command,
                "cwd": component.get("cwd", project_root),
                "component": component.get("name", "root"),
                "reason": "Perform finite validation/build in the component that owns its manifest.",
            })

    wants_execution = any(
        phrase in prompt
        for phrase in [
            "run the complete test suite", "run the full test suite",
            "run the test suite", "run tests", "execute tests", "then run",
            "execute the framework", "execute the project", "launch the game",
            "start the game", "run the game", "launch the app", "start the app",
            "run the app", "launch the application", "start the application",
            "run the application", "start the server", "launch the server",
            "run the server", "start the flask server", "start the fastapi backend",
            "start the backend", "start the frontend", "start the react",
            "start the web server", "launch the web server", "launch the website",
            "open the website", "serve the website", "start the website",
            "run the website", "launch it", "start it", "run it", "open it",
            "serve it", "launch if possible", "start if possible", "run if possible",
        ]
    )

    # -----------------------------------------------------
    # LAUNCH EACH RUNNABLE COMPONENT, VERIFY EACH HTTP SERVICE
    # -----------------------------------------------------
    launched_components = 0

    if wants_execution:
        for component in components:
            launch_command = infer_component_launch_command(
                component,
                user_prompt,
            )
            if not launch_command:
                continue

            launched_components += 1
            cwd = component.get("cwd", project_root)
            component_name = component.get("name", "root")
            long_running = is_long_running_command(
                command=launch_command,
                manifest=component.get("manifest", {}),
                user_prompt=user_prompt,
            )

            if long_running:
                stages.append({
                    "kind": "background_process",
                    "command": launch_command,
                    "cwd": cwd,
                    "component": component_name,
                    "reason": "Launch this component as an independent long-running process.",
                })

                runtime_url = infer_component_health_url(
                    component,
                    launch_command,
                    user_prompt,
                )

                if runtime_url:
                    stages.append({
                        "kind": "runtime_verification",
                        "command": "",
                        "cwd": cwd,
                        "component": component_name,
                        "url": runtime_url,
                        "launch_command": launch_command,
                        "reason": "Verify this detached HTTP component is reachable before continuing.",
                    })
            else:
                stages.append({
                    "kind": "execution",
                    "command": launch_command,
                    "cwd": cwd,
                    "component": component_name,
                    "reason": "Execute this finite generated component.",
                })

        if launched_components == 0:
            # Backward-compatible fallback for single-root projects that do not
            # expose a standard component manifest.
            run_command = infer_generated_project_run_command(
                manifest=manifest,
                user_prompt=user_prompt,
            )
            if run_command:
                if is_long_running_command(run_command, manifest, user_prompt):
                    stages.append({
                        "kind": "background_process",
                        "command": run_command,
                        "cwd": project_root,
                        "component": "root",
                        "reason": "Launch the root project as a long-running process.",
                    })
                    runtime_url = infer_runtime_http_url(manifest, run_command)
                    if runtime_url:
                        stages.append({
                            "kind": "runtime_verification",
                            "command": "",
                            "cwd": project_root,
                            "component": "root",
                            "url": runtime_url,
                            "launch_command": run_command,
                            "reason": "Verify the root HTTP application is reachable.",
                        })
                else:
                    stages.append({
                        "kind": "execution",
                        "command": run_command,
                        "cwd": project_root,
                        "component": "root",
                        "reason": "Execute the generated root project.",
                    })
            else:
                stages.append({
                    "kind": "unsupported",
                    "command": "",
                    "cwd": project_root,
                    "reason": "Execution was requested, but no safe runnable component could be inferred.",
                })

    # After all independently launched components are healthy, perform any
    # explicitly requested cross-component/API workflow (CRUD, etc.) using real
    # tools. This stage does not replace the deterministic per-service probes.
    if request_has_extended_runtime_checks(user_prompt):
        if any(stage.get("kind") == "background_process" for stage in stages):
            stages.append({
                "kind": "runtime_verification_tools",
                "command": "",
                "cwd": project_root,
                "component": "integration",
                "reason": "Perform the user's requested real cross-component/API runtime checks.",
            })
        else:
            stages.append({
                "kind": "unsupported",
                "command": "",
                "cwd": project_root,
                "reason": "Extended runtime checks were requested, but no background services were launched.",
            })

    return stages

def format_compound_command_failure(command, command_result):
    """Return a deterministic failure message without spending another LLM call."""

    result = command_result if isinstance(command_result, dict) else {}
    error = (
        result.get("error")
        or result.get("stderr")
        or result.get("message")
        or "The command did not report success."
    )
    exit_code = result.get("returncode", result.get("exit_code"))
    timed_out = bool(result.get("timed_out") or result.get("timeout"))

    details = [f"Command failed: {command}"]
    if exit_code is not None:
        details.append(f"Exit code: {exit_code}")
    if timed_out:
        details.append("The finite command timed out.")
    if error:
        details.append(f"Error: {error}")

    return "\n".join(details)


def _successful_runtime_urls_from_tools(
    tools_used,
):
    """Collect evidence-backed runtime URLs from successful HTTP probes."""

    urls = []
    for item in tools_used or []:
        if not isinstance(item, dict):
            continue
        if item.get("tool_engine") != "python_runtime_verifier":
            continue
        result = item.get("result")
        arguments = item.get("arguments", {}) or {}
        if not isinstance(result, dict) or result.get("success") is not True:
            continue
        stdout = str(result.get("stdout", "") or "").strip()
        match = re.search(r"(?<!\d)([1-5]\d{2})(?!\d)", stdout)
        if not match:
            continue
        status = int(match.group(1))
        if not 200 <= status < 400:
            continue
        url = str(arguments.get("runtime_url", "") or "").strip()
        if url and (url, status) not in urls:
            urls.append((url, status))
    return urls


def continue_compound_workflow(
    llm,
    user_prompt,
    project_root,
    stages,
    stage_index=0,
    tools_used=None,
    approved_tool_result=None,
):
    """
    Continue a compound workflow across approvals using stage-specific cwd.

    v19 treats each stage as an independently located execution unit. A
    successful runtime probe advances to the next stage instead of prematurely
    ending the whole workflow, which is required for multi-service projects.
    """

    accumulated_tools = list(tools_used or [])
    current_index = int(stage_index or 0)

    if approved_tool_result is not None:
        if current_index <= 0:
            raise ValueError("Compound workflow resume state is invalid.")

        previous_stage = stages[current_index - 1]
        previous_cwd = str(previous_stage.get("cwd", project_root) or project_root)
        previous_command = str(previous_stage.get("executed_command") or previous_stage.get("command", "") or "")

        accumulated_tools.append({
            "tool_name": "run_command",
            "arguments": {
                "command": previous_command,
                "cwd": previous_cwd,
                "approved": True,
                "stage_kind": previous_stage.get("kind", "command"),
                "component": previous_stage.get("component", "root"),
            },
            "result": approved_tool_result,
            "tool_engine": "python_compound_orchestrator",
        })

        if (
            not isinstance(approved_tool_result, dict)
            or approved_tool_result.get("success") is not True
        ):
            return {
                "response": format_compound_command_failure(
                    previous_command,
                    approved_tool_result,
                ),
                "tools_used": accumulated_tools,
                "pending_approval": None,
                "summary_response": None,
                "completed": False,
            }

    while current_index < len(stages):
        stage = stages[current_index]
        kind = str(stage.get("kind", "command") or "command")
        stage_cwd = str(stage.get("cwd", project_root) or project_root)
        component_name = str(stage.get("component", "root") or "root")

        if kind == "unsupported":
            return {
                "response": (
                    "The project generation/verification stages completed, but "
                    "the requested workflow is not fully complete:\n\n"
                    f"{stage.get('reason', 'A required stage could not be planned safely.')}"
                ),
                "tools_used": accumulated_tools,
                "pending_approval": None,
                "summary_response": None,
                "completed": False,
            }

        if kind == "runtime_verification":
            runtime_url = str(stage.get("url", "") or "").strip()

            if runtime_url:
                probe = verify_runtime_http_once(
                    project_root=stage_cwd,
                    url=runtime_url,
                )

                if probe.get("tool_record"):
                    record = dict(probe.get("tool_record"))
                    record.setdefault("arguments", {})["component"] = component_name
                    accumulated_tools.append(record)

                if probe.get("approval_required"):
                    return {
                        "response": (
                            "The runtime HTTP verification command needs your "
                            f"approval: {probe.get('command', '')}"
                        ),
                        "tools_used": accumulated_tools,
                        "pending_approval": {
                            "type": "command",
                            "command": probe.get("command", ""),
                            "cwd": stage_cwd,
                            "resume_state": {
                                "mode": "compound_runtime_probe",
                                "user_prompt": user_prompt,
                                "project_root": project_root,
                                "stages": stages,
                                "stage_index": current_index + 1,
                                "tools_used": accumulated_tools,
                                "runtime_url": runtime_url,
                                "command": probe.get("command", ""),
                                "cwd": stage_cwd,
                                "component": component_name,
                            },
                        },
                        "summary_response": None,
                        "completed": False,
                    }

                if not probe.get("success"):
                    return {
                        "response": (
                            f"Runtime verification failed for component `{component_name}`.\n\n"
                            f"Expected URL: {runtime_url}\n"
                            f"Working directory: {stage_cwd}\n"
                            f"Verification error: {probe.get('error', 'Unknown error')}"
                        ),
                        "tools_used": accumulated_tools,
                        "pending_approval": None,
                        "summary_response": None,
                        "completed": False,
                    }

                # Important v19 behavior: one healthy service is not the end of
                # a multi-service workflow. Advance to the next stage.
                current_index += 1
                continue

            # No deterministic URL: require real tool evidence from the LLM tool
            # engine, but continue afterward rather than declaring global success.
            baseline_tool_count = len(accumulated_tools)
            runtime_result = run_runtime_verification_with_tools(
                llm=llm,
                user_prompt=user_prompt,
                project_root=stage_cwd,
                initial_tools_used=accumulated_tools,
            )

            runtime_tools = runtime_result.get("tools_used", accumulated_tools)
            pending = runtime_result.get("pending_approval")

            if pending:
                return {
                    "response": extract_response_text(runtime_result.get("response")),
                    "tools_used": runtime_tools,
                    "pending_approval": pending,
                    "summary_response": runtime_result.get("response"),
                    "completed": False,
                }

            new_runtime_tools = runtime_tools[baseline_tool_count:]
            successful_runtime_command = any(
                isinstance(item, dict)
                and item.get("tool_name") == "run_command"
                and isinstance(item.get("result"), dict)
                and item.get("result", {}).get("success") is True
                for item in new_runtime_tools
            )

            if not successful_runtime_command:
                response_obj = runtime_result.get("response")
                return {
                    "response": (
                        extract_response_text(response_obj)
                        + "\n\nRuntime verification did not produce a successful real command result."
                    ).strip(),
                    "tools_used": runtime_tools,
                    "pending_approval": None,
                    "summary_response": response_obj,
                    "completed": False,
                }

            accumulated_tools = list(runtime_tools)
            current_index += 1
            continue

        if kind == "runtime_verification_tools":
            baseline_tool_count = len(accumulated_tools)
            runtime_result = run_runtime_verification_with_tools(
                llm=llm,
                user_prompt=user_prompt,
                project_root=stage_cwd,
                initial_tools_used=accumulated_tools,
            )
            runtime_tools = runtime_result.get("tools_used", accumulated_tools)
            pending = runtime_result.get("pending_approval")

            if pending:
                return {
                    "response": extract_response_text(runtime_result.get("response")),
                    "tools_used": runtime_tools,
                    "pending_approval": pending,
                    "summary_response": runtime_result.get("response"),
                    "completed": False,
                }

            new_runtime_tools = runtime_tools[baseline_tool_count:]
            successful_runtime_command = any(
                isinstance(item, dict)
                and item.get("tool_name") == "run_command"
                and isinstance(item.get("result"), dict)
                and item.get("result", {}).get("success") is True
                for item in new_runtime_tools
            )

            response_obj = runtime_result.get("response")
            if not successful_runtime_command:
                return {
                    "response": (
                        extract_response_text(response_obj)
                        + "\n\nThe requested integration/runtime verification did not produce successful real command evidence."
                    ).strip(),
                    "tools_used": runtime_tools,
                    "pending_approval": None,
                    "summary_response": response_obj,
                    "completed": False,
                }

            accumulated_tools = list(runtime_tools)
            current_index += 1
            continue

        original_command = str(stage.get("command", "") or "").strip()

        if kind == "background_process":
            command = build_detached_windows_command(
                command=original_command,
                project_root=stage_cwd,
            )
        else:
            command = validate_direct_execution_command(original_command)

        if not command:
            return {
                "response": (
                    "A required post-generation stage could not determine a "
                    "safe command, so the workflow stopped without claiming success."
                ),
                "tools_used": accumulated_tools,
                "pending_approval": None,
                "summary_response": None,
                "completed": False,
            }

        command = validate_direct_execution_command(command)
        stage["executed_command"] = command

        arguments = {
            "command": command,
            "cwd": stage_cwd,
            "timeout": 120,
            "approved": False,
        }

        result = execute_tool("run_command", arguments)

        accumulated_tools.append({
            "tool_name": "run_command",
            "arguments": {
                "command": command,
                "cwd": stage_cwd,
                "timeout": 120,
                "original_command": original_command,
                "stage_kind": kind,
                "component": component_name,
            },
            "result": result,
            "tool_engine": "python_compound_orchestrator",
        })

        if isinstance(result, dict) and result.get("approval_required") is True:
            return {
                "response": (
                    f"The next required command needs your approval: {command}\n\n"
                    f"Component: {component_name}\nWorking directory: {stage_cwd}"
                ),
                "tools_used": accumulated_tools,
                "pending_approval": {
                    "type": "command",
                    "command": command,
                    "cwd": stage_cwd,
                    "resume_state": {
                        "mode": "compound_generation",
                        "user_prompt": user_prompt,
                        "project_root": project_root,
                        "stages": stages,
                        "stage_index": current_index + 1,
                        "tools_used": accumulated_tools,
                    },
                },
                "completed": False,
            }

        if not isinstance(result, dict) or result.get("success") is not True:
            return {
                "response": (
                    f"Component: {component_name}\nWorking directory: {stage_cwd}\n"
                    + format_compound_command_failure(command, result)
                ),
                "tools_used": accumulated_tools,
                "pending_approval": None,
                "summary_response": None,
                "completed": False,
            }

        if kind == "execution":
            summary = summarize_execution_once(
                llm=llm,
                user_prompt=user_prompt,
                execution_plan={
                    "command": command,
                    "cwd": stage_cwd,
                    "reason": stage.get("reason", ""),
                },
                command_result=result,
            )
            response_text = extract_response_text(summary)
            current_index += 1
            if current_index >= len(stages):
                return {
                    "response": response_text,
                    "tools_used": accumulated_tools,
                    "pending_approval": None,
                    "summary_response": summary,
                    "completed": True,
                }
            continue

        current_index += 1

    verified_urls = _successful_runtime_urls_from_tools(accumulated_tools)
    if verified_urls:
        url_lines = "\n".join(
            f"- {url} (HTTP {status})"
            for url, status in verified_urls
        )
        response = (
            "All requested post-generation stages completed successfully.\n\n"
            "Verified runtime endpoints:\n"
            f"{url_lines}"
        )
    else:
        response = "All requested post-generation stages completed successfully."

    return {
        "response": response,
        "tools_used": accumulated_tools,
        "pending_approval": None,
        "summary_response": None,
        "completed": True,
    }

def generate_project_completion_manifest(
    llm,
    current_prompt,
    original_request,
    project_path,
    inspection_data,
    skill_context="",
    document_context="",
):
    """Generate all remaining files for a partially created project in one call."""

    file_sections = []

    for item in inspection_data.get("files", []):
        file_sections.append(
            f"\n===== EXISTING FILE: {item.get('path', '')} =====\n"
            f"{item.get('content', '')}\n"
            "===== END EXISTING FILE =====\n"
        )

    completion_prompt = f"""
You are completing an existing partially generated software project.

ORIGINAL GENERATION REQUEST:

{original_request}

CURRENT USER REQUEST:

{current_prompt}

TARGET PROJECT ROOT:

{project_path}

EXISTING PROJECT TREE:

{inspection_data.get('tree', '')}

EXISTING FILE CONTENTS:

{''.join(file_sections)}

SKILL INSTRUCTIONS:

{skill_context or 'None'}

DOCUMENT CONTEXT:

{document_context or 'None'}

EXECUTION CONTRACT:

Generate ALL remaining missing files required to satisfy the original request
in ONE response. Do not call tools. Do not install anything. Do not run tests.
Do not ask whether to continue. Do not emit files that are already present and
correct. Do not emit JSON or Markdown fences.

Use exactly:

PROJECT_ROOT: {project_path}
<<<FILE:relative/path/to/file>>>
complete file content
<<<END_FILE>>>

Every FILE block must be complete and must end with <<<END_FILE>>>.
"""

    response = llm.invoke(
        completion_prompt
    )

    manifest = parse_project_bundle(
        extract_response_text(response).strip()
    )

    manifest["project_root"] = project_path

    return manifest, response


# =========================================================
# ONE-SHOT PROJECT MANIFEST GENERATION
# =========================================================

def parse_project_bundle(
    text,
):
    """
    Parse the compact one-shot project bundle returned by the model.

    Format:
        PROJECT_ROOT: folder-name
        <<<FILE:path/to/file>>>
        complete file content
        <<<END_FILE>>>

    This avoids JSON escaping overhead and JSON corruption when source
    files contain quotes, backslashes, braces, or multiline content.
    """

    text = str(
        text
        or ""
    ).replace(
        "\r\n",
        "\n",
    )

    root_match = re.search(
        r"(?m)^PROJECT_ROOT:\s*(.+?)\s*$",
        text,
    )

    if not root_match:
        raise ValueError(
            "The model response did not contain PROJECT_ROOT."
        )

    project_root = clean_user_path(
        root_match.group(1)
    )

    if not project_root:
        raise ValueError(
            "The model returned an empty PROJECT_ROOT."
        )

    file_pattern = re.compile(
        r"(?ms)^<<<FILE:(.+?)>>>\s*\n(.*?)^<<<END_FILE>>>\s*$"
    )

    files = []

    for match in file_pattern.finditer(
        text
    ):
        relative_path = clean_user_path(
            match.group(1)
        )

        content = match.group(2)

        # Remove only the separator newline immediately before END_FILE.
        # Preserve the generated file's other whitespace exactly.
        if content.endswith("\n"):
            content = content[:-1]

        if not relative_path:
            continue

        files.append(
            {
                "path": relative_path,
                "content": content,
            }
        )

    if not files:
        raise ValueError(
            "The model response did not contain any complete FILE blocks."
        )

    # Detect an output that was cut off in the middle of a file. This gives
    # a clear provider/output-limit error instead of a misleading JSON error.
    file_starts = len(
        re.findall(
            r"(?m)^<<<FILE:",
            text,
        )
    )

    file_ends = len(
        re.findall(
            r"(?m)^<<<END_FILE>>>\s*$",
            text,
        )
    )

    if file_starts != file_ends:
        raise ValueError(
            "The model output was truncated before the final file completed. "
            f"Received {file_starts} file starts but only {file_ends} complete "
            "file endings. Reduce the requested boilerplate size or use a "
            "model/provider with a larger completion allowance."
        )

    return {
        "project_root": project_root,
        "files": files,
    }


def generate_project_manifest(
    llm,
    user_prompt,
    skill_context="",
    document_context="",
):
    """
    Ask the selected LLM once for the complete multi-file project.

    No native tools are bound here and no iterative tool loop is used.
    Instead of JSON, the model returns a compact delimiter-based bundle.
    Python parses the bundle and writes all files deterministically.
    """

    requested_project_root = extract_generation_target(
        user_prompt
    )

    root_instruction = (
        f"The user explicitly requested this project root: {requested_project_root}. "
        "Use it exactly as PROJECT_ROOT."
        if requested_project_root
        else "Choose a concise project root that matches the user's request."
    )

    generation_prompt = f"""
You are generating a complete multi-file software project.

USER REQUEST:

{user_prompt}

DOMAIN / SKILL INSTRUCTIONS:

{skill_context or "No specialized skill instructions were selected."}

SUPPLIED DOCUMENT CONTEXT:

{document_context or "No additional document context was supplied."}

EXECUTION CONTRACT:

{root_instruction}

Generate the COMPLETE requested project creation stage in ONE response.
If the user also asks to inspect, install, execute, or analyze afterward, do NOT
perform those later stages inside the generated bundle. Generate every required
project file first; Python orchestration will handle later stages after writing
and verifying the project.
Do not call tools.
Do not inspect the filesystem.
Do not generate files incrementally.
Do not ask for another model call.
Do not output JSON.
Do not use Markdown code fences around the bundle.
Do not add explanatory prose before or after the bundle.

Use EXACTLY this compact format:

PROJECT_ROOT: project-folder-name
<<<FILE:relative/path/to/file>>>
complete file content
<<<END_FILE>>>
<<<FILE:another/file>>>
complete file content
<<<END_FILE>>>

RULES:

1. Include all files needed for a small but runnable boilerplate that satisfies
   the user's request.
2. Prefer concise, production-sensible starter code over verbose examples.
3. Every emitted file must contain complete usable content.
4. Do not use placeholders such as "...", "existing code", or
   "add implementation here".
5. Paths must be relative to PROJECT_ROOT.
6. Do not repeat large documentation or explanatory comments inside files.
7. Avoid unnecessary sample files. Generate the minimum complete structure
   required to demonstrate the requested architecture and run it.
8. Preserve the user's requested technology, language, architecture,
   conventions, and constraints.
9. Follow selected skill instructions when supplied.
10. When supplied documents contain relevant facts or constraints, ground the
    generated project in them and do not invent contradictory information.
11. Every <<<FILE:...>>> block MUST end with <<<END_FILE>>>.
12. Finish all file blocks before ending the response.
"""

    response = llm.invoke(
        generation_prompt
    )

    response_text = (
        extract_response_text(
            response
        )
        .strip()
    )

    manifest = parse_project_bundle(
        response_text
    )

    if requested_project_root:
        manifest["project_root"] = requested_project_root

    return (
        manifest,
        response,
    )


# =========================================================
# DETERMINISTIC PYTHON BULK WRITER
# =========================================================

def write_project_manifest(
    manifest,
):
    """
    Write the complete generated manifest using the existing controlled
    Python filesystem tools. No additional LLM calls occur per file.
    """

    if not isinstance(
        manifest,
        dict,
    ):
        raise ValueError(
            "Project manifest must be a dictionary."
        )

    project_root = str(
        manifest.get(
            "project_root",
            "",
        )
    ).strip()

    if not project_root:
        raise ValueError(
            "Project manifest does not contain project_root."
        )

    files = manifest.get(
        "files",
        []
    )

    if not isinstance(
        files,
        list,
    ):
        raise ValueError(
            "Project manifest files must be a list."
        )

    root_result = execute_tool(
        "create_directory",
        {
            "path": project_root,
        },
    )

    tools_used = [
        {
            "tool_name": "create_directory",
            "arguments": {
                "path": project_root,
            },
            "result": root_result,
            "tool_engine": "python_bulk_writer",
        }
    ]

    if (
        not isinstance(
            root_result,
            dict,
        )
        or not root_result.get(
            "success"
        )
    ):
        raise ValueError(
            "Could not create the generated project root: "
            f"{serialize_tool_result(root_result)}"
        )

    written_files = []
    failed_files = []

    for file_item in files:

        if not isinstance(
            file_item,
            dict,
        ):
            failed_files.append(
                {
                    "path": "",
                    "error": "Manifest file entry was not an object.",
                }
            )
            continue

        relative_path = str(
            file_item.get(
                "path",
                "",
            )
        ).strip()

        if not relative_path:
            failed_files.append(
                {
                    "path": "",
                    "error": "Manifest file entry had an empty path.",
                }
            )
            continue

        relative_path_obj = Path(
            relative_path
        )

        # Manifest file paths must stay beneath project_root.
        # The filesystem safety layer still remains authoritative.
        if (
            relative_path_obj.is_absolute()
            or ".." in relative_path_obj.parts
        ):
            failed_files.append(
                {
                    "path": relative_path,
                    "error": (
                        "Rejected unsafe manifest path. File paths must "
                        "be relative and remain inside project_root."
                    ),
                }
            )
            continue

        content = file_item.get(
            "content",
            "",
        )

        if content is None:
            content = ""

        full_path = str(
            Path(
                project_root
            )
            / relative_path_obj
        )

        parent_directory = str(
            Path(
                full_path
            ).parent
        )

        directory_result = execute_tool(
            "create_directory",
            {
                "path": parent_directory,
            },
        )

        tools_used.append(
            {
                "tool_name": "create_directory",
                "arguments": {
                    "path": parent_directory,
                },
                "result": directory_result,
                "tool_engine": "python_bulk_writer",
            }
        )

        if (
            not isinstance(
                directory_result,
                dict,
            )
            or not directory_result.get(
                "success"
            )
        ):
            failed_files.append(
                {
                    "path": full_path,
                    "error": serialize_tool_result(
                        directory_result
                    ),
                }
            )
            continue

        write_arguments = {
            "path": full_path,
            "content": str(
                content
            ),
            "overwrite": True,
        }

        write_result = execute_tool(
            "write_file",
            write_arguments,
        )

        tools_used.append(
            {
                "tool_name": "write_file",
                "arguments": {
                    "path": full_path,
                    "overwrite": True,
                },
                "result": write_result,
                "tool_engine": "python_bulk_writer",
            }
        )

        if (
            isinstance(
                write_result,
                dict,
            )
            and write_result.get(
                "success"
            )
        ):
            written_files.append(
                full_path
            )

        else:
            failed_files.append(
                {
                    "path": full_path,
                    "error": serialize_tool_result(
                        write_result
                    ),
                }
            )

    return {
        "project_root": project_root,
        "written_files": written_files,
        "failed_files": failed_files,
        "tools_used": tools_used,
    }


# =========================================================
# TOOL DESCRIPTIONS
# =========================================================

TOOL_DESCRIPTIONS = {
    "repository_tree": (
        "Inspect a real project or approved workspace tree. "
        "Use a relative path for the accelerator workspace or an "
        "absolute path only when that external workspace was explicitly "
        "approved by the user. "
        'Arguments: {"max_depth": 3, "path": "."}'
    ),
    "list_directory": (
        "List files and directories inside the accelerator workspace "
        "or an explicitly approved external workspace. "
        'Arguments: {"path": "."}'
    ),
    "create_directory": (
        "Create a directory inside the accelerator workspace or an "
        "explicitly approved external workspace. "
        "Use this for project/framework folders. "
        'Arguments: {"path": "D:\\Automation\\MIGA-Playwright\\tests"}'
    ),
    "read_file": (
        "Read a text file inside the accelerator workspace or an "
        "explicitly approved external workspace. "
        'Arguments: {"path": "relative/path.py"}'
    ),
    "write_file": (
        "Create a new text file, or overwrite an existing text file only "
        "when overwrite=true is explicitly intended. "
        "The target must be inside an approved workspace. "
        'Arguments: {"path": "D:\\Automation\\MIGA-Playwright\\package.json", '
        '"content": "{...}", "overwrite": false}'
    ),
    "replace_in_file": (
        "Perform a targeted exact-text replacement in an existing text file. "
        "Prefer this over overwriting a whole file for small code changes. "
        "If the target text appears multiple times, use a more specific "
        "target unless replace_all=true is explicitly appropriate. "
        'Arguments: {"path": "relative/path.py", "old_text": "old", '
        '"new_text": "new", "replace_all": false}'
    ),
    "search_files": (
        "Search file contents inside the accelerator workspace or an "
        "explicitly approved external workspace. "
        'Arguments: {"query": "text", "path": "."}'
    ),
    "mcp_list_servers": (
        "List enabled external MCP servers from config/mcp.json."
    ),
    "mcp_list_tools": (
        "Connect to an enabled MCP server and list its live tool names, descriptions, "
        "and input schemas. Arguments: {\"server_name\": \"groww\"}"
    ),
    "mcp_call_tool": (
        "Call one live MCP tool after discovering its exact schema. Server-level safety "
        "rules in mcp.json are enforced by Python before execution. "
        "Arguments: {\"server_name\": \"groww\", \"tool_name\": \"...\", \"arguments\": {}}"
    ),
    "run_command": (
        "Run a command through the controlled terminal tool. "
        "Use cwd to run commands inside a specific approved workspace. "
        "Safe commands may run directly. Commands such as npm install, "
        "pip install, git commit, git switch, or other environment-changing "
        "commands require explicit user approval and should not be retried "
        "with approved=true unless the application has actually captured "
        "that approval. "
        'Arguments: {"command": "npx playwright test", '
        '"cwd": "D:\\Automation\\MIGA-Playwright"}'
    ),
}


# =========================================================
# DETECT TOOL-RELEVANT REQUEST
# =========================================================

def should_enable_tools(
    user_prompt,
):

    prompt = str(
        user_prompt
    ).lower()

    tool_terms = [
        "repository",
        "repo",
        "codebase",
        "project files",
        "project structure",
        "folder structure",
        "directory",
        "filesystem",
        "file system",
        "read file",
        "read the file",
        "inspect file",
        "inspect the file",
        "inspect code",
        "inspect my code",
        "inspect project",
        "inspect repository",
        "search files",
        "search the code",
        "terminal",
        "command",
        "run python",
        "run pytest",
        "run tests",
        "execute tests",
        "git status",
        "git diff",
        "git branch",
        "current branch",
        "python version",
        "node version",
        "npm version",
        "playwright test",
        "self-improving",
        "self improving",
        "build this codebase",
        "modify this codebase",
        "work on this codebase",
        "create framework",
        "create a framework",
        "build framework",
        "build a framework",
        "create project",
        "create a project",
        "build project",
        "build a project",
        "create website",
        "build website",
        "generate website",
        "create webpage",
        "build webpage",
        "create app",
        "build app",
        "create application",
        "build application",
        "create api",
        "build api",
        "create game",
        "build game",
        "create folder",
        "create directory",
        "write file",
        "create file",
        "edit file",
        "modify file",
        "replace in file",
        "playwright framework",
        "automation framework",
        "external workspace",
        "workspace",
        "npm install",
        "pip install",
        "playwright install",
    ]

    configured_mcp_aliases = get_enabled_mcp_aliases()

    return (
        any(term in prompt for term in tool_terms)
        or "mcp" in prompt
        or any(alias in prompt for alias in configured_mcp_aliases)
    )


# =========================================================
# BUILD TOOL INSTRUCTIONS
# =========================================================

def build_tool_instructions():

    available_tools = list_tools()

    lines = []

    for tool_name in available_tools:

        description = TOOL_DESCRIPTIONS.get(
            tool_name,
            "Controlled project tool.",
        )

        lines.append(
            f"- {tool_name}: {description}"
        )

    return "\n".join(
        lines
    )


# =========================================================
# CLEAN POSSIBLE JSON RESPONSE
# =========================================================

def clean_possible_json(
    text,
):

    return (
        str(text)
        .replace("```json", "")
        .replace("```JSON", "")
        .replace("```", "")
        .strip()
    )


# =========================================================
# PARSE TOOL REQUEST
# =========================================================

def parse_tool_request(
    response_text,
):

    cleaned = clean_possible_json(
        response_text
    )

    try:

        payload = json.loads(
            cleaned
        )

    except Exception:

        return None

    if not isinstance(
        payload,
        dict,
    ):

        return None

    if payload.get(
        "action"
    ) != "tool":

        return None

    tool_name = payload.get(
        "tool_name"
    )

    arguments = payload.get(
        "arguments",
        {},
    )

    if not isinstance(
        tool_name,
        str,
    ):

        return None

    if not isinstance(
        arguments,
        dict,
    ):

        return None

    return {
        "tool_name": tool_name,
        "arguments": arguments,
    }


# =========================================================
# SERIALIZE TOOL RESULT
# =========================================================

def serialize_tool_result(
    result,
):

    try:

        return json.dumps(
            result,
            indent=2,
            ensure_ascii=False,
            default=str,
        )

    except Exception:

        return str(
            result
        )


# =========================================================
# SERIALIZE LANGCHAIN MESSAGES FOR RESUME
# =========================================================

def serialize_messages(
    messages,
):

    serialized = []

    for message in messages:

        if isinstance(
            message,
            SystemMessage,
        ):

            role = "system"

        elif isinstance(
            message,
            HumanMessage,
        ):

            role = "user"

        elif isinstance(
            message,
            AIMessage,
        ):

            role = "assistant"

        else:

            continue

        serialized.append(
            {
                "role": role,
                "content": str(
                    message.content
                ),
            }
        )

    return serialized


# =========================================================
# RESTORE LANGCHAIN MESSAGES FOR RESUME
# =========================================================

def restore_messages(
    serialized_messages,
):

    messages = []

    for item in (
        serialized_messages
        or []
    ):

        role = item.get(
            "role"
        )

        content = item.get(
            "content",
            "",
        )

        if role == "system":

            messages.append(
                SystemMessage(
                    content=content
                )
            )

        elif role == "user":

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



# =========================================================
# INVOKE WITH NATIVE LANGCHAIN TOOL CALLING
# =========================================================

def invoke_with_native_tools(
    llm,
    messages,
    initial_tools_used=None,
    require_initial_tool=False,
):

    tools_used = list(
        initial_tools_used
        or []
    )

    native_tools = (
        build_native_tools()
    )

    native_tool_map = (
        build_native_tool_map(
            native_tools
        )
    )

    # Do not force tool_choice="auto" here. Some OpenAI-compatible
    # providers/free models translate that inconsistently and can return
    # "Tool choice is none, but model called a tool". Binding the schemas
    # without an explicit choice lets the provider use its native default.
    # Bind native tools without forcing provider-level tool_choice.
    # Several OpenAI-compatible providers/models implement "required"
    # inconsistently and can return 400 tool-use errors.
    bound_llm_auto = llm.bind_tools(
        native_tools,
    )

    bound_llm_required = None

    tool_retry_attempted = False
    successful_native_tool_call_seen = False

    for _ in range(
        MAX_TOOL_ITERATIONS
    ):

        response = bound_llm_auto.invoke(
            messages
        )

        tool_calls = getattr(
            response,
            "tool_calls",
            [],
        ) or []

        # -------------------------------------------------
        # NO NATIVE TOOL CALL
        # -------------------------------------------------

        if not tool_calls:

            # When the execution router has classified the request as a real
            # tool-loop action, a prose-only first response is not acceptable.
            # Fail closed instead of allowing the model to hallucinate that it
            # cannot access the local machine.
            if not tool_retry_attempted:

                tool_retry_attempted = True

                messages.append(
                    response
                )

                messages.append(
                    HumanMessage(
                        content=(
                            "The ORIGINAL user request requires interaction "
                            "with the actual filesystem, repository, approved "
                            "workspace, terminal, connected account, or MCP service. "
                            "Use one of the native tools "
                            "available to you instead of giving manual commands "
                            "or saying you cannot access the local machine. "
                            "If no available tool can perform the request, only "
                            "then explain the limitation."
                        )
                    )
                )

                continue

            if (
                require_initial_tool
                and not successful_native_tool_call_seen
            ):
                raise RuntimeError(
                    "The model did not issue a native tool call after "
                    "an explicit tool-use retry."
                )

            return {
                "response": response,
                "tools_used": tools_used,
                "pending_approval": None,
                "tool_engine": "native",
            }

        successful_native_tool_call_seen = True

        # Preserve the assistant response that carries
        # the model's structured native tool calls.
        messages.append(
            response
        )

        # -------------------------------------------------
        # EXECUTE EACH NATIVE TOOL CALL
        # -------------------------------------------------

        for call in tool_calls:

            tool_name = call.get(
                "name"
            )

            arguments = call.get(
                "args",
                {},
            ) or {}

            tool_call_id = call.get(
                "id"
            )

            tool = native_tool_map.get(
                tool_name
            )

            if tool is None:

                tool_result = {
                    "error": (
                        f"Unknown native tool: "
                        f"{tool_name}"
                    )
                }

            else:

                try:

                    tool_result = (
                        tool.invoke(
                            arguments
                        )
                    )

                except Exception as error:

                    tool_result = {
                        "error": str(
                            error
                        )
                    }

            tools_used.append(
                {
                    "tool_name": tool_name,
                    "arguments": arguments,
                    "result": tool_result,
                    "tool_engine": "native",
                }
            )

            # ---------------------------------------------
            # PAUSE FOR EXPLICIT TERMINAL APPROVAL
            # ---------------------------------------------

            if (
                tool_name == "run_command"
                and isinstance(
                    tool_result,
                    dict,
                )
                and tool_result.get(
                    "approval_required"
                ) is True
            ):

                command = (
                    arguments.get(
                        "command"
                    )
                    or tool_result.get(
                        "command"
                    )
                )

                cwd = (
                    arguments.get(
                        "cwd"
                    )
                    or tool_result.get(
                        "cwd"
                    )
                )

                messages.append(
                    ToolMessage(
                        content=(
                            serialize_tool_result(
                                tool_result
                            )
                        ),
                        tool_call_id=(
                            tool_call_id
                        ),
                    )
                )

                return {
                    "response": response,
                    "tools_used": tools_used,
                    "pending_approval": {
                        "type": "command",
                        "command": command,
                        "cwd": cwd,
                        "resume_state": {
                            "mode": "native",
                            "messages": messages,
                            "tools_used": tools_used,
                        },
                    },
                    "tool_engine": "native",
                }

            messages.append(
                ToolMessage(
                    content=(
                        serialize_tool_result(
                            tool_result
                        )
                    ),
                    tool_call_id=(
                        tool_call_id
                    ),
                )
            )

        # -------------------------------------------------
        # CONTINUE MULTI-STEP ORIGINAL REQUEST
        # -------------------------------------------------
        # Add this ONCE after all native tool calls from
        # the current model response have completed.
        # This prevents the model from stopping after a
        # single successful read/write/list operation.
        messages.append(
            HumanMessage(
                content=(
                    "Continue the ORIGINAL user request. "
                    "Do not stop after one successful tool call if more "
                    "requested files, checks, edits, commands, or actions "
                    "remain. Review what the user originally asked for, "
                    "then use the next required tool or tools. "
                    "Only return a final answer after every explicitly "
                    "requested step has been completed, or when a real "
                    "blocking error prevents further progress. "
                    "Do not repeat work that has already completed "
                    "successfully."
                )
            )
        )

    # -----------------------------------------------------
    # ITERATION LIMIT REACHED
    # -----------------------------------------------------

    messages.append(
        HumanMessage(
            content=(
                "The native tool iteration limit has been reached. "
            "Do not perform any additional tool operations. "
            "Summarize exactly what was completed, "
            "what failed, and what still remains."
            )
        )
    )

    response = llm.invoke(
        messages
    )

    return {
        "response": response,
        "tools_used": tools_used,
        "pending_approval": None,
        "tool_engine": "native",
    }


# =========================================================
# INVOKE WITH HYBRID TOOL ENGINE
# Native first; JSON protocol remains the fallback.
# =========================================================

def invoke_with_tool_engine(
    llm,
    messages,
    tools_enabled,
    initial_tools_used=None,
    require_initial_tool=False,
):

    if not tools_enabled:

        response = llm.invoke(
            messages
        )

        return {
            "response": response,
            "tools_used": list(
                initial_tools_used
                or []
            ),
            "pending_approval": None,
            "tool_engine": "none",
        }

    # -----------------------------------------------------
    # TRY NATIVE TOOL CALLING FIRST
    # -----------------------------------------------------

    try:

        return invoke_with_native_tools(
            llm=llm,
            messages=messages,
            initial_tools_used=(
                initial_tools_used
            ),
            require_initial_tool=require_initial_tool,
        )

    except Exception as error:

        error_text = str(
            error
        ).lower()

        # A provider rate limit is not a native-tool capability failure.
        # Do not make a second JSON-fallback LLM call, which wastes tokens
        # and can immediately hit the same TPM limit again.
        if (
            "429" in error_text
            or "rate limit" in error_text
            or "rate_limit_exceeded" in error_text
            or "tokens per minute" in error_text
        ):
            print(
                "LLM rate limit reached; JSON fallback skipped "
                "to avoid a duplicate model call."
            )
            raise

        print(
            "Native tool calling unavailable; "
            "falling back to JSON tool protocol:"
        )

        print(
            error
        )

    # -----------------------------------------------------
    # JSON FALLBACK
    # -----------------------------------------------------

    fallback_messages = list(
        messages
    )

    fallback_messages.append(
        HumanMessage(
            content=(
                "Native tool calling was unavailable. Use the "
                "application's JSON fallback tool protocol. When "
                "a tool is required, return ONLY one JSON object "
                "with action='tool', tool_name and arguments. "
                "Do not use Markdown."
            )
        )
    )

    result = invoke_with_tools(
        llm=llm,
        messages=fallback_messages,
        tools_enabled=True,
        initial_tools_used=(
            initial_tools_used
        ),
    )

    result[
        "tool_engine"
    ] = "json_fallback"

    return result


# =========================================================
# CALL LLM WITH OPTIONAL TOOL LOOP
# =========================================================

def invoke_with_tools(
    llm,
    messages,
    tools_enabled,
    initial_tools_used=None,
):

    tools_used = list(
        initial_tools_used
        or []
    )

    # -----------------------------------------------------
    # NORMAL LLM CALL
    # -----------------------------------------------------

    if not tools_enabled:

        response = llm.invoke(
            messages
        )

        return {
            "response": response,
            "tools_used": tools_used,
            "pending_approval": None,
            "tool_engine": "none",
        }

    # -----------------------------------------------------
    # CONTROLLED TOOL LOOP
    # -----------------------------------------------------

    tool_retry_attempted = False

    for _ in range(
        MAX_TOOL_ITERATIONS
    ):

        response = llm.invoke(
            messages
        )

        response_text = (
            extract_response_text(
                response
            )
        )

        tool_request = (
            parse_tool_request(
                response_text
            )
        )

        # -------------------------------------------------
        # NO TOOL REQUEST
        # -------------------------------------------------

        if not tool_request:

            # ---------------------------------------------
            # FORCE ONE TOOL-USE RECONSIDERATION
            # ---------------------------------------------

            if not tool_retry_attempted:

                tool_retry_attempted = True

                messages.append(
                    AIMessage(
                        content=response_text
                    )
                )

                messages.append(
                    HumanMessage(
                        content=(
                            "Your previous response did not use a tool.\n\n"
                            "The ORIGINAL user request requires interaction "
                            "with the actual filesystem, repository, approved "
                            "workspace, terminal, connected account, or MCP service.\n\n"
                            "You DO have controlled local tools available "
                            "through this application.\n\n"
                            "Do not tell the user to perform the filesystem "
                            "or terminal operation manually when an available "
                            "tool can perform the requested action.\n\n"
                            "Re-evaluate the ORIGINAL user request using the "
                            "AVAILABLE TOOLS from the system instructions.\n\n"
                            "If an available tool can perform the next required "
                            "operation, return ONLY one tool-request JSON object.\n\n"
                            "Do not use Markdown.\n"
                            "Do not add explanatory text.\n"
                            "Request exactly one tool at a time.\n\n"
                            "Example:\n"
                            "{\n"
                            '  "action": "tool",\n'
                            '  "tool_name": "create_directory",\n'
                            '  "arguments": {\n'
                            '    "path": "D:\\\\Automation\\\\Example"\n'
                            "  }\n"
                            "}\n\n"
                            "If no available tool can perform the operation, "
                            "only then explain the limitation."
                        )
                    )
                )

                continue

            # ---------------------------------------------
            # SECOND NON-TOOL RESPONSE = FINAL ANSWER
            # ---------------------------------------------

            return {
                "response": response,
                "tools_used": tools_used,
                "pending_approval": None,
            }

        tool_name = tool_request[
            "tool_name"
        ]

        arguments = tool_request[
            "arguments"
        ]

        # -------------------------------------------------
        # EXECUTE CONTROLLED TOOL
        # -------------------------------------------------

        tool_result = execute_tool(
            tool_name,
            arguments,
        )

        tools_used.append(
            {
                "tool_name": tool_name,
                "arguments": arguments,
                "result": tool_result,
            }
        )

        # -------------------------------------------------
        # STOP FOR EXPLICIT USER APPROVAL
        # -------------------------------------------------

        if (
            tool_name == "run_command"
            and tool_result.get(
                "approval_required"
            ) is True
        ):

            command = (
                arguments.get(
                    "command"
                )
                or tool_result.get(
                    "command"
                )
            )

            cwd = (
                arguments.get(
                    "cwd"
                )
                or tool_result.get(
                    "cwd"
                )
            )

            # Preserve the model's command request so the
            # conversation can continue after approval.
            messages.append(
                AIMessage(
                    content=response_text
                )
            )

            return {
                "response": response,
                "tools_used": tools_used,
                "pending_approval": {
                    "type": "command",
                    "command": command,
                    "cwd": cwd,
                    "resume_state": {
                        "messages": (
                            serialize_messages(
                                messages
                            )
                        ),
                        "tools_used": tools_used,
                    },
                },
            }

        messages.append(
            AIMessage(
                content=response_text
            )
        )

        messages.append(
            HumanMessage(
                content=(
                    "TOOL RESULT\n"
                    f"Tool: {tool_name}\n"
                    f"Result:\n"
                    f"{serialize_tool_result(tool_result)}\n\n"
                    "Inspect this actual tool result carefully. "
                    "Do not claim success if the result reports an error, "
                    "blocked operation, or approval_required=true. "
                    "If another tool is required, return another tool-request "
                    "JSON object. Otherwise return the final user-facing answer."
                )
            )
        )

    # -----------------------------------------------------
    # TOOL ITERATION LIMIT REACHED
    # -----------------------------------------------------

    messages.append(
        HumanMessage(
            content=(
                "The controlled tool-iteration limit has been reached. "
                "Do not request another tool. Summarize what was actually "
                "verified, what remains unverified, and the safest next step."
            )
        )
    )

    response = llm.invoke(
        messages
    )

    return {
        "response": response,
        "tools_used": tools_used,
        "pending_approval": None,
    }


# =========================================================
# RESUME GENERIC AGENT AFTER APPROVED COMMAND
# =========================================================

def resume_generic_agent(
    provider,
    model,
    resume_state,
    approved_tool_result,
):

    resume_state = (
        resume_state
        or {}
    )

    previous_tools_used = (
        resume_state.get(
            "tools_used",
            [],
        )
        or []
    )

    llm = get_llm(
        provider=provider,
        model=model,
    )

    mode = resume_state.get(
        "mode",
        "json",
    )

    # -----------------------------------------------------
    # COMPOUND GENERATION RESUME
    # -----------------------------------------------------

    if mode == "compound_generation":

        result = continue_compound_workflow(
            llm=llm,
            user_prompt=str(resume_state.get("user_prompt", "") or ""),
            project_root=str(resume_state.get("project_root", ".") or "."),
            stages=list(resume_state.get("stages", []) or []),
            stage_index=int(resume_state.get("stage_index", 0) or 0),
            tools_used=previous_tools_used,
            approved_tool_result=approved_tool_result,
        )

        response_for_metadata = result.get(
            "summary_response"
        )

        metadata = getattr(
            response_for_metadata,
            "response_metadata",
            {},
        ) or {}

        runtime_model = (
            metadata.get("model_name")
            or metadata.get("model")
            or model
        )

        return {
            "response": result.get("response", ""),
            "runtime_model": runtime_model,
            "tools_used": result.get("tools_used", []),
            "tools_enabled": True,
            "pending_approval": result.get("pending_approval"),
            "tool_engine": "python_compound_orchestrator",
        }

    # -----------------------------------------------------
    # DETERMINISTIC RUNTIME PROBE RESUME
    # -----------------------------------------------------

    if mode == "compound_runtime_probe":

        runtime_url = str(resume_state.get("runtime_url", "") or "").strip()
        accumulated_tools = list(previous_tools_used)
        stage_cwd = str(resume_state.get("cwd", resume_state.get("project_root", ".")) or ".")
        component_name = str(resume_state.get("component", "root") or "root")

        stdout = ""
        if isinstance(approved_tool_result, dict):
            stdout = str(approved_tool_result.get("stdout", "") or "").strip()

        status_match = re.search(r"(?<!\d)([1-5]\d{2})(?!\d)", stdout)
        status_code = int(status_match.group(1)) if status_match else None
        probe_success = bool(
            isinstance(approved_tool_result, dict)
            and approved_tool_result.get("success") is True
            and status_code is not None
            and 200 <= status_code < 400
        )

        accumulated_tools.append({
            "tool_name": "run_command",
            "arguments": {
                "command": resume_state.get("command", "runtime HTTP probe"),
                "cwd": stage_cwd,
                "approved": True,
                "stage_kind": "runtime_verification",
                "runtime_url": runtime_url,
                "component": component_name,
            },
            "result": approved_tool_result,
            "tool_engine": "python_runtime_verifier",
        })

        if not probe_success:
            return {
                "response": (
                    f"Runtime verification failed for component `{component_name}`.\n\n"
                    f"Expected URL: {runtime_url}\n"
                    f"Actual result: {serialize_tool_result(approved_tool_result)}"
                ),
                "runtime_model": "Deterministic Runtime Verifier",
                "tools_used": accumulated_tools,
                "tools_enabled": True,
                "pending_approval": None,
                "tool_engine": "python_runtime_verifier",
            }

        # Continue all remaining stages (for example the second service and
        # integration checks) instead of treating one successful probe as the
        # completion of the full workflow.
        result = continue_compound_workflow(
            llm=llm,
            user_prompt=str(resume_state.get("user_prompt", "") or ""),
            project_root=str(resume_state.get("project_root", ".") or "."),
            stages=list(resume_state.get("stages", []) or []),
            stage_index=int(resume_state.get("stage_index", 0) or 0),
            tools_used=accumulated_tools,
            approved_tool_result=None,
        )

        return {
            "response": result.get("response", ""),
            "runtime_model": "Deterministic Runtime Verifier",
            "tools_used": result.get("tools_used", accumulated_tools),
            "tools_enabled": True,
            "pending_approval": result.get("pending_approval"),
            "tool_engine": "python_compound_orchestrator",
        }

    # -----------------------------------------------------
    # DIRECT EXECUTION RESUME
    # -----------------------------------------------------

    if mode == "direct_execution":

        execution_plan = (
            resume_state.get(
                "execution_plan",
                {},
            )
            or {}
        )

        original_user_prompt = str(
            resume_state.get(
                "user_prompt",
                "",
            )
            or ""
        )

        summary_response = summarize_execution_once(
            llm=llm,
            user_prompt=original_user_prompt,
            execution_plan=execution_plan,
            command_result=approved_tool_result,
        )

        response_text = extract_response_text(
            summary_response
        )

        metadata = getattr(
            summary_response,
            "response_metadata",
            {},
        ) or {}

        runtime_model = (
            metadata.get(
                "model_name"
            )
            or metadata.get(
                "model"
            )
            or model
        )

        return {
            "response": response_text,
            "runtime_model": runtime_model,
            "tools_used": previous_tools_used,
            "tools_enabled": True,
            "pending_approval": None,
            "tool_engine": "python_direct_executor",
        }

    # -----------------------------------------------------
    # NATIVE TOOL RESUME
    # -----------------------------------------------------

    if mode == "native":

        messages = list(
            resume_state.get(
                "messages",
                [],
            )
            or []
        )

        messages.append(
            HumanMessage(
                content=(
                    "The user explicitly approved the previously pending "
                    "terminal command. The command has now executed. "
                    "Continue the ORIGINAL user request using this actual "
                    "command result:\n\n"
                    f"{serialize_tool_result(approved_tool_result)}"
                )
            )
        )

        invocation_result = (
            invoke_with_native_tools(
                llm=llm,
                messages=messages,
                initial_tools_used=(
                    previous_tools_used
                ),
            )
        )

    # -----------------------------------------------------
    # JSON FALLBACK RESUME
    # -----------------------------------------------------

    else:

        messages = restore_messages(
            resume_state.get(
                "messages",
                [],
            )
        )

        messages.append(
            HumanMessage(
                content=(
                    "TOOL RESULT\n"
                    "The user explicitly approved the pending command.\n"
                    f"Result:\n"
                    f"{serialize_tool_result(approved_tool_result)}\n\n"
                    "Continue the ORIGINAL user request from exactly where "
                    "you paused. Inspect this actual result. If another tool "
                    "is needed, request one tool at a time. If another command "
                    "requires approval, pause again. Otherwise finish the task."
                )
            )
        )

        invocation_result = (
            invoke_with_tools(
                llm=llm,
                messages=messages,
                tools_enabled=True,
                initial_tools_used=(
                    previous_tools_used
                ),
            )
        )

    response = invocation_result[
        "response"
    ]

    response_text = (
        extract_response_text(
            response
        )
    )

    metadata = getattr(
        response,
        "response_metadata",
        {},
    ) or {}

    runtime_model = (
        metadata.get(
            "model_name"
        )
        or metadata.get(
            "model"
        )
        or model
    )

    return {
        "response": response_text,
        "runtime_model": runtime_model,
        "tools_used": invocation_result.get(
            "tools_used",
            [],
        ),
        "tools_enabled": True,
        "pending_approval": (
            invocation_result.get(
                "pending_approval"
            )
        ),
        "tool_engine": (
            invocation_result.get(
                "tool_engine",
                mode,
            )
        ),
    }


# =========================================================
# GENERIC AGENT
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
):

    # -----------------------------------------------------
    # VALIDATE USER INPUT
    # -----------------------------------------------------

    if user_prompt is None:
        user_prompt = ""

    user_prompt = str(
        user_prompt
    ).strip()

    if not user_prompt:

        return {
            "response": (
                "Please enter a message "
                "before sending."
            ),
            "runtime_model": model,
            "selected_skills": [],
            "rag_sources": [],
            "tools_used": [],
            "tools_enabled": False,
            "pending_approval": None,
            "execution_mode": EXECUTION_MODE_CHAT,
            "tool_engine": "none",
        }


    # -----------------------------------------------------
    # SAFE DEFAULTS
    # -----------------------------------------------------

    chat_history = (
        chat_history
        or []
    )

    selected_skills = (
        selected_skills
        or []
    )

    documents = (
        documents
        or []
    )

    approved_workspaces = (
        approved_workspaces
        or []
    )


    # =====================================================
    # DIRECT FILESYSTEM ACTION
    # Simple explicit filesystem requests are executed
    # by Python directly instead of relying on the model
    # to decide whether to call a tool.
    # =====================================================

    if enable_tools:

        direct_result = (
            try_direct_filesystem_action(
                user_prompt
            )
        )

        if (
            direct_result
            and direct_result.get(
                "handled"
            )
        ):

            return {
                "response": (
                    direct_result.get(
                        "response",
                        "Filesystem action completed.",
                    )
                ),
                "runtime_model": (
                    "Direct Tool Router"
                ),
                "selected_skills": [],
                "rag_sources": [],
                "tools_used": (
                    direct_result.get(
                        "tools_used",
                        [],
                    )
                ),
                "tools_enabled": True,
                "pending_approval": None,
                "execution_mode": "direct",
                "tool_engine": "direct",
            }


    # =====================================================
    # TOOL AVAILABILITY FOR THIS REQUEST
    # =====================================================

    tools_enabled = (
        bool(enable_tools)
        and should_enable_tools(
            user_prompt
        )
    )


    # =====================================================
    # GET SELECTED LLM
    # =====================================================

    llm = get_llm(
        provider=provider,
        model=model,
    )


    # =====================================================
    # PRECOMPUTE EXECUTION MODE BEFORE SKILL ROUTING
    # =====================================================
    # Generation/completion requests should not be contaminated by unrelated
    # requirement skills merely because their prompt contains a list of
    # "requirements".
    execution_mode = select_execution_mode(
        user_prompt=user_prompt,
        enable_tools=bool(enable_tools),
    )

    print("Generic Agent version:", GENERIC_AGENT_VERSION)
    print("Pre-routed execution mode:", execution_mode)

    # =====================================================
    # SKILL ROUTING
    # =====================================================

    prompt_lower_for_skill = user_prompt.lower()
    explicit_requirement_intent = any(
        phrase in prompt_lower_for_skill
        for phrase in [
            "validate requirement",
            "validate requirements",
            "interpret requirement",
            "interpret requirements",
            "requirements analysis",
        ]
    )

    if (
        execution_mode in {
            EXECUTION_MODE_BULK_GENERATION,
            EXECUTION_MODE_BULK_COMPLETION,
        }
        and not explicit_requirement_intent
        and str(skill_mode).lower() == "auto"
    ):
        # Skip the LLM skill router completely for generic software generation
        # when no matching software-generation skill exists.
        skill_result = {
            "selected_skills": [],
            "loaded_skills": [],
            "routing_method": "generation_guard",
        }
        print("Skill router: generation_guard -> []")
    else:
        skill_result = route_skills(
            user_prompt=user_prompt,
            skill_mode=skill_mode,
            selected_skills=selected_skills,
            provider=provider,
            model=model,
        )

    active_skills = skill_result.get(
        "selected_skills",
        [],
    )

    loaded_skills = skill_result.get(
        "loaded_skills",
        [],
    )

    # Auto-routing should not inject requirement-analysis skills into a
    # software framework generation request unless the user actually asked
    # for requirement validation/interpretation. This prevents unrelated
    # skills from contaminating code generation.
    if str(skill_mode).lower() == "auto":
        prompt_lower = user_prompt.lower()
        asks_requirement_work = any(
            phrase in prompt_lower
            for phrase in [
                "validate requirement",
                "validate requirements",
                "interpret requirement",
                "interpret requirements",
                "requirements analysis",
            ]
        )

        if not asks_requirement_work:
            filtered_loaded = []
            filtered_active = []

            for skill in loaded_skills:
                name = str(skill.get("name", ""))
                if name.lower().startswith("requirements_"):
                    continue
                filtered_loaded.append(skill)
                filtered_active.append(name)

            loaded_skills = filtered_loaded
            active_skills = [
                name
                for name in active_skills
                if not str(name).lower().startswith("requirements_")
            ]


    # =====================================================
    # BUILD SKILL CONTEXT
    # =====================================================

    skill_context = ""

    if loaded_skills:

        skill_sections = []

        for skill in loaded_skills:

            skill_sections.append(
                f"""
SKILL: {skill["name"]}

{skill["content"]}
"""
            )

        skill_context = "\n".join(
            skill_sections
        )


    # =====================================================
    # DOCUMENT KNOWLEDGE
    # =====================================================

    document_context = ""

    rag_sources = []


    # -----------------------------------------------------
    # ONLY PROCESS DOCUMENTS WHEN THEY EXIST
    # -----------------------------------------------------

    if documents:

        # -------------------------------------------------
        # RAG MODE
        # -------------------------------------------------

        if use_rag:

            rag_result = build_rag_context(
                query=user_prompt,
                documents=documents,
                top_k=5,
            )

            document_context = (
                rag_result.get(
                    "context",
                    "",
                )
            )

            rag_sources = (
                rag_result.get(
                    "sources",
                    [],
                )
            )


        # -------------------------------------------------
        # DIRECT DOCUMENT MODE
        # -------------------------------------------------

        else:

            document_sections = []

            for document in documents:

                text = document.get(
                    "text",
                    "",
                )

                source = document.get(
                    "source",
                    "Unknown",
                )

                if not text:
                    continue

                document_sections.append(
                    f"""
SOURCE: {source}

{text}
"""
                )

                if source not in rag_sources:

                    rag_sources.append(
                        source
                    )

            document_context = "\n".join(
                document_sections
            )



    # =====================================================
    # SELECT GENERIC EXECUTION MODE
    # =====================================================
    # This routing is technology-independent:
    # - chat for normal reasoning/conversation
    # - bulk_generation for greenfield multi-file creation
    # - tool_loop for tasks requiring observation of real state
    # =====================================================

    # execution_mode was intentionally selected before skill routing so that
    # unrelated skills cannot influence or obscure generation routing.
    print(
        "Execution mode:",
        execution_mode,
    )

    # =====================================================
    # EXECUTION MODE IS AUTHORITATIVE FOR TOOL ACCESS
    # =====================================================
    # If the router has classified the request as TOOL_LOOP,
    # machine interaction is required by definition.
    #
    # Previously, tools_enabled was calculated separately via
    # should_enable_tools(). A prompt such as:
    #
    #   "Run the Playwright project in D:\\QE Accelerator\\..."
    #
    # correctly selected TOOL_LOOP because of "Run ", but
    # should_enable_tools() returned False because it did not
    # contain one of its narrower phrases such as "run tests"
    # or "playwright test". The result was TOOL_LOOP with tools
    # disabled, causing a normal prose LLM response.
    #
    # Keep the global enable_tools switch authoritative, but once
    # TOOL_LOOP has been selected, do not let the secondary keyword
    # detector disable the very tools that mode requires.
    if (
        execution_mode
        in {
            EXECUTION_MODE_BULK_GENERATION,
            EXECUTION_MODE_BULK_COMPLETION,
            EXECUTION_MODE_BULK_INSPECTION,
            EXECUTION_MODE_DIRECT_EXECUTION,
            EXECUTION_MODE_TOOL_LOOP,
        }
        and bool(enable_tools)
    ):
        tools_enabled = True

    print(
        "Tools enabled:",
        tools_enabled,
    )


    # =====================================================
    # FAST DIRECT EXECUTION
    # =====================================================
    # Explicit run/execute requests bypass the heavy native tool loop.
    # Python gathers minimal project evidence, the LLM plans one command,
    # Python executes it, and the LLM summarizes the actual result.
    # =====================================================

    if (
        execution_mode
        == EXECUTION_MODE_DIRECT_EXECUTION
    ):

        try:

            direct_result = execute_direct_once(
                llm=llm,
                user_prompt=user_prompt,
            )

            response_text = direct_result.get(
                "response",
                "",
            )

            response_for_metadata = (
                direct_result.get(
                    "summary_response"
                )
                or direct_result.get(
                    "planning_response"
                )
            )

            metadata = getattr(
                response_for_metadata,
                "response_metadata",
                {},
            ) or {}

            runtime_model = (
                metadata.get(
                    "model_name"
                )
                or metadata.get(
                    "model"
                )
                or model
            )

            return {
                "response": response_text,
                "runtime_model": runtime_model,
                "selected_skills": active_skills,
                "rag_sources": rag_sources,
                "tools_used": direct_result.get(
                    "tools_used",
                    [],
                ),
                "tools_enabled": True,
                "pending_approval": direct_result.get(
                    "pending_approval"
                ),
                "execution_mode": (
                    EXECUTION_MODE_DIRECT_EXECUTION
                ),
                "tool_engine": "python_direct_executor",
            }

        except Exception as error:

            return {
                "response": (
                    "Direct project execution failed:\n\n"
                    f"{error}"
                ),
                "runtime_model": (
                    model
                    or "Unknown"
                ),
                "selected_skills": active_skills,
                "rag_sources": rag_sources,
                "tools_used": [],
                "tools_enabled": bool(
                    enable_tools
                ),
                "pending_approval": None,
                "execution_mode": (
                    EXECUTION_MODE_DIRECT_EXECUTION
                ),
                "tool_engine": "python_direct_executor",
            }


    # =====================================================
    # ONE-SHOT BULK GENERATION
    # =====================================================

    if (
        execution_mode
        == EXECUTION_MODE_BULK_GENERATION
    ):

        try:

            (
                manifest,
                generation_response,
            ) = generate_project_manifest(
                llm=llm,
                user_prompt=user_prompt,
                skill_context=skill_context,
                document_context=document_context,
            )

            write_result = write_project_manifest(
                manifest
            )

            project_root = write_result.get(
                "project_root",
                "",
            )

            written_files = write_result.get(
                "written_files",
                [],
            )

            failed_files = write_result.get(
                "failed_files",
                [],
            )

            expected_files = [
                str(item.get("path", ""))
                for item in manifest.get("files", [])
                if isinstance(item, dict)
                and str(item.get("path", "")).strip()
            ]

            verification = verify_generated_project(
                project_root=project_root,
                expected_files=expected_files,
            )

            tools_used = list(
                write_result.get("tools_used", [])
            ) + list(
                verification.get("tools_used", [])
            )

            metadata = getattr(
                generation_response,
                "response_metadata",
                {},
            ) or {}

            runtime_model = (
                metadata.get("model_name")
                or metadata.get("model")
                or model
            )

            if failed_files or not verification.get("success"):
                failed_lines = [
                    f"- {item.get('path', '')}: {item.get('error', 'Unknown error')}"
                    for item in failed_files
                ]

                missing = verification.get(
                    "missing_files",
                    [],
                )

                if missing:
                    failed_lines.extend(
                        f"- Missing after verification: {path}"
                        for path in missing
                    )

                return {
                    "response": (
                        f"Bulk generation did not complete cleanly for `{project_root}`.\n\n"
                        f"Created {len(written_files)} files.\n\n"
                        + "\n".join(failed_lines)
                    ),
                    "runtime_model": runtime_model,
                    "selected_skills": active_skills,
                    "rag_sources": rag_sources,
                    "tools_used": tools_used,
                    "tools_enabled": True,
                    "pending_approval": None,
                    "execution_mode": EXECUTION_MODE_BULK_GENERATION,
                    "tool_engine": "python_bulk_writer",
                }

            stages = build_compound_post_generation_stages(
                user_prompt=user_prompt,
                manifest=manifest,
            )

            if stages:
                compound_result = continue_compound_workflow(
                    llm=llm,
                    user_prompt=user_prompt,
                    project_root=project_root,
                    stages=stages,
                    stage_index=0,
                    tools_used=tools_used,
                )

                return {
                    "response": compound_result.get(
                        "response",
                        "",
                    ),
                    "runtime_model": runtime_model,
                    "selected_skills": active_skills,
                    "rag_sources": rag_sources,
                    "tools_used": compound_result.get(
                        "tools_used",
                        tools_used,
                    ),
                    "tools_enabled": True,
                    "pending_approval": compound_result.get(
                        "pending_approval"
                    ),
                    "execution_mode": EXECUTION_MODE_BULK_GENERATION,
                    "tool_engine": "python_compound_orchestrator",
                }

            return {
                "response": (
                    f"Generated and verified project successfully: `{project_root}`\n\n"
                    f"Created {len(written_files)} files."
                ),
                "runtime_model": runtime_model,
                "selected_skills": active_skills,
                "rag_sources": rag_sources,
                "tools_used": tools_used,
                "tools_enabled": True,
                "pending_approval": None,
                "execution_mode": EXECUTION_MODE_BULK_GENERATION,
                "tool_engine": "python_bulk_writer",
            }

        except Exception as error:

            return {
                "response": (
                    "Bulk project generation failed:\n\n"
                    f"{error}"
                ),
                "runtime_model": model or "Unknown",
                "selected_skills": active_skills,
                "rag_sources": rag_sources,
                "tools_used": [],
                "tools_enabled": bool(enable_tools),
                "pending_approval": None,
                "execution_mode": EXECUTION_MODE_BULK_GENERATION,
                "tool_engine": "python_bulk_writer",
            }


    # =====================================================
    # ONE-SHOT BULK COMPLETION
    # =====================================================

    if (
        execution_mode
        == EXECUTION_MODE_BULK_COMPLETION
    ):

        try:
            project_path = (
                extract_generation_target(user_prompt)
                or extract_inspection_target(user_prompt)
            )

            inspection_data = collect_project_inspection(
                project_path=project_path,
                max_files=30,
                max_chars_per_file=5000,
                max_total_chars=26000,
            )

            original_request = find_original_generation_request(
                chat_history=chat_history,
                current_prompt=user_prompt,
            )

            manifest, completion_response = generate_project_completion_manifest(
                llm=llm,
                current_prompt=user_prompt,
                original_request=original_request,
                project_path=project_path,
                inspection_data=inspection_data,
                skill_context=skill_context,
                document_context=document_context,
            )

            write_result = write_project_manifest(
                manifest
            )

            expected_files = [
                str(item.get("path", ""))
                for item in manifest.get("files", [])
                if isinstance(item, dict)
                and str(item.get("path", "")).strip()
            ]

            verification = verify_generated_project(
                project_root=project_path,
                expected_files=expected_files,
            )

            tools_used = (
                list(inspection_data.get("tools_used", []))
                + list(write_result.get("tools_used", []))
                + list(verification.get("tools_used", []))
            )

            metadata = getattr(
                completion_response,
                "response_metadata",
                {},
            ) or {}

            runtime_model = (
                metadata.get("model_name")
                or metadata.get("model")
                or model
            )

            failed_files = write_result.get("failed_files", [])

            if failed_files or not verification.get("success"):
                return {
                    "response": (
                        f"Bulk completion was attempted for `{project_path}`, "
                        "but verification still found incomplete file operations."
                    ),
                    "runtime_model": runtime_model,
                    "selected_skills": active_skills,
                    "rag_sources": rag_sources,
                    "tools_used": tools_used,
                    "tools_enabled": True,
                    "pending_approval": None,
                    "execution_mode": EXECUTION_MODE_BULK_COMPLETION,
                    "tool_engine": "python_bulk_completion",
                }

            combined_manifest_files = []

            for existing_item in inspection_data.get("files", []):
                combined_manifest_files.append(
                    {
                        "path": str(existing_item.get("path", "")),
                        "content": str(existing_item.get("content", "") or ""),
                    }
                )

            combined_manifest_files.extend(
                manifest.get("files", []) or []
            )

            stage_manifest = {
                "project_root": project_path,
                "files": combined_manifest_files,
            }

            stages = build_compound_post_generation_stages(
                user_prompt=(
                    original_request
                    + "\n\n"
                    + user_prompt
                ),
                manifest=stage_manifest,
            )

            if stages:
                compound_result = continue_compound_workflow(
                    llm=llm,
                    user_prompt=(
                        original_request
                        + "\n\n"
                        + user_prompt
                    ),
                    project_root=project_path,
                    stages=stages,
                    stage_index=0,
                    tools_used=tools_used,
                )

                return {
                    "response": compound_result.get("response", ""),
                    "runtime_model": runtime_model,
                    "selected_skills": active_skills,
                    "rag_sources": rag_sources,
                    "tools_used": compound_result.get("tools_used", tools_used),
                    "tools_enabled": True,
                    "pending_approval": compound_result.get("pending_approval"),
                    "execution_mode": EXECUTION_MODE_BULK_COMPLETION,
                    "tool_engine": "python_compound_orchestrator",
                }

            return {
                "response": (
                    f"Completed and verified the remaining generated files in "
                    f"`{project_path}`."
                ),
                "runtime_model": runtime_model,
                "selected_skills": active_skills,
                "rag_sources": rag_sources,
                "tools_used": tools_used,
                "tools_enabled": True,
                "pending_approval": None,
                "execution_mode": EXECUTION_MODE_BULK_COMPLETION,
                "tool_engine": "python_bulk_completion",
            }

        except Exception as error:
            return {
                "response": (
                    "Bulk project completion failed:\n\n"
                    f"{error}"
                ),
                "runtime_model": model or "Unknown",
                "selected_skills": active_skills,
                "rag_sources": rag_sources,
                "tools_used": [],
                "tools_enabled": bool(enable_tools),
                "pending_approval": None,
                "execution_mode": EXECUTION_MODE_BULK_COMPLETION,
                "tool_engine": "python_bulk_completion",
            }


    # =====================================================
    # ONE-SHOT READ-ONLY BULK INSPECTION
    # =====================================================
    # Python gathers repository evidence first. The selected LLM then
    # receives the collected evidence in ONE analysis call. No iterative
    # LLM -> tool -> LLM loop is used for read-only inspection.
    # =====================================================

    if (
        execution_mode
        == EXECUTION_MODE_BULK_INSPECTION
    ):

        try:

            project_path = (
                extract_inspection_target(
                    user_prompt
                )
            )

            inspection_data = (
                collect_project_inspection(
                    project_path=project_path,
                )
            )

            inspection_response = (
                inspect_project_once(
                    llm=llm,
                    user_prompt=user_prompt,
                    inspection_data=inspection_data,
                    skill_context=skill_context,
                    document_context=document_context,
                )
            )

            response_text = (
                extract_response_text(
                    inspection_response
                )
            )

            metadata = getattr(
                inspection_response,
                "response_metadata",
                {},
            ) or {}

            runtime_model = (
                metadata.get(
                    "model_name"
                )
                or metadata.get(
                    "model"
                )
                or model
            )

            return {
                "response": response_text,
                "runtime_model": runtime_model,
                "selected_skills": active_skills,
                "rag_sources": rag_sources,
                "tools_used": inspection_data.get(
                    "tools_used",
                    [],
                ),
                "tools_enabled": True,
                "pending_approval": None,
                "execution_mode": (
                    EXECUTION_MODE_BULK_INSPECTION
                ),
                "tool_engine": (
                    "python_bulk_inspector"
                ),
            }

        except Exception as error:

            return {
                "response": (
                    "Bulk project inspection failed:\n\n"
                    f"{error}"
                ),
                "runtime_model": (
                    model
                    or "Unknown"
                ),
                "selected_skills": active_skills,
                "rag_sources": rag_sources,
                "tools_used": [],
                "tools_enabled": bool(
                    enable_tools
                ),
                "pending_approval": None,
                "execution_mode": (
                    EXECUTION_MODE_BULK_INSPECTION
                ),
                "tool_engine": (
                    "python_bulk_inspector"
                ),
            }


    # =====================================================
    # APPROVED WORKSPACE CONTEXT
    # =====================================================

    approved_workspace_context = ""

    if approved_workspaces:

        approved_workspace_lines = []

        for workspace in approved_workspaces:

            workspace = str(
                workspace
            ).strip()

            if workspace:

                approved_workspace_lines.append(
                    f"- {workspace}"
                )

        if approved_workspace_lines:

            approved_workspace_context = (
                "\n".join(
                    approved_workspace_lines
                )
            )


    # =====================================================
    # SYSTEM PROMPT
    # =====================================================

    system_prompt = (
        "You are the Generic AI Agent inside "
        "the Agentic AI QE Accelerator. "

        "You are a general-purpose AI assistant "
        "capable of helping with software engineering, "
        "quality engineering, test automation, "
        "requirements analysis, coding, debugging, "
        "documentation, architecture, research, "
        "reasoning and general questions. "

        "Provide accurate, practical and well-structured "
        "responses. "

        "Do not invent information. "
        "If information is missing or uncertain, "
        "state that clearly. "

        "Follow the supplied skill instructions when "
        "skills have been selected. "

        "When document knowledge is supplied, "
        "ground your answer in that information. "

        "Do not invent facts that are not present "
        "in the supplied documents. "

        "If the documents do not contain enough "
        "information, say so clearly."
    )


    # -----------------------------------------------------
    # ADD CONTROLLED TOOL INSTRUCTIONS WHEN RELEVANT
    # -----------------------------------------------------

    if tools_enabled:

        system_prompt += (
            "\n\n"
            "==============================\n"
            "CONTROLLED PROJECT TOOLS\n"
            "==============================\n"
            "You have access to controlled tools for inspecting the "
            "actual project workspace and running permitted commands.\n\n"
            "IMPORTANT TOOL RULES:\n"
            "1. Never claim you inspected, read, searched, created, edited, "
            "executed, or verified anything unless the corresponding tool "
            "actually ran and returned a successful result.\n"
            "2. Do not invent repository files, directories, code, "
            "test results, terminal output, Git state, workspace approval, "
            "or tool results.\n"
            "3. Use tools whenever the user's request depends on the actual "
            "local codebase, approved external workspace, or terminal state. "
            "For explicit action requests such as create, write, edit, inspect, "
            "search, run, install, test, or build, prefer executing the relevant "
            "available tool rather than merely describing manual steps.\n"
            "4. Workspace approval is enforced by the Python filesystem "
            "safety layer, not by you. The APPROVED EXTERNAL WORKSPACES "
            "section below is authoritative. If a requested path is listed "
            "there, it is already approved. Do NOT ask the user to approve "
            "it again. Attempt the filesystem tool directly. If the path is "
            "not approved, the filesystem tool will reject it; only after an "
            "actual tool rejection may you ask the user to approve it.\n"
            "5. Prefer read/search tools before editing existing code. "
            "Understand the target file before modifying it.\n"
            "6. Prefer replace_in_file for small targeted edits. Use write_file "
            "for new files or whole-file replacement only when appropriate.\n"
            "7. Never access blocked secret paths such as .env, .git, .venv, "
            "private keys, certificates, or other paths rejected by the "
            "filesystem safety layer.\n"
            "8. If a terminal command returns approval_required=true, the "
            "tool loop must pause and return a pending approval request to the "
            "application UI. Do not retry the command yourself with approved=true.\n"
            "9. If a command or filesystem operation is blocked, report that "
            "it was blocked. Do not pretend it succeeded.\n"
            "10. Do not delete files or directories because no delete tool is "
            "currently exposed.\n"
            "11. When creating a framework in an external workspace, use the "
            "approved absolute workspace path consistently for filesystem "
            "operations and as cwd for terminal commands.\n"
            "12. After creating or modifying code, use safe validation commands "
            "when available and relevant, such as syntax checks, pytest, "
            "git diff, npm test, or npx playwright test.\n"
            "13. When a filesystem or terminal tool is available for the user's "
            "requested action, do not respond with generic statements such as "
            "'I cannot access your local machine' or instructions telling the "
            "user to perform the action manually. Attempt the controlled tool "
            "first and report the real tool result.\n"
            "14. Never use run_command merely to inspect directories, discover "
            "the current working directory, or change directories. Do not run "
            "dir, ls, pwd, cd, Get-ChildItem, or equivalent commands when "
            "repository_tree or list_directory can perform the inspection.\n"
            "15. run_command already accepts cwd. When running npm, Playwright, "
            "pytest, or another project command, pass the approved project "
            "directory directly as cwd. Never run cd before the command.\n"
            "16. For connected-service questions, use mcp_list_servers when needed, "
            "then mcp_list_tools for the selected server before mcp_call_tool. Never "
            "invent external account, portfolio, repository, browser, or service data.\n"
            "17. MCP permissions are configured per server in config/mcp.json. When a "
            "server is read_only, never attempt a tool that changes remote state. The "
            "Python MCP adapter enforces blocked tool patterns before remote execution.\n"
            "18. For financial portfolio analysis obtained through an MCP server, "
            "distinguish observed account data from calculated metrics and interpretation, "
            "and do not represent analysis as guaranteed investment advice.\n\n"
            "AVAILABLE TOOLS:\n"
            f"{build_tool_instructions()}\n\n"
            "Use the model's native tool-calling mechanism whenever it is "
            "available. Do not output tool calls as ordinary prose. "
            "Do not emit JSON tool requests as normal assistant text when "
            "native tool calling is available.\n\n"
            "Only when the application explicitly falls back to JSON tool "
            "mode, use one JSON object in this shape:\n"
            "{\n"
            '  "action": "tool",\n'
            '  "tool_name": "repository_tree",\n'
            '  "arguments": {"max_depth": 3, "path": "."}\n'
            "}\n\n"
            "For example, to create a file in an approved workspace:\n"
            "{\n"
            '  "action": "tool",\n'
            '  "tool_name": "write_file",\n'
            '  "arguments": {\n'
            '    "path": "D:\\\\Automation\\\\MIGA-Playwright\\\\package.json",\n'
            '    "content": "{...}",\n'
            '    "overwrite": false\n'
            "  }\n"
            "}\n\n"
            "Do not wrap tool requests in Markdown. "
            "Do not include explanatory text with a tool request. "
            "Request only one tool at a time. "
            "After a TOOL RESULT is returned, inspect the actual result "
            "before deciding whether another tool is required or whether "
            "you can provide the final answer."
        )


    # -----------------------------------------------------
    # ADD APPROVED WORKSPACES WHEN PRESENT
    # -----------------------------------------------------

    if (
        tools_enabled
        and approved_workspace_context
    ):

        system_prompt += (
            "\n\n"
            "==============================\n"
            "APPROVED EXTERNAL WORKSPACES\n"
            "==============================\n"
            "The following external workspaces have already "
            "been explicitly approved by the user through the "
            "application UI:\n\n"
            f"{approved_workspace_context}\n\n"
            "These paths are ALREADY APPROVED. "
            "Do not request approval for them again. "
            "Use the filesystem and terminal tools directly. "
            "Workspace access is ultimately enforced by the "
            "Python filesystem safety layer."
        )


    # -----------------------------------------------------
    # ADD SKILLS ONLY WHEN PRESENT
    # -----------------------------------------------------

    if skill_context:

        system_prompt += (
            "\n\n"
            "==============================\n"
            "ACTIVE SKILLS\n"
            "==============================\n"
            f"{skill_context}"
        )


    # -----------------------------------------------------
    # ADD DOCUMENT KNOWLEDGE ONLY WHEN PRESENT
    # -----------------------------------------------------

    if document_context:

        system_prompt += (
            "\n\n"
            "==============================\n"
            "DOCUMENT KNOWLEDGE\n"
            "==============================\n"
            f"{document_context}"
        )


    # =====================================================
    # BUILD MESSAGE LIST
    # =====================================================

    messages = [
        SystemMessage(
            content=system_prompt
        )
    ]


    # =====================================================
    # PREVIOUS CHAT HISTORY
    # =====================================================

    for message in chat_history:

        role = message.get(
            "role"
        )

        content = message.get(
            "content"
        )

        if content is None:
            continue

        content = str(
            content
        ).strip()

        if not content:
            continue


        # -------------------------------------------------
        # USER HISTORY
        # -------------------------------------------------

        if role == "user":

            messages.append(
                HumanMessage(
                    content=content
                )
            )


        # -------------------------------------------------
        # ASSISTANT HISTORY
        # -------------------------------------------------

        elif role == "assistant":

            messages.append(
                AIMessage(
                    content=content
                )
            )


    # =====================================================
    # CURRENT USER MESSAGE
    # =====================================================

    messages.append(
        HumanMessage(
            content=user_prompt
        )
    )


    # =====================================================
    # CALL LLM / CONTROLLED TOOL LOOP
    # =====================================================

    invocation_result = (
        invoke_with_tool_engine(
            llm=llm,
            messages=messages,
            tools_enabled=tools_enabled,
            require_initial_tool=(
                execution_mode
                == EXECUTION_MODE_TOOL_LOOP
            ),
        )
    )

    response = invocation_result[
        "response"
    ]

    tools_used = invocation_result.get(
        "tools_used",
        [],
    )

    pending_approval = (
        invocation_result.get(
            "pending_approval"
        )
    )

    tool_engine = (
        invocation_result.get(
            "tool_engine",
            "none",
        )
    )

    response_text = (
        extract_response_text(
            response
        )
    )

    # =====================================================
    # GET RUNTIME MODEL
    # =====================================================

    metadata = getattr(
        response,
        "response_metadata",
        {},
    ) or {}

    runtime_model = (
        metadata.get(
            "model_name"
        )
        or metadata.get(
            "model"
        )
        or model
    )


    # =====================================================
    # RETURN RESULT
    # =====================================================

    return {
        "response": response_text,
        "runtime_model": runtime_model,
        "selected_skills": active_skills,
        "rag_sources": rag_sources,
        "tools_used": tools_used,
        "tools_enabled": tools_enabled,
        "pending_approval": pending_approval,
        "execution_mode": execution_mode,
        "tool_engine": tool_engine,
    }