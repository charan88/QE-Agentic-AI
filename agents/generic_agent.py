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
        " containing ",
        " inside it ",
        " for ",
        " with ",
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

    match = re.search(
        (
            r'(?:search|find)\s+'
            r'(?:the\s+)?(?:files|code|workspace|folder)?'
            r'\s*(?:for|containing)\s+'
            r'["\']?(?P<query>.+?)["\']?'
            r'\s+(?:inside|in)\s+'
            r'(?P<path>[A-Za-z]:\\.+)$'
        ),
        prompt,
        flags=(
            re.IGNORECASE
            | re.DOTALL
        ),
    )

    if not match:
        return None

    query = (
        match.group(
            "query"
        )
        .strip()
        .strip('"')
        .strip("'")
    )

    path = clean_user_path(
        match.group(
            "path"
        )
    )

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

    if result.get(
        "error"
    ):

        return build_direct_result(
            (
                "The file search could not be completed:\n\n"
                f"{serialize_tool_result(result)}"
            ),
            tools_used,
        )

    matches = result.get(
        "matches",
        [],
    )

    if matches:

        response = (
            f"Files containing `{query}`:\n\n"
            + "\n".join(
                f"- `{item}`"
                for item in matches
            )
        )

    else:

        response = (
            f"No matching files were found for `{query}` "
            f"inside `{path}`."
        )

    return build_direct_result(
        response,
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

MAX_TOOL_ITERATIONS = 20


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

    bound_llm = llm.bind_tools(
        native_tools,
        tool_choice="auto",
    )

    tool_retry_attempted = False

    for _ in range(
        MAX_TOOL_ITERATIONS
    ):

        response = bound_llm.invoke(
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

            return {
                "response": response,
                "tools_used": tools_used,
                "pending_approval": None,
                "tool_engine": "native",
            }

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
        )

    except Exception as error:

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
    # SKILL ROUTING
    # =====================================================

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
        "tool_engine": tool_engine,
    }