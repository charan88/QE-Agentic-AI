import json
import ast as py_ast
import re
import ntpath
import queue
import threading
import time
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

GENERIC_AGENT_VERSION = "v26.2.7-debug-command-guard"



# =========================================================
# V25.1 LLM CALL SAFETY
# =========================================================
# A provider/network call must not be able to block the Streamlit request
# forever. The worker is daemonized so a timed-out provider call cannot keep
# the Python process alive during shutdown. Generation code treats this as a
# resumable provider failure and does NOT automatically spend another retry.
LLM_INVOKE_TIMEOUT_SECONDS = 120


class LLMInvocationTimeoutError(TimeoutError):
    """Raised when one LLM invocation exceeds the bounded wait time."""


class WholeFileTooLargeError(ValueError):
    """Raised only when evidence indicates one complete file exceeded output capacity."""


class TruncatedFileOutputError(WholeFileTooLargeError):
    """Raised when a provider returned a usable but incomplete file body.

    partial_content preserves the generated prefix so a bounded continuation
    call can finish the file without restarting a large workspace-edit loop.
    """

    def __init__(
        self,
        message,
        partial_content="",
    ):
        super().__init__(message)
        self.partial_content = str(
            partial_content
            or ""
        )


def _invoke_llm_with_timeout(
    llm,
    payload,
    timeout_seconds=LLM_INVOKE_TIMEOUT_SECONDS,
):
    """Invoke any LangChain chat model with a bounded wall-clock wait.

    The underlying provider SDK may not expose a uniform timeout option across
    OpenRouter, Groq, Gemini, and future providers. This wrapper therefore
    provides a provider-neutral guard at the orchestration layer.
    """

    result_queue = queue.Queue(maxsize=1)

    def _worker():
        try:
            result_queue.put(("result", llm.invoke(payload)))
        except BaseException as error:  # preserve provider exception type
            result_queue.put(("error", error))

    worker = threading.Thread(
        target=_worker,
        name="qe-llm-invoke",
        daemon=True,
    )
    worker.start()

    try:
        kind, value = result_queue.get(timeout=float(timeout_seconds))
    except queue.Empty as error:
        raise LLMInvocationTimeoutError(
            f"LLM invocation exceeded {timeout_seconds} seconds. "
            "The current work remains resumable; no automatic retry was started."
        ) from error

    if kind == "error":
        raise value

    return value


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
# V25.2 DIRECT ROUTER COMPOUND-REQUEST GUARD
# =========================================================

def _direct_filesystem_request_is_simple(
    user_prompt,
    pre_routed_mode,
):
    """
    Return True only when the direct filesystem router can satisfy the WHOLE
    request by itself.

    v25.1 allowed a phrase such as "inspect repository" inside a much larger
    resume/generation request to short-circuit the complete workflow. v25.2
    pre-routes first and never lets a one-step filesystem shortcut hijack bulk
    generation/completion/debugging/direct-execution workflows.

    Simple explicit filesystem commands still retain the fast path.
    """

    prompt = str(user_prompt or "").strip()
    lower = prompt.lower()

    if not prompt:
        return False

    if pre_routed_mode in {
        EXECUTION_MODE_BULK_GENERATION,
        EXECUTION_MODE_BULK_COMPLETION,
        EXECUTION_MODE_DEBUGGING,
        EXECUTION_MODE_DIRECT_EXECUTION,
    }:
        return False

    # These signals mean the filesystem operation is only one step in a larger
    # workflow and must not be returned as the final result.
    compound_signals = [
        " resume ",
        " continue ",
        " then ",
        " before ",
        " after ",
        " and generate ",
        " and create ",
        " and validate ",
        " and run ",
        " and execute ",
        " and install ",
        " and fix ",
        " and repair ",
        " and update ",
        " and modify ",
        " and compare ",
        " and summarize ",
        " and analyse ",
        " and analyze ",
        " and tell me whether ",
        " and tell me if ",
        " remaining files",
        "missing files",
        "_qe_generation_state.json",
    ]

    padded = f" {lower} "

    if any(signal in padded for signal in compound_signals):
        return False

    # Long tool-loop/inspection prompts are much more likely to be compound
    # requests than a single read/list/search/tree/create operation.
    if (
        pre_routed_mode in {
            EXECUTION_MODE_TOOL_LOOP,
            EXECUTION_MODE_BULK_INSPECTION,
        }
        and len(prompt.split()) > 45
    ):
        return False

    return True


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



def _native_command_is_long_running(
    command,
):
    """
    Detect common foreground server/dev commands issued by the native tool loop.

    This is intentionally generic runtime behavior, not framework-specific
    project logic. A synchronous terminal wrapper must not wait forever on
    commands whose normal success condition is to remain alive.
    """

    value = str(
        command
        or ""
    ).strip().lower()

    if not value:
        return False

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


def _build_native_detached_windows_command(
    command,
    cwd,
):
    """
    Detach one long-running native command on Windows.

    The existing terminal tool is synchronous. Start-Process lets the
    approval-controlled launch command return while the service remains alive.
    """

    command = str(
        command
        or ""
    ).strip()

    cwd = str(
        cwd
        or "."
    ).strip()

    if not command:
        return command

    def ps_quote(value):
        return str(value).replace(
            "'",
            "''",
        )

    # Use cmd.exe for shell shims and compound executable resolution such as
    # npm/npx. This mirrors the already-proven compound generation launcher.
    return (
        'powershell -NoProfile -Command '
        f'"Start-Process -FilePath \'cmd.exe\' '
        f'-ArgumentList \'/c {ps_quote(command)}\' '
        f'-WorkingDirectory \'{ps_quote(cwd)}\'"'
    )


def native_run_command(
    command,
    timeout=60,
    cwd=None,
):

    original_command = str(
        command
        or ""
    ).strip()

    executed_command = original_command
    detached = False

    # Native debugging/tool-loop commands used to execute foreground dev
    # servers synchronously, which caused the UI to appear stuck until timeout.
    # Convert recognized long-running launch commands to an approval-controlled
    # detached Start-Process invocation.
    if (
        cwd
        and _native_command_is_long_running(
            original_command
        )
        and not original_command.lower().startswith(
            "powershell -noprofile -command"
        )
    ):
        executed_command = _build_native_detached_windows_command(
            command=original_command,
            cwd=cwd,
        )
        detached = True

    # The model can never self-approve a protected command.
    # Explicit approval remains in the Streamlit UI.
    result = execute_tool(
        "run_command",
        {
            "command": executed_command,
            "timeout": timeout,
            "cwd": cwd,
            "approved": False,
        },
    )

    if isinstance(
        result,
        dict,
    ):
        result = dict(
            result
        )
        result.setdefault(
            "original_command",
            original_command,
        )
        result.setdefault(
            "executed_command",
            executed_command,
        )
        result.setdefault(
            "detached",
            detached,
        )

    return result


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

def build_native_tools(
    allowed_names=None,
):

    tools = [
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

    if allowed_names is None:
        return tools

    allowed = {str(name) for name in allowed_names}
    return [tool for tool in tools if tool.name in allowed]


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
EXECUTION_MODE_DEBUGGING = "debugging"
EXECUTION_MODE_TOOL_LOOP = "tool_loop"



# =========================================================
# GENERIC EXECUTION MODE ROUTER
# =========================================================


def _parse_semantic_routing_response(
    response_text,
):
    """Parse the first valid semantic-routing JSON object.

    v26.1 is intentionally tolerant of provider formatting noise. Some models
    return a correct JSON object followed by commentary, which makes
    ``json.loads`` fail with ``Extra data``. Use JSONDecoder.raw_decode from
    each object start so the first complete object is accepted while trailing
    prose is ignored. Python still validates the selected execution mode later.
    """

    raw = str(response_text or "").strip()

    if not raw:
        raise ValueError(
            "Semantic routing planner returned an empty response."
        )

    fenced = re.fullmatch(
        r"```(?:json)?\s*\n?(.*?)\n?```",
        raw,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if fenced:
        raw = fenced.group(1).strip()

    decoder = json.JSONDecoder()
    errors = []

    # Fast path: strict JSON only.
    try:
        payload = json.loads(raw)
        if isinstance(payload, dict):
            return payload
        errors.append("strict JSON value was not an object")
    except Exception as error:
        errors.append(f"strict: {error}")

    # Resilient path: accept the first complete JSON object and ignore any
    # provider commentary before/after it. raw_decode stops exactly where the
    # first JSON value ends, avoiding the v26.0 ``Extra data`` failure.
    for match in re.finditer(r"\{", raw):
        candidate = raw[match.start():]
        try:
            payload, _end_index = decoder.raw_decode(candidate)
        except Exception as error:
            errors.append(f"raw_decode@{match.start()}: {error}")
            continue

        if isinstance(payload, dict):
            return payload

        errors.append(
            f"raw_decode@{match.start()} produced a non-object JSON value"
        )

    diagnostic = "; ".join(errors[-4:]) or "no JSON object found"
    raise ValueError(
        "Semantic routing planner returned invalid JSON: "
        f"{diagnostic}"
    )

def _semantic_router_history_context(
    chat_history,
    max_messages=4,
    max_chars=1600,
):
    """Bound recent conversation so references such as 'continue it' can be resolved."""

    selected = []
    for item in list(chat_history or [])[-max_messages:]:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role", "") or "").strip().lower()
        content = str(item.get("content", "") or "").strip()
        if role not in {"user", "assistant"} or not content:
            continue
        selected.append(f"{role.upper()}: {content}")

    rendered = "\n\n".join(selected)
    if len(rendered) <= max_chars:
        return rendered
    return rendered[-max_chars:]


def _conservative_execution_mode_fallback(
    enable_tools=True,
):
    """Never guess a generation mode when semantic routing itself fails."""

    if enable_tools:
        return EXECUTION_MODE_TOOL_LOOP
    return EXECUTION_MODE_CHAT


def plan_execution_mode_semantically(
    llm,
    user_prompt,
    enable_tools=True,
    chat_history=None,
):
    """Let the selected LLM choose intent; Python validates and dispatches."""

    prompt = str(user_prompt or "").strip()
    if not prompt:
        return {
            "execution_mode": EXECUTION_MODE_CHAT,
            "intent": "empty_input",
            "needs_tools": False,
            "confidence": 1.0,
            "reason": "No user request was supplied.",
            "routing_method": "semantic_planner",
            "planner_response": None,
        }

    if not enable_tools:
        return {
            "execution_mode": EXECUTION_MODE_CHAT,
            "intent": "conversation_without_tools",
            "needs_tools": False,
            "confidence": 1.0,
            "reason": "Tool use is disabled for this request.",
            "routing_method": "semantic_planner",
            "planner_response": None,
        }

    history_context = _semantic_router_history_context(chat_history)
    configured_mcp_aliases = get_enabled_mcp_aliases()

    # Routing only needs the semantic objective, not every implementation detail
    # in a long coding/debugging request. Bound it independently of the later
    # execution context so an 8K TPM provider cannot fail before routing.
    router_request = str(prompt)
    if len(router_request) > 2200:
        marker = "\n...[routing request middle truncated by v26.2.3 TPM guard]...\n"
        usable = 2200 - len(marker)
        head = int(usable * 0.65)
        tail = usable - head
        router_request = router_request[:head] + marker + router_request[-tail:]

    planner_prompt = f"""
You are the semantic routing planner for a general-purpose coding/QE agent.

Your only job is to understand the USER'S CURRENT INTENT and choose the most
appropriate existing execution engine. Do NOT solve the task and do NOT call tools.

CURRENT USER REQUEST:
{router_request}

RECENT CONVERSATION CONTEXT:
{history_context or "None"}

AVAILABLE MCP SERVER ALIASES:
{json.dumps(configured_mcp_aliases, ensure_ascii=False)}

AVAILABLE EXECUTION MODES:

1. chat
   Normal reasoning/conversation with no filesystem, terminal, repository, or MCP interaction.

2. bulk_generation
   Create a NEW substantial multi-file software artifact/project, or intentionally
   regenerate/replace an entire project. Uses the existing manifest-first incremental generator.

3. bulk_completion
   Continue/resume an ALREADY STARTED incremental project generation with unfinished planned files.
   This is generation-resume, not repair of an existing completed project.

4. bulk_inspection
   Read-only inspection/review/assessment of an existing repository/project.

5. direct_execution
   A simple finite command/run request where one controlled execution is enough.

6. debugging
   Diagnose AND repair an EXISTING project/regression/packaging/runtime/code problem
   using evidence, targeted edits, and post-edit validation.

7. tool_loop
   Iterative filesystem/terminal/MCP work that does not fit the specialized modes above.

ROUTING PRINCIPLES:
- Route by meaning and current objective, NOT by keyword counts.
- Respect negation and constraints. "Do not regenerate" is authoritative.
- Mentions of files, folders, skills, manifests, architecture, or generation history do NOT
  by themselves imply bulk_generation.
- Existing-project diagnose+repair => debugging, even if the prompt describes desired artifacts.
- New substantial multi-file creation => bulk_generation.
- Resume unfinished incremental generation => bulk_completion.
- Existing-project read-only review => bulk_inspection.
- One finite execution => direct_execution.
- MCP or other iterative machine interaction => tool_loop.
- If uncertain between broad generation and an existing-project mode, choose the safer
  non-generation mode.
- You cannot grant permissions. Python workspace and terminal policy remains authoritative.

Return ONLY valid JSON:
{{
  "execution_mode": "chat|bulk_generation|bulk_completion|bulk_inspection|direct_execution|debugging|tool_loop",
  "intent": "short semantic intent label",
  "needs_tools": true,
  "confidence": 0.0,
  "reason": "one concise sentence"
}}
"""

    try:
        response = _invoke_llm_with_timeout(llm, planner_prompt)
        payload = _parse_semantic_routing_response(
            extract_response_text(response)
        )

        allowed_modes = {
            EXECUTION_MODE_CHAT,
            EXECUTION_MODE_BULK_GENERATION,
            EXECUTION_MODE_BULK_COMPLETION,
            EXECUTION_MODE_BULK_INSPECTION,
            EXECUTION_MODE_DIRECT_EXECUTION,
            EXECUTION_MODE_DEBUGGING,
            EXECUTION_MODE_TOOL_LOOP,
        }
        execution_mode = str(
            payload.get("execution_mode", "") or ""
        ).strip().lower()
        if execution_mode not in allowed_modes:
            raise ValueError(
                f"Unsupported semantic execution mode: {execution_mode!r}"
            )

        needs_tools = bool(
            payload.get(
                "needs_tools",
                execution_mode != EXECUTION_MODE_CHAT,
            )
        )
        if execution_mode != EXECUTION_MODE_CHAT:
            needs_tools = True

        try:
            confidence = float(payload.get("confidence", 0.0))
        except Exception:
            confidence = 0.0
        confidence = max(0.0, min(1.0, confidence))

        return {
            "execution_mode": execution_mode,
            "intent": str(payload.get("intent", "") or "").strip(),
            "needs_tools": needs_tools,
            "confidence": confidence,
            "reason": str(payload.get("reason", "") or "").strip(),
            "routing_method": "semantic_planner",
            "planner_response": response,
        }

    except Exception as error:
        fallback_mode = _conservative_execution_mode_fallback(
            enable_tools=enable_tools,
        )
        print(
            "Semantic routing planner failed; using conservative fallback:",
            fallback_mode,
            "| error:",
            str(error)[:700],
        )
        return {
            "execution_mode": fallback_mode,
            "intent": "routing_fallback",
            "needs_tools": bool(enable_tools),
            "confidence": 0.0,
            "reason": (
                "The semantic planner was unavailable or invalid; using the conservative "
                "non-generation fallback."
            ),
            "routing_method": "conservative_fallback",
            "routing_error": str(error),
            "planner_response": None,
        }


def select_execution_mode(
    user_prompt,
    enable_tools=True,
    llm=None,
    chat_history=None,
):
    """Compatibility wrapper around v26 semantic routing."""

    if llm is None:
        return _conservative_execution_mode_fallback(
            enable_tools=enable_tools,
        )

    decision = plan_execution_mode_semantically(
        llm=llm,
        user_prompt=user_prompt,
        enable_tools=enable_tools,
        chat_history=chat_history,
    )
    return decision["execution_mode"]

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

    response = _invoke_llm_with_timeout(llm, 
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

    response = _invoke_llm_with_timeout(llm, planning_prompt)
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

    return _invoke_llm_with_timeout(llm, 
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
# V24 EVIDENCE-DRIVEN DEBUGGING HELPERS
# =========================================================

def extract_debug_target(
    user_prompt,
):
    """Resolve the existing workspace targeted by a debug/repair request."""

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

    return "."


def collect_debug_preflight(
    project_path,
):
    """
    Collect small deterministic evidence BEFORE the LLM starts debugging.

    Most important: inspect the local Git delta when available. If the
    workspace is not a Git repository, that fact is preserved as evidence and
    the model must reproduce/trace the current failure instead of inventing a
    "recent change".
    """

    tools_used = []
    evidence = {
        "project_path": project_path,
        "tree": "",
        "git_status": None,
        "git_diff": None,
        "git_diff_cached": None,
    }

    tree_arguments = {
        "path": project_path,
        "max_depth": 4,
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
            "tool_engine": "python_debug_preflight",
        }
    )

    if (
        not isinstance(tree_result, dict)
        or tree_result.get("error")
        or tree_result.get("success") is False
    ):
        raise ValueError(
            "The debug target could not be inspected: "
            f"{serialize_tool_result(tree_result)}"
        )

    evidence["tree"] = str(
        tree_result.get(
            "tree",
            "",
        )
        or ""
    )[:6000]

    # Git commands are read-only evidence. A non-Git workspace is not an error
    # for the debugging workflow; the command result simply proves that Git
    # delta evidence is unavailable.
    git_commands = [
        ("git_status", "git status --short"),
        ("git_diff", "git diff -- ."),
        ("git_diff_cached", "git diff --cached -- ."),
    ]

    for key, command in git_commands:
        arguments = {
            "command": command,
            "cwd": project_path,
            "timeout": 30,
            "approved": False,
        }

        result = execute_tool(
            "run_command",
            arguments,
        )

        tools_used.append(
            {
                "tool_name": "run_command",
                "arguments": {
                    "command": command,
                    "cwd": project_path,
                    "timeout": 30,
                    "stage_kind": "debug_preflight",
                },
                "result": result,
                "tool_engine": "python_debug_preflight",
            }
        )

        evidence[key] = result

    return {
        "evidence": evidence,
        "tools_used": tools_used,
    }


def format_debug_preflight_evidence(
    preflight,
):
    """Render a deliberately small preflight packet for low-TPM models.

    v26.2 keeps the evidence that matters for the first debugging decision,
    but does not repeat a many-thousand-character repository dump in every
    model request. The agent can read/search exact files with tools when needed.
    """

    evidence = (
        preflight.get(
            "evidence",
            {},
        )
        if isinstance(preflight, dict)
        else {}
    )

    def compact_result(value, max_chars=1800):
        rendered = serialize_tool_result(value)
        if len(rendered) <= max_chars:
            return rendered
        head = max_chars // 2
        tail = max_chars - head
        return (
            rendered[:head]
            + "\n...[debug evidence middle truncated]...\n"
            + rendered[-tail:]
        )

    tree = str(evidence.get("tree", "") or "")
    if len(tree) > 1100:
        tree = tree[:1100] + "\n...[project tree truncated; use repository_tree/read_file for detail]..."

    return (
        "TARGET WORKSPACE:\n"
        f"{evidence.get('project_path', '.')}\n\n"
        "PROJECT TREE (bounded):\n"
        f"{tree}\n\n"
        "GIT STATUS --SHORT:\n"
        f"{compact_result(evidence.get('git_status'), 500)}\n\n"
        "GIT DIFF (UNSTAGED, bounded):\n"
        f"{compact_result(evidence.get('git_diff'), 700)}\n\n"
        "GIT DIFF (STAGED, bounded):\n"
        f"{compact_result(evidence.get('git_diff_cached'), 500)}"
    )


DEBUG_NATIVE_TOOL_NAMES = {
    "repository_tree",
    "read_file",
    "search_files",
    "replace_in_file",
    "write_file",
    "run_command",
}

DEBUG_MAX_CHAT_HISTORY_CHARS = 500
DEBUG_MAX_USER_PROMPT_CHARS = 2200
DEBUG_MAX_TOOL_RESULT_CHARS = 2800
DEBUG_OLD_TOOL_RESULT_CHARS = 500


def _bounded_debug_user_prompt(user_prompt):
    """Bound the current debugging request before the native tool call.

    The semantic objective normally lives at the beginning and explicit safety/
    completion constraints often live at the end. Preserve both. The complete
    original prompt is still available to deterministic orchestration/state; this
    helper only limits the text sent to low-TPM debugging model calls.
    """

    value = str(user_prompt or "").strip()
    if len(value) <= DEBUG_MAX_USER_PROMPT_CHARS:
        return value

    marker = "\n\n...[current debugging request middle truncated by v26.2.3 TPM guard]...\n\n"
    usable = max(0, DEBUG_MAX_USER_PROMPT_CHARS - len(marker))
    head = int(usable * 0.62)
    tail = usable - head
    return value[:head] + marker + value[-tail:]

# v26.2.1 approval-resume budgets. The initial debugging request is already
# compact in v26.2; these limits target the separate post-approval request,
# where replaying the full native transcript could still exceed an 8K TPM tier.
DEBUG_RESUME_ORIGINAL_REQUEST_CHARS = 2200
DEBUG_RESUME_COMMAND_RESULT_CHARS = 1800
DEBUG_RESUME_LEDGER_CHARS = 2400
DEBUG_RESUME_SYSTEM_CHARS = 2200

DEBUG_RESUME_NATIVE_TOOL_NAMES = {
    "repository_tree",
    "read_file",
    "search_files",
    "replace_in_file",
    "write_file",
    "run_command",
}

# v26.2.7 debugging command guard. The LLM must not drift outside the project
# being repaired or repeatedly ask the user to approve the same failed
# diagnostic command. File/directory inspection belongs to native filesystem
# tools, not shell/Python one-liners.
DEBUG_FILE_INSPECTION_COMMAND_SIGNALS = (
    "type ",
    "get-content ",
    "cat ",
    "more ",
    "os.walk(",
    "os.path.getsize(",
    "pathlib.path(",
    "open(r'",
    'open(r"',
    "read_text(",
    "read_bytes(",
)


def _normalize_windows_compare_path(value):
    """Normalize a Windows path for containment/equality checks."""

    value = str(value or "").strip().strip('"').strip("'")
    if not value:
        return ""
    return ntpath.normcase(ntpath.normpath(value))


def _debug_target_from_request(debug_original_request):
    """Resolve the authoritative existing-project root for debugging commands."""

    target = str(extract_debug_target(debug_original_request) or ".").strip()
    if re.match(r"^[A-Za-z]:\\", target):
        return ntpath.normpath(target)
    return target


def _normalize_debug_run_cwd(requested_cwd, debug_original_request):
    """Keep debugging terminal commands inside the requested project root.

    A model-supplied drive root such as ``D:\\`` must never replace the actual
    debug target ``D:\\QE Accelerator\\...``. Relative cwd values are resolved
    beneath the target. Absolute subdirectories inside the target are allowed.
    """

    target = _debug_target_from_request(debug_original_request)
    requested = str(requested_cwd or "").strip().strip('"').strip("'")

    if not re.match(r"^[A-Za-z]:\\", target):
        return requested or target or "."

    target_cmp = _normalize_windows_compare_path(target)

    if not requested or requested in {".", ".\\", "./"}:
        return target

    if re.match(r"^[A-Za-z]:\\", requested):
        requested_norm = ntpath.normpath(requested)
        requested_cmp = _normalize_windows_compare_path(requested_norm)
        target_prefix = target_cmp.rstrip("\\") + "\\"
        if requested_cmp == target_cmp or requested_cmp.startswith(target_prefix):
            return requested_norm

        print(
            "V26.2.7 corrected debugging cwd:",
            requested,
            "->",
            target,
        )
        return target

    candidate = ntpath.normpath(ntpath.join(target, requested))
    candidate_cmp = _normalize_windows_compare_path(candidate)
    target_prefix = target_cmp.rstrip("\\") + "\\"
    if candidate_cmp == target_cmp or candidate_cmp.startswith(target_prefix):
        return candidate

    print(
        "V26.2.7 rejected escaping debugging cwd:",
        requested,
        "->",
        target,
    )
    return target


def _debug_command_is_filesystem_inspection(command):
    """Detect shell/Python diagnostics that duplicate native filesystem tools."""

    value = _normalize_validation_command(command)
    if not value:
        return False

    # Explicit file/directory shell readers should use read_file/repository_tree.
    if value.startswith(("type ", "get-content ", "cat ", "more ", "dir ")):
        return True

    # Python one-liners used only to walk/read/stat files are a common source of
    # approval loops and console-encoding failures. Keep Python execution for
    # actual imports/tests/validation, not filesystem discovery.
    if value.startswith("python -c ") or value.startswith("python3 -c "):
        return any(signal in value for signal in DEBUG_FILE_INSPECTION_COMMAND_SIGNALS)

    return False


def _debug_repeated_failed_command_without_change(tools_used, command, cwd):
    """Return True if the same failed command is being retried with no edit since.

    Re-running a failed validation AFTER a write/replace is required and remains
    allowed. Repeating the same failed diagnostic without any intervening
    mutation is blocked locally so it cannot create an approval loop.
    """

    normalized_command = _normalize_validation_command(command)
    normalized_cwd = _normalize_windows_compare_path(cwd)
    records = list(tools_used or [])

    last_match_index = None
    last_match_failed = False

    for index, item in enumerate(records):
        if not isinstance(item, dict) or item.get("tool_name") != "run_command":
            continue
        args = item.get("arguments", {}) or {}
        if _normalize_validation_command(args.get("command", "")) != normalized_command:
            continue
        if _normalize_windows_compare_path(args.get("cwd")) != normalized_cwd:
            continue
        result = item.get("result", {})
        if isinstance(result, dict) and result.get("approval_required") is True:
            continue
        last_match_index = index
        last_match_failed = _result_failed(result)

    if last_match_index is None or not last_match_failed:
        return False

    mutation_after = any(
        isinstance(item, dict)
        and item.get("tool_name") in {"write_file", "replace_in_file"}
        for item in records[last_match_index + 1:]
    )

    return not mutation_after

# v26.2.5 bounded multi-segment debugging. One native segment retains the
# existing MAX_TOOL_ITERATIONS ceiling. If that ceiling is reached while the
# deterministic debugging evidence gate still says the repair is incomplete,
# Python starts a fresh compact segment instead of asking the model to summarize
# and stop. This avoids both premature termination and unbounded transcript growth.
DEBUG_MAX_SEGMENTS = 3
DEBUG_SEGMENT_ORIGINAL_REQUEST_CHARS = 2200
DEBUG_SEGMENT_LEDGER_CHARS = 2400
DEBUG_SEGMENT_SYSTEM_CHARS = 2300
DEBUG_SEGMENT_USER_CHARS = 2600


def _bounded_debug_chat_history(chat_history):
    """Keep only recent conversational context needed to resolve references."""

    selected = []
    total = 0

    for item in reversed(list(chat_history or [])):
        if not isinstance(item, dict):
            continue

        role = str(item.get("role", "") or "").strip().lower()
        if role not in {"user", "assistant"}:
            continue

        content = str(item.get("content", "") or "").strip()
        if not content:
            continue

        remaining = DEBUG_MAX_CHAT_HISTORY_CHARS - total
        if remaining <= 0:
            break

        if len(content) > remaining:
            content = content[-remaining:]

        selected.append({"role": role, "content": content})
        total += len(content)

        if len(selected) >= 2:
            break

    return list(reversed(selected))


def _compact_debug_tool_result(tool_name, result, max_chars=DEBUG_MAX_TOOL_RESULT_CHARS):
    """Bound tool evidence sent back to the model while retaining full tools_used."""

    if not isinstance(result, dict):
        rendered = serialize_tool_result(result)
    else:
        compact = dict(result)

        # Large file/terminal bodies dominate TPM. Preserve head + tail so
        # imports/errors and final summaries remain visible.
        for key in ("content", "stdout", "stderr", "tree"):
            value = compact.get(key)
            if not isinstance(value, str) or len(value) <= max_chars:
                continue
            head = max_chars // 2
            tail = max_chars - head
            compact[key] = (
                value[:head]
                + f"\n...[{tool_name} {key} middle truncated by v26.2]...\n"
                + value[-tail:]
            )

        rendered = serialize_tool_result(compact)

    if len(rendered) <= max_chars + 1200:
        return rendered

    head = (max_chars + 1200) // 2
    tail = (max_chars + 1200) - head
    return (
        rendered[:head]
        + "\n...[tool result payload truncated by v26.2]...\n"
        + rendered[-tail:]
    )


def _compact_debug_message_payload(messages):
    """Shrink old conversational/tool bodies without breaking tool-call IDs.

    All message objects stay in order, so LangChain/provider tool-call pairing
    remains valid. Only older text payloads are shortened.
    """

    source = list(messages or [])
    # v26.2.4: low-TPM tiers can fail even on short transcripts when a recent
    # read/terminal result is large. Compact by content size, not message count.
    keep_from = max(1, len(source) - 4)
    compacted = []

    for index, message in enumerate(source):
        if index == 0 or index >= keep_from:
            compacted.append(message)
            continue

        content = str(getattr(message, "content", "") or "")
        limit = DEBUG_OLD_TOOL_RESULT_CHARS if isinstance(message, ToolMessage) else 600

        if len(content) <= limit:
            compacted.append(message)
            continue

        shortened = content[: limit // 2] + "\n...[older context truncated]...\n" + content[-(limit // 2):]

        if hasattr(message, "model_copy"):
            compacted.append(message.model_copy(update={"content": shortened}))
        else:
            try:
                compacted.append(message.copy(update={"content": shortened}))
            except Exception:
                compacted.append(message)

    return compacted


def _compact_debug_resume_result(result, max_chars=DEBUG_RESUME_COMMAND_RESULT_CHARS):
    """Render the approved command result without replaying a huge terminal body."""

    rendered = serialize_tool_result(result)
    if len(rendered) <= max_chars:
        return rendered

    head = max_chars // 2
    tail = max_chars - head
    return (
        rendered[:head]
        + "\n...[approved command result middle truncated by v26.2.1]...\n"
        + rendered[-tail:]
    )


def _debug_resume_original_request(messages):
    """Recover the current user objective from the pre-approval transcript.

    We stop at the first assistant tool-call turn and use the last HumanMessage
    before it. This avoids mistaking later orchestration nudges such as
    "Continue the ORIGINAL user request" for the user's actual request.
    """

    candidate = ""

    for message in list(messages or []):
        if isinstance(message, AIMessage) and (
            getattr(message, "tool_calls", None)
            or getattr(message, "additional_kwargs", {}).get("tool_calls")
        ):
            break

        if isinstance(message, HumanMessage):
            content = str(getattr(message, "content", "") or "").strip()
            if content:
                candidate = content

    if not candidate:
        for message in reversed(list(messages or [])):
            if not isinstance(message, HumanMessage):
                continue
            content = str(getattr(message, "content", "") or "").strip()
            if not content:
                continue
            if content.lower().startswith("continue the original user request"):
                continue
            candidate = content
            break

    return _truncate_context_text(
        candidate,
        DEBUG_RESUME_ORIGINAL_REQUEST_CHARS,
        label="debug resume original request",
    )


def _debug_resume_evidence_ledger(tools_used):
    """Build a tiny deterministic ledger from full internal tool evidence.

    Full tool results remain in ``tools_used`` for validation truth. Only this
    compact projection is shown to the model after approval.
    """

    lines = []

    for item in list(tools_used or [])[-14:]:
        if not isinstance(item, dict):
            continue

        tool_name = str(item.get("tool_name", "") or "")
        arguments = item.get("arguments", {}) or {}
        result = item.get("result", {})

        if tool_name == "run_command":
            subject = str(arguments.get("command", "") or "")
            cwd = str(arguments.get("cwd", "") or "")
            subject = f"{subject} | cwd={cwd}" if cwd else subject
        elif tool_name in {"read_file", "write_file", "replace_in_file"}:
            subject = str(arguments.get("path", "") or "")
        elif tool_name == "search_files":
            subject = (
                f"{arguments.get('query', '')} | path={arguments.get('path', '.')}"
            )
        elif tool_name in {"repository_tree", "repo_tree", "list_directory"}:
            subject = str(arguments.get("path", ".") or ".")
        else:
            subject = ""

        if isinstance(result, dict):
            if result.get("approval_required") is True:
                status = "approval_required"
            elif _result_failed(result):
                status = "failed"
            elif _result_success(result):
                status = "success"
            else:
                status = "observed"

            detail = str(
                result.get("error")
                or result.get("stderr")
                or result.get("message")
                or ""
            ).strip()
        else:
            status = "observed"
            detail = ""

        if detail:
            detail = _truncate_context_text(detail, 280, "debug resume evidence")

        line = f"- {tool_name}: {status}"
        if subject:
            line += f" | {subject}"
        if detail:
            line += f" | {detail}"
        lines.append(line)

    rendered = "\n".join(lines) or "- No prior tool evidence was recorded."
    return _truncate_context_text(
        rendered,
        DEBUG_RESUME_LEDGER_CHARS,
        label="debug resume evidence ledger",
    )


def _build_compact_debug_resume_messages(
    previous_messages,
    resumed_tools_used,
    approved_tool_result,
    command="",
    cwd=None,
):
    """Rebuild a low-TPM debugging transcript after terminal approval.

    Do not replay prior read_file/tree/Git/tool bodies. The full evidence ledger
    is retained in Python, while the model receives the user objective, a compact
    action ledger, and the actual approved-command outcome. It can reread exact
    files if more evidence is needed.
    """

    original_request = _debug_resume_original_request(previous_messages)
    evidence_ledger = _debug_resume_evidence_ledger(resumed_tools_used)
    command_result = _compact_debug_resume_result(approved_tool_result)

    system_text = (
        "You are resuming an EXISTING-project debugging/repair workflow after "
        "the user approved one terminal command. Use actual evidence and the "
        "controlled tools; do not regenerate the project. The compact ledger "
        "below summarizes prior actions, while full validation truth remains "
        "enforced by Python. If more detail is needed, reread/search only the "
        "specific file. Use read_file/repository_tree/search_files for filesystem inspection, not terminal/Python inspection one-liners. Never repeat an unchanged failed command; change the evidence or repair first. Apply only evidence-backed minimal edits. Re-run the "
        "same relevant validation after a repair. Never claim PASS while a "
        "relevant test/compile/lint/build result remains unresolved. A missing "
        "validator package (for example 'No module named pytest') proves the "
        "validator is unavailable in the current environment; it does not by "
        "itself prove an application defect. Do not install dependencies unless "
        "the user explicitly approves an installation.\n\n"
        "PRIOR ACTION LEDGER:\n" + evidence_ledger
    )
    system_text = _truncate_context_text(
        system_text,
        DEBUG_RESUME_SYSTEM_CHARS,
        label="debug resume system",
    )

    resume_text = (
        "ORIGINAL USER REQUEST:\n"
        f"{original_request or 'Continue the existing debugging objective.'}\n\n"
        "APPROVED COMMAND THAT JUST FINISHED:\n"
        f"Command: {str(command or '').strip() or 'Unknown'}\n"
        f"Working directory: {str(cwd or '').strip() or 'Unknown'}\n\n"
        "ACTUAL APPROVED COMMAND RESULT:\n"
        f"{command_result}\n\n"
        "Continue from this evidence. Do not repeat completed work. If the "
        "command failed because a validation tool/dependency is unavailable, "
        "do not edit product code merely to make that environment error disappear; "
        "use another already-available finite validation when appropriate, or "
        "request approval before any required installation."
    )

    compact_messages = [
        SystemMessage(content=system_text),
        HumanMessage(content=resume_text),
    ]

    print(
        "V26.2.1 compact approval resume chars:",
        sum(len(str(getattr(item, "content", "") or "")) for item in compact_messages),
    )

    return compact_messages


def _build_compact_debug_segment_messages(
    original_request,
    tools_used,
    segment_index,
):
    """Build a fresh low-TPM debugging segment from deterministic evidence.

    The full tool ledger remains in Python. The model receives only the original
    objective, a compact evidence projection, and the exact mandatory workflow
    step that is still missing. Prior native ToolMessage bodies are deliberately
    not replayed.
    """

    request_text = _truncate_context_text(
        original_request,
        DEBUG_SEGMENT_ORIGINAL_REQUEST_CHARS,
        label="debug segment original request",
    )

    ledger = _truncate_context_text(
        _debug_resume_evidence_ledger(tools_used),
        DEBUG_SEGMENT_LEDGER_CHARS,
        label="debug segment evidence ledger",
    )

    continue_instruction = build_debugging_continue_instruction(
        tools_used
    )

    status = debug_workflow_evidence_status(
        tools_used
    )

    system_text = (
        "You are continuing an EXISTING-project debugging/repair workflow in a "
        "fresh bounded segment. Do not regenerate the project and do not repeat "
        "completed work. Use controlled tools and actual evidence only. Before "
        "reconstructing an apparently corrupted configuration, entry point, or "
        "source file, inspect enough surviving evidence (for example manifests, "
        "imports, tests, README/configuration, and neighboring package files) to "
        "establish the intended contract instead of guessing architecture. Apply "
        "the smallest evidence-backed repair. Re-run relevant validation after "
        "editing. Never claim PASS while the deterministic evidence gate is "
        "incomplete or a relevant validation failure remains unresolved. Do not "
        "install dependencies or perform destructive cleanup without the existing "
        "approval mechanism."
    )
    system_text = _truncate_context_text(
        system_text,
        DEBUG_SEGMENT_SYSTEM_CHARS,
        label="debug segment system",
    )

    status_summary = json.dumps(
        {
            "reproduction_seen": status.get("reproduction_seen"),
            "mutation_seen": status.get("mutation_seen"),
            "post_edit_verification_seen": status.get("post_edit_verification_seen"),
            "validation_failure_unresolved": status.get("validation_failure_unresolved"),
            "complete": status.get("complete"),
        },
        ensure_ascii=False,
    )

    user_text = (
        f"ORIGINAL USER REQUEST:\n{request_text}\n\n"
        f"DEBUG SEGMENT: {int(segment_index) + 1}/{DEBUG_MAX_SEGMENTS}\n"
        f"DETERMINISTIC EVIDENCE STATUS: {status_summary}\n\n"
        f"PRIOR ACTION LEDGER (compact):\n{ledger}\n\n"
        "MANDATORY NEXT WORK:\n"
        f"{continue_instruction or 'Finish the requested repair and produce an evidence-grounded final report.'}"
    )
    user_text = _truncate_context_text(
        user_text,
        DEBUG_SEGMENT_USER_CHARS,
        label="debug segment user",
    )

    messages = [
        SystemMessage(content=system_text),
        HumanMessage(content=user_text),
    ]

    print(
        "V26.2.5 compact debug continuation chars:",
        sum(len(str(getattr(item, "content", "") or "")) for item in messages),
        "| segment:",
        int(segment_index) + 1,
        "/",
        DEBUG_MAX_SEGMENTS,
    )

    return messages


def _build_debug_limit_response(
    original_request,
    tools_used,
):
    """Return a deterministic PARTIAL result when all bounded segments expire."""

    status = debug_workflow_evidence_status(tools_used)
    next_work = build_debugging_continue_instruction(tools_used)
    ledger = _debug_resume_evidence_ledger(tools_used)

    compact_status = {
        "reproduction_seen": status.get("reproduction_seen"),
        "mutation_seen": status.get("mutation_seen"),
        "post_edit_verification_seen": status.get("post_edit_verification_seen"),
        "validation_failure_unresolved": status.get("validation_failure_unresolved"),
        "complete": status.get("complete"),
    }

    content = (
        "PARTIAL PASS — the bounded debugging execution budget was exhausted "
        "before the deterministic repair/validation gate was satisfied.\n\n"
        f"Evidence status: {json.dumps(compact_status, ensure_ascii=False)}\n\n"
        f"Remaining mandatory work:\n{next_work or 'Additional evidence is still required.'}\n\n"
        f"Compact action ledger:\n{ledger}"
    )

    return AIMessage(
        content=_truncate_context_text(
            content,
            6200,
            label="debug bounded-limit report",
        )
    )


def _build_compact_debug_final_messages(
    original_request,
    tools_used,
):
    """Build a small no-tool final-report request after the evidence gate passes."""

    request_text = _truncate_context_text(
        original_request,
        1800,
        label="debug final original request",
    )
    ledger = _truncate_context_text(
        _debug_resume_evidence_ledger(tools_used),
        2600,
        label="debug final evidence ledger",
    )

    return [
        SystemMessage(
            content=(
                "Produce a concise final report for an existing-project debugging task. "
                "The deterministic Python evidence gate has already passed. Do not call "
                "tools and do not invent details beyond the supplied action ledger. "
                "State what was repaired, what validation actually succeeded, and any "
                "remaining caveats."
            )
        ),
        HumanMessage(
            content=(
                f"ORIGINAL USER REQUEST:\n{request_text}\n\n"
                f"VERIFIED ACTION LEDGER:\n{ledger}"
            )
        ),
    ]


def _build_low_tpm_debug_system_prompt(
    debug_preflight_context,
    approved_workspace_context="",
    skill_context="",
    document_context="",
):
    """Compact debugging contract for providers with ~8K TPM ceilings."""

    sections = [
        (
            "You are the Generic AI Agent repairing an EXISTING software project. "
            "Use controlled filesystem/terminal tools and actual evidence. Do not regenerate "
            "the project. Do not invent files, command results, or runtime state.\n\n"
            "DEBUG WORKFLOW:\n"
            "1. Reproduce or run the closest finite validation.\n"
            "2. Use the supplied Git/tree evidence, then read/search only relevant files.\n"
            "3. Separate proven cause from pre-existing or unverified issues.\n"
            "4. Apply the smallest evidence-backed edit; prefer replace_in_file.\n"
            "5. Re-run the same relevant validation after editing.\n"
            "6. Never claim PASS while a relevant test/compile/lint/build command remains failing.\n"
            "7. Do not install dependencies or run destructive actions without the existing approval mechanism.\n"
            "8. Use repository_tree/read_file/search_files for ALL file/directory inspection; never use type/dir/cat/Get-Content or Python os.walk/open/getsize one-liners for inspection.\n"
            "9. run_command cwd is constrained to the debug project root/subdirectories; never use a drive root and never prepend cd.\n"
            "10. Report PARTIAL/FAIL when evidence remains unresolved."
        ),
        "PRE-COLLECTED DEBUG EVIDENCE:\n" + str(debug_preflight_context or "None"),
    ]

    if approved_workspace_context:
        sections.append(
            "APPROVED WORKSPACES (already approved; do not ask again):\n"
            + _truncate_context_text(approved_workspace_context, 1000, "approved workspaces")
        )

    if skill_context:
        sections.append(
            "ACTIVE SKILL CONTEXT:\n"
            + _truncate_context_text(skill_context, 1200, "debug skill context")
        )

    if document_context:
        sections.append(
            "DOCUMENT CONTEXT:\n"
            + _truncate_context_text(document_context, 1400, "debug document context")
        )

    return "\n\n".join(sections)


def _normalize_validation_command(
    command,
):
    """Normalize a command for evidence comparison without executing it."""

    return " ".join(
        str(command or "")
        .strip()
        .lower()
        .split()
    )


def _validation_command_kind(
    command,
):
    """Classify finite commands that can legitimately support validation status.

    A successful arbitrary smoke command must never erase a failing test/build/
    compile/lint result. This classifier is deliberately execution-oriented,
    not technology-routing logic.
    """

    value = _normalize_validation_command(
        command
    )

    if not value:
        return ""

    checks = [
        ("test", [
            "pytest",
            "unittest",
            "playwright test",
            "npm test",
            "npm run test",
            "mvn test",
            "gradle test",
            "gradlew test",
            "go test",
            "cargo test",
            "dotnet test",
        ]),
        ("compile", [
            "py_compile",
            "compileall",
            "tsc ",
            "tsc --",
            "npm run typecheck",
            "npm run check",
            "mvn compile",
            "gradle compile",
            "gradlew compile",
        ]),
        ("lint", [
            "npm run lint",
            "ruff ",
            "flake8",
            "pylint",
            "eslint",
        ]),
        ("build", [
            "npm run build",
            "mvn package",
            "mvn verify",
            "gradle build",
            "gradlew build",
            "dotnet build",
            "cargo build",
        ]),
    ]

    for kind, signals in checks:
        if any(signal in value for signal in signals):
            return kind

    return ""


def _result_success(
    result,
):
    return bool(
        isinstance(result, dict)
        and result.get("success") is True
        and result.get("approval_required") is not True
    )


def _result_failed(
    result,
):
    if not isinstance(result, dict):
        return True

    if result.get("approval_required") is True:
        return False

    if result.get("success") is False:
        return True

    exit_code = result.get(
        "returncode",
        result.get("exit_code"),
    )

    return (
        exit_code is not None
        and exit_code != 0
    )


def debug_workflow_evidence_status(
    tools_used,
):
    """Evaluate repair evidence with validation truth as the final authority.

    v26.0 only required *some* successful command after a mutation. That let a
    passing smoke command override a failing full test suite. v26.1 tracks
    validation commands independently and keeps each failed validation
    unresolved until the same normalized command is rerun successfully.
    """

    records = [
        item
        for item in (tools_used or [])
        if isinstance(item, dict)
    ]

    mutation_index = None

    for index, item in enumerate(records):
        if item.get("tool_name") in {
            "replace_in_file",
            "write_file",
        }:
            mutation_index = index

    non_preflight_commands = []
    post_edit_commands = []

    for index, item in enumerate(records):
        if item.get("tool_name") != "run_command":
            continue

        if item.get("tool_engine") == "python_debug_preflight":
            continue

        arguments = item.get("arguments", {}) or {}
        result = item.get("result", {}) or {}
        command = str(arguments.get("command", "") or "")
        normalized_command = _normalize_validation_command(command)
        validation_kind = _validation_command_kind(command)

        record = {
            "index": index,
            "success": _result_success(result),
            "failed": _result_failed(result),
            "approval_required": bool(
                isinstance(result, dict)
                and result.get("approval_required") is True
            ),
            "command": command,
            "normalized_command": normalized_command,
            "validation_kind": validation_kind,
        }

        non_preflight_commands.append(record)

        if (
            mutation_index is not None
            and index > mutation_index
        ):
            post_edit_commands.append(record)

    reproduction_seen = bool(
        non_preflight_commands
    )

    # Track the latest result for each actual validation command after the edit.
    latest_validation_by_command = {}
    for item in post_edit_commands:
        if not item["validation_kind"]:
            continue
        if item["approval_required"]:
            continue
        latest_validation_by_command[
            item["normalized_command"]
        ] = item

    unresolved_validation_failures = [
        item
        for item in latest_validation_by_command.values()
        if item["failed"]
    ]

    successful_post_edit_validations = [
        item
        for item in latest_validation_by_command.values()
        if item["success"]
    ]

    # Backward-compatible evidence for repair tasks that genuinely have no
    # compile/test/lint/build command available. A successful finite command may
    # prove the specific reproduction was fixed, but it cannot override a known
    # unresolved validation failure.
    successful_post_edit_command_seen = any(
        item["success"]
        for item in post_edit_commands
    )

    validation_failure_unresolved = bool(
        unresolved_validation_failures
    )

    post_edit_verification_seen = bool(
        mutation_index is not None
        and successful_post_edit_command_seen
        and not validation_failure_unresolved
    )

    return {
        "reproduction_seen": reproduction_seen,
        "mutation_seen": mutation_index is not None,
        "post_edit_verification_seen": post_edit_verification_seen,
        "successful_post_edit_validation_seen": bool(
            successful_post_edit_validations
        ),
        "validation_failure_unresolved": validation_failure_unresolved,
        "unresolved_validation_failures": unresolved_validation_failures,
        "complete": bool(
            reproduction_seen
            and mutation_index is not None
            and post_edit_verification_seen
            and not validation_failure_unresolved
        ),
    }


def build_debugging_continue_instruction(
    tools_used,
):
    """Tell the model exactly which mandatory repair evidence is still absent."""

    status = debug_workflow_evidence_status(
        tools_used
    )

    if not status["reproduction_seen"]:
        return (
            "Do not give the final diagnosis yet. You have not established a "
            "real current failure/validation result with a non-preflight "
            "command. Reproduce or validate the reported problem using the "
            "safest relevant finite command available from the actual project. "
            "Then correlate that evidence with the local delta/code before editing."
        )

    if not status["mutation_seen"]:
        return (
            "Do not stop yet. You have execution evidence but have not applied "
            "the requested minimal repair. Inspect the failure evidence and "
            "local delta, identify the causal change, and make the smallest "
            "supported edit. Do not fix unrelated suspicious code."
        )

    if status["validation_failure_unresolved"]:
        failures = status.get(
            "unresolved_validation_failures",
            [],
        )
        commands = "\n".join(
            f"- {item.get('command', '')}"
            for item in failures
            if item.get("command")
        ) or "- unresolved validation command"

        return (
            "Do not claim PASS, successful validation, or completion. A relevant "
            "post-edit validation command is still failing, and a later smoke "
            "command cannot override that evidence.\n\n"
            "Unresolved validation failures:\n"
            f"{commands}\n\n"
            "Repair the evidence-backed cause if it is within the requested "
            "scope, then rerun the SAME failed validation command. If it cannot "
            "be repaired safely, finish with PARTIAL PASS/FAIL and clearly report "
            "the unresolved validation failure instead of claiming success."
        )

    if not status["post_edit_verification_seen"]:
        return (
            "Do not claim success yet. Code was modified, but there is no "
            "successful post-edit command evidence. Re-run the same relevant "
            "validation/reproduction check after the edit. If it still fails, "
            "continue diagnosing from the new evidence."
        )

    return ""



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
    """Normalize a generated manifest-relative path without destroying dotfiles.

    IMPORTANT:
    The old implementation used ``lstrip("./")``. That does NOT mean
    "remove a leading ./"; it removes every leading dot and slash character.

    As a result:
        .env.example -> env.example
        .gitignore   -> gitignore

    That caused v25.1-v25.3.2 to repeatedly believe .env.example was missing and
    could also collapse env.example + .env.example into the same target during
    legacy restructuring.

    v25.3.3 removes only explicit relative-path prefixes while preserving
    legitimate leading-dot filenames.
    """

    path = str(value or "").replace("\\", "/").strip()

    # Remove one or more explicit "./" relative prefixes only.
    while path.startswith("./"):
        path = path[2:]

    # Manifest paths are always project-relative; tolerate accidental leading
    # slashes without stripping a legitimate leading dot.
    path = path.lstrip("/")

    return path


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

    response = _invoke_llm_with_timeout(llm, 
        completion_prompt
    )

    manifest = parse_project_bundle(
        extract_response_text(response).strip()
    )

    manifest["project_root"] = project_path

    return manifest, response



# =========================================================
# V22 INCREMENTAL PROJECT GENERATION
# =========================================================
#
# v21 generated the entire project body in one model response and only wrote
# files after the complete response had been parsed. Large projects could hit
# provider completion limits before the final FILE block closed, leaving no
# project directory to resume.
#
# v22 separates generation into:
#   1. PLAN  - one small JSON manifest containing paths/purposes/dependencies.
#   2. WRITE - generate ONE file per model call and write it immediately.
#   3. STATE - persist progress after every completed file.
#   4. RUN   - after every planned file exists, reuse the existing
#              install/build/launch/runtime-verification orchestration.
#
# This is generic. It does not contain game-, React-, Playwright-, or
# framework-specific generation logic.
# =========================================================

GENERATION_STATE_FILENAME = "_qe_generation_state.json"
MAX_INCREMENTAL_FILES = 40

# v22.2 context-budget controls.
# These are character budgets rather than tokenizer-specific token budgets so
# they work across OpenRouter/Groq/Gemini-compatible models without adding a
# tokenizer dependency. The defaults intentionally stay well below an 8k TPM
# request ceiling even for verbose prompts.
MAX_INCREMENTAL_REQUEST_CHARS = 11000
MAX_ORIGINAL_REQUEST_CHARS = 4200
MAX_ARCHITECTURE_SUMMARY_CHARS = 1800
MAX_PLAN_CONTEXT_CHARS = 2600
MAX_DEPENDENCY_CONTEXT_CHARS = 4200
MAX_SINGLE_DEPENDENCY_CHARS = 2200
MAX_SKILL_CONTEXT_CHARS = 1600
MAX_DOCUMENT_CONTEXT_CHARS = 1800

# v22.3 resilience controls.
MAX_INCREMENTAL_FILE_ATTEMPTS = 2
INCREMENTAL_RETRY_PROMPT_CHARS = 7000

# Legacy v22.4 chunk helper retained for compatibility; v25 does not use it
# in the normal adaptive generation path.
MAX_FILE_CHUNKS = 8
MAX_CHUNK_REQUEST_CHARS = 6500
MAX_CHUNK_PREFIX_CONTEXT_CHARS = 2200

# =========================================================
# V23 WORKSPACE-AWARE ITERATIVE CODING
# =========================================================
# v25 keeps this durable workspace editing engine ONLY as the fallback for a
# file that cannot be safely returned in one complete model response. Normal
# source files use the v25 adaptive whole-file writer instead. The fallback is
# intentionally similar to mature coding-agent behavior:
#
#   inspect -> decide one small edit -> execute -> inspect -> repeat
#
# The old incremental planner/state remains useful for architecture and resume.
V23_MAX_FILE_ITERATIONS = 12
V23_MAX_ACTION_PROMPT_CHARS = 9000
V23_MAX_INITIAL_FILE_CHARS = 4200
V23_MAX_REPLACEMENT_CHARS = 2600
V23_MAX_CURRENT_FILE_CONTEXT_CHARS = 5200
V23_MAX_PROJECT_TREE_CHARS = 2200
V23_MAX_WORKSPACE_ERROR_CHARS = 1800
V23_ACTION_PARSE_RETRIES = 2
V23_ACTION_REPAIR_PROMPT_CHARS = 3200


def _join_project_path(
    project_root,
    relative_path,
):
    """Join a manifest-relative path beneath a Windows or local project root."""

    relative_path = normalize_manifest_relative_path(
        relative_path
    )

    if re.match(
        r"^[A-Za-z]:\\",
        str(project_root or ""),
    ):
        return ntpath.join(
            str(project_root),
            *relative_path.split("/"),
        )

    return str(
        Path(project_root)
        / Path(relative_path)
    )


def generation_state_path(
    project_root,
):
    """Return the persistent v22 generation-state path."""

    return _join_project_path(
        project_root,
        GENERATION_STATE_FILENAME,
    )


def validate_incremental_plan(
    plan,
    requested_project_root=None,
    max_files=None,
):
    """Validate and normalize the small architecture/file plan returned by the LLM."""

    if not isinstance(
        plan,
        dict,
    ):
        raise ValueError(
            "Incremental project planner must return a JSON object."
        )

    project_root = str(
        requested_project_root
        or plan.get("project_root", "")
        or ""
    ).strip()

    if not project_root:
        raise ValueError(
            "Incremental project planner did not provide project_root."
        )

    raw_files = plan.get(
        "files",
        [],
    )

    if not isinstance(
        raw_files,
        list,
    ) or not raw_files:
        raise ValueError(
            "Incremental project planner did not provide any files."
        )

    effective_max_files = (
        MAX_INCREMENTAL_FILES
        if max_files is None
        else int(max_files)
    )

    if len(
        raw_files
    ) > effective_max_files:
        raise ValueError(
            "The project planner proposed too many files for one incremental "
            f"generation run ({len(raw_files)} > {effective_max_files}). "
            "Ask for a smaller first milestone or split the project into "
            "independently buildable components."
        )

    normalized_files = []
    seen = set()

    for index, item in enumerate(
        raw_files,
        start=1,
    ):
        if not isinstance(
            item,
            dict,
        ):
            raise ValueError(
                f"Planner file entry {index} was not an object."
            )

        raw_relative_path = str(
            item.get(
                "path",
                "",
            )
            or ""
        ).strip()

        # Planner output such as "assets/" describes a directory, not a file.
        # Directories are created automatically from parent paths when actual
        # files are written, so directory-only entries must not enter the file
        # generation queue.
        if _is_directory_only_plan_entry(
            raw_relative_path
        ):
            continue

        relative_path = _normalize_planned_file_path(
            raw_relative_path
        )

        if not relative_path:
            raise ValueError(
                f"Planner file entry {index} had an empty path."
            )

        relative_obj = Path(
            relative_path
        )

        if (
            relative_obj.is_absolute()
            or ".." in relative_obj.parts
            or re.match(
                r"^[A-Za-z]:",
                relative_path,
            )
        ):
            raise ValueError(
                "Planner returned an unsafe file path: "
                f"{relative_path}"
            )

        path_key = relative_path.lower()

        if path_key in seen:
            raise ValueError(
                f"Planner returned duplicate file path: {relative_path}"
            )

        seen.add(
            path_key
        )

        depends_on = item.get(
            "depends_on",
            [],
        ) or []

        if isinstance(
            depends_on,
            str,
        ):
            depends_on = [
                depends_on
            ]

        if not isinstance(
            depends_on,
            list,
        ):
            depends_on = []

        depends_on = [
            normalize_manifest_relative_path(
                dependency
            ).strip()
            for dependency in depends_on
            if str(
                dependency
                or ""
            ).strip()
        ]

        normalized_files.append(
            {
                "path": relative_path,
                "purpose": str(
                    item.get(
                        "purpose",
                        "",
                    )
                    or ""
                ).strip(),
                "artifact_type": str(
                    item.get(
                        "artifact_type",
                        "source",
                    )
                    or "source"
                ).strip().lower(),
                "depends_on": depends_on,
            }
        )

    if not normalized_files:
        raise ValueError(
            "Incremental project planner did not provide any actual file "
            "entries after directory-only entries were removed."
        )

    return {
        "project_root": project_root,
        "architecture_summary": str(
            plan.get(
                "architecture_summary",
                "",
            )
            or ""
        ).strip(),
        "files": normalized_files,
    }


def _incremental_plan_quality_issues(
    plan,
    user_prompt,
):
    """Return structural manifest problems that must be fixed before writing.

    The guard is intentionally generic: it does not impose a Selenium,
    Playwright, game, React, or Python-specific architecture. It only prevents
    a substantial source project from collapsing into a flat root and enforces
    artifact classes the user explicitly requested.
    """

    files = [
        item for item in (plan.get("files", []) or [])
        if isinstance(item, dict)
    ]
    prompt = str(user_prompt or "").lower()
    issues = []

    source_suffixes = {
        ".py", ".js", ".jsx", ".ts", ".tsx", ".java", ".cs",
        ".go", ".rs", ".kt", ".kts", ".rb", ".php",
    }
    source_paths = [
        normalize_manifest_relative_path(item.get("path", ""))
        for item in files
        if Path(normalize_manifest_relative_path(item.get("path", ""))).suffix.lower()
        in source_suffixes
    ]
    root_source_count = sum(1 for path in source_paths if "/" not in path)

    if (
        len(source_paths) >= 5
        and root_source_count / max(len(source_paths), 1) >= 0.70
    ):
        issues.append(
            "flat_source_layout: substantial projects must organize source files "
            "into maintainable relative directories instead of placing nearly all "
            "source files in project_root"
        )

    skills_requested = any(
        signal in prompt
        for signal in [
            "skill files", "skill file", "skills/", "skills directory",
            "skills folder", "skill markdown", "skills md", "skills .md",
            " skills ",
        ]
    )
    if skills_requested:
        has_skill_md = any(
            normalize_manifest_relative_path(item.get("path", "")).lower().startswith("skills/")
            and normalize_manifest_relative_path(item.get("path", "")).lower().endswith(".md")
            for item in files
        )
        if not has_skill_md:
            issues.append(
                "missing_requested_skills: the user explicitly requested skill Markdown "
                "artifacts, but no skills/*.md files are present in the manifest"
            )

    paths_lower = [
        normalize_manifest_relative_path(item.get("path", "")).lower()
        for item in files
    ]

    if ".env.example" in prompt and ".env.example" not in paths_lower:
        issues.append(
            "missing_requested_env_example: the user explicitly requested .env.example"
        )

    if "readme" in prompt and not any(
        Path(path).name.lower() in {"readme.md", "readme.txt", "readme.rst"}
        for path in paths_lower
    ):
        issues.append(
            "missing_requested_readme: the user explicitly requested README documentation"
        )

    fixtures_requested = any(
        signal in prompt for signal in [" fixtures ", "fixtures/", "fixture files"]
    )
    if fixtures_requested and not any(
        path.startswith("fixtures/") or "/fixtures/" in f"/{path}/"
        for path in paths_lower
    ):
        issues.append(
            "missing_requested_fixtures: the user explicitly requested fixture artifacts"
        )

    tests_requested = any(
        signal in prompt
        for signal in ["unit tests", "integration tests", "tests/", "test suite"]
    )
    if tests_requested and not any(
        path.startswith("tests/") or "/tests/" in f"/{path}/"
        or Path(path).name.startswith("test_")
        or Path(path).name.endswith("_test.py")
        for path in paths_lower
    ):
        issues.append(
            "missing_requested_tests: the user explicitly requested test artifacts"
        )

    return issues


def _repair_incremental_project_plan_once(
    llm,
    user_prompt,
    plan,
    quality_issues,
    requested_project_root=None,
):
    """Repair only the manifest when the first planning call violates structure.

    This is at most ONE extra small LLM call and happens before any project file
    is written. It is cheaper and safer than discovering a flat/incomplete
    architecture after dozens of generation calls.
    """

    repair_prompt = f"""
Repair this software-project FILE MANIFEST only. Do not generate source code.

ORIGINAL USER REQUEST:
{_truncate_context_text(user_prompt, 3200, 'plan repair request')}

CURRENT MANIFEST:
{json.dumps(plan, indent=2, ensure_ascii=False)}

STRUCTURAL PROBLEMS:
{json.dumps(quality_issues, indent=2)}

Return ONLY valid JSON using exactly this schema:
{{
  "project_root": "project root",
  "architecture_summary": "short architecture summary",
  "files": [
    {{
      "path": "relative/path/to/file",
      "purpose": "what this file owns",
      "artifact_type": "source|skill|test|config|documentation|fixture|entrypoint|other",
      "depends_on": ["direct/dependency/path"]
    }}
  ]
}}

RULES:
1. Preserve the requested architecture and technology.
2. For a substantial multi-file project, use maintainable relative directories.
3. Keep root-level files only for files that conventionally belong at the root
   (for example README, dependency/build metadata, .gitignore, .env.example).
4. If the user explicitly requested skill files, include the required skills/*.md
   artifacts and map them to the relevant implementation through purpose/depends_on.
5. Update depends_on paths after reorganizing files.
6. List FILES only, never bare directories.
7. Do not add secrets, generated dependencies, build output, or optional future work.
8. Do not exceed {MAX_INCREMENTAL_FILES} files.
9. JSON only. No Markdown fences or commentary.
"""

    response = _invoke_llm_with_timeout(
        llm,
        _truncate_context_text(repair_prompt, 9000, 'plan repair prompt'),
    )
    raw = clean_possible_json(extract_response_text(response))
    try:
        repaired = json.loads(raw)
    except Exception as error:
        raise ValueError(
            f"Incremental project manifest repair returned invalid JSON: {error}"
        )

    return validate_incremental_plan(
        repaired,
        requested_project_root=requested_project_root,
    ), response


def generate_incremental_project_plan(
    llm,
    user_prompt,
    skill_context="",
    document_context="",
):
    """
    Generate only a compact project architecture + file manifest.

    No source-code bodies are requested in this call. This keeps the planning
    completion small even when the final project itself is large.
    """

    requested_project_root = extract_generation_target(
        user_prompt
    )

    root_instruction = (
        f'Use this exact project root: "{requested_project_root}".'
        if requested_project_root
        else (
            "Choose a concise project_root that matches the user request. "
            "Prefer a relative root unless the user explicitly supplied an "
            "absolute path."
        )
    )

    planning_prompt = f"""
You are planning a complete software project before incremental code generation.

USER REQUEST:

{user_prompt}

DOMAIN / SKILL INSTRUCTIONS:

{skill_context or "None"}

SUPPLIED DOCUMENT CONTEXT:

{document_context or "None"}

PLANNING CONTRACT:

{root_instruction}

Return ONLY valid JSON. Do not generate source-code contents yet.

Use exactly this schema:

{{
  "project_root": "project root",
  "architecture_summary": "short architecture summary",
  "files": [
    {{
      "path": "relative/path/to/file",
      "purpose": "what this file owns",
      "artifact_type": "source|skill|test|config|documentation|fixture|entrypoint|other",
      "depends_on": ["relative/path/of/direct/dependency"]
    }}
  ]
}}

RULES:

1. Plan every file needed for a runnable first complete version of the user's
   requested application.
2. Keep each source file focused enough to be generated safely in ONE later
   model completion. Split large responsibilities across modules.
3. Prefer a maintainable architecture over one enormous source file.
   For a substantial multi-file project, organize source files into meaningful
   relative directories; do NOT flatten nearly all source files into project_root.
4. Include dependency/build manifests and README files when the chosen stack
   needs them. If the user explicitly requests skill Markdown files, they are
   required project artifacts and MUST appear as skills/*.md entries in this plan.
5. Paths must be relative to project_root.
6. Do not include placeholders, optional future files, generated dependency
   folders, build output, secrets, .env files, node_modules, virtual
   environments, or binary assets.
   IMPORTANT: list FILES only. Never emit bare directory entries such as
   "assets/" or "src/". Parent directories are created automatically.
   Use ".gitignore", never "gitignore".
7. Keep the plan concise. Do not exceed {MAX_INCREMENTAL_FILES} files.
8. Use depends_on only for DIRECT source/config dependencies whose contents may
   be useful while generating the current file.
9. Preserve the user's required technology and behavior. If the user allows
   technology choice, choose the simplest maintainable stack capable of the
   requested result.
10. Return JSON only. No Markdown fences and no prose outside the JSON.
"""

    response = _invoke_llm_with_timeout(llm, 
        planning_prompt
    )

    response_text = clean_possible_json(
        extract_response_text(
            response
        )
    )

    try:
        raw_plan = json.loads(
            response_text
        )
    except Exception as error:
        raise ValueError(
            "Incremental project planner returned invalid JSON: "
            f"{error}"
        )

    plan = validate_incremental_plan(
        raw_plan,
        requested_project_root=requested_project_root,
    )

    quality_issues = _incremental_plan_quality_issues(
        plan,
        user_prompt,
    )

    if quality_issues:
        print(
            "V25.1 manifest quality repair required:",
            " | ".join(quality_issues),
        )
        plan, repair_response = _repair_incremental_project_plan_once(
            llm=llm,
            user_prompt=user_prompt,
            plan=plan,
            quality_issues=quality_issues,
            requested_project_root=requested_project_root,
        )
        remaining_issues = _incremental_plan_quality_issues(
            plan,
            user_prompt,
        )
        if remaining_issues:
            raise ValueError(
                "Project manifest remained structurally incomplete after one "
                "bounded repair call: " + " | ".join(remaining_issues)
            )
        response = repair_response

    print(
        "V25.1 manifest accepted:",
        len(plan.get("files", []) or []),
        "files",
    )

    return (
        plan,
        response,
    )


def create_incremental_project_root(
    project_root,
):
    """Create the project root before any source-file generation begins."""

    arguments = {
        "path": project_root,
    }

    result = execute_tool(
        "create_directory",
        arguments,
    )

    record = {
        "tool_name": "create_directory",
        "arguments": arguments,
        "result": result,
        "tool_engine": "python_v23_workspace_coder",
    }

    if (
        not isinstance(
            result,
            dict,
        )
        or result.get(
            "success"
        ) is not True
    ):
        raise ValueError(
            "Could not create incremental project root: "
            f"{serialize_tool_result(result)}"
        )

    return record


def build_initial_generation_state(
    plan,
    user_prompt,
):
    """Create the persistent state object used for interruption-safe resume."""

    return {
        "version": GENERIC_AGENT_VERSION,
        "mode": "incremental_generation",
        "project_root": plan.get(
            "project_root",
            "",
        ),
        "original_request": str(
            user_prompt
            or ""
        ),
        "architecture_summary": plan.get(
            "architecture_summary",
            "",
        ),
        "files": [
            {
                "path": item.get(
                    "path",
                    "",
                ),
                "purpose": item.get(
                    "purpose",
                    "",
                ),
                "artifact_type": item.get(
                    "artifact_type",
                    "source",
                ),
                "depends_on": list(
                    item.get(
                        "depends_on",
                        [],
                    )
                    or []
                ),
                "status": "pending",
                "error": "",
            }
            for item in plan.get(
                "files",
                [],
            )
        ],
        "status": "generating",
    }


def persist_generation_state(
    project_root,
    state,
):
    """Persist resume metadata after every successful generated file."""

    state_path = generation_state_path(
        project_root
    )

    arguments = {
        "path": state_path,
        "content": json.dumps(
            state,
            indent=2,
            ensure_ascii=False,
        ),
        "overwrite": True,
    }

    result = execute_tool(
        "write_file",
        arguments,
    )

    record = {
        "tool_name": "write_file",
        "arguments": {
            "path": state_path,
            "overwrite": True,
        },
        "result": result,
        "tool_engine": "python_incremental_state",
    }

    if (
        not isinstance(
            result,
            dict,
        )
        or result.get(
            "success"
        ) is not True
    ):
        raise ValueError(
            "Could not persist incremental generation state: "
            f"{serialize_tool_result(result)}"
        )

    return record


def sanitize_incremental_generation_state(
    state,
):
    """
    Repair persisted v22/v22.1 state before resume.

    Bare directory entries such as `assets/` were valid planner mistakes in
    older state files. They are not source files and should never block resume.
    """

    if not isinstance(
        state,
        dict,
    ):
        return state

    cleaned_files = []

    for item in (
        state.get(
            "files",
            [],
        )
        or []
    ):
        if not isinstance(
            item,
            dict,
        ):
            continue

        raw_path = str(
            item.get(
                "path",
                "",
            )
            or ""
        ).strip()

        if (
            not raw_path
            or _is_directory_only_plan_entry(
                raw_path
            )
        ):
            continue

        item = dict(
            item
        )
        item["path"] = _normalize_planned_file_path(
            raw_path
        )
        cleaned_files.append(
            item
        )

    state["files"] = cleaned_files
    state["version"] = GENERIC_AGENT_VERSION

    return state


def load_generation_state(
    project_root,
):
    """Load v22 resume state when the project contains it."""

    state_path = generation_state_path(
        project_root
    )

    result = execute_tool(
        "read_file",
        {
            "path": state_path,
            "max_chars": 100000,
        },
    )

    if (
        not isinstance(
            result,
            dict,
        )
        or result.get(
            "error"
        )
        or result.get(
            "success"
        ) is False
    ):
        return None

    content = str(
        result.get(
            "content",
            "",
        )
        or ""
    ).strip()

    if not content:
        return None

    try:
        state = json.loads(
            content
        )
    except Exception:
        return None

    if not isinstance(
        state,
        dict,
    ):
        return None

    if state.get(
        "mode"
    ) != "incremental_generation":
        return None

    # Existing v22/v22.1/v22.2 projects resume without restarting.
    # Clean stale directory-only planner entries while preserving every real
    # completed/pending file status.
    state = sanitize_incremental_generation_state(
        state
    )

    return state



def _truncate_context_text(
    value,
    max_chars,
    label="context",
):
    """Bound arbitrary prompt context without hiding that truncation occurred."""

    value = str(value or "")

    if len(value) <= max_chars:
        return value

    if max_chars <= 80:
        return value[:max_chars]

    suffix = (
        f"\n\n...[{label} truncated by v22.2 context budget]..."
    )

    usable = max_chars - len(suffix)

    if usable <= 0:
        return value[:max_chars]

    # Preserve the beginning because product requirements, architecture,
    # imports, and interfaces are usually declared there.
    return value[:usable] + suffix


def _normalize_planned_file_path(
    relative_path,
):
    """
    Normalize common planner mistakes before state is persisted.

    - `gitignore` becomes `.gitignore`.
    - trailing-slash directory entries are rejected as non-files.
    """

    relative_path = normalize_manifest_relative_path(
        relative_path
    ).strip()

    if relative_path.lower() == "gitignore":
        relative_path = ".gitignore"

    # Older manifests sometimes used env.example. The requested conventional
    # artifact is .env.example; normalize the legacy alias during plan/state
    # sanitation now that dotfile preservation is correct.
    if relative_path.lower() == "env.example":
        relative_path = ".env.example"

    return relative_path


def _is_directory_only_plan_entry(
    raw_path,
):
    """Return True when a planner emitted a bare directory instead of a file."""

    raw_path = str(raw_path or "").strip()

    if not raw_path:
        return False

    return (
        raw_path.endswith("/")
        or raw_path.endswith("\\")
    )


def _compact_project_plan_for_file(
    plan,
    current_file,
):
    """
    Create a bounded plan view for ONE file-generation call.

    The old v22.1 implementation repeated the full project plan on every model
    request. For larger projects that unnecessarily inflated request tokens.
    v22.2 keeps the current file, direct dependencies, and a compact overview of
    the remaining architecture.
    """

    current_path = normalize_manifest_relative_path(
        current_file.get(
            "path",
            "",
        )
    )

    dependency_paths = {
        normalize_manifest_relative_path(
            dependency
        )
        for dependency in (
            current_file.get(
                "depends_on",
                [],
            )
            or []
        )
    }

    priority = []
    secondary = []

    for item in (
        plan.get(
            "files",
            [],
        )
        or []
    ):
        path = normalize_manifest_relative_path(
            item.get(
                "path",
                "",
            )
        )

        line = (
            f"- {path}: "
            f"{str(item.get('purpose', '') or '').strip()}"
        )

        if (
            path == current_path
            or path in dependency_paths
        ):
            priority.append(
                line
            )
        else:
            secondary.append(
                line
            )

    compact = "\n".join(
        priority
        + secondary
    )

    return _truncate_context_text(
        compact,
        MAX_PLAN_CONTEXT_CHARS,
        label="project plan",
    )


def _build_file_generation_request_context(
    user_prompt,
    plan,
    file_entry,
    dependency_context,
    skill_context="",
    document_context="",
):
    """
    Build a bounded, provider-agnostic context bundle for one file.

    The hard failure we observed was an 8,447-token request against an 8,000
    TPM ceiling. This helper prevents prompt growth from repeatedly embedding:
    the full original request, the complete plan, large dependencies, skills,
    and document context in every single-file call.
    """

    request_context = _truncate_context_text(
        user_prompt,
        MAX_ORIGINAL_REQUEST_CHARS,
        label="original request",
    )

    architecture_context = _truncate_context_text(
        plan.get(
            "architecture_summary",
            "",
        ),
        MAX_ARCHITECTURE_SUMMARY_CHARS,
        label="architecture summary",
    )

    plan_context = _compact_project_plan_for_file(
        plan,
        file_entry,
    )

    dependency_context = _truncate_context_text(
        dependency_context,
        MAX_DEPENDENCY_CONTEXT_CHARS,
        label="dependency context",
    )

    skill_context = _truncate_context_text(
        skill_context,
        MAX_SKILL_CONTEXT_CHARS,
        label="skill context",
    )

    document_context = _truncate_context_text(
        document_context,
        MAX_DOCUMENT_CONTEXT_CHARS,
        label="document context",
    )

    return {
        "request": request_context,
        "architecture": architecture_context,
        "plan": plan_context,
        "dependencies": dependency_context,
        "skills": skill_context,
        "documents": document_context,
    }


def _shrink_generation_prompt_if_needed(
    prompt,
):
    """
    Last-resort request-size guard.

    Normal section budgets should already keep the request small. This final
    guard ensures accidental future prompt growth still cannot balloon a single
    incremental request indefinitely.
    """

    prompt = str(prompt or "")

    if len(prompt) <= MAX_INCREMENTAL_REQUEST_CHARS:
        return prompt

    marker = (
        "\n\n...[v22.2 final prompt budget truncation applied]..."
    )

    usable = (
        MAX_INCREMENTAL_REQUEST_CHARS
        - len(marker)
    )

    if usable <= 0:
        return prompt[
            :MAX_INCREMENTAL_REQUEST_CHARS
        ]

    return (
        prompt[:usable]
        + marker
    )


def _dependency_context_from_disk(
    project_root,
    file_entry,
):
    """
    Read only bounded direct dependencies declared by the planner.

    v22.1 allowed up to 18k dependency characters, which could push a single
    file-generation request over Groq's 8k TPM ceiling. v22.2 keeps this context
    deliberately compact.
    """

    sections = []
    total_chars = 0

    for dependency in (
        file_entry.get(
            "depends_on",
            [],
        )
        or []
    ):
        dependency = normalize_manifest_relative_path(
            dependency
        ).strip()

        if not dependency:
            continue

        remaining = (
            MAX_DEPENDENCY_CONTEXT_CHARS
            - total_chars
        )

        if remaining <= 0:
            break

        per_file_budget = min(
            MAX_SINGLE_DEPENDENCY_CHARS,
            remaining,
        )

        full_path = _join_project_path(
            project_root,
            dependency,
        )

        result = execute_tool(
            "read_file",
            {
                "path": full_path,
                "max_chars": per_file_budget,
            },
        )

        if (
            not isinstance(
                result,
                dict,
            )
            or result.get(
                "error"
            )
            or result.get(
                "success"
            ) is False
        ):
            continue

        content = str(
            result.get(
                "content",
                "",
            )
            or ""
        )

        content = _truncate_context_text(
            content,
            per_file_budget,
            label=f"dependency {dependency}",
        )

        section = (
            f"\n===== DIRECT DEPENDENCY: {dependency} =====\n"
            f"{content}\n"
            "===== END DIRECT DEPENDENCY =====\n"
        )

        # Include separators in the budget too.
        if len(section) > remaining:
            section = _truncate_context_text(
                section,
                remaining,
                label="dependency section",
            )

        sections.append(
            section
        )

        total_chars += len(
            section
        )

    return "".join(
        sections
    )

def _response_indicates_output_truncation(
    response,
):
    """Detect provider-declared output truncation without depending on one SDK.

    LangChain providers expose finish/stop reasons in different metadata
    locations. This helper checks common locations conservatively.
    """

    if response is None:
        return False

    metadata_sources = []

    for attribute in [
        "response_metadata",
        "usage_metadata",
        "additional_kwargs",
    ]:
        value = getattr(
            response,
            attribute,
            None,
        )
        if isinstance(
            value,
            dict,
        ):
            metadata_sources.append(
                value
            )

    truncation_values = {
        "length",
        "max_tokens",
        "max_token",
        "max_output_tokens",
        "max_tokens_reached",
        "token_limit",
        "output_limit",
        "max_tokens_exceeded",
    }

    def walk(value):
        if isinstance(value, dict):
            for key, child in value.items():
                key_lower = str(key or "").lower()
                if key_lower in {
                    "finish_reason",
                    "stop_reason",
                    "finishreason",
                    "stopreason",
                    "reason",
                }:
                    child_lower = str(child or "").strip().lower()
                    if child_lower in truncation_values:
                        return True
                    if (
                        "max" in child_lower
                        and "token" in child_lower
                    ):
                        return True
                    if child_lower == "length":
                        return True

                if walk(child):
                    return True

        elif isinstance(value, (list, tuple)):
            return any(
                walk(item)
                for item in value
            )

        return False

    return any(
        walk(metadata)
        for metadata in metadata_sources
    )


def _is_non_retryable_generation_provider_error(
    error,
):
    """Return True for errors where an immediate duplicate LLM call is wasteful."""

    if isinstance(
        error,
        LLMInvocationTimeoutError,
    ):
        return True

    message = str(
        error
        or ""
    ).lower()

    signals = [
        "429",
        "rate limit",
        "rate_limit",
        "quota",
        "free-models-per-day",
        "daily limit",
        "tokens per minute",
        "requests per minute",
        "401",
        "unauthorized",
        "authentication",
        "invalid api key",
        "api key invalid",
        "403",
        "forbidden",
        "billing",
        "insufficient credits",
    ]

    return any(
        signal in message
        for signal in signals
    )


def _read_existing_pending_file_content(
    project_root,
    relative_path,
    max_chars=12000,
):
    """Read a previously interrupted partial file, if one exists.

    This is recovery context only. Existing content is never marked complete
    merely because it exists.
    """

    full_path = _join_project_path(
        project_root,
        relative_path,
    )

    result = execute_tool(
        "read_file",
        {
            "path": full_path,
            "max_chars": max_chars,
        },
    )

    if (
        not isinstance(result, dict)
        or result.get("error")
        or result.get("success") is False
    ):
        return ""

    return str(
        result.get(
            "content",
            "",
        )
        or ""
    )


def _bounded_existing_file_context(
    content,
    max_chars=4200,
):
    """Preserve head + tail of an interrupted file without bloating prompts."""

    content = str(
        content
        or ""
    )

    if len(content) <= max_chars:
        return content

    head = max_chars // 2
    tail = max_chars - head

    return (
        content[:head]
        + "\n\n...[existing partial file middle omitted]...\n\n"
        + content[-tail:]
    )


def _strip_generation_preamble(
    text,
):
    """Remove harmless provider prose before otherwise usable file content."""

    candidate = str(
        text
        or ""
    ).strip()

    # Strip one complete outer Markdown fence.
    fenced = re.fullmatch(
        r"```(?:[A-Za-z0-9_+.-]+)?\s*\n(.*?)\n```",
        candidate,
        flags=re.DOTALL,
    )

    if fenced:
        candidate = fenced.group(1).strip()

    # Remove one common prose preamble line. Do not repeatedly strip arbitrary
    # lines because README/Markdown content may legitimately start with prose.
    candidate = re.sub(
        r"^(?:here(?:'s| is)|sure[,!:]?|certainly[,!:]?).*?\n",
        "",
        candidate,
        count=1,
        flags=re.IGNORECASE,
    ).strip()

    return candidate


def parse_incremental_file_response(
    text,
    expected_path,
    allow_markerless=True,
    provider_truncated=False,
):
    """Parse one generated file while avoiding formatting-only retries.

    v25.5 accepts a clean markerless file on the FIRST attempt. The wrapper is
    still supported and remains useful for explicit truncation detection.

    A provider-declared length stop, an unmatched FILE_CONTENT wrapper, or an
    unmatched Markdown fence is treated as real truncation and never written as
    a completed file.
    """

    raw = str(
        text
        or ""
    ).replace(
        "\r\n",
        "\n",
    ).strip()

    if not raw:
        raise ValueError(
            f"The model returned empty content for `{expected_path}`."
        )

    # A complete explicit wrapper is strongest evidence and wins even if some
    # provider metadata is noisy.
    match = re.search(
        r"<<<FILE_CONTENT>>>\s*\n?(.*?)\n?\s*<<<END_FILE_CONTENT>>>",
        raw,
        flags=re.DOTALL,
    )

    if match:
        content = match.group(1).rstrip("\n")

        if not content.strip():
            raise ValueError(
                f"The model returned an empty FILE_CONTENT block for `{expected_path}`."
            )

        return content

    start_match = re.search(
        r"<<<FILE_CONTENT>>>\s*\n?",
        raw,
    )
    end_match = re.search(
        r"<<<END_FILE_CONTENT>>>",
        raw,
    )

    # The model began the wrapper but never closed it. Preserve the prefix for
    # a bounded continuation rather than throwing it away.
    if start_match and not end_match:
        partial = raw[
            start_match.end():
        ].rstrip()

        raise TruncatedFileOutputError(
            (
                "The model output was truncated while generating "
                f"`{expected_path}`."
            ),
            partial_content=partial,
        )

    candidate = _strip_generation_preamble(
        raw
    )

    # An unmatched Markdown fence is another strong incomplete-output signal.
    if candidate.count("```") % 2 == 1:
        partial = re.sub(
            r"^```(?:[A-Za-z0-9_+.-]+)?\s*\n?",
            "",
            candidate,
            count=1,
        ).rstrip()

        raise TruncatedFileOutputError(
            (
                "The model output ended inside an unclosed Markdown fence while "
                f"generating `{expected_path}`."
            ),
            partial_content=partial,
        )

    if provider_truncated:
        raise TruncatedFileOutputError(
            (
                "The provider reported an output-length stop while generating "
                f"`{expected_path}`."
            ),
            partial_content=candidate,
        )

    if not allow_markerless:
        raise ValueError(
            "The model did not return the required complete FILE_CONTENT block "
            f"for `{expected_path}`."
        )

    lower = candidate.lower()

    conversational_starts = (
        "i cannot",
        "i can't",
        "i’m unable",
        "i am unable",
        "sorry",
        "as an ai",
        "i won't",
        "i will not",
    )

    if (
        len(candidate) < 20
        or lower.startswith(
            conversational_starts
        )
    ):
        raise ValueError(
            f"The model did not return usable complete file content for `{expected_path}`."
        )

    # Markerless output is accepted immediately. Compilation/tests remain the
    # correct place to detect semantic/syntax defects; formatting alone should
    # not consume another model request.
    return candidate.rstrip("\n")


def _merge_continuation_without_duplicate_overlap(
    prefix,
    suffix,
    max_overlap=2000,
):
    """Join a generated prefix and continuation while removing repeated overlap."""

    prefix = str(
        prefix
        or ""
    ).rstrip("\n")
    suffix = str(
        suffix
        or ""
    ).lstrip("\n")

    if not prefix:
        return suffix

    if not suffix:
        return prefix

    upper = min(
        len(prefix),
        len(suffix),
        int(max_overlap),
    )

    for overlap in range(
        upper,
        0,
        -1,
    ):
        if prefix[-overlap:] == suffix[:overlap]:
            return (
                prefix
                + suffix[overlap:]
            )

    return (
        prefix
        + "\n"
        + suffix
    )


def _complete_truncated_file_once(
    llm,
    user_prompt,
    plan,
    file_entry,
    partial_content,
):
    """Finish one genuinely truncated file with ONE bounded continuation call.

    This replaces the old up-to-12-turn workspace fallback for normal project
    generation. Only the tail of the prefix is sent back to the model.
    """

    file_path = str(
        file_entry.get(
            "path",
            "",
        )
        or ""
    )

    partial_content = str(
        partial_content
        or ""
    )

    if not partial_content.strip():
        raise WholeFileTooLargeError(
            f"No usable partial content was available to continue `{file_path}`."
        )

    tail = partial_content[
        -2600:
    ]

    continuation_prompt = f"""
Continue ONE truncated project file from the exact tail below.

FILE:
{file_path}

PURPOSE:
{file_entry.get('purpose', '')}

ARCHITECTURE:
{_truncate_context_text(plan.get('architecture_summary', ''), 900, 'continuation architecture')}

EXACT EXISTING TAIL:
<<<EXISTING_TAIL>>>
{tail}
<<<END_EXISTING_TAIL>>>

Return ONLY the missing suffix that comes AFTER the existing tail.
Do not repeat the existing tail.
Do not restart the file.
Do not use Markdown fences.
Do not explain.
Do not call tools.
Keep the continuation concise and finish the file completely.

Use:
<<<CONTINUATION>>>
remaining file content only
<<<END_CONTINUATION>>>
"""

    continuation_prompt = _truncate_context_text(
        continuation_prompt,
        5000,
        label="file continuation prompt",
    )

    print(
        "V25.5 bounded continuation:",
        file_path,
        "| existing chars:",
        len(partial_content),
        "| prompt chars:",
        len(continuation_prompt),
    )

    response = _invoke_llm_with_timeout(
        llm,
        continuation_prompt,
    )

    response_text = extract_response_text(
        response
    ).replace(
        "\r\n",
        "\n",
    ).strip()

    if _response_indicates_output_truncation(
        response
    ):
        raise WholeFileTooLargeError(
            f"The one bounded continuation for `{file_path}` also hit the provider output limit."
        )

    match = re.search(
        r"<<<CONTINUATION>>>\s*\n?(.*?)\n?\s*<<<END_CONTINUATION>>>",
        response_text,
        flags=re.DOTALL,
    )

    if match:
        continuation = match.group(1).rstrip("\n")
    else:
        continuation = _strip_generation_preamble(
            response_text
        )

        if continuation.count("```") % 2 == 1:
            raise WholeFileTooLargeError(
                f"The continuation for `{file_path}` was itself truncated."
            )

    if not continuation.strip():
        raise WholeFileTooLargeError(
            f"The continuation for `{file_path}` was empty."
        )

    return (
        _merge_continuation_without_duplicate_overlap(
            partial_content,
            continuation,
        ),
        response,
    )


def parse_incremental_chunk_response(
    text,
    expected_path,
):
    """
    Parse one bounded continuation chunk for an oversized file.

    The model must return:
        <<<FILE_CHUNK>>>
        ...
        <<<CHUNK_STATUS:CONTINUE>>>
    or:
        <<<CHUNK_STATUS:DONE>>>
    """

    text = str(
        text
        or ""
    ).replace(
        "\r\n",
        "\n",
    ).strip()

    fenced = re.fullmatch(
        r"```(?:[A-Za-z0-9_+.-]+)?\s*\n(.*?)\n```",
        text,
        flags=re.DOTALL,
    )
    if fenced:
        text = fenced.group(1).strip()

    match = re.search(
        (
            r"<<<FILE_CHUNK>>>\s*\n?"
            r"(.*?)"
            r"\n?\s*<<<CHUNK_STATUS:(CONTINUE|DONE)>>>"
        ),
        text,
        flags=re.DOTALL | re.IGNORECASE,
    )

    if not match:
        raise ValueError(
            "The model did not return the required FILE_CHUNK/status block "
            f"for `{expected_path}`."
        )

    chunk = match.group(1).rstrip("\n")
    status = match.group(2).upper()

    if not chunk.strip():
        raise ValueError(
            f"The model returned an empty chunk for `{expected_path}`."
        )

    return (
        chunk,
        status,
    )


def generate_incremental_file_in_chunks(
    llm,
    user_prompt,
    plan,
    file_entry,
    skill_context="",
    document_context="",
):
    """
    Generate one oversized source file across several bounded continuations.

    This is only used after normal one-file generation retries have failed.
    Each continuation receives only the tail of the already generated file,
    not the whole accumulated source, so prompt size remains bounded.
    """

    project_root = plan.get(
        "project_root",
        "",
    )
    file_path = file_entry.get(
        "path",
        "",
    )

    dependency_context = _dependency_context_from_disk(
        project_root,
        file_entry,
    )

    bounded = _build_file_generation_request_context(
        user_prompt=user_prompt,
        plan=plan,
        file_entry=file_entry,
        dependency_context=dependency_context,
        skill_context=skill_context,
        document_context=document_context,
    )

    product_goal = _truncate_context_text(
        bounded["request"],
        1800,
        label="chunked product goal",
    )
    architecture = _truncate_context_text(
        bounded["architecture"],
        900,
        label="chunked architecture",
    )
    dependencies = _truncate_context_text(
        bounded["dependencies"],
        1800,
        label="chunked dependencies",
    )

    accumulated = []
    last_response = None

    for chunk_index in range(
        1,
        MAX_FILE_CHUNKS + 1,
    ):
        existing_text = "\n".join(
            accumulated
        )

        if existing_text:
            continuation_tail = existing_text[
                -MAX_CHUNK_PREFIX_CONTEXT_CHARS:
            ]
            continuation_instruction = f"""
The file has already been generated up to this exact tail:

<<<EXISTING_FILE_TAIL>>>
{continuation_tail}
<<<END_EXISTING_FILE_TAIL>>>

Continue IMMEDIATELY AFTER that tail.
Do not repeat any text from EXISTING_FILE_TAIL.
"""
        else:
            continuation_instruction = """
This is the FIRST chunk. Start at the very beginning of the file.
"""

        chunk_prompt = f"""
You are generating an oversized source file in bounded continuation chunks.

PRODUCT GOAL:
{product_goal}

ARCHITECTURE:
{architecture or "None"}

CURRENT FILE:
Path: {file_path}
Purpose: {file_entry.get('purpose', '')}
Direct dependencies: {file_entry.get('depends_on', [])}

DIRECT DEPENDENCY CONTENT:
{dependencies or "None"}

{continuation_instruction}

CHUNK RULES:
1. Output only the NEXT portion of `{file_path}`.
2. Keep this chunk reasonably small. Prefer clean syntactic boundaries.
3. Do not repeat previously generated content.
4. Do not use Markdown fences or explanatory prose.
5. If more code is still required after this chunk, end with:
   <<<CHUNK_STATUS:CONTINUE>>>
6. If this chunk completes the entire file, end with:
   <<<CHUNK_STATUS:DONE>>>
7. Wrap the chunk itself exactly as:

<<<FILE_CHUNK>>>
next source-code chunk
<<<CHUNK_STATUS:CONTINUE>>>

or DONE on the last chunk.
"""

        chunk_prompt = _truncate_context_text(
            chunk_prompt,
            MAX_CHUNK_REQUEST_CHARS,
            label=f"chunk request {chunk_index}",
        )

        print(
            "Incremental chunk fallback:",
            file_path,
            "| chunk:",
            chunk_index,
            "/",
            MAX_FILE_CHUNKS,
            "| prompt chars:",
            len(chunk_prompt),
        )

        response = _invoke_llm_with_timeout(llm, 
            chunk_prompt
        )
        last_response = response

        chunk_text, status = parse_incremental_chunk_response(
            extract_response_text(
                response
            ),
            expected_path=file_path,
        )

        accumulated.append(
            chunk_text
        )

        if status == "DONE":
            content = "\n".join(
                accumulated
            ).rstrip("\n")

            if not content.strip():
                raise ValueError(
                    f"Chunked fallback produced empty content for `{file_path}`."
                )

            return (
                content,
                last_response,
            )

    raise ValueError(
        f"Chunked fallback for `{file_path}` reached "
        f"{MAX_FILE_CHUNKS} chunks without receiving DONE."
    )


def _is_explicit_whole_file_capacity_failure(error):
    """Return True only for evidence that a complete response hit capacity."""

    message = str(error or "").lower()
    signals = [
        "model output was truncated while generating",
        "output token",
        "max_tokens",
        "max tokens",
        "maximum context",
        "context length",
        "context_length",
        "completion limit",
        "response too large",
        "output too large",
        "token limit",
        "length limit",
        "finish_reason=length",
        "finish reason: length",
    ]
    return any(signal in message for signal in signals)


def generate_incremental_file(
    llm,
    user_prompt,
    plan,
    file_entry,
    skill_context="",
    document_context="",
):
    """Generate one planned file with a one-call normal path.

    v25.5 goals:
    - Normal file: ONE LLM call.
    - Missing wrapper alone: ZERO retry.
    - Timeout/quota/auth error: ZERO retry.
    - Genuine truncation: at most one compact whole-file retry plus one bounded
      continuation; never enter the 12-turn workspace loop.
    - Previously interrupted partial content may be used as recovery context.
    """

    project_root = plan.get(
        "project_root",
        "",
    )
    file_path = str(
        file_entry.get(
            "path",
            "",
        )
        or ""
    )

    dependency_context = _dependency_context_from_disk(
        project_root,
        file_entry,
    )

    bounded = _build_file_generation_request_context(
        user_prompt=user_prompt,
        plan=plan,
        file_entry=file_entry,
        dependency_context=dependency_context,
        skill_context=skill_context,
        document_context=document_context,
    )

    existing_partial = _read_existing_pending_file_content(
        project_root,
        file_path,
    )

    best_partial = str(
        existing_partial
        or ""
    )

    last_error = None

    for attempt in range(
        1,
        MAX_INCREMENTAL_FILE_ATTEMPTS + 1,
    ):
        if attempt == 1:
            # v25.5.1 restores the full bounded project context from v25.4.3.
            # The efficiency gain now comes from accepting valid markerless
            # output on the FIRST call, not from starving the model of context.
            request_context = bounded["request"]
            architecture_context = bounded["architecture"]
            plan_context = bounded["plan"]
            dependency_context_for_attempt = bounded["dependencies"]
            skill_context_for_attempt = bounded["skills"]
            document_context_for_attempt = bounded["documents"]
            prompt_budget = MAX_INCREMENTAL_REQUEST_CHARS
        else:
            # One compact retry is retained only for genuine truncation,
            # refusal/empty output, or another real generation failure.
            request_context = _truncate_context_text(
                bounded["request"],
                1800,
                label="compact retry request",
            )
            architecture_context = _truncate_context_text(
                bounded["architecture"],
                900,
                label="compact retry architecture",
            )
            plan_context = ""
            dependency_context_for_attempt = _truncate_context_text(
                bounded["dependencies"],
                2200,
                label="compact retry dependencies",
            )
            skill_context_for_attempt = ""
            document_context_for_attempt = ""
            prompt_budget = INCREMENTAL_RETRY_PROMPT_CHARS

        existing_context = ""

        if existing_partial:
            existing_context = f"""
INTERRUPTED FILE CONTENT ALREADY ON DISK:
{_bounded_existing_file_context(existing_partial)}

The persisted state still marks this file pending. Treat the text above only as
recovery context. Return the COMPLETE final file, not merely a patch.
"""

        file_prompt = f"""
Generate ONE complete file for an existing software project.

PRODUCT GOAL:
{request_context}

PROJECT ROOT:
{project_root}

ARCHITECTURE:
{architecture_context or "None"}

RELEVANT PLAN:
{plan_context or "None"}

CURRENT FILE:
Path: {file_path}
Purpose: {file_entry.get('purpose', '')}
Artifact type: {file_entry.get('artifact_type', 'source')}
Direct dependencies: {file_entry.get('depends_on', [])}

DIRECT DEPENDENCY CONTENT:
{dependency_context_for_attempt or "None"}

SKILL CONTEXT:
{skill_context_for_attempt or "None"}

DOCUMENT CONTEXT:
{document_context_for_attempt or "None"}

{existing_context}

OUTPUT CONTRACT:
Return ONLY the complete final contents of `{file_path}`.

Preferred wrapper:
<<<FILE_CONTENT>>>
complete file contents
<<<END_FILE_CONTENT>>>

The wrapper is preferred but not required.
Do not use explanatory prose.
Do not call tools.
Do not use placeholders or TODO-only implementation.
Keep the file concise, complete, and consistent with its dependencies.
"""

        file_prompt = _truncate_context_text(
            file_prompt,
            prompt_budget,
            label=f"fast file generation attempt {attempt}",
        )

        print(
            "V25.5 file generation:",
            file_path,
            "| attempt:",
            attempt,
            "/",
            MAX_INCREMENTAL_FILE_ATTEMPTS,
            "| prompt chars:",
            len(file_prompt),
            "| budget:",
            prompt_budget,
        )

        try:
            response = _invoke_llm_with_timeout(
                llm,
                file_prompt,
            )

            response_text = extract_response_text(
                response
            )

            content = parse_incremental_file_response(
                response_text,
                expected_path=file_path,
                allow_markerless=True,
                provider_truncated=_response_indicates_output_truncation(
                    response
                ),
            )

            if not str(
                content
                or ""
            ).strip():
                raise ValueError(
                    f"The model returned empty content for `{file_path}`."
                )

            if attempt == 1:
                print(
                    "V25.5 first-call file accepted:",
                    file_path,
                    "| chars:",
                    len(content),
                )

            return (
                content,
                response,
            )

        except TruncatedFileOutputError as error:
            last_error = error

            if len(
                str(error.partial_content or "")
            ) > len(
                best_partial
            ):
                best_partial = str(
                    error.partial_content
                    or ""
                )

            print(
                "V25.5 explicit truncation:",
                file_path,
                "| attempt:",
                attempt,
                "| partial chars:",
                len(
                    str(
                        error.partial_content
                        or ""
                    )
                ),
            )

            # A compact second whole-file attempt is useful because many
            # providers complete successfully once excess prompt context is
            # removed. Do not use a workspace edit loop.
            continue

        except Exception as error:
            last_error = error

            if _is_non_retryable_generation_provider_error(
                error
            ):
                print(
                    "V25.5 non-retryable provider failure:",
                    file_path,
                    "| no duplicate LLM call",
                    "| error:",
                    str(error)[:700],
                )
                raise

            # Formatting/empty/refusal style problems may receive one compact
            # retry. Missing wrapper alone no longer reaches this branch.
            print(
                "V25.5 compact retry required:",
                file_path,
                "| attempt:",
                attempt,
                "| error:",
                str(error)[:700],
            )

    # Both whole-file attempts provided explicit capacity evidence or otherwise
    # failed. If any usable prefix exists, spend exactly ONE bounded
    # continuation call instead of up to 12 workspace-agent turns.
    if best_partial.strip():
        try:
            completed_content, continuation_response = _complete_truncated_file_once(
                llm=llm,
                user_prompt=user_prompt,
                plan=plan,
                file_entry=file_entry,
                partial_content=best_partial,
            )

            if not completed_content.strip():
                raise WholeFileTooLargeError(
                    f"Continuation recovery produced empty content for `{file_path}`."
                )

            print(
                "V25.5 continuation completed:",
                file_path,
                "| final chars:",
                len(completed_content),
            )

            return (
                completed_content,
                continuation_response,
            )

        except Exception as continuation_error:
            if _is_non_retryable_generation_provider_error(
                continuation_error
            ):
                raise

            raise WholeFileTooLargeError(
                (
                    f"`{file_path}` could not be completed after two bounded "
                    "whole-file attempts and one bounded continuation. "
                    "The file remains pending for resume. "
                    f"Last error: {continuation_error}"
                )
            ) from continuation_error

    raise ValueError(
        f"Fast file generation failed for `{file_path}` after "
        f"{MAX_INCREMENTAL_FILE_ATTEMPTS} bounded attempts. "
        f"Last error: {last_error}"
    )


def write_incremental_file(
    project_root,
    relative_path,
    content,
):
    """Write one completed file immediately and return deterministic tool evidence."""

    relative_path = normalize_manifest_relative_path(
        relative_path
    ).strip()

    relative_obj = Path(
        relative_path
    )

    if (
        relative_obj.is_absolute()
        or ".." in relative_obj.parts
        or re.match(
            r"^[A-Za-z]:",
            relative_path,
        )
    ):
        raise ValueError(
            f"Rejected unsafe incremental file path: {relative_path}"
        )

    full_path = _join_project_path(
        project_root,
        relative_path,
    )

    if re.match(
        r"^[A-Za-z]:\\",
        full_path,
    ):
        parent_directory = ntpath.dirname(
            full_path
        )
    else:
        parent_directory = str(
            Path(full_path).parent
        )

    tools_used = []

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
            "tool_engine": "python_v23_workspace_coder",
        }
    )

    if (
        not isinstance(
            directory_result,
            dict,
        )
        or directory_result.get(
            "success"
        ) is not True
    ):
        raise ValueError(
            f"Could not create parent directory for `{relative_path}`: "
            f"{serialize_tool_result(directory_result)}"
        )

    write_result = execute_tool(
        "write_file",
        {
            "path": full_path,
            "content": str(
                content
            ),
            "overwrite": True,
        },
    )

    tools_used.append(
        {
            "tool_name": "write_file",
            "arguments": {
                "path": full_path,
                "overwrite": True,
            },
            "result": write_result,
            "tool_engine": "python_v23_workspace_coder",
        }
    )

    if (
        not isinstance(
            write_result,
            dict,
        )
        or write_result.get(
            "success"
        ) is not True
    ):
        raise ValueError(
            f"Could not write `{relative_path}`: "
            f"{serialize_tool_result(write_result)}"
        )

    return {
        "full_path": full_path,
        "tools_used": tools_used,
    }


def _update_generation_state_file_status(
    state,
    relative_path,
    status,
    error="",
):
    """Update one file entry in the in-memory persistent generation state."""

    target = normalize_manifest_relative_path(
        relative_path
    ).lower()

    for item in state.get(
        "files",
        [],
    ):
        if normalize_manifest_relative_path(
            item.get(
                "path",
                "",
            )
        ).lower() == target:
            item["status"] = status
            item["error"] = str(
                error
                or ""
            )
            return


def _plan_from_generation_state(
    state,
):
    """Reconstruct a validated plan from persistent resume state."""

    raw_plan = {
        "project_root": state.get(
            "project_root",
            "",
        ),
        "architecture_summary": state.get(
            "architecture_summary",
            "",
        ),
        "files": [
            {
                "path": item.get(
                    "path",
                    "",
                ),
                "purpose": item.get(
                    "purpose",
                    "",
                ),
                "artifact_type": item.get(
                    "artifact_type",
                    "source",
                ),
                "depends_on": item.get(
                    "depends_on",
                    [],
                ),
            }
            for item in state.get(
                "files",
                [],
            )
            if isinstance(
                item,
                dict,
            )
        ],
    }

    # v25.4.3:
    # A legacy restructure can legitimately contain more files than the normal
    # greenfield generation ceiling because it preserves all existing files and
    # adds missing requested artifacts. After approval, the rewritten state is
    # reconstructed here before generation resumes. Previously this function
    # silently re-applied the normal 40-file limit and caused the approved
    # recovery to fail with "43 > 40".
    #
    # Only legacy-restructured state receives the bounded larger allowance.
    # Normal generation/resume behavior remains unchanged.
    max_files = None

    if state.get("legacy_restructure_applied"):
        existing_state_count = len([
            item
            for item in (state.get("files", []) or [])
            if isinstance(item, dict)
        ])

        max_files = min(
            80,
            max(
                MAX_INCREMENTAL_FILES,
                existing_state_count + 24,
            ),
        )

    return validate_incremental_plan(
        raw_plan,
        requested_project_root=state.get(
            "project_root",
            "",
        ),
        max_files=max_files,
    )


def read_incremental_manifest_from_disk(
    project_root,
    plan,
    max_chars_per_file=100000,
):
    """
    Rebuild an in-memory manifest from the files that were actually written.

    Existing post-generation component discovery/build/runtime logic can then
    remain unchanged.
    """

    files = []
    tools_used = []
    missing = []

    for file_entry in plan.get(
        "files",
        [],
    ):
        relative_path = file_entry.get(
            "path",
            "",
        )

        full_path = _join_project_path(
            project_root,
            relative_path,
        )

        arguments = {
            "path": full_path,
            "max_chars": max_chars_per_file,
        }

        result = execute_tool(
            "read_file",
            arguments,
        )

        tools_used.append(
            {
                "tool_name": "read_file",
                "arguments": arguments,
                "result": {
                    "success": bool(
                        isinstance(
                            result,
                            dict,
                        )
                        and not result.get(
                            "error"
                        )
                        and result.get(
                            "success"
                        ) is not False
                    ),
                    "path": full_path,
                },
                "tool_engine": "python_incremental_verifier",
            }
        )

        if (
            not isinstance(
                result,
                dict,
            )
            or result.get(
                "error"
            )
            or result.get(
                "success"
            ) is False
        ):
            missing.append(
                relative_path
            )
            continue

        files.append(
            {
                "path": relative_path,
                "content": str(
                    result.get(
                        "content",
                        "",
                    )
                    or ""
                ),
            }
        )

    return {
        "manifest": {
            "project_root": project_root,
            "files": files,
        },
        "missing_files": missing,
        "tools_used": tools_used,
    }



# =========================================================
# V23 WORKSPACE-AWARE CODING ENGINE
# =========================================================

def _v23_read_text_file(
    path,
    max_chars,
):
    """Read a workspace file without raising when it does not yet exist."""

    result = execute_tool(
        "read_file",
        {
            "path": path,
            "max_chars": max_chars,
        },
    )

    if (
        not isinstance(result, dict)
        or result.get("error")
        or result.get("success") is False
    ):
        return {
            "exists": False,
            "content": "",
            "result": result,
        }

    return {
        "exists": True,
        "content": str(result.get("content", "") or ""),
        "result": result,
    }


def _v23_bounded_file_context(
    content,
    max_chars=V23_MAX_CURRENT_FILE_CONTEXT_CHARS,
):
    """
    Keep useful head + tail context for a growing source file.

    Exact edit anchors usually live near declarations or recent code, so
    preserving both ends is more useful than sending only the beginning.
    """

    content = str(content or "")

    if len(content) <= max_chars:
        return content

    head_budget = max_chars // 2
    tail_budget = max_chars - head_budget

    return (
        content[:head_budget]
        + "\n\n...[middle omitted by v23 workspace context budget]...\n\n"
        + content[-tail_budget:]
    )


def _v23_extract_json_object(
    text,
):
    """
    Parse one compact workspace action resiliently.

    Preferred output is strict JSON, but OpenAI-compatible models sometimes
    return a Python-style dictionary with single quotes or a trailing comma.
    v23.1 accepts those harmless formatting deviations while still requiring a
    dictionary with a supported workspace action.
    """

    raw = str(
        text
        or ""
    ).strip()

    # Remove one outer Markdown fence when the model adds it despite the prompt.
    fenced = re.fullmatch(
        r"```(?:json|python|text)?\s*\n?(.*?)\n?```",
        raw,
        flags=(
            re.IGNORECASE
            | re.DOTALL
        ),
    )

    if fenced:
        raw = fenced.group(1).strip()

    cleaned = clean_possible_json(
        raw
    ).strip()

    candidates = []

    if cleaned:
        candidates.append(
            cleaned
        )

    # Extract the first balanced object from surrounding prose.
    start = cleaned.find("{")

    if start >= 0:
        depth = 0
        in_string = False
        quote_char = ""
        escaped = False

        for index in range(
            start,
            len(cleaned),
        ):
            char = cleaned[index]

            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == quote_char:
                    in_string = False
                    quote_char = ""
                continue

            if char in {
                '"',
                "'",
            }:
                in_string = True
                quote_char = char
                continue

            if char == "{":
                depth += 1

            elif char == "}":
                depth -= 1

                if depth == 0:
                    candidate = cleaned[
                        start:index + 1
                    ]

                    if candidate not in candidates:
                        candidates.append(
                            candidate
                        )

                    break

    errors = []

    for candidate in candidates:
        # 1. Strict JSON.
        try:
            payload = json.loads(
                candidate
            )

            if isinstance(
                payload,
                dict,
            ):
                return payload

        except Exception as error:
            errors.append(
                f"json: {error}"
            )

        # 2. Python-literal dictionary.
        # Handles model output such as:
        # {'action': 'replace', 'path': 'src/game.js', ...}
        try:
            payload = py_ast.literal_eval(
                candidate
            )

            if isinstance(
                payload,
                dict,
            ):
                return payload

        except Exception as error:
            errors.append(
                f"literal: {error}"
            )

        # 3. Conservative trailing-comma repair for otherwise-valid JSON.
        repaired = re.sub(
            r",\s*([}\]])",
            r"\1",
            candidate,
        )

        if repaired != candidate:
            try:
                payload = json.loads(
                    repaired
                )

                if isinstance(
                    payload,
                    dict,
                ):
                    return payload

            except Exception as error:
                errors.append(
                    f"repaired-json: {error}"
                )

    # 4. Conservative JavaScript-object repair:
    #    { action: "write", path: "src/game.js", ... }
    # Only quote identifier-like keys that appear immediately after { or ,.
    for candidate in candidates:
        js_repaired = re.sub(
            r'([{,]\s*)([A-Za-z_][A-Za-z0-9_]*)\s*:',
            r'\1"\2":',
            candidate,
        )

        # Remove a trailing comma before a closing bracket/brace.
        js_repaired = re.sub(
            r",\s*([}\]])",
            r"\1",
            js_repaired,
        )

        if js_repaired != candidate:
            try:
                payload = json.loads(
                    js_repaired
                )

                if isinstance(
                    payload,
                    dict,
                ):
                    return payload

            except Exception as error:
                errors.append(
                    f"js-object-repair: {error}"
                )

            try:
                payload = py_ast.literal_eval(
                    js_repaired
                )

                if isinstance(
                    payload,
                    dict,
                ):
                    return payload

            except Exception as error:
                errors.append(
                    f"js-literal-repair: {error}"
                )

    diagnostic = (
        "; ".join(
            errors[-5:]
        )
        or "no parseable object found"
    )

    raise ValueError(
        "Workspace coding model did not return a parseable action object. "
        f"Parser diagnostics: {diagnostic}"
    )


def _v23_normalize_workspace_action(
    action,
):
    """
    Normalize harmless provider formatting differences before execution.

    Supported actions remain intentionally tiny: read, write, replace, complete.
    """

    if not isinstance(
        action,
        dict,
    ):
        raise ValueError(
            "Workspace coding action must be an object."
        )

    normalized = dict(
        action
    )

    raw_action = str(
        normalized.get(
            "action",
            "",
        )
        or ""
    ).strip().lower()

    aliases = {
        "create": "write",
        "write_file": "write",
        "update": "replace",
        "edit": "replace",
        "replace_in_file": "replace",
        "read_file": "read",
        "inspect": "read",
        "view": "read",
        "observe": "read",
        "done": "complete",
        "finished": "complete",
    }

    normalized["action"] = aliases.get(
        raw_action,
        raw_action,
    )

    if normalized["action"] not in {
        "read",
        "write",
        "replace",
        "complete",
    }:
        raise ValueError(
            "Unsupported workspace action returned by model: "
            f"{normalized['action'] or '<empty>'}"
        )

    return normalized


def _v23_repair_action_response(
    llm,
    raw_response_text,
    expected_path,
    file_exists,
):
    """
    Convert a malformed action response into one strict JSON action.

    This is a tiny control-plane repair call, not source-code generation.
    It prevents a harmless formatting mistake from aborting the whole
    workspace loop.
    """

    raw_response_text = _truncate_context_text(
        raw_response_text,
        1800,
        label="malformed action response",
    )

    allowed = (
        "read, replace, or complete"
        if file_exists
        else "read or write"
    )

    repair_prompt = f"""
Convert the malformed workspace-action response below into ONE strict JSON object.

EXPECTED FILE:
{expected_path}

ALLOWED ACTIONS:
{allowed}

MALFORMED RESPONSE:
{raw_response_text}

RULES:
1. Preserve the intended code/text values as faithfully as possible.
2. Use DOUBLE-QUOTED JSON property names and string values.
3. Return JSON only. No Markdown. No explanation.
4. Valid schemas are:

For a safe observation of the target file:
{{
  "action": "read",
  "path": "{expected_path}",
  "reason": "short reason"
}}

For a new file:
{{
  "action": "write",
  "path": "{expected_path}",
  "content": "bounded implementation",
  "reason": "short reason"
}}

For an existing file:
{{
  "action": "replace",
  "path": "{expected_path}",
  "old_text": "exact existing text",
  "new_text": "replacement text",
  "reason": "short reason"
}}

or:
{{
  "action": "complete",
  "path": "{expected_path}",
  "reason": "short reason"
}}
"""

    repair_prompt = _truncate_context_text(
        repair_prompt,
        V23_ACTION_REPAIR_PROMPT_CHARS,
        label="v23 action repair",
    )

    response = _invoke_llm_with_timeout(llm, 
        repair_prompt
    )

    return (
        _v23_extract_json_object(
            extract_response_text(
                response
            )
        ),
        response,
    )


def _v23_get_action_with_repair(
    llm,
    prompt,
    expected_path,
    file_exists,
):
    """
    Get one workspace action without letting formatting alone kill progress.

    Flow:
      normal action call
      -> tolerant parser
      -> up to two tiny repair calls
      -> fail closed only if all parsing/repair attempts fail
    """

    response = _invoke_llm_with_timeout(llm, 
        prompt
    )

    raw_text = extract_response_text(
        response
    )

    try:
        action = _v23_extract_json_object(
            raw_text
        )

        return (
            _v23_normalize_workspace_action(
                action
            ),
            response,
        )

    except Exception as first_error:
        last_error = first_error
        repair_source = raw_text
        last_response = response

    for repair_attempt in range(
        1,
        V23_ACTION_PARSE_RETRIES + 1,
    ):
        print(
            "V23 workspace action repair:",
            expected_path,
            "| attempt:",
            repair_attempt,
            "/",
            V23_ACTION_PARSE_RETRIES,
        )

        try:
            action, repair_response = _v23_repair_action_response(
                llm=llm,
                raw_response_text=repair_source,
                expected_path=expected_path,
                file_exists=file_exists,
            )

            return (
                _v23_normalize_workspace_action(
                    action
                ),
                repair_response,
            )

        except Exception as error:
            last_error = error
            last_response = repair_response if "repair_response" in locals() else last_response
            repair_source = str(
                repair_source
            )

    raise ValueError(
        "Workspace action remained unparseable after tolerant parsing and "
        f"{V23_ACTION_PARSE_RETRIES} repair attempts. Last error: {last_error}"
    )


def _v23_validate_relative_target(
    expected_relative_path,
    proposed_path,
):
    """Prevent the workspace loop from editing a different planned file."""

    expected = normalize_manifest_relative_path(
        expected_relative_path
    ).strip()

    proposed = normalize_manifest_relative_path(
        proposed_path
        or expected
    ).strip()

    if proposed.lower() != expected.lower():
        raise ValueError(
            "Workspace coding action attempted to edit a different file. "
            f"Expected `{expected}` but received `{proposed}`."
        )

    return expected


def _v23_collect_tree(
    project_root,
):
    """Collect a small real workspace tree for the coding decision."""

    result = execute_tool(
        "repository_tree",
        {
            "path": project_root,
            "max_depth": 4,
        },
    )

    if (
        isinstance(result, dict)
        and not result.get("error")
        and result.get("success") is not False
    ):
        return str(result.get("tree", "") or "")[:V23_MAX_PROJECT_TREE_CHARS]

    return ""


def _v23_action_prompt(
    user_prompt,
    project_root,
    plan,
    file_entry,
    current_content,
    file_exists,
    previous_observation="",
):
    """
    Ask for ONE small coding action against the actual target file.

    The model never needs to serialize a giant complete project/file. It only
    proposes one bounded write/replace or declares the current file complete.
    """

    dependency_context = _dependency_context_from_disk(
        project_root,
        file_entry,
    )

    bounded = _build_file_generation_request_context(
        user_prompt=user_prompt,
        plan=plan,
        file_entry=file_entry,
        dependency_context=dependency_context,
        skill_context="",
        document_context="",
    )

    current_context = _v23_bounded_file_context(
        current_content
    )

    tree_context = _v23_collect_tree(
        project_root
    )

    observation = _truncate_context_text(
        previous_observation,
        V23_MAX_WORKSPACE_ERROR_CHARS,
        label="previous workspace observation",
    )

    if file_exists:
        action_rules = f"""
The file already exists. Choose exactly ONE action:

A) Small targeted replacement:
{{
  "action": "replace",
  "path": "{file_entry.get('path', '')}",
  "old_text": "exact text copied from CURRENT FILE",
  "new_text": "replacement text",
  "reason": "short reason"
}}

B) If the file already satisfies its assigned purpose:
{{
  "action": "complete",
  "path": "{file_entry.get('path', '')}",
  "reason": "why the file is sufficiently complete"
}}

Do NOT return the entire file again.
old_text must be an exact, non-empty substring visible in CURRENT FILE.
Keep new_text under about {V23_MAX_REPLACEMENT_CHARS} characters.
"""
    else:
        action_rules = f"""
The file does not exist yet. Return exactly ONE bounded initial write:

{{
  "action": "write",
  "path": "{file_entry.get('path', '')}",
  "content": "concise functional starting implementation",
  "reason": "short reason"
}}

IMPORTANT:
- HARD LIMIT: keep content under {V23_MAX_INITIAL_FILE_CHARS} characters.
- If the full implementation would be larger, write only the smallest valid
  architectural skeleton now. Later iterations will refine the same file.
- Create a maintainable, functional skeleton, not a giant monolith.
- Delegate responsibilities to the other planned modules instead of
  implementing the whole application inside this one file.
- Do not use placeholders such as TODO-only code.
"""

    prompt = f"""
You are the workspace coding controller for ONE planned file.

PRODUCT GOAL:
{_truncate_context_text(bounded["request"], 2400, "v23 product goal")}

PROJECT ROOT:
{project_root}

ARCHITECTURE:
{_truncate_context_text(bounded["architecture"], 1200, "v23 architecture")}

TARGET FILE:
Path: {file_entry.get('path', '')}
Purpose: {file_entry.get('purpose', '')}
Direct dependencies: {file_entry.get('depends_on', [])}

REAL WORKSPACE TREE:
{tree_context or "Unavailable"}

DIRECT DEPENDENCY CONTEXT:
{_truncate_context_text(bounded["dependencies"], 2200, "v23 dependencies") or "None"}

CURRENT FILE EXISTS:
{file_exists}

CURRENT FILE:
{current_context or "None"}

PREVIOUS TOOL/VALIDATION OBSERVATION:
{observation or "None"}

WORKSPACE ACTION CONTRACT:
{action_rules}

GENERAL RULES:
1. Return ONLY one object. Strict JSON with DOUBLE-QUOTED property names is preferred.
   Do not use Markdown fences or explanatory prose.
2. Perform ONE small step, not the whole project.
3. Supported actions are read, write, replace, complete.
   The current target file is already supplied below, so prefer write/replace/complete.
   Use read only when you need a fresh observation before editing.
3. Do not call tools yourself; Python executes the approved action.
4. Do not edit another file.
5. Do not install dependencies here.
6. Keep code concise and compatible with the observed architecture.
7. If the current file is already good enough for its assigned responsibility,
   use action="complete" instead of rewriting it.
"""

    return _truncate_context_text(
        prompt,
        V23_MAX_ACTION_PROMPT_CHARS,
        label="v23 workspace action prompt",
    )



def _v24_workspace_action_is_oversized(
    action,
):
    """Return True when a valid workspace action exceeds the safe edit budget."""

    action_type = str(
        (action or {}).get(
            "action",
            "",
        )
        or ""
    ).strip().lower()

    if action_type == "write":
        content = str(
            (action or {}).get(
                "content",
                "",
            )
            or ""
        )
        return len(content) > V23_MAX_INITIAL_FILE_CHARS * 2

    if action_type == "replace":
        new_text = str(
            (action or {}).get(
                "new_text",
                "",
            )
            or ""
        )
        return len(new_text) > V23_MAX_REPLACEMENT_CHARS * 2

    return False


def _v24_compact_oversized_workspace_action(
    llm,
    action,
    expected_path,
    file_exists,
):
    """
    Recover from a semantically valid but oversized coding action.

    Mature coding agents should not abort a project because one source file is
    large. Ask the model for ONE smaller first edit and let subsequent workspace
    iterations refine the real file on disk.
    """

    action_type = str(
        (action or {}).get(
            "action",
            "",
        )
        or ""
    ).strip().lower()

    if action_type == "write":
        oversized_text = str(
            (action or {}).get(
                "content",
                "",
            )
            or ""
        )
        max_chars = V23_MAX_INITIAL_FILE_CHARS
        allowed_action = "write"
        contract = f"""
Return one smaller initial write:
{{
  "action": "write",
  "path": "{expected_path}",
  "content": "small functional skeleton",
  "reason": "short reason"
}}
"""
    else:
        oversized_text = str(
            (action or {}).get(
                "new_text",
                "",
            )
            or ""
        )
        max_chars = V23_MAX_REPLACEMENT_CHARS
        allowed_action = "replace"
        old_text = str(
            (action or {}).get(
                "old_text",
                "",
            )
            or ""
        )
        contract = f"""
Return one smaller targeted replacement:
{{
  "action": "replace",
  "path": "{expected_path}",
  "old_text": {old_text!r},
  "new_text": "small focused replacement",
  "reason": "short reason"
}}
"""

    # Only bounded source context is needed to recover intent. The next loop
    # observes the real workspace again and can continue refinement.
    source_excerpt = _truncate_context_text(
        oversized_text,
        4200,
        label="oversized workspace action",
    )

    prompt = f"""
The previous workspace coding action for `{expected_path}` was valid in intent
but too large to execute safely.

Do NOT abandon the file.
Convert it into ONE small first step that can be refined in later iterations.

FILE EXISTS:
{file_exists}

ALLOWED ACTION:
{allowed_action}

MAXIMUM CODE/TEXT BUDGET:
Keep the generated code/text comfortably below {max_chars} characters.

INTENDED OVERSIZED CONTENT EXCERPT:
{source_excerpt}

REQUIRED JSON CONTRACT:
{contract}

RULES:
1. Return strict JSON only.
2. Preserve the most important imports, public interfaces, orchestration shape,
   or other architectural contracts needed by this file.
3. Prefer a small valid implementation over a monolithic implementation.
4. Do not use TODO-only placeholders.
5. Do not edit another file.
6. Later workspace iterations will observe this file and refine it.
"""

    response = _invoke_llm_with_timeout(llm, 
        _truncate_context_text(
            prompt,
            6500,
            label="oversized workspace action recovery prompt",
        )
    )

    recovered = _v23_normalize_workspace_action(
        _v23_extract_json_object(
            extract_response_text(
                response
            )
        )
    )

    _v23_validate_relative_target(
        expected_path,
        recovered.get(
            "path",
            expected_path,
        ),
    )

    if recovered.get("action") != allowed_action:
        raise ValueError(
            "Oversized action recovery returned an unexpected action: "
            f"{recovered.get('action')}"
        )

    if _v24_workspace_action_is_oversized(
        recovered
    ):
        raise ValueError(
            "Oversized action recovery still exceeded the safe workspace budget."
        )

    return recovered, response



def _v24_recover_stale_replace_action(
    llm,
    project_root,
    relative_path,
    action,
):
    """
    Recover when replace_in_file rejects old_text because the model's edit was
    based on stale or slightly mismatched workspace text.

    Re-read the real file, then ask for one fresh exact-substring replacement.
    """

    full_path = _join_project_path(
        project_root,
        relative_path,
    )

    read_result = _v23_read_text_file(
        full_path,
        max_chars=100000,
    )

    if not read_result.get(
        "exists"
    ):
        raise ValueError(
            "Cannot recover a stale replacement because the target file "
            f"does not exist: {relative_path}"
        )

    current_content = str(
        read_result.get(
            "content",
            "",
        )
        or ""
    )

    if not current_content:
        raise ValueError(
            "Cannot recover a stale replacement because the target file is empty: "
            f"{relative_path}"
        )

    failed_old_text = str(
        (action or {}).get(
            "old_text",
            "",
        )
        or ""
    )

    failed_new_text = str(
        (action or {}).get(
            "new_text",
            "",
        )
        or ""
    )

    prompt = f"""
A workspace replacement for `{relative_path}` failed because the supplied
old_text was not an exact substring of the real file.

Do NOT abandon the file.
Use the CURRENT FILE CONTENT below as the only source of truth.

CURRENT FILE:
{_v23_bounded_file_context(current_content)}

FAILED EDIT INTENT:
old_text:
{_truncate_context_text(failed_old_text, 1600, "failed old_text")}

new_text:
{_truncate_context_text(failed_new_text, 2400, "failed new_text")}

Return ONE fresh targeted edit as strict JSON:

{{
  "action": "replace",
  "path": "{relative_path}",
  "old_text": "EXACT non-empty substring copied verbatim from CURRENT FILE",
  "new_text": "small focused replacement",
  "reason": "short reason"
}}

RULES:
1. old_text MUST appear verbatim in CURRENT FILE.
2. Keep new_text comfortably below {V23_MAX_REPLACEMENT_CHARS} characters.
3. Preserve the original edit intent where it still makes sense.
4. Do not return the whole file.
5. Do not edit another file.
6. Return JSON only.
"""

    response = _invoke_llm_with_timeout(llm, 
        _truncate_context_text(
            prompt,
            9000,
            label="stale replace recovery prompt",
        )
    )

    recovered = _v23_normalize_workspace_action(
        _v23_extract_json_object(
            extract_response_text(
                response
            )
        )
    )

    _v23_validate_relative_target(
        relative_path,
        recovered.get(
            "path",
            relative_path,
        ),
    )

    if recovered.get(
        "action"
    ) != "replace":
        raise ValueError(
            "Stale replacement recovery did not return a replace action."
        )

    recovered_old_text = str(
        recovered.get(
            "old_text",
            "",
        )
        or ""
    )

    if (
        not recovered_old_text
        or recovered_old_text not in current_content
    ):
        raise ValueError(
            "Stale replacement recovery still returned old_text that is not "
            "present in the current file."
        )

    if _v24_workspace_action_is_oversized(
        recovered
    ):
        raise ValueError(
            "Stale replacement recovery returned an oversized replacement."
        )

    return recovered, response


def _v23_execute_workspace_action(
    project_root,
    relative_path,
    action,
):
    """Execute one validated workspace action through existing safe tools."""

    action_type = str(
        action.get(
            "action",
            "",
        )
        or ""
    ).strip().lower()

    relative_path = _v23_validate_relative_target(
        relative_path,
        action.get(
            "path",
            relative_path,
        ),
    )

    full_path = _join_project_path(
        project_root,
        relative_path,
    )

    if action_type == "read":
        read_result = _v23_read_text_file(
            full_path,
            max_chars=100000,
        )

        exists = bool(
            read_result.get(
                "exists"
            )
        )

        content = str(
            read_result.get(
                "content",
                "",
            )
            or ""
        )

        tool_record = {
            "tool_name": "read_file",
            "arguments": {
                "path": full_path,
            },
            "result": read_result.get(
                "result",
                read_result,
            ),
            "tool_engine": "python_v23_workspace_coder",
        }

        if exists:
            observation = (
                f"Read workspace file {relative_path}. "
                f"Current size: {len(content)} characters. "
                "The next workspace iteration will receive the refreshed file content."
            )
        else:
            observation = (
                f"Workspace file {relative_path} does not exist yet. "
                "The next workspace action should create it with a bounded write."
            )

        return {
            "success": True,
            "complete": False,
            "tools_used": [tool_record],
            "observation": observation,
        }

    if action_type == "complete":
        return {
            "success": True,
            "complete": True,
            "tools_used": [],
            "observation": str(action.get("reason", "") or ""),
        }

    if action_type == "write":
        content = str(
            action.get(
                "content",
                "",
            )
            or ""
        )

        if not content.strip():
            raise ValueError(
                "Workspace write action returned empty content."
            )

        if len(content) > V23_MAX_INITIAL_FILE_CHARS * 2:
            raise ValueError(
                "Workspace write action was too large. The v23 engine requires "
                "a small initial implementation that can be refined later."
            )

        write_result = write_incremental_file(
            project_root=project_root,
            relative_path=relative_path,
            content=content,
        )

        return {
            "success": True,
            "complete": False,
            "tools_used": write_result.get("tools_used", []),
            "observation": (
                f"Wrote initial workspace implementation for {relative_path} "
                f"({len(content)} characters)."
            ),
        }

    if action_type == "replace":
        old_text = str(
            action.get(
                "old_text",
                "",
            )
            or ""
        )
        new_text = str(
            action.get(
                "new_text",
                "",
            )
            or ""
        )

        if not old_text:
            raise ValueError(
                "Workspace replace action requires non-empty old_text."
            )

        if len(new_text) > V23_MAX_REPLACEMENT_CHARS * 2:
            raise ValueError(
                "Workspace replacement was too large. Use a smaller focused edit."
            )

        result = execute_tool(
            "replace_in_file",
            {
                "path": full_path,
                "old_text": old_text,
                "new_text": new_text,
                "replace_all": False,
            },
        )

        record = {
            "tool_name": "replace_in_file",
            "arguments": {
                "path": full_path,
                "old_text_chars": len(old_text),
                "new_text_chars": len(new_text),
                "replace_all": False,
            },
            "result": result,
            "tool_engine": "python_v23_workspace_coder",
        }

        if (
            not isinstance(result, dict)
            or result.get("error")
            or result.get("success") is not True
        ):
            raise ValueError(
                "Workspace replacement failed: "
                f"{serialize_tool_result(result)}"
            )

        return {
            "success": True,
            "complete": False,
            "tools_used": [record],
            "observation": (
                f"Applied focused replacement to {relative_path} "
                f"({len(old_text)} -> {len(new_text)} characters)."
            ),
        }

    raise ValueError(
        "Unsupported v23 workspace action: "
        f"{action_type or '<empty>'}"
    )


def v23_complete_file_with_workspace_loop(
    llm,
    user_prompt,
    plan,
    file_entry,
):
    """
    Complete one planned file by repeatedly observing and editing real disk state.

    This is the architectural replacement for the fragile giant-file/chunk
    serialization path. Each LLM turn is small and every successful edit is
    immediately durable on disk.
    """

    project_root = str(
        plan.get(
            "project_root",
            "",
        )
        or ""
    )
    relative_path = str(
        file_entry.get(
            "path",
            "",
        )
        or ""
    )

    full_path = _join_project_path(
        project_root,
        relative_path,
    )

    tools_used = []
    previous_observation = ""
    last_response = None

    for iteration in range(
        1,
        V23_MAX_FILE_ITERATIONS + 1,
    ):
        read_result = _v23_read_text_file(
            full_path,
            max_chars=100000,
        )

        file_exists = bool(
            read_result.get(
                "exists"
            )
        )
        current_content = str(
            read_result.get(
                "content",
                "",
            )
            or ""
        )

        print(
            "V23 workspace file:",
            relative_path,
            "| iteration:",
            iteration,
            "/",
            V23_MAX_FILE_ITERATIONS,
            "| exists:",
            file_exists,
            "| chars:",
            len(current_content),
        )

        prompt = _v23_action_prompt(
            user_prompt=user_prompt,
            project_root=project_root,
            plan=plan,
            file_entry=file_entry,
            current_content=current_content,
            file_exists=file_exists,
            previous_observation=previous_observation,
        )

        (
            action,
            action_response,
        ) = _v23_get_action_with_repair(
            llm=llm,
            prompt=prompt,
            expected_path=relative_path,
            file_exists=file_exists,
        )

        last_response = action_response

        action_type = str(
            action.get(
                "action",
                "",
            )
            or ""
        ).strip().lower()

        print(
            "V23 workspace action:",
            relative_path,
            "->",
            action_type,
        )

        # A provider may choose "read" even though the loop already supplied the
        # current target content. Permit one such observation, but fail closed on
        # an immediate repeated read so the model cannot burn all iterations
        # without making progress.
        if (
            action_type == "read"
            and previous_observation.startswith(
                (
                    "Read workspace file ",
                    "Workspace file ",
                )
            )
        ):
            raise ValueError(
                "Workspace model requested a repeated read without making an edit. "
                "The current target state was already supplied; expected write, "
                "replace, or complete on the next action."
            )

        # A semantically valid action can still be too large for one safe write.
        # Do not abort the entire resumable project. Convert it into a smaller
        # first edit and continue refining the same real file on later iterations.
        if _v24_workspace_action_is_oversized(
            action
        ):
            print(
                "V24 oversized workspace action recovery:",
                relative_path,
                "| action:",
                action_type,
            )

            recovery_error = None

            for recovery_attempt in range(
                1,
                3,
            ):
                try:
                    (
                        action,
                        recovery_response,
                    ) = _v24_compact_oversized_workspace_action(
                        llm=llm,
                        action=action,
                        expected_path=relative_path,
                        file_exists=file_exists,
                    )

                    last_response = recovery_response
                    action_type = str(
                        action.get(
                            "action",
                            "",
                        )
                        or ""
                    ).strip().lower()

                    print(
                        "V24 oversized action recovered:",
                        relative_path,
                        "| attempt:",
                        recovery_attempt,
                        "| action:",
                        action_type,
                    )
                    recovery_error = None
                    break

                except Exception as error:
                    recovery_error = error
                    print(
                        "V24 oversized action recovery retry:",
                        relative_path,
                        "| attempt:",
                        recovery_attempt,
                        "| error:",
                        str(error)[:500],
                    )

            if recovery_error is not None:
                raise ValueError(
                    "Workspace action remained oversized after automatic "
                    f"decomposition attempts: {recovery_error}"
                )

        try:
            result = _v23_execute_workspace_action(
                project_root=project_root,
                relative_path=relative_path,
                action=action,
            )

        except Exception as execution_error:
            error_text = str(
                execution_error
            )

            # replace_in_file is exact-match by design. Models can occasionally
            # propose an old_text copied from stale context or with a tiny
            # whitespace mismatch. Re-read the real file and repair the edit
            # instead of aborting the entire resumable project.
            if (
                action_type == "replace"
                and (
                    "Target text was not found" in error_text
                    or "Workspace replacement failed" in error_text
                )
            ):
                print(
                    "V24 stale replacement recovery:",
                    relative_path,
                )

                replacement_error = None

                for replacement_attempt in range(
                    1,
                    3,
                ):
                    try:
                        (
                            action,
                            recovery_response,
                        ) = _v24_recover_stale_replace_action(
                            llm=llm,
                            project_root=project_root,
                            relative_path=relative_path,
                            action=action,
                        )

                        last_response = recovery_response

                        result = _v23_execute_workspace_action(
                            project_root=project_root,
                            relative_path=relative_path,
                            action=action,
                        )

                        print(
                            "V24 stale replacement recovered:",
                            relative_path,
                            "| attempt:",
                            replacement_attempt,
                        )

                        replacement_error = None
                        break

                    except Exception as recovery_error:
                        replacement_error = recovery_error
                        print(
                            "V24 stale replacement recovery retry:",
                            relative_path,
                            "| attempt:",
                            replacement_attempt,
                            "| error:",
                            str(recovery_error)[:500],
                        )

                if replacement_error is not None:
                    raise ValueError(
                        "Workspace replacement remained stale after automatic "
                        f"recovery attempts: {replacement_error}"
                    ) from execution_error

            else:
                raise

        tools_used.extend(
            result.get(
                "tools_used",
                [],
            )
        )

        previous_observation = str(
            result.get(
                "observation",
                "",
            )
            or ""
        )

        if result.get(
            "complete"
        ):
            final_read = _v23_read_text_file(
                full_path,
                max_chars=100000,
            )

            if not final_read.get(
                "exists"
            ):
                raise ValueError(
                    "Workspace model declared the file complete, but the file "
                    f"does not exist: {relative_path}"
                )

            final_content = str(
                final_read.get(
                    "content",
                    "",
                )
                or ""
            )

            if not final_content.strip():
                raise ValueError(
                    "Workspace model declared an empty file complete: "
                    f"{relative_path}"
                )

            return {
                "success": True,
                "content": final_content,
                "tools_used": tools_used,
                "last_response": last_response,
                "iterations": iteration,
            }

    # Fail closed. The file remains on disk for the next resume and can continue
    # from real content rather than starting again.
    raise ValueError(
        f"V23 workspace loop reached {V23_MAX_FILE_ITERATIONS} iterations "
        f"for `{relative_path}` without a complete decision. Existing edits "
        "were preserved on disk for the next resume."
    )



# =========================================================
# V25.1 ADAPTIVE WHOLE-FILE WRITER
# =========================================================
#
# Default:
#   generate ONE complete file -> write it atomically -> persist state
#
# Fallback only when the provider cannot safely return the complete file
# (truncation/output-size/incomplete-content style failure):
#   inspect real workspace -> small write/replace -> repeat
#
# This removes the v23 small-edit loop from the normal path while preserving
# durable resume behavior for genuinely oversized files.
# =========================================================


def _v25_is_oversized_whole_file_failure(
    error,
):
    """Use incremental fallback only for explicit whole-file capacity evidence.

    v25.0 accidentally classified every exhausted whole-file retry as oversized
    because it matched the generic phrase "whole-file generation failed".
    v25.1 removes that broad signal.
    """

    return isinstance(error, WholeFileTooLargeError)

def _v25_generate_and_write_whole_file(
    llm,
    user_prompt,
    plan,
    file_entry,
    skill_context="",
    document_context="",
):
    """
    Generate a normal planned file in one complete model output and write it
    atomically to disk.

    Existing pending/partial files are replaced only after a complete new file
    body has been successfully parsed, so an interrupted provider response
    cannot destroy recoverable workspace state.
    """

    relative_path = str(
        file_entry.get(
            "path",
            "",
        )
        or ""
    )

    content, response = generate_incremental_file(
        llm=llm,
        user_prompt=user_prompt,
        plan=plan,
        file_entry=file_entry,
        skill_context=skill_context,
        document_context=document_context,
    )

    if not str(
        content
        or ""
    ).strip():
        raise ValueError(
            f"Whole-file generation returned empty content for `{relative_path}`."
        )

    write_result = write_incremental_file(
        project_root=plan.get(
            "project_root",
            "",
        ),
        relative_path=relative_path,
        content=content,
    )

    return {
        "success": True,
        "content": content,
        "tools_used": write_result.get(
            "tools_used",
            [],
        ),
        "last_response": response,
        "mode": "whole_file",
        "characters": len(
            content
        ),
    }


def _v25_generate_file_adaptively(
    llm,
    user_prompt,
    plan,
    file_entry,
    skill_context="",
    document_context="",
):
    """Fast whole-file generation with bounded recovery.

    v25.5 deliberately does NOT enter v23_complete_file_with_workspace_loop
    from project generation. That loop can consume up to 12 additional LLM
    turns for a single file and caused the observed long-running generation.

    generate_incremental_file already provides:
      normal file -> one call
      genuine truncation -> compact retry
      still truncated -> one bounded continuation

    If those bounded attempts fail, preserve state and stop for explicit resume.
    """

    relative_path = str(
        file_entry.get(
            "path",
            "",
        )
        or ""
    )

    print(
        "V25.5 adaptive file:",
        relative_path,
        "| strategy: one-call normal path; bounded recovery only",
    )

    return _v25_generate_and_write_whole_file(
        llm=llm,
        user_prompt=user_prompt,
        plan=plan,
        file_entry=file_entry,
        skill_context=skill_context,
        document_context=document_context,
    )


def run_incremental_generation(
    llm,
    user_prompt,
    plan,
    state,
    skill_context="",
    document_context="",
):
    """
    Generate every pending file with an adaptive writer.

    Normal files are generated completely in one model response and written
    atomically. Only files that cannot be returned safely as a complete output
    fall back to the durable workspace-edit loop.

    Completed files survive any later model/provider error because each file is
    written and state-persisted before the next model request starts.
    """

    project_root = plan.get(
        "project_root",
        ""
    )

    tools_used = []
    written_files = []
    last_response = None

    state_by_path = {
        normalize_manifest_relative_path(
            item.get(
                "path",
                "",
            )
        ).lower(): item
        for item in state.get(
            "files",
            [],
        )
        if isinstance(
            item,
            dict,
        )
    }

    for file_entry in plan.get(
        "files",
        [],
    ):
        relative_path = file_entry.get(
            "path",
            "",
        )
        state_item = state_by_path.get(
            normalize_manifest_relative_path(
                relative_path
            ).lower(),
            {},
        )

        if state_item.get(
            "status"
        ) == "completed":
            continue

        try:
            # v25 primary generation path:
            #   normal file -> one complete model output -> one atomic write.
            #
            # The slower v23 workspace-edit loop is now used only when the
            # provider cannot safely return the complete file in one response.
            adaptive_result = _v25_generate_file_adaptively(
                llm=llm,
                user_prompt=user_prompt,
                plan=plan,
                file_entry=file_entry,
                skill_context=skill_context,
                document_context=document_context,
            )

            last_response = adaptive_result.get(
                "last_response"
            )

            tools_used.extend(
                adaptive_result.get(
                    "tools_used",
                    [],
                )
            )

            print(
                "V25.1 adaptive file completed:",
                relative_path,
                "| mode:",
                adaptive_result.get(
                    "mode",
                    "unknown",
                ),
            )

            written_files.append(
                relative_path
            )

            _update_generation_state_file_status(
                state,
                relative_path,
                "completed",
                "",
            )

            tools_used.append(
                persist_generation_state(
                    project_root,
                    state,
                )
            )

        except Exception as error:
            _update_generation_state_file_status(
                state,
                relative_path,
                "pending",
                str(
                    error
                ),
            )

            state["status"] = "interrupted"
            state["last_error"] = str(
                error
            )

            try:
                tools_used.append(
                    persist_generation_state(
                        project_root,
                        state,
                    )
                )
            except Exception:
                pass

            pending_files = [
                item.get(
                    "path",
                    "",
                )
                for item in state.get(
                    "files",
                    [],
                )
                if item.get(
                    "status"
                ) != "completed"
            ]

            return {
                "success": False,
                "project_root": project_root,
                "state": state,
                "written_files": written_files,
                "pending_files": pending_files,
                "failed_file": relative_path,
                "error": str(
                    error
                ),
                "tools_used": tools_used,
                "last_response": last_response,
            }

    state["status"] = "generated"
    state["last_error"] = ""

    tools_used.append(
        persist_generation_state(
            project_root,
            state,
        )
    )

    return {
        "success": True,
        "project_root": project_root,
        "state": state,
        "written_files": written_files,
        "pending_files": [],
        "failed_file": "",
        "error": "",
        "tools_used": tools_used,
        "last_response": last_response,
    }


def generate_project_incrementally(
    llm,
    user_prompt,
    skill_context="",
    document_context="",
):
    """Plan a greenfield project, create its root immediately, then generate files."""

    (
        plan,
        planning_response,
    ) = generate_incremental_project_plan(
        llm=llm,
        user_prompt=user_prompt,
        skill_context=skill_context,
        document_context=document_context,
    )

    project_root = plan.get(
        "project_root",
        ""
    )

    tools_used = [
        create_incremental_project_root(
            project_root
        )
    ]

    state = build_initial_generation_state(
        plan,
        user_prompt,
    )

    tools_used.append(
        persist_generation_state(
            project_root,
            state,
        )
    )

    generation_result = run_incremental_generation(
        llm=llm,
        user_prompt=user_prompt,
        plan=plan,
        state=state,
        skill_context=skill_context,
        document_context=document_context,
    )

    generation_result["tools_used"] = (
        tools_used
        + generation_result.get(
            "tools_used",
            [],
        )
    )
    generation_result["plan"] = plan
    generation_result["planning_response"] = planning_response

    return generation_result



# =========================================================
# V25.2 LEGACY PROJECT RECOVERY
# =========================================================
#
# A v25.0/v25.1 project may already contain useful completed work but have a
# flat/incomplete manifest. Starting over wastes provider calls and user work.
#
# v25.2 uses a copy-first controlled migration:
#   1. Build a structured migration plan (one bounded LLM call).
#   2. Pause for explicit approval BEFORE any restructuring mutation.
#   3. After approval, copy existing files to structured paths.
#      Old files remain in place as compatibility/rollback copies.
#   4. Atomically rewrite _qe_generation_state.json to the structured manifest.
#   5. Add genuinely missing artifacts as pending.
#   6. Continue normal whole-file-first generation.
#
# No legacy source file is deleted automatically.
# =========================================================


def _legacy_source_candidates(
    relative_path,
):
    """Return compatibility candidates for older planner naming mistakes."""

    normalized = normalize_manifest_relative_path(relative_path).strip()
    candidates = [normalized]

    if normalized.lower() == ".gitignore":
        candidates.append("gitignore")

    if normalized.lower() == ".env.example":
        candidates.append("env.example")

    # Preserve order while removing duplicates.
    return list(dict.fromkeys(candidates))


def _validate_legacy_restructure_plan(
    restructure_plan,
    state,
    original_request,
):
    """
    Validate a copy-first migration plan against the persisted legacy state.

    Every existing state entry must appear exactly once through source_path.
    New artifacts use source_path="" and remain pending.
    """

    if not isinstance(restructure_plan, dict):
        raise ValueError("Legacy restructure planner must return a JSON object.")

    raw_files = restructure_plan.get("files", []) or []
    if not isinstance(raw_files, list) or not raw_files:
        raise ValueError("Legacy restructure planner returned no file mappings.")

    # v25.3.1: legacy recovery must not reuse the normal "new project"
    # manifest ceiling blindly. A legacy project already has persisted files
    # and restructuring can legitimately add requested skills/tests/docs.
    #
    # Keep normal generation capped by MAX_INCREMENTAL_FILES, but allow a
    # bounded legacy expansion based on the number of existing persisted files.
    existing_state_count = len([
        item for item in (state.get("files", []) or [])
        if isinstance(item, dict)
    ])
    legacy_file_limit = min(
        80,
        max(
            MAX_INCREMENTAL_FILES,
            existing_state_count + 24,
        ),
    )

    if len(raw_files) > legacy_file_limit:
        raise ValueError(
            "Legacy restructure planner proposed too many files even for the "
            "bounded recovery allowance "
            f"({len(raw_files)} > {legacy_file_limit}; "
            f"existing persisted files={existing_state_count})."
        )

    state_items = [
        item for item in (state.get("files", []) or [])
        if isinstance(item, dict)
    ]

    existing_by_source = {
        normalize_manifest_relative_path(item.get("path", "")).lower(): item
        for item in state_items
    }

    seen_sources = set()
    seen_targets = set()
    normalized_files = []

    for index, item in enumerate(raw_files, start=1):
        if not isinstance(item, dict):
            raise ValueError(
                f"Legacy restructure entry {index} must be an object."
            )

        source_path = normalize_manifest_relative_path(
            item.get("source_path", "")
        ).strip()
        target_path = _normalize_planned_file_path(
            item.get("path", "")
        )

        if not target_path:
            raise ValueError(
                f"Legacy restructure entry {index} has an empty target path."
            )

        target_obj = Path(target_path)
        if (
            target_obj.is_absolute()
            or ".." in target_obj.parts
            or re.match(r"^[A-Za-z]:", target_path)
        ):
            raise ValueError(
                f"Legacy restructure planner returned unsafe target: {target_path}"
            )

        target_key = target_path.lower()
        if target_key in seen_targets:
            raise ValueError(
                f"Legacy restructure planner returned duplicate target: {target_path}"
            )
        seen_targets.add(target_key)

        source_item = None
        if source_path:
            source_key = source_path.lower()
            if source_key not in existing_by_source:
                raise ValueError(
                    "Legacy restructure planner referenced a source that is not "
                    f"in persisted state: {source_path}"
                )
            if source_key in seen_sources:
                raise ValueError(
                    f"Legacy source was mapped more than once: {source_path}"
                )
            seen_sources.add(source_key)
            source_item = existing_by_source[source_key]

        depends_on = item.get("depends_on", []) or []
        if isinstance(depends_on, str):
            depends_on = [depends_on]
        if not isinstance(depends_on, list):
            depends_on = []

        normalized_files.append({
            "source_path": source_path,
            "path": target_path,
            "purpose": str(
                item.get(
                    "purpose",
                    (source_item or {}).get("purpose", ""),
                )
                or ""
            ).strip(),
            "artifact_type": str(
                item.get(
                    "artifact_type",
                    (source_item or {}).get("artifact_type", "source"),
                )
                or "source"
            ).strip().lower(),
            "depends_on": [
                normalize_manifest_relative_path(dep).strip()
                for dep in depends_on
                if str(dep or "").strip()
            ],
        })

    missing_sources = sorted(
        set(existing_by_source) - seen_sources
    )
    if missing_sources:
        raise ValueError(
            "Legacy restructure plan omitted existing persisted files: "
            + ", ".join(missing_sources)
        )

    candidate_plan = {
        "project_root": str(state.get("project_root", "") or ""),
        "architecture_summary": str(
            restructure_plan.get(
                "architecture_summary",
                state.get("architecture_summary", ""),
            )
            or ""
        ).strip(),
        "files": [
            {
                "path": item["path"],
                "purpose": item["purpose"],
                "artifact_type": item["artifact_type"],
                "depends_on": item["depends_on"],
            }
            for item in normalized_files
        ],
    }

    # Reuse the normal plan validator and quality guard. This guarantees the
    # legacy upgrade actually fixes the structural defects instead of merely
    # renaming the same flat manifest.
    validated_candidate = validate_incremental_plan(
        candidate_plan,
        requested_project_root=state.get("project_root", ""),
        max_files=legacy_file_limit,
    )

    remaining_issues = _incremental_plan_quality_issues(
        validated_candidate,
        original_request,
    )
    if remaining_issues:
        raise ValueError(
            "Legacy restructure plan is still structurally incomplete: "
            + " | ".join(remaining_issues)
        )

    return {
        "project_root": validated_candidate["project_root"],
        "architecture_summary": validated_candidate["architecture_summary"],
        "files": normalized_files,
    }



def _deterministic_legacy_restructure_plan(
    state,
    original_request,
):
    """
    Build a safe structured legacy migration plan without an LLM.

    This is a fallback only. It preserves every existing persisted file exactly
    once and uses conservative filename/artifact-type routing. It also adds the
    explicitly requested root/skill artifacts that v25.1 detected as missing.

    The goal is not to redesign application logic. The goal is to recover from
    provider responses that are empty, malformed, or structurally useless.
    """

    files = [
        item for item in (state.get("files", []) or [])
        if isinstance(item, dict)
    ]

    prompt = str(original_request or "")
    lower_prompt = prompt.lower()

    def classify_target(item):
        raw = normalize_manifest_relative_path(
            item.get("path", "")
        ).strip()
        name = Path(raw).name
        name_lower = name.lower()
        artifact_type = str(
            item.get("artifact_type", "source") or "source"
        ).strip().lower()

        # Preserve already-structured paths.
        if "/" in raw:
            return raw

        # Conventional root files.
        if name_lower == "gitignore":
            return ".gitignore"
        if name_lower in {".gitignore", "pyproject.toml", "requirements.txt",
                          "package.json", "tsconfig.json", "readme.md"}:
            return raw
        if name_lower in {"env.example", ".env.example"}:
            return ".env.example"

        # Tests/examples.
        if name_lower.startswith("test_") or name_lower.endswith("_test.py"):
            return f"tests/{name}"
        if name_lower.endswith(".java") and "sample" in name_lower:
            return f"examples/selenium/{name}"
        if name_lower.endswith((".spec.ts", ".spec.js")):
            return f"examples/playwright/{name}"

        # Entry points.
        if name_lower in {"cli.py", "main.py", "app.py", "run.py"}:
            return name

        # Configuration.
        if artifact_type == "config" or name_lower.endswith(
            (".yaml", ".yml", ".toml", ".ini", ".cfg", ".json")
        ):
            return f"config/{name}"

        # Domain-neutral source grouping from filename semantics.
        if "orchestrator" in name_lower or "graph" in name_lower:
            return f"orchestration/{name}"

        if "state" in name_lower or "model" in name_lower or "schema" in name_lower:
            return f"core/{name}"

        if name_lower.endswith("_agent.py") or name_lower.endswith("agent.py"):
            return f"agents/{name}"

        if any(token in name_lower for token in [
            "client", "runner", "collector", "recommender", "analyzer",
            "transformer", "service",
        ]):
            return f"services/{name}"

        if any(token in name_lower for token in [
            "util", "helper", "locator",
        ]):
            return f"utils/{name}"

        # Keep unknown source files in src/ rather than the root.
        if Path(name_lower).suffix in {
            ".py", ".js", ".jsx", ".ts", ".tsx", ".java", ".cs",
            ".go", ".rs", ".kt", ".kts", ".rb", ".php",
        }:
            return f"src/{name}"

        return raw

    mappings = []
    old_to_new = {}

    for item in files:
        source_path = normalize_manifest_relative_path(
            item.get("path", "")
        ).strip()

        if not source_path:
            continue

        target_path = classify_target(item)
        old_to_new[source_path.lower()] = target_path

        mappings.append({
            "source_path": source_path,
            "path": target_path,
            "purpose": str(item.get("purpose", "") or "").strip(),
            "artifact_type": str(
                item.get("artifact_type", "source") or "source"
            ).strip().lower(),
            "depends_on": [],
        })

    # Re-map direct dependencies after target paths are known.
    source_by_lower = {
        normalize_manifest_relative_path(item.get("path", "")).lower(): item
        for item in files
    }

    for mapping in mappings:
        source_item = source_by_lower.get(
            mapping["source_path"].lower(),
            {},
        )
        remapped = []

        for dep in source_item.get("depends_on", []) or []:
            dep_norm = normalize_manifest_relative_path(dep).strip()
            if not dep_norm:
                continue
            remapped.append(
                old_to_new.get(dep_norm.lower(), dep_norm)
            )

        mapping["depends_on"] = remapped

    existing_targets = {
        normalize_manifest_relative_path(item["path"]).lower()
        for item in mappings
    }

    # Explicit root artifacts identified by the v25.1 quality guard.
    if ".env.example" in lower_prompt and ".env.example" not in existing_targets:
        mappings.append({
            "source_path": "",
            "path": ".env.example",
            "purpose": "Environment-variable template with placeholders only.",
            "artifact_type": "config",
            "depends_on": [],
        })
        existing_targets.add(".env.example")

    if "readme" in lower_prompt and "readme.md" not in existing_targets:
        mappings.append({
            "source_path": "",
            "path": "README.md",
            "purpose": "Project setup, architecture, usage, validation, and recovery documentation.",
            "artifact_type": "documentation",
            "depends_on": [],
        })
        existing_targets.add("readme.md")

    # When skills were explicitly requested, derive skill artifacts from the
    # existing major agent capabilities. This remains generic: names come from
    # actual persisted agent filenames/purposes rather than a hard-coded product.
    skills_requested = any(
        signal in lower_prompt
        for signal in [
            "skill files", "skill file", "skills/", "skills directory",
            "skills folder", "skill markdown", "skills md", "skills .md",
            " skills ",
        ]
    )

    if skills_requested and not any(
        path.startswith("skills/") and path.endswith(".md")
        for path in existing_targets
    ):
        capability_names = []

        for item in files:
            raw_name = Path(
                normalize_manifest_relative_path(item.get("path", ""))
            ).stem.lower()

            if raw_name.endswith("_agent"):
                raw_name = raw_name[:-6]

            if raw_name in {
                "assessment",
                "discovery",
                "planning",
                "transformation",
                "locator_intelligence",
                "framework_generation",
                "validation",
                "healing",
                "behavioural_equivalence",
            }:
                capability_names.append(raw_name)

        # Preserve order and ensure the common discovery/assessment pair is
        # represented once if either exists.
        normalized_caps = []
        for cap in capability_names:
            if cap == "assessment" and "discovery" in capability_names:
                continue
            if cap not in normalized_caps:
                normalized_caps.append(cap)

        for cap in normalized_caps:
            skill_name = (
                "discovery_and_assessment"
                if cap == "discovery"
                else cap
            )
            path = f"skills/{skill_name}.md"

            if path.lower() in existing_targets:
                continue

            mappings.append({
                "source_path": "",
                "path": path,
                "purpose": (
                    f"Reusable domain instructions for the "
                    f"{skill_name.replace('_', ' ')} capability."
                ),
                "artifact_type": "skill",
                "depends_on": [],
            })
            existing_targets.add(path.lower())

    # Add explicitly requested CLI entrypoint if old manifest omitted it.
    if "cli" in lower_prompt and not any(
        Path(path).name.lower() == "cli.py"
        for path in existing_targets
    ):
        mappings.append({
            "source_path": "",
            "path": "cli.py",
            "purpose": "Command-line entry point for the generated accelerator.",
            "artifact_type": "entrypoint",
            "depends_on": [],
        })

    return {
        "architecture_summary": (
            "Recovered copy-first structured architecture generated "
            "deterministically from the persisted legacy manifest."
        ),
        "files": mappings,
    }


def _plan_legacy_project_restructure(
    llm,
    state,
    original_request=None,
    quality_issues=None,
    current_prompt=None,
):
    """
    v25.4: deterministic-first legacy recovery.

    Legacy restructuring is a state-recovery problem, not a creative planning
    problem. The persisted generation state already contains the files,
    statuses, purposes, dependencies, and completed work that must be
    preserved. Therefore the recovery path no longer calls an LLM at all.

    This removes provider formatting/quota/timeout failures from the critical
    recovery path. The resulting plan is still passed through the exact same
    deterministic safety and structure validator before the user sees the
    approval checkpoint.
    """

    # v25.4.2 compatibility:
    # Older/newer callers in the bulk-completion path may pass the active user
    # request as current_prompt instead of original_request. Accept both so the
    # deterministic recovery function remains backward compatible while the
    # rest of the Generic Agent evolves.
    if original_request is None:
        original_request = current_prompt or state.get("original_request", "")

    if quality_issues is None:
        quality_issues = []

    print(
        "V25.4.3 building deterministic legacy restructure plan "
        "from persisted generation state; no LLM call required."
    )

    payload = _deterministic_legacy_restructure_plan(
        state=state,
        original_request=original_request,
    )

    validated = _validate_legacy_restructure_plan(
        payload,
        state=state,
        original_request=original_request,
    )

    print(
        "V25.4.3 deterministic legacy restructure plan accepted:",
        len(validated.get("files", []) or []),
        "files",
    )

    # Historical callers expect a 2-tuple (plan, response). No provider
    # response exists in deterministic recovery, so return None explicitly.
    return validated, None


def _legacy_approval_command():
    """
    Return an approval-gate command.

    The command itself is intentionally non-mutating. Actual project mutations
    occur only in resume_generic_agent AFTER this approved command succeeds.
    """

    return (
        'powershell -NoProfile -Command '
        '"Write-Output \'QE legacy project restructuring approved\'"'
    )


def _build_legacy_restructure_pending_approval(
    project_root,
    original_request,
    current_prompt,
    state,
    restructure_plan,
    quality_issues,
    skill_context="",
    document_context="",
    tools_used=None,
):
    """Build the UI approval payload for a controlled legacy restructure."""

    move_lines = []
    new_lines = []

    for item in restructure_plan.get("files", []) or []:
        source = str(item.get("source_path", "") or "").strip()
        target = str(item.get("path", "") or "").strip()

        if source:
            if normalize_manifest_relative_path(source).lower() != target.lower():
                move_lines.append(f"- {source} -> {target}")
        else:
            new_lines.append(f"- {target}")

    response = (
        "The existing project can be recovered without starting over.\n\n"
        "v25.2 prepared a COPY-FIRST structured migration plan. Existing source "
        "files will remain in place as compatibility/rollback copies; structured "
        "copies and the persisted generation manifest will be updated only after "
        "your approval.\n\n"
        "Structural issues detected:\n"
        + "\n".join(f"- {issue}" for issue in quality_issues)
        + "\n\nPlanned existing-file mappings:\n"
        + ("\n".join(move_lines) or "- No path changes required")
        + "\n\nNew missing artifacts to add to the generation queue:\n"
        + ("\n".join(new_lines) or "- None")
        + "\n\nApprove the pending restructuring command to apply this plan."
    )

    return {
        "success": False,
        "project_root": project_root,
        "state": state,
        "written_files": [],
        "pending_files": [
            item.get("path", "")
            for item in (state.get("files", []) or [])
            if isinstance(item, dict) and item.get("status") != "completed"
        ],
        "failed_file": None,
        "error": "",
        "tools_used": list(tools_used or []),
        "last_response": None,
        "original_request": original_request,
        "legacy_restructure_required": True,
        "legacy_restructure_plan": restructure_plan,
        "response": response,
        "pending_approval": {
            "type": "command",
            "command": _legacy_approval_command(),
            "cwd": project_root,
            "resume_state": {
                "mode": "legacy_restructure",
                "project_root": project_root,
                "original_request": original_request,
                "current_prompt": current_prompt,
                "quality_issues": list(quality_issues or []),
                "legacy_restructure_plan": restructure_plan,
                "skill_context": str(skill_context or ""),
                "document_context": str(document_context or ""),
                "tools_used": list(tools_used or []),
            },
        },
    }


def _read_legacy_source_for_copy(
    project_root,
    source_path,
):
    """Read a legacy source using compatibility aliases for old naming bugs."""

    attempts = []

    for candidate in _legacy_source_candidates(source_path):
        full_path = _join_project_path(project_root, candidate)
        result = execute_tool(
            "read_file",
            {
                "path": full_path,
                "max_chars": 200000,
            },
        )
        attempts.append((candidate, result))

        if (
            isinstance(result, dict)
            and not result.get("error")
            and result.get("success") is not False
        ):
            return {
                "candidate": candidate,
                "full_path": full_path,
                "content": str(result.get("content", "") or ""),
                "result": result,
            }

    raise ValueError(
        "Could not read legacy source for controlled copy: "
        f"{source_path}. Attempts: "
        + ", ".join(candidate for candidate, _ in attempts)
    )


def _apply_legacy_restructure_after_approval(
    project_root,
    restructure_plan,
    original_request,
):
    """
    Apply the approved copy-first restructure and atomically rewrite state.

    No legacy source is deleted. Destination collisions fail closed unless the
    destination already contains exactly the same content.
    """

    state = load_generation_state(project_root)
    if not state:
        raise ValueError(
            "Legacy restructure approval returned, but persisted generation "
            "state could not be loaded."
        )

    # Revalidate against the latest on-disk state before mutating anything.
    restructure_plan = _validate_legacy_restructure_plan(
        restructure_plan,
        state=state,
        original_request=original_request,
    )

    original_items = {
        normalize_manifest_relative_path(item.get("path", "")).lower(): item
        for item in (state.get("files", []) or [])
        if isinstance(item, dict)
    }

    tools_used = []
    new_state_files = []
    source_aliases = {}

    for mapping in restructure_plan.get("files", []) or []:
        source_path = str(mapping.get("source_path", "") or "").strip()
        target_path = str(mapping.get("path", "") or "").strip()

        if source_path:
            source_key = normalize_manifest_relative_path(source_path).lower()
            source_item = original_items[source_key]
            source_status = str(source_item.get("status", "pending") or "pending")
            source_error = str(source_item.get("error", "") or "")

            # Preserve completed files and any partial pending file that already
            # exists. Pending files with no source body simply remain pending at
            # the new target path.
            source_read = None
            try:
                source_read = _read_legacy_source_for_copy(
                    project_root,
                    source_path,
                )
            except Exception:
                if source_status == "completed":
                    raise

            if source_read is not None:
                destination_full = _join_project_path(
                    project_root,
                    target_path,
                )

                destination_probe = execute_tool(
                    "read_file",
                    {
                        "path": destination_full,
                        "max_chars": 200000,
                    },
                )

                destination_exists = bool(
                    isinstance(destination_probe, dict)
                    and not destination_probe.get("error")
                    and destination_probe.get("success") is not False
                )

                if destination_exists:
                    destination_content = str(
                        destination_probe.get("content", "") or ""
                    )
                    if destination_content != source_read["content"]:
                        raise ValueError(
                            "Legacy restructure target collision with different "
                            f"content: {target_path}"
                        )
                elif (
                    normalize_manifest_relative_path(
                        source_read["candidate"]
                    ).lower()
                    != normalize_manifest_relative_path(target_path).lower()
                ):
                    write_result = write_incremental_file(
                        project_root=project_root,
                        relative_path=target_path,
                        content=source_read["content"],
                    )
                    tools_used.extend(
                        write_result.get("tools_used", [])
                    )

                source_aliases[source_path] = target_path

            new_state_files.append({
                "path": target_path,
                "purpose": mapping.get("purpose", source_item.get("purpose", "")),
                "artifact_type": mapping.get(
                    "artifact_type",
                    source_item.get("artifact_type", "source"),
                ),
                "depends_on": list(mapping.get("depends_on", []) or []),
                "status": source_status,
                "error": source_error,
                "legacy_source_path": source_path,
            })

        else:
            new_state_files.append({
                "path": target_path,
                "purpose": mapping.get("purpose", ""),
                "artifact_type": mapping.get("artifact_type", "source"),
                "depends_on": list(mapping.get("depends_on", []) or []),
                "status": "pending",
                "error": "",
                "legacy_source_path": "",
            })

    state["files"] = new_state_files
    state["architecture_summary"] = restructure_plan.get(
        "architecture_summary",
        state.get("architecture_summary", ""),
    )
    state["status"] = "generating"
    state["last_error"] = ""
    state["version"] = GENERIC_AGENT_VERSION
    state["legacy_restructure_applied"] = True
    state["legacy_source_aliases"] = source_aliases
    state["legacy_restructure_strategy"] = "copy_first_preserve_originals"

    tools_used.append(
        persist_generation_state(
            project_root,
            state,
        )
    )

    plan = _plan_from_generation_state(state)

    remaining_issues = _incremental_plan_quality_issues(
        plan,
        original_request,
    )
    if remaining_issues:
        raise ValueError(
            "Approved legacy restructure was applied but the rewritten manifest "
            "still fails structural validation: "
            + " | ".join(remaining_issues)
        )

    return {
        "state": state,
        "plan": plan,
        "tools_used": tools_used,
        "source_aliases": source_aliases,
    }


def resume_incremental_generation(
    llm,
    project_root,
    current_prompt,
    skill_context="",
    document_context="",
    chat_history=None,
):
    """Resume only pending files from a v22 state file."""

    state = load_generation_state(
        project_root
    )

    if not state:
        return None

    plan = _plan_from_generation_state(
        state
    )

    original_request = str(
        state.get(
            "original_request",
            "",
        )
        or ""
    ).strip()

    if not original_request:
        original_request = find_original_generation_request(
            chat_history=chat_history,
            current_prompt=current_prompt,
        )

    # v25.2 recovers structurally incomplete legacy projects instead of
    # forcing a clean restart. Planning is read-only; actual copy/state mutation
    # is deferred until the UI returns explicit approval.
    legacy_quality_issues = _incremental_plan_quality_issues(
        plan,
        original_request,
    )
    completed_count = sum(
        1 for item in (state.get("files", []) or [])
        if isinstance(item, dict) and item.get("status") == "completed"
    )

    if legacy_quality_issues and completed_count:
        print("V25.4.3 legacy recovery required:", " | ".join(legacy_quality_issues))
        restructure_plan, restructure_response = _plan_legacy_project_restructure(
            llm=llm,
            state=state,
            original_request=original_request,
            current_prompt=current_prompt,
            quality_issues=legacy_quality_issues,
        )

        state["status"] = "structure_upgrade_approval_required"
        state["last_error"] = ""
        try:
            persist_generation_state(project_root, state)
        except Exception:
            pass

        pending = _build_legacy_restructure_pending_approval(
            project_root=project_root,
            original_request=original_request,
            current_prompt=current_prompt,
            state=state,
            restructure_plan=restructure_plan,
            quality_issues=legacy_quality_issues,
            skill_context=skill_context,
            document_context=document_context,
            tools_used=[],
        )
        pending["plan"] = plan
        pending["last_response"] = restructure_response
        return pending

    # v22.2 does not concatenate the full resume instruction onto the full
    # original request for every pending file. The persisted original request
    # remains the product contract; the current prompt is only a control-plane
    # instruction to continue.
    generation_request = original_request

    result = run_incremental_generation(
        llm=llm,
        user_prompt=generation_request,
        plan=plan,
        state=state,
        skill_context=skill_context,
        document_context=document_context,
    )

    result["plan"] = plan
    result["original_request"] = original_request

    return result



# =========================================================
# LEGACY ONE-SHOT PROJECT MANIFEST GENERATION (V21 FALLBACK)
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


# Legacy greenfield one-shot generation was intentionally removed in v22.1.
# New projects must use generate_project_incrementally().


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
        "Long-running local server/dev commands are detached by the native "
        "wrapper so the workflow can continue to finite verification. "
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
# V26.2.2 PROVIDER TOOL-CALL RECOVERY
# =========================================================

def _extract_failed_tool_generation_from_error(error):
    """Extract provider-returned malformed tool-call JSON without another LLM call.

    Groq/OpenAI-compatible providers can reject a model-generated tool call before
    LangChain receives an AIMessage, returning error.code=tool_use_failed plus a
    ``failed_generation`` string. Recover that exact model output locally so a
    harmless JSON formatting defect does not destroy an approval/debugging resume.
    """

    # Preferred path: OpenAI-compatible exceptions commonly expose a structured
    # ``body`` dictionary.
    body = getattr(error, "body", None)
    if isinstance(body, dict):
        error_body = body.get("error", body)
        if isinstance(error_body, dict):
            failed = error_body.get("failed_generation")
            if failed:
                return str(failed)

    # Some SDK versions keep the JSON body on ``response`` instead.
    response = getattr(error, "response", None)
    if response is not None:
        try:
            payload = response.json()
        except Exception:
            payload = None
        if isinstance(payload, dict):
            error_body = payload.get("error", payload)
            if isinstance(error_body, dict):
                failed = error_body.get("failed_generation")
                if failed:
                    return str(failed)

    # Last resort: recover the Python-repr quoted failed_generation value from
    # the exception text. ``ast.literal_eval`` safely decodes escaped Windows
    # backslashes and embedded JSON quotes.
    rendered = str(error or "")
    match = re.search(
        r"['\"]failed_generation['\"]\s*:\s*(?P<quoted>'(?:\\.|[^'])*'|\"(?:\\.|[^\"])*\")",
        rendered,
        flags=re.DOTALL,
    )
    if not match:
        return ""

    quoted = match.group("quoted")
    try:
        value = py_ast.literal_eval(quoted)
    except Exception:
        return ""

    return str(value or "")


def _parse_recoverable_failed_tool_generation(raw_generation):
    """Parse one malformed provider tool call using conservative local repairs.

    This is intentionally not a general JSON auto-corrector. It only fixes
    formatting defects that preserve unambiguous tool intent, such as a dangling
    empty string before a closing brace or a trailing comma. If the tool name or
    arguments remain ambiguous, recovery fails closed.
    """

    raw = str(raw_generation or "").strip()
    if not raw:
        return None

    fenced = re.fullmatch(
        r"```(?:json)?\s*\n?(.*?)\n?```",
        raw,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if fenced:
        raw = fenced.group(1).strip()

    candidates = [raw]

    repaired = raw
    # Example observed from Groq:
    # {"name":"search_files","arguments":{"path":"...","query":"pytest.",""}}
    repaired = re.sub(r',\s*""\s*(?=[}\]])', '', repaired)
    repaired = re.sub(r",\s*([}\]])", r"\1", repaired)
    if repaired not in candidates:
        candidates.append(repaired)

    payload = None
    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
        except Exception:
            try:
                parsed = py_ast.literal_eval(candidate)
            except Exception:
                continue
        if isinstance(parsed, dict):
            payload = parsed
            break

    if not isinstance(payload, dict):
        return None

    tool_name = str(
        payload.get("name")
        or payload.get("tool_name")
        or ""
    ).strip()

    arguments = payload.get(
        "arguments",
        payload.get("args", {}),
    )

    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except Exception:
            try:
                arguments = py_ast.literal_eval(arguments)
            except Exception:
                return None

    if not tool_name or not isinstance(arguments, dict):
        return None

    return {
        "name": tool_name,
        "args": arguments,
    }


def _recover_native_tool_call_from_provider_error(
    error,
    native_tool_map,
    iteration_index,
):
    """Return a synthetic LangChain tool call for one unambiguous provider 400.

    No second model request is spent. The recovered call is accepted only when
    the requested tool is already in the currently bound/allowed native-tool map.
    """

    rendered = str(error or "").lower()
    if (
        "tool_use_failed" not in rendered
        and "failed to parse tool call arguments as json" not in rendered
    ):
        return None

    failed_generation = _extract_failed_tool_generation_from_error(error)
    recovered = _parse_recoverable_failed_tool_generation(failed_generation)
    if not recovered:
        return None

    tool_name = recovered["name"]
    if tool_name not in native_tool_map:
        return None

    return {
        "name": tool_name,
        "args": recovered["args"],
        "id": f"v2622_recovered_tool_{int(iteration_index) + 1}",
        "type": "tool_call",
    }


# =========================================================
# V26.2.6 PROVIDER-DIRECTED TRANSIENT TPM BACKOFF
# =========================================================

def _provider_directed_retry_delay_seconds(error, max_delay_seconds=5.0):
    """Return a short retry delay only when the provider explicitly asks for it.

    This is intentionally NOT a generic retry policy. It handles the reproduced
    Groq rolling-TPM case where the request itself is below the 8K limit but the
    current minute already contains earlier tokens, e.g. "Used 4101, Requested
    4021 ... Please try again in 915ms". No tool has executed when this error is
    raised, so one delayed re-attempt of the same model call is safe.
    """

    message = str(error or "")
    lower = message.lower()

    transient_limit = (
        ("429" in lower or "rate limit" in lower or "rate_limit" in lower)
        and ("tokens per minute" in lower or "tpm" in lower)
    )
    if not transient_limit:
        return None

    match_ms = re.search(
        r"try\s+again\s+in\s+([0-9]+(?:\.[0-9]+)?)\s*ms",
        lower,
        flags=re.IGNORECASE,
    )
    if match_ms:
        delay = float(match_ms.group(1)) / 1000.0
    else:
        match_seconds = re.search(
            r"try\s+again\s+in\s+([0-9]+(?:\.[0-9]+)?)\s*(?:s|sec|secs|second|seconds)\b",
            lower,
            flags=re.IGNORECASE,
        )
        if not match_seconds:
            return None
        delay = float(match_seconds.group(1))

    # Small scheduling cushion, but never turn this into a long hidden wait.
    delay = max(0.05, delay + 0.20)
    if delay > float(max_delay_seconds):
        return None
    return delay


def _invoke_native_llm_with_one_transient_tpm_retry(
    bound_llm,
    invocation_messages,
):
    """Invoke once, then honor one explicit short provider retry interval."""

    try:
        return _invoke_llm_with_timeout(
            bound_llm,
            invocation_messages,
        )
    except Exception as first_error:
        delay = _provider_directed_retry_delay_seconds(first_error)
        if delay is None:
            raise

        print(
            "V26.2.6 transient TPM backoff:",
            f"{delay:.2f}s",
            "| retrying the same model call once",
        )
        time.sleep(delay)

        # Exactly one retry. If the provider still rejects it, surface that
        # real error to the existing caller/fallback path.
        return _invoke_llm_with_timeout(
            bound_llm,
            invocation_messages,
        )


# =========================================================
# INVOKE WITH NATIVE LANGCHAIN TOOL CALLING
# =========================================================

def invoke_with_native_tools(
    llm,
    messages,
    initial_tools_used=None,
    require_initial_tool=False,
    workflow_guard=None,
    allowed_tool_names=None,
    debug_segment_index=0,
    debug_original_request=None,
):

    tools_used = list(
        initial_tools_used
        or []
    )

    if workflow_guard == "debugging":
        debug_segment_index = max(0, int(debug_segment_index or 0))
        debug_original_request = str(
            debug_original_request
            or _debug_resume_original_request(messages)
            or "Continue the existing debugging objective."
        ).strip()

    native_tools = (
        build_native_tools(
            allowed_names=(
                allowed_tool_names
                if allowed_tool_names is not None
                else (
                    DEBUG_NATIVE_TOOL_NAMES
                    if workflow_guard == "debugging"
                    else None
                )
            )
        )
    )

    if workflow_guard == "debugging":
        print(
            "V26.2 debugging native tool subset:",
            [tool.name for tool in native_tools],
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

    for iteration_index in range(
        MAX_TOOL_ITERATIONS
    ):

        invocation_messages = (
            _compact_debug_message_payload(messages)
            if workflow_guard == "debugging"
            else messages
        )

        try:
            response = _invoke_native_llm_with_one_transient_tpm_retry(
                bound_llm_auto,
                invocation_messages,
            )

            tool_calls = getattr(
                response,
                "tool_calls",
                [],
            ) or []

        except Exception as provider_error:
            # v26.2.2: some OpenAI-compatible providers reject malformed tool
            # argument JSON before LangChain can return an AIMessage. Recover
            # one unambiguous failed_generation locally instead of crashing the
            # approval/debugging resume or spending a duplicate LLM request.
            recovered_call = _recover_native_tool_call_from_provider_error(
                error=provider_error,
                native_tool_map=native_tool_map,
                iteration_index=iteration_index,
            )

            if recovered_call is None:
                raise

            print(
                "V26.2.2 recovered malformed native tool call:",
                recovered_call.get("name"),
            )

            response = AIMessage(
                content="",
                tool_calls=[recovered_call],
            )
            tool_calls = [recovered_call]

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

            # v24 debugging cannot end on a plausible prose diagnosis alone.
            # Require observed execution -> minimal edit -> successful
            # post-edit execution evidence before accepting a final answer.
            if workflow_guard == "debugging":
                continue_instruction = build_debugging_continue_instruction(
                    tools_used
                )

                if continue_instruction:
                    messages.append(
                        response
                    )
                    messages.append(
                        HumanMessage(
                            content=continue_instruction
                        )
                    )
                    continue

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

            # v26.2: a debugging model may request a huge file body. Cap the
            # observation sent through one tool turn; it can request another
            # targeted read/search if more evidence is needed.
            if (
                workflow_guard == "debugging"
                and tool_name == "read_file"
            ):
                arguments = dict(arguments)
                requested_max = arguments.get("max_chars", 8000)
                try:
                    requested_max = int(requested_max)
                except Exception:
                    requested_max = 8000
                arguments["max_chars"] = max(1, min(requested_max, 8000))

            # v26.2.7: debugging commands are constrained to the actual
            # project target. Do not let a model drift to a drive root (for
            # example D:\) and recursively inspect the wrong workspace.
            if workflow_guard == "debugging" and tool_name == "run_command":
                arguments = dict(arguments)
                command_text = str(arguments.get("command", "") or "").strip()
                arguments["cwd"] = _normalize_debug_run_cwd(
                    arguments.get("cwd"),
                    debug_original_request,
                )

                # Native read/search/tree tools already exist and do not need
                # terminal approval. Block shell/Python file-inspection loops
                # locally and tell the model which tools to use instead.
                if _debug_command_is_filesystem_inspection(command_text):
                    tool_result = {
                        "success": False,
                        "error": (
                            "debug_filesystem_inspection_command_blocked: "
                            "Use read_file, repository_tree, or search_files for "
                            "file/directory inspection instead of run_command."
                        ),
                        "command": command_text,
                        "cwd": arguments.get("cwd"),
                    }

                    tools_used.append(
                        {
                            "tool_name": tool_name,
                            "arguments": arguments,
                            "result": tool_result,
                            "tool_engine": "python_debug_command_guard",
                        }
                    )
                    messages.append(
                        ToolMessage(
                            content=_compact_debug_tool_result(tool_name, tool_result),
                            tool_call_id=tool_call_id,
                        )
                    )
                    print(
                        "V26.2.7 blocked debugging filesystem inspection command:",
                        command_text[:220],
                    )
                    continue

                # Never ask for approval for the exact same failed command over
                # and over when nothing has changed since the failure.
                if _debug_repeated_failed_command_without_change(
                    tools_used,
                    command_text,
                    arguments.get("cwd"),
                ):
                    tool_result = {
                        "success": False,
                        "error": (
                            "repeated_failed_debug_command_blocked: The same "
                            "command already failed in this working directory and "
                            "no file mutation occurred afterward. Inspect different "
                            "evidence or repair the cause before rerunning it."
                        ),
                        "command": command_text,
                        "cwd": arguments.get("cwd"),
                    }
                    tools_used.append(
                        {
                            "tool_name": tool_name,
                            "arguments": arguments,
                            "result": tool_result,
                            "tool_engine": "python_debug_command_guard",
                        }
                    )
                    messages.append(
                        ToolMessage(
                            content=_compact_debug_tool_result(tool_name, tool_result),
                            tool_call_id=tool_call_id,
                        )
                    )
                    print(
                        "V26.2.7 blocked repeated failed debugging command:",
                        command_text[:220],
                    )
                    continue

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
                            _compact_debug_tool_result(
                                tool_name,
                                tool_result,
                            ) if workflow_guard == "debugging" else serialize_tool_result(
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
                            "workflow_guard": workflow_guard,
                            "execution_mode": (
                                EXECUTION_MODE_DEBUGGING
                                if workflow_guard == "debugging"
                                else EXECUTION_MODE_TOOL_LOOP
                            ),
                            "command": command,
                            "cwd": cwd,
                            "debug_segment_index": (
                                debug_segment_index
                                if workflow_guard == "debugging"
                                else 0
                            ),
                            "debug_original_request": (
                                debug_original_request
                                if workflow_guard == "debugging"
                                else ""
                            ),
                        },
                    },
                    "tool_engine": "native",
                }

            messages.append(
                ToolMessage(
                    content=(
                        _compact_debug_tool_result(
                            tool_name,
                            tool_result,
                        ) if workflow_guard == "debugging" else serialize_tool_result(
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
                    "successfully. If this is a debugging/repair task, do not "
                    "stop at a plausible static defect: correlate the observed "
                    "failure with the local delta, apply the smallest causal "
                    "edit, and re-run validation after the edit."
                )
            )
        )

    # -----------------------------------------------------
    # ITERATION LIMIT REACHED
    # -----------------------------------------------------

    if workflow_guard == "debugging":
        status = debug_workflow_evidence_status(
            tools_used
        )

        # v26.2.5: one segment ending is not workflow completion. Rotate to a
        # fresh compact transcript while the deterministic evidence gate is
        # still incomplete. Full tool evidence remains in Python.
        if (
            not status.get("complete")
            and debug_segment_index + 1 < DEBUG_MAX_SEGMENTS
        ):
            next_segment_index = debug_segment_index + 1
            print(
                "V26.2.5 debug segment limit reached; continuing:",
                next_segment_index + 1,
                "/",
                DEBUG_MAX_SEGMENTS,
            )

            continuation_messages = _build_compact_debug_segment_messages(
                original_request=debug_original_request,
                tools_used=tools_used,
                segment_index=next_segment_index,
            )

            return invoke_with_native_tools(
                llm=llm,
                messages=continuation_messages,
                initial_tools_used=tools_used,
                require_initial_tool=True,
                workflow_guard=workflow_guard,
                allowed_tool_names=(
                    allowed_tool_names
                    if allowed_tool_names is not None
                    else DEBUG_NATIVE_TOOL_NAMES
                ),
                debug_segment_index=next_segment_index,
                debug_original_request=debug_original_request,
            )

        if not status.get("complete"):
            print(
                "V26.2.5 debug segment budget exhausted without complete evidence."
            )
            return {
                "response": _build_debug_limit_response(
                    original_request=debug_original_request,
                    tools_used=tools_used,
                ),
                "tools_used": tools_used,
                "pending_approval": None,
                "tool_engine": "native",
            }

        # The final tool call may satisfy the evidence gate exactly on the last
        # iteration. Use a compact no-tool report instead of replaying the full
        # native transcript and bound schemas.
        try:
            response = _invoke_llm_with_timeout(
                llm,
                _build_compact_debug_final_messages(
                    original_request=debug_original_request,
                    tools_used=tools_used,
                ),
            )
        except Exception as error:
            response = AIMessage(
                content=(
                    "PASS — the deterministic debugging evidence gate is complete. "
                    "A compact final-report model call failed, so no additional "
                    "unverified narrative was generated. Error: "
                    + str(error)[:500]
                )
            )

        return {
            "response": response,
            "tools_used": tools_used,
            "pending_approval": None,
            "tool_engine": "native",
        }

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

    response = _invoke_llm_with_timeout(llm,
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
    workflow_guard=None,
):

    if not tools_enabled:

        response = _invoke_llm_with_timeout(llm, 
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
            workflow_guard=workflow_guard,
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

    if workflow_guard == "debugging":
        fallback_messages.append(
            HumanMessage(
                content=(
                    "This is an evidence-driven debugging/repair workflow. "
                    "Do not stop at static analysis. Establish the current "
                    "failure with a real command when possible, inspect the "
                    "local delta, make only the causal minimal edit, then "
                    "re-run validation after the edit before claiming success."
                )
            )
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
        workflow_guard=workflow_guard,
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
    workflow_guard=None,
):

    tools_used = list(
        initial_tools_used
        or []
    )

    # -----------------------------------------------------
    # NORMAL LLM CALL
    # -----------------------------------------------------

    if not tools_enabled:

        response = _invoke_llm_with_timeout(llm, 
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

        response = _invoke_llm_with_timeout(llm, 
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

            if workflow_guard == "debugging":
                continue_instruction = build_debugging_continue_instruction(
                    tools_used
                )

                if continue_instruction:
                    messages.append(
                        AIMessage(
                            content=response_text
                        )
                    )
                    messages.append(
                        HumanMessage(
                            content=continue_instruction
                        )
                    )
                    continue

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
                        "mode": "json",
                        "messages": (
                            serialize_messages(
                                messages
                            )
                        ),
                        "tools_used": tools_used,
                        "workflow_guard": workflow_guard,
                        "execution_mode": (
                            EXECUTION_MODE_DEBUGGING
                            if workflow_guard == "debugging"
                            else EXECUTION_MODE_TOOL_LOOP
                        ),
                        "command": command,
                        "cwd": cwd,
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

    response = _invoke_llm_with_timeout(llm, 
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

    workflow_guard = resume_state.get(
        "workflow_guard"
    )

    # Preserve the actual approved command result in the evidence ledger.
    # The pre-approval record only says approval_required=true and cannot prove
    # whether the command later passed or failed.
    resumed_tools_used = list(
        previous_tools_used
    )

    if mode in {"native", "json"}:
        resumed_tools_used.append(
            {
                "tool_name": "run_command",
                "arguments": {
                    "command": resume_state.get("command", ""),
                    "cwd": resume_state.get("cwd"),
                    "approved": True,
                    "stage_kind": (
                        "debug_validation"
                        if workflow_guard == "debugging"
                        else "approved_command"
                    ),
                },
                "result": approved_tool_result,
                "tool_engine": (
                    "native_resume"
                    if mode == "native"
                    else "json_resume"
                ),
            }
        )

    # -----------------------------------------------------
    # V25.2 LEGACY RESTRUCTURE APPROVAL RESUME
    # -----------------------------------------------------

    if mode == "legacy_restructure":

        project_root = str(
            resume_state.get("project_root", ".") or "."
        )
        original_request = str(
            resume_state.get("original_request", "") or ""
        )
        current_prompt = str(
            resume_state.get("current_prompt", "") or ""
        )
        restructure_plan = (
            resume_state.get("legacy_restructure_plan", {})
            or {}
        )
        skill_context = str(
            resume_state.get("skill_context", "") or ""
        )
        document_context = str(
            resume_state.get("document_context", "") or ""
        )

        if (
            not isinstance(approved_tool_result, dict)
            or approved_tool_result.get("success") is not True
        ):
            return {
                "response": (
                    "Legacy project restructuring was not applied because the "
                    "approval command did not complete successfully. Existing "
                    "project files and generation state remain preserved.\n\n"
                    f"Approval result: {serialize_tool_result(approved_tool_result)}"
                ),
                "runtime_model": "Legacy Recovery Controller",
                "tools_used": previous_tools_used,
                "tools_enabled": True,
                "pending_approval": None,
                "tool_engine": "python_legacy_recovery",
            }

        applied = _apply_legacy_restructure_after_approval(
            project_root=project_root,
            restructure_plan=restructure_plan,
            original_request=original_request,
        )

        tools_used = list(previous_tools_used)
        tools_used.append({
            "tool_name": "run_command",
            "arguments": {
                "command": _legacy_approval_command(),
                "cwd": project_root,
                "approved": True,
                "stage_kind": "legacy_restructure_approval",
            },
            "result": approved_tool_result,
            "tool_engine": "python_legacy_recovery",
        })
        tools_used.extend(
            applied.get("tools_used", [])
        )

        state = applied["state"]
        plan = applied["plan"]

        generation_result = run_incremental_generation(
            llm=llm,
            user_prompt=original_request,
            plan=plan,
            state=state,
            skill_context=skill_context,
            document_context=document_context,
        )

        tools_used.extend(
            generation_result.get("tools_used", [])
        )

        if not generation_result.get("success"):
            pending_files = generation_result.get("pending_files", []) or []
            failed_file = generation_result.get("failed_file")
            blocked_line = (
                f"Blocked file: `{failed_file}`\n"
                if failed_file
                else "Blocked file: None\n"
            )

            return {
                "response": (
                    "Legacy project restructuring was approved and applied "
                    "copy-first. Existing legacy files were preserved, but "
                    "continued generation stopped on a pending file.\n\n"
                    f"Project: `{project_root}`\n"
                    f"{blocked_line}\n"
                    f"Error:\n{generation_result.get('error', '')}\n\n"
                    "Still pending:\n"
                    + (
                        "\n".join(f"- {path}" for path in pending_files)
                        or "- None reported"
                    )
                ),
                "runtime_model": model or "Unknown",
                "tools_used": tools_used,
                "tools_enabled": True,
                "pending_approval": None,
                "tool_engine": "python_legacy_recovery",
            }

        disk_manifest_result = read_incremental_manifest_from_disk(
            project_root=project_root,
            plan=plan,
        )
        tools_used.extend(
            disk_manifest_result.get("tools_used", [])
        )

        missing_files = disk_manifest_result.get("missing_files", []) or []
        if missing_files:
            return {
                "response": (
                    "Legacy restructuring and generation completed their model "
                    "steps, but deterministic verification found missing planned "
                    "files:\n\n"
                    + "\n".join(f"- {path}" for path in missing_files)
                ),
                "runtime_model": model or "Unknown",
                "tools_used": tools_used,
                "tools_enabled": True,
                "pending_approval": None,
                "tool_engine": "python_incremental_verifier",
            }

        manifest = disk_manifest_result.get("manifest", {})
        combined_request = (
            original_request
            + "\n\n"
            + current_prompt
        ).strip()

        stages = build_compound_post_generation_stages(
            user_prompt=combined_request,
            manifest=manifest,
        )

        if stages:
            result = continue_compound_workflow(
                llm=llm,
                user_prompt=combined_request,
                project_root=project_root,
                stages=stages,
                stage_index=0,
                tools_used=tools_used,
            )

            return {
                "response": result.get("response", ""),
                "runtime_model": model or "Unknown",
                "tools_used": result.get("tools_used", tools_used),
                "tools_enabled": True,
                "pending_approval": result.get("pending_approval"),
                "tool_engine": "python_compound_orchestrator",
            }

        return {
            "response": (
                f"Legacy project recovered and generation completed in "
                f"`{project_root}`.\n\n"
                "The restructure used a copy-first strategy: original legacy "
                "files remain in place for rollback/compatibility, while the "
                "persisted generation manifest now tracks the structured paths."
            ),
            "runtime_model": model or "Unknown",
            "tools_used": tools_used,
            "tools_enabled": True,
            "pending_approval": None,
            "tool_engine": "python_legacy_recovery",
        }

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

        previous_messages = list(
            resume_state.get(
                "messages",
                [],
            )
            or []
        )

        if workflow_guard == "debugging":
            messages = _build_compact_debug_resume_messages(
                previous_messages=previous_messages,
                resumed_tools_used=resumed_tools_used,
                approved_tool_result=approved_tool_result,
                command=resume_state.get("command", ""),
                cwd=resume_state.get("cwd"),
            )
            resume_allowed_tools = DEBUG_RESUME_NATIVE_TOOL_NAMES
            print(
                "V26.2.1 debugging resume tool subset:",
                sorted(resume_allowed_tools),
            )
        else:
            messages = previous_messages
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
            resume_allowed_tools = None

        invocation_result = (
            invoke_with_native_tools(
                llm=llm,
                messages=messages,
                initial_tools_used=(
                    resumed_tools_used
                ),
                workflow_guard=workflow_guard,
                allowed_tool_names=resume_allowed_tools,
                debug_segment_index=int(
                    resume_state.get("debug_segment_index", 0) or 0
                ),
                debug_original_request=(
                    resume_state.get("debug_original_request")
                    if workflow_guard == "debugging"
                    else None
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
                    resumed_tools_used
                ),
                workflow_guard=workflow_guard,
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
    # ATOMIC DIRECT FILESYSTEM FAST PATH
    # =====================================================
    # v26 keeps this zero-LLM optimization only for explicit self-contained
    # filesystem requests. It is not the semantic router for general prompts.
    if (
        enable_tools
        and _direct_filesystem_request_is_simple(
            user_prompt,
            None,
        )
    ):
        direct_result = try_direct_filesystem_action(user_prompt)
        if direct_result and direct_result.get("handled"):
            return {
                "response": direct_result.get(
                    "response",
                    "Filesystem action completed.",
                ),
                "runtime_model": "Direct Tool Router",
                "selected_skills": [],
                "rag_sources": [],
                "tools_used": direct_result.get("tools_used", []),
                "tools_enabled": True,
                "pending_approval": None,
                "execution_mode": "direct",
                "tool_engine": "direct",
                "routing_method": "atomic_direct_fast_path",
                "routing_reason": (
                    "The request was an explicit self-contained filesystem action."
                ),
            }

    # =====================================================
    # GET SELECTED LLM
    # =====================================================
    llm = get_llm(
        provider=provider,
        model=model,
    )

    # =====================================================
    # V26 SEMANTIC EXECUTION ROUTING
    # =====================================================
    routing_decision = plan_execution_mode_semantically(
        llm=llm,
        user_prompt=user_prompt,
        enable_tools=bool(enable_tools),
        chat_history=chat_history,
    )

    execution_mode = routing_decision.get(
        "execution_mode",
        _conservative_execution_mode_fallback(
            enable_tools=bool(enable_tools),
        ),
    )

    tools_enabled = bool(
        enable_tools
        and routing_decision.get(
            "needs_tools",
            execution_mode != EXECUTION_MODE_CHAT,
        )
    )

    print("Generic Agent version:", GENERIC_AGENT_VERSION)
    print("Semantic routed execution mode:", execution_mode)
    print("Routing method:", routing_decision.get("routing_method", "unknown"))
    print("Routing intent:", routing_decision.get("intent", ""))
    print("Routing confidence:", routing_decision.get("confidence", 0.0))
    print("Routing reason:", routing_decision.get("reason", ""))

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
        try:
            skill_result = route_skills(
                user_prompt=user_prompt,
                skill_mode=skill_mode,
                selected_skills=selected_skills,
                provider=provider,
                model=model,
            )
        except Exception as skill_error:
            # Skill selection is advisory. A provider TPM/quota failure in Auto
            # routing must not abort an otherwise executable debugging task.
            # Explicit/manual skill selection still fails closed.
            error_text = str(skill_error or "").lower()
            provider_limit_error = any(
                signal in error_text
                for signal in [
                    "413", "tokens per minute", "tpm", "rate limit",
                    "rate_limit", "request too large", "quota",
                ]
            )
            if str(skill_mode).lower() == "auto" and provider_limit_error:
                print(
                    "V26.2.3 skill router provider limit; continuing without optional skills:",
                    str(skill_error)[:500],
                )
                skill_result = {
                    "selected_skills": [],
                    "loaded_skills": [],
                    "routing_method": "provider_limit_fallback",
                }
            else:
                raise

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
    # EXECUTION MODE + GLOBAL SWITCH ARE AUTHORITATIVE FOR TOOLS
    # =====================================================
    # Every non-chat engine needs machine tools. The semantic planner can never
    # override the caller's global enable_tools=False.
    if (
        execution_mode
        in {
            EXECUTION_MODE_BULK_GENERATION,
            EXECUTION_MODE_BULK_COMPLETION,
            EXECUTION_MODE_BULK_INSPECTION,
            EXECUTION_MODE_DIRECT_EXECUTION,
            EXECUTION_MODE_DEBUGGING,
            EXECUTION_MODE_TOOL_LOOP,
        }
        and bool(enable_tools)
    ):
        tools_enabled = True

    if not bool(enable_tools):
        tools_enabled = False

    print(
        "Tools enabled:",
        tools_enabled,
    )

    # =====================================================
    # V24 DEBUGGING PREFLIGHT
    # =====================================================
    # Collect repository/delta evidence deterministically before the model
    # begins reasoning. This prevents broad static-analysis findings from
    # silently replacing the actual regression the user asked us to repair.
    debug_preflight = {
        "evidence": {},
        "tools_used": [],
    }
    debug_preflight_context = ""

    if (
        execution_mode
        == EXECUTION_MODE_DEBUGGING
        and tools_enabled
    ):
        try:
            debug_target = extract_debug_target(
                user_prompt
            )

            debug_preflight = collect_debug_preflight(
                debug_target
            )

            debug_preflight_context = format_debug_preflight_evidence(
                debug_preflight
            )

            print(
                "Debugging preflight target:",
                debug_target,
            )

        except Exception as error:
            debug_preflight_context = (
                "Debugging preflight could not fully collect repository "
                f"evidence: {error}"
            )

            print(
                debug_preflight_context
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
    # V23 WORKSPACE-AWARE BULK GENERATION
    # =====================================================
    # Plan first, create the root immediately, then generate/write one file
    # per LLM call. If any later completion is truncated or rate-limited,
    # completed files and _qe_generation_state.json remain on disk for resume.
    # =====================================================

    if (
        execution_mode
        == EXECUTION_MODE_BULK_GENERATION
    ):

        try:
            generation_result = generate_project_incrementally(
                llm=llm,
                user_prompt=user_prompt,
                skill_context=skill_context,
                document_context=document_context,
            )

            project_root = generation_result.get(
                "project_root",
                "",
            )
            plan = generation_result.get(
                "plan",
                {},
            )
            tools_used = list(
                generation_result.get(
                    "tools_used",
                    [],
                )
            )

            response_for_metadata = (
                generation_result.get(
                    "last_response"
                )
                or generation_result.get(
                    "planning_response"
                )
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

            if not generation_result.get(
                "success"
            ):
                pending_files = generation_result.get(
                    "pending_files",
                    [],
                )
                pending_text = "\n".join(
                    f"- {path}"
                    for path in pending_files
                ) or "- None reported"

                return {
                    "response": (
                        "Incremental project generation was interrupted, but "
                        "completed work was preserved on disk.\n\n"
                        f"Project: `{project_root}`\n"
                        f"Files completed in this run: "
                        f"{len(generation_result.get('written_files', []))}\n"
                        f"File that blocked progress: "
                        f"`{generation_result.get('failed_file', '')}`\n\n"
                        f"Error:\n{generation_result.get('error', '')}\n\n"
                        "Pending files:\n"
                        f"{pending_text}\n\n"
                        "Generation state was persisted to "
                        f"`{GENERATION_STATE_FILENAME}`. Use a request such as "
                        "'Continue the existing project' with this project path "
                        "to resume only the pending files."
                    ),
                    "runtime_model": runtime_model,
                    "selected_skills": active_skills,
                    "rag_sources": rag_sources,
                    "tools_used": tools_used,
                    "tools_enabled": True,
                    "pending_approval": None,
                    "execution_mode": EXECUTION_MODE_BULK_GENERATION,
                    "tool_engine": "python_v23_workspace_coder",
                }

            disk_manifest_result = read_incremental_manifest_from_disk(
                project_root=project_root,
                plan=plan,
            )

            tools_used.extend(
                disk_manifest_result.get(
                    "tools_used",
                    [],
                )
            )

            missing_files = disk_manifest_result.get(
                "missing_files",
                [],
            )

            if missing_files:
                return {
                    "response": (
                        f"Incremental generation finished its model calls for "
                        f"`{project_root}`, but deterministic verification found "
                        "missing planned files:\n\n"
                        + "\n".join(
                            f"- {path}"
                            for path in missing_files
                        )
                    ),
                    "runtime_model": runtime_model,
                    "selected_skills": active_skills,
                    "rag_sources": rag_sources,
                    "tools_used": tools_used,
                    "tools_enabled": True,
                    "pending_approval": None,
                    "execution_mode": EXECUTION_MODE_BULK_GENERATION,
                    "tool_engine": "python_incremental_verifier",
                }

            manifest = disk_manifest_result.get(
                "manifest",
                {},
            )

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
                    f"Incrementally generated and verified project "
                    f"successfully: `{project_root}`\n\n"
                    f"Created {len(plan.get('files', []))} planned files.\n"
                    f"Resume state: `{GENERATION_STATE_FILENAME}`"
                ),
                "runtime_model": runtime_model,
                "selected_skills": active_skills,
                "rag_sources": rag_sources,
                "tools_used": tools_used,
                "tools_enabled": True,
                "pending_approval": None,
                "execution_mode": EXECUTION_MODE_BULK_GENERATION,
                "tool_engine": "python_v23_workspace_coder",
            }

        except Exception as error:
            return {
                "response": (
                    "Incremental project generation failed before the "
                    "workflow could complete:\n\n"
                    f"{error}"
                ),
                "runtime_model": model or "Unknown",
                "selected_skills": active_skills,
                "rag_sources": rag_sources,
                "tools_used": [],
                "tools_enabled": bool(enable_tools),
                "pending_approval": None,
                "execution_mode": EXECUTION_MODE_BULK_GENERATION,
                "tool_engine": "python_v23_workspace_coder",
            }


    # =====================================================
    # V23 WORKSPACE-AWARE COMPLETION / RESUME
    # =====================================================
    # If _qe_generation_state.json exists, resume only pending files.
    # For older partial projects without v22 state, keep the v21 one-shot
    # completion path as a backward-compatible fallback.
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

            incremental_resume = resume_incremental_generation(
                llm=llm,
                project_root=project_path,
                current_prompt=user_prompt,
                skill_context=skill_context,
                document_context=document_context,
                chat_history=chat_history,
            )

            if incremental_resume is not None:
                tools_used = list(
                    incremental_resume.get(
                        "tools_used",
                        [],
                    )
                )
                plan = incremental_resume.get(
                    "plan",
                    {},
                )
                original_request = incremental_resume.get(
                    "original_request",
                    "",
                )

                response_for_metadata = incremental_resume.get(
                    "last_response"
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

                if incremental_resume.get(
                    "pending_approval"
                ):
                    return {
                        "response": incremental_resume.get(
                            "response",
                            "Legacy project restructuring requires approval.",
                        ),
                        "runtime_model": runtime_model,
                        "selected_skills": active_skills,
                        "rag_sources": rag_sources,
                        "tools_used": tools_used,
                        "tools_enabled": True,
                        "pending_approval": incremental_resume.get(
                            "pending_approval"
                        ),
                        "execution_mode": EXECUTION_MODE_BULK_COMPLETION,
                        "tool_engine": "python_legacy_recovery",
                    }

                if not incremental_resume.get(
                    "success"
                ):
                    pending_files = incremental_resume.get(
                        "pending_files",
                        [],
                    )
                    failed_file = incremental_resume.get(
                        "failed_file"
                    )
                    blocked_line = (
                        f"Blocked file: `{failed_file}`\n"
                        if failed_file
                        else "Blocked file: None\n"
                    )

                    return {
                        "response": (
                            "Incremental project resume stopped again, but all "
                            "previously completed files remain preserved.\n\n"
                            f"Project: `{project_path}`\n"
                            f"New files completed in this resume: "
                            f"{len(incremental_resume.get('written_files', []))}\n"
                            f"{blocked_line}\n"
                            f"Error:\n{incremental_resume.get('error', '')}\n\n"
                            "Still pending:\n"
                            + (
                                "\n".join(
                                    f"- {path}"
                                    for path in pending_files
                                )
                                or "- None reported"
                            )
                        ),
                        "runtime_model": runtime_model,
                        "selected_skills": active_skills,
                        "rag_sources": rag_sources,
                        "tools_used": tools_used,
                        "tools_enabled": True,
                        "pending_approval": None,
                        "execution_mode": EXECUTION_MODE_BULK_COMPLETION,
                        "tool_engine": "python_v23_workspace_coder",
                    }

                disk_manifest_result = read_incremental_manifest_from_disk(
                    project_root=project_path,
                    plan=plan,
                )

                tools_used.extend(
                    disk_manifest_result.get(
                        "tools_used",
                        [],
                    )
                )

                if disk_manifest_result.get(
                    "missing_files"
                ):
                    return {
                        "response": (
                            f"Incremental generation state says completion "
                            f"finished for `{project_path}`, but deterministic "
                            "verification still found missing planned files:\n\n"
                            + "\n".join(
                                f"- {path}"
                                for path in disk_manifest_result.get(
                                    "missing_files",
                                    [],
                                )
                            )
                        ),
                        "runtime_model": runtime_model,
                        "selected_skills": active_skills,
                        "rag_sources": rag_sources,
                        "tools_used": tools_used,
                        "tools_enabled": True,
                        "pending_approval": None,
                        "execution_mode": EXECUTION_MODE_BULK_COMPLETION,
                        "tool_engine": "python_incremental_verifier",
                    }

                manifest = disk_manifest_result.get(
                    "manifest",
                    {},
                )

                combined_request = (
                    str(original_request or "")
                    + "\n\n"
                    + str(user_prompt or "")
                ).strip()

                stages = build_compound_post_generation_stages(
                    user_prompt=combined_request,
                    manifest=manifest,
                )

                if stages:
                    compound_result = continue_compound_workflow(
                        llm=llm,
                        user_prompt=combined_request,
                        project_root=project_path,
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
                        "execution_mode": EXECUTION_MODE_BULK_COMPLETION,
                        "tool_engine": "python_compound_orchestrator",
                    }

                return {
                    "response": (
                        f"Resumed and completed all pending incremental files "
                        f"in `{project_path}`."
                    ),
                    "runtime_model": runtime_model,
                    "selected_skills": active_skills,
                    "rag_sources": rag_sources,
                    "tools_used": tools_used,
                    "tools_enabled": True,
                    "pending_approval": None,
                    "execution_mode": EXECUTION_MODE_BULK_COMPLETION,
                    "tool_engine": "python_v23_workspace_coder",
                }

            # -------------------------------------------------
            # BACKWARD-COMPATIBLE V21 COMPLETION FALLBACK
            # -------------------------------------------------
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
                        f"Legacy bulk completion was attempted for "
                        f"`{project_path}`, but verification still found "
                        "incomplete file operations."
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
                existing_path = str(
                    existing_item.get(
                        "path",
                        "",
                    )
                )

                # Convert absolute inspected paths back to component-relative
                # paths when possible so component discovery stays correct.
                relative_existing = existing_path
                try:
                    if re.match(r"^[A-Za-z]:\\", str(project_path)):
                        relative_existing = ntpath.relpath(
                            existing_path,
                            project_path,
                        ).replace("\\", "/")
                except Exception:
                    pass

                combined_manifest_files.append(
                    {
                        "path": relative_existing,
                        "content": str(
                            existing_item.get(
                                "content",
                                "",
                            )
                            or ""
                        ),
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
                    "tools_used": compound_result.get(
                        "tools_used",
                        tools_used,
                    ),
                    "tools_enabled": True,
                    "pending_approval": compound_result.get(
                        "pending_approval"
                    ),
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
                "tool_engine": "python_v23_workspace_coder",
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
    # V24 EVIDENCE-DRIVEN DEBUGGING CONTRACT
    # -----------------------------------------------------

    if (
        execution_mode
        == EXECUTION_MODE_DEBUGGING
    ):

        system_prompt += (
            "\n\n"
            "==============================\n"
            "EVIDENCE-DRIVEN DEBUGGING MODE\n"
            "==============================\n"
            "This is an EXISTING-project regression/repair task. Do not treat "
            "it as a broad code-review exercise. The goal is to identify the "
            "reported/current regression, repair only the causal issue, and "
            "prove the repair with execution evidence.\n\n"
            "MANDATORY ORDER OF WORK:\n"
            "1. OBSERVE/REPRODUCE: establish the current failure or the closest "
            "safe finite validation using run_command. Do not declare a root "
            "cause from static reading alone when execution evidence is available.\n"
            "2. CHECK DELTA: inspect the Git status/diff evidence supplied below "
            "before hunting the whole repository. A recent/local change is a "
            "high-priority regression candidate, but it still must correlate "
            "with the observed failure. If the workspace is not a Git repo, "
            "say delta evidence is unavailable and trace from the observed error.\n"
            "3. HYPOTHESIS: distinguish (a) likely introduced regression, "
            "(b) unrelated/pre-existing issue, and (c) unverified suspicious "
            "code. Never promote category (b) or (c) to THE root cause merely "
            "because it looks wrong.\n"
            "4. MINIMAL REPAIR: prefer replace_in_file and change only the "
            "smallest code needed to address the evidence-backed cause. Do not "
            "opportunistically fix unrelated issues.\n"
            "5. RE-RUN: after editing, re-run the same relevant validation or "
            "reproduction command. A successful edit operation is not proof of "
            "a successful fix. If verification requires a server/dev process, "
            "launch it as a background service and then use a separate finite "
            "HTTP/test command to prove runtime behavior; do not wait on a "
            "foreground server process.\n"
            "6. ITERATE: if the post-edit check still fails, use the new "
            "evidence and continue. Do not revert to broad speculation.\n"
            "7. FINAL REPORT: only claim fixed when tool evidence proves the "
            "post-edit check succeeded. Report the observed failure, causal "
            "change, exact minimal edit, and post-fix evidence. Mention any "
            "secondary issue separately and label it unverified unless tested.\n\n"
            "PRE-COLLECTED DEBUG EVIDENCE:\n"
            f"{debug_preflight_context or 'No preflight evidence was available.'}"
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
    # V26.2 LOW-TPM DEBUGGING CONTEXT
    # =====================================================
    # The normal generic system prompt intentionally contains broad tool/MCP
    # guidance. In debugging mode that duplicated native tool schemas and could
    # exceed Groq's 8K TPM request ceiling before the first tool call. Replace
    # it with a compact evidence-driven contract; provider tool schemas remain
    # authoritative for callable tools.
    if execution_mode == EXECUTION_MODE_DEBUGGING:
        system_prompt = _build_low_tpm_debug_system_prompt(
            debug_preflight_context=debug_preflight_context,
            approved_workspace_context=approved_workspace_context,
            skill_context=skill_context,
            document_context=document_context,
        )

        print(
            "V26.2 compact debugging system chars:",
            len(system_prompt),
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

    effective_chat_history = (
        _bounded_debug_chat_history(chat_history)
        if execution_mode == EXECUTION_MODE_DEBUGGING
        else chat_history
    )

    if execution_mode == EXECUTION_MODE_DEBUGGING:
        print(
            "V26.2 bounded debugging history chars:",
            sum(len(str(item.get("content", "") or "")) for item in effective_chat_history),
        )

    for message in effective_chat_history:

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

    current_message_content = (
        _bounded_debug_user_prompt(user_prompt)
        if execution_mode == EXECUTION_MODE_DEBUGGING
        else user_prompt
    )

    if execution_mode == EXECUTION_MODE_DEBUGGING:
        print(
            "V26.2.4 strict debugging user chars:",
            len(current_message_content),
        )

    messages.append(
        HumanMessage(
            content=current_message_content
        )
    )


    # =====================================================
    # CALL LLM / CONTROLLED TOOL LOOP
    # =====================================================

    if execution_mode == EXECUTION_MODE_DEBUGGING:
        print(
            "V26.2.4 initial debug message chars:",
            sum(len(str(getattr(message, "content", "") or "")) for message in messages),
        )

    invocation_result = (
        invoke_with_tool_engine(
            llm=llm,
            messages=messages,
            tools_enabled=tools_enabled,
            initial_tools_used=(
                debug_preflight.get(
                    "tools_used",
                    [],
                )
                if execution_mode == EXECUTION_MODE_DEBUGGING
                else None
            ),
            require_initial_tool=(
                execution_mode
                in {
                    EXECUTION_MODE_TOOL_LOOP,
                    EXECUTION_MODE_DEBUGGING,
                }
            ),
            workflow_guard=(
                "debugging"
                if execution_mode == EXECUTION_MODE_DEBUGGING
                else None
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