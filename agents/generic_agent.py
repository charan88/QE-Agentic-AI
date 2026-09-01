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

GENERIC_AGENT_VERSION = "v14-routing-rate-limit-fix"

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

    Routing precedence is intentionally generation-first. A compound request
    such as "create a framework, install it, run it and analyze the results"
    must first use one-shot bulk generation instead of falling into the slow
    iterative tool loop merely because later stages contain words such as
    install/run/diagnose.
    """

    prompt = str(
        user_prompt
        or ""
    ).strip().lower()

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

    action_prompt = re.sub(
        r"\s+",
        " ",
        action_prompt,
    ).strip()

    generation_verbs = [
        "generate",
        "create",
        "build",
        "scaffold",
        "develop",
        "set up",
        "setup",
    ]

    multi_file_targets = [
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
    ]

    # Strong multi-file generation intent. This intentionally does not care
    # whether later clauses also say install/run/analyze; generation must win.
    has_generation_intent = (
        any(
            re.search(rf"\b{re.escape(verb)}\b", action_prompt)
            for verb in generation_verbs
        )
        and any(
            re.search(rf"\b{re.escape(target)}\b", action_prompt)
            for target in multi_file_targets
        )
    )

    completion_patterns = [
        "continue the existing",
        "continue existing",
        "continue the framework",
        "continue the project",
        "continue from where",
        "complete the existing",
        "complete existing",
        "complete the framework",
        "complete the project",
        "complete all remaining",
        "complete remaining",
        "finish the existing",
        "finish existing",
        "finish the framework",
        "finish the project",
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

    # -----------------------------------------------------
    # GENERATION / COMPLETION MUST WIN FIRST
    # -----------------------------------------------------

    if enable_tools and has_completion_intent:
        return EXECUTION_MODE_BULK_COMPLETION

    if enable_tools and has_generation_intent:
        return EXECUTION_MODE_BULK_GENERATION

    # -----------------------------------------------------
    # POSITIVE ITERATIVE / MUTATING INTENT
    # -----------------------------------------------------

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

    # -----------------------------------------------------
    # EXPLICIT EXECUTION INTENT
    # -----------------------------------------------------

    has_direct_execution_intent = bool(
        re.search(
            r"^\s*(?:run|execute|start|launch)\b",
            action_prompt,
            flags=re.IGNORECASE,
        )
    ) or bool(
        re.search(
            r"\bthen\s+(?:run|execute|start|launch)\b",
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

    # -----------------------------------------------------
    # READ-ONLY INSPECTION
    # -----------------------------------------------------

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


# =========================================================
# GENERIC READ-ONLY BULK INSPECTION
# =========================================================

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
        "pom.xml",
        "build.gradle",
        "build.gradle.kts",
        "Makefile",
        "README.md",
        "readme.md",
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
    Choose the execution command using deterministic project metadata first.

    This avoids an expensive LLM call for common project types.
    The LLM is used only as a fallback when no safe command can be inferred.
    """

    files = execution_context.get(
        "files",
        [],
    )

    by_name = {}

    for item in files:

        path = str(
            item.get(
                "path",
                "",
            )
        )

        name = (
            ntpath.basename(
                path
            )
            or Path(
                path
            ).name
        ).lower()

        by_name[
            name
        ] = str(
            item.get(
                "content",
                "",
            )
            or ""
        )

    project_path = execution_context.get(
        "project_path",
        ".",
    )

    # -----------------------------------------------------
    # EXPLICIT USER COMMAND ALWAYS WINS
    # -----------------------------------------------------

    explicit_command = extract_explicit_command(
        user_prompt
    )

    if explicit_command:

        explicit_command = validate_direct_execution_command(
            explicit_command
        )

        return {
            "command": explicit_command,
            "cwd": project_path,
            "reason": (
                "The user explicitly requested this exact command."
            ),
            "response": None,
            "planner": "user_explicit_command",
        }

    # -----------------------------------------------------
    # NODE / NPM
    # -----------------------------------------------------

    package_text = by_name.get(
        "package.json"
    )

    if package_text:

        try:

            package_data = json.loads(
                package_text
            )

            scripts = package_data.get(
                "scripts",
                {},
            ) or {}

            if isinstance(
                scripts,
                dict,
            ):

                # Prefer the conventional test script.
                if str(
                    scripts.get(
                        "test",
                        "",
                    )
                    or ""
                ).strip():

                    return {
                        "command": "npm test",
                        "cwd": project_path,
                        "reason": (
                            "package.json defines an existing test script."
                        ),
                        "response": None,
                        "planner": "python_manifest",
                    }

                # Common execution scripts, still generic.
                for script_name in [
                    "start",
                    "dev",
                    "run",
                ]:

                    if str(
                        scripts.get(
                            script_name,
                            "",
                        )
                        or ""
                    ).strip():

                        return {
                            "command": f"npm run {script_name}",
                            "cwd": project_path,
                            "reason": (
                                f"package.json defines an existing "
                                f"{script_name} script."
                            ),
                            "response": None,
                            "planner": "python_manifest",
                        }

        except Exception:
            pass

    # -----------------------------------------------------
    # PYTHON
    # -----------------------------------------------------

    if (
        "pyproject.toml" in by_name
        or "requirements.txt" in by_name
    ):

        return {
            "command": "pytest",
            "cwd": project_path,
            "reason": (
                "Python project metadata was found; pytest is the "
                "standard non-installing test command."
            ),
            "response": None,
            "planner": "python_manifest",
        }

    # -----------------------------------------------------
    # MAVEN
    # -----------------------------------------------------

    if "pom.xml" in by_name:

        return {
            "command": "mvn test",
            "cwd": project_path,
            "reason": (
                "pom.xml was found, so the existing Maven test lifecycle "
                "is the appropriate execution command."
            ),
            "response": None,
            "planner": "python_manifest",
        }

    # -----------------------------------------------------
    # GRADLE
    # -----------------------------------------------------

    if (
        "build.gradle" in by_name
        or "build.gradle.kts" in by_name
    ):

        return {
            "command": "gradle test",
            "cwd": project_path,
            "reason": (
                "Gradle build metadata was found."
            ),
            "response": None,
            "planner": "python_manifest",
        }

    # -----------------------------------------------------
    # LLM FALLBACK ONLY WHEN DETERMINISTIC PLANNING FAILS
    # -----------------------------------------------------

    file_sections = []

    for item in files:

        file_sections.append(
            (
                f"\n===== FILE: {item.get('path', '')} =====\n"
                f"{item.get('content', '')}\n"
                "===== END FILE =====\n"
            )
        )

    planning_prompt = f"""
You are a lightweight software execution planner.

ORIGINAL USER REQUEST:

{user_prompt}

TARGET PROJECT:

{project_path}

PROJECT TREE:

{execution_context.get("tree", "")}

ROOT EXECUTION FILES:

{"".join(file_sections) or "None were readable."}

Choose exactly ONE command that best satisfies the user's request using the
project's existing environment.

RULES:

1. Do not install packages, browsers, dependencies, plugins, runtimes, or
   system software unless the user explicitly requested installation.
2. Do not create, edit, delete, or modify project files.
3. Prefer an existing project script or standard non-installing test command.
4. Do not use cd. The application supplies cwd separately.
5. Do not chain commands.
6. If evidence is insufficient, return an empty command.
7. Return ONLY valid JSON:

{{
  "command": "single command here",
  "cwd": "{project_path}",
  "reason": "short reason"
}}
"""

    response = llm.invoke(
        planning_prompt
    )

    response_text = clean_possible_json(
        extract_response_text(
            response
        )
    )

    try:

        plan = json.loads(
            response_text
        )

    except Exception as error:

        raise ValueError(
            "Execution planner returned invalid JSON: "
            f"{error}"
        )

    return {
        "command": str(
            plan.get(
                "command",
                "",
            )
            or ""
        ).strip(),
        "cwd": str(
            plan.get(
                "cwd",
                project_path,
            )
            or project_path
        ).strip(),
        "reason": str(
            plan.get(
                "reason",
                "",
            )
            or ""
        ).strip(),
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
    """Recover the most recent generation request for a completion turn."""

    candidates = []

    for item in (
        chat_history
        or []
    ):
        if item.get("role") != "user":
            continue

        content = str(
            item.get("content", "")
            or ""
        ).strip()

        lower = content.lower()

        if (
            any(v in lower for v in ["generate", "create", "build", "scaffold"])
            and any(t in lower for t in ["framework", "project", "boilerplate", "codebase", "application"])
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
):
    """Infer a safe run/test command from the generated manifest itself."""

    files = manifest.get("files", []) or []
    by_name = {}

    for item in files:
        raw_path = str(item.get("path", ""))
        name = (
            ntpath.basename(raw_path)
            or Path(raw_path).name
        ).lower()
        by_name[name] = str(item.get("content", "") or "")

    package_text = by_name.get("package.json")

    if package_text:
        try:
            package_data = json.loads(package_text)
            scripts = package_data.get("scripts", {}) or {}

            if isinstance(scripts, dict):
                if str(scripts.get("test", "") or "").strip():
                    return "npm test"

                for script_name in ["start", "dev", "run"]:
                    if str(scripts.get(script_name, "") or "").strip():
                        return f"npm run {script_name}"
        except Exception:
            pass

    names = set(by_name)

    if "pom.xml" in names:
        return "mvn test"

    if (
        "build.gradle" in names
        or "build.gradle.kts" in names
    ):
        return "gradle test"

    if (
        "pyproject.toml" in names
        or "requirements.txt" in names
    ):
        return "pytest"

    return ""


def build_compound_post_generation_stages(
    user_prompt,
    manifest,
):
    """
    Build a small deterministic post-generation plan from explicit user intent.

    The planner stays generic. Technology-specific commands are used only when
    the user explicitly asked for that technology's setup action.
    """

    prompt = str(user_prompt or "").lower()
    stages = []

    files = manifest.get("files", []) or []
    names = {
        (
            ntpath.basename(str(item.get("path", "")))
            or Path(str(item.get("path", ""))).name
        ).lower()
        for item in files
    }

    wants_dependency_install = any(
        phrase in prompt
        for phrase in [
            "install dependencies",
            "install the dependencies",
            "install project's existing npm dependencies",
            "install the project's existing npm dependencies",
            "install npm dependencies",
            "install existing dependencies",
        ]
    )

    if wants_dependency_install:
        if "package.json" in names:
            stages.append(
                {
                    "kind": "command",
                    "command": "npm install",
                    "reason": "Install dependencies declared by package.json.",
                }
            )
        elif "requirements.txt" in names:
            stages.append(
                {
                    "kind": "command",
                    "command": "python -m pip install -r requirements.txt",
                    "reason": "Install dependencies declared by requirements.txt.",
                }
            )

    wants_playwright_browsers = (
        "playwright" in prompt
        and "browser" in prompt
        and "install" in prompt
    )

    if wants_playwright_browsers:
        stages.append(
            {
                "kind": "command",
                "command": "npx playwright install",
                "reason": "Install the Playwright browsers explicitly requested by the user.",
            }
        )

    wants_execution = any(
        phrase in prompt
        for phrase in [
            "run the complete test suite",
            "run the full test suite",
            "run the test suite",
            "run tests",
            "execute tests",
            "then run",
            "after generating",
        ]
    ) and any(
        token in prompt
        for token in ["run", "execute"]
    )

    if wants_execution:
        run_command = infer_generated_project_run_command(
            manifest
        )

        if run_command:
            stages.append(
                {
                    "kind": "execution",
                    "command": run_command,
                    "reason": "Execute the generated project's existing test/run script.",
                }
            )

    return stages


def continue_compound_workflow(
    llm,
    user_prompt,
    project_root,
    stages,
    stage_index=0,
    tools_used=None,
    approved_tool_result=None,
):
    """Continue a compound generation workflow across approval boundaries."""

    accumulated_tools = list(
        tools_used
        or []
    )

    current_index = int(
        stage_index
        or 0
    )

    if approved_tool_result is not None:
        if current_index <= 0:
            raise ValueError(
                "Compound workflow resume state is invalid."
            )

        previous_stage = stages[current_index - 1]

        accumulated_tools.append(
            {
                "tool_name": "run_command",
                "arguments": {
                    "command": previous_stage.get("command", ""),
                    "cwd": project_root,
                    "approved": True,
                },
                "result": approved_tool_result,
                "tool_engine": "python_compound_orchestrator",
            }
        )

        if (
            not isinstance(approved_tool_result, dict)
            or approved_tool_result.get("success") is not True
        ):
            summary = summarize_execution_once(
                llm=llm,
                user_prompt=user_prompt,
                execution_plan={
                    "command": previous_stage.get("command", ""),
                    "cwd": project_root,
                    "reason": previous_stage.get("reason", ""),
                },
                command_result=approved_tool_result,
            )

            return {
                "response": extract_response_text(summary),
                "tools_used": accumulated_tools,
                "pending_approval": None,
                "summary_response": summary,
                "completed": False,
            }

    while current_index < len(stages):
        stage = stages[current_index]
        command = validate_direct_execution_command(
            stage.get("command", "")
        )

        arguments = {
            "command": command,
            "cwd": project_root,
            "timeout": 120,
            "approved": False,
        }

        result = execute_tool(
            "run_command",
            arguments,
        )

        accumulated_tools.append(
            {
                "tool_name": "run_command",
                "arguments": {
                    "command": command,
                    "cwd": project_root,
                    "timeout": 120,
                },
                "result": result,
                "tool_engine": "python_compound_orchestrator",
            }
        )

        if (
            isinstance(result, dict)
            and result.get("approval_required") is True
        ):
            return {
                "response": (
                    f"The next required command needs your approval: {command}"
                ),
                "tools_used": accumulated_tools,
                "pending_approval": {
                    "type": "command",
                    "command": command,
                    "cwd": project_root,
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

        if (
            not isinstance(result, dict)
            or result.get("success") is not True
        ):
            summary = summarize_execution_once(
                llm=llm,
                user_prompt=user_prompt,
                execution_plan={
                    "command": command,
                    "cwd": project_root,
                    "reason": stage.get("reason", ""),
                },
                command_result=result,
            )

            return {
                "response": extract_response_text(summary),
                "tools_used": accumulated_tools,
                "pending_approval": None,
                "summary_response": summary,
                "completed": False,
            }

        if stage.get("kind") == "execution":
            summary = summarize_execution_once(
                llm=llm,
                user_prompt=user_prompt,
                execution_plan={
                    "command": command,
                    "cwd": project_root,
                    "reason": stage.get("reason", ""),
                },
                command_result=result,
            )

            response_text = extract_response_text(
                summary
            )

            current_index += 1

            if current_index >= len(stages):
                return {
                    "response": response_text,
                    "tools_used": accumulated_tools,
                    "pending_approval": None,
                    "summary_response": summary,
                    "completed": True,
                }

        current_index += 1

    return {
        "response": "All requested post-generation stages completed successfully.",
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

    return any(
        term in prompt
        for term in tool_terms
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
                            "workspace, or terminal. Use one of the native tools "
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
                            "workspace, or terminal.\n\n"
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
            "directory directly as cwd. Never run cd before the command.\n\n"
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