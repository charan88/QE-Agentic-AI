"""Generic MCP client adapter for the QE Agent Studio.

Server definitions live in config/mcp.json.  This module deliberately keeps
MCP transport/configuration outside generic_agent.py so new MCP servers can be
added without changing the agent core.
"""

import asyncio
import json
import os
import re
import shutil
import threading
from pathlib import Path
from typing import Any

from config import settings


DEFAULT_BLOCKED_MUTATION_PATTERNS = [
    "place_order",
    "create_order",
    "modify_order",
    "update_order",
    "cancel_order",
    "execute_order",
    "buy_order",
    "sell_order",
    "square_off",
    "exit_position",
    "place.*order",
    "cancel.*order",
    "modify.*order",
    "create.*order",
    "execute.*order",
]


def _config_path() -> Path:
    raw = str(getattr(settings, "MCP_CONFIG_PATH", "config/mcp.json") or "config/mcp.json")
    path = Path(raw)
    if not path.is_absolute():
        path = Path.cwd() / path
    return path.resolve()


def _load_config() -> dict[str, Any]:
    path = _config_path()
    if not path.exists():
        return {
            "success": False,
            "error": f"MCP configuration file was not found: {path}",
            "path": str(path),
            "mcpServers": {},
        }

    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception as error:
        return {
            "success": False,
            "error": f"Could not parse MCP configuration: {error}",
            "path": str(path),
            "mcpServers": {},
        }

    servers = payload.get("mcpServers", {})
    if not isinstance(servers, dict):
        return {
            "success": False,
            "error": "mcp.json must contain an object named 'mcpServers'.",
            "path": str(path),
            "mcpServers": {},
        }

    return {
        "success": True,
        "path": str(path),
        "mcpServers": servers,
    }


def _server_config(server_name: str) -> tuple[dict[str, Any] | None, str | None]:
    loaded = _load_config()
    if not loaded.get("success"):
        return None, str(loaded.get("error", "MCP configuration could not be loaded."))

    name = str(server_name or "").strip()
    if not name:
        return None, "server_name is required."

    raw = loaded["mcpServers"].get(name)
    if not isinstance(raw, dict):
        available = [
            key for key, value in loaded["mcpServers"].items()
            if isinstance(value, dict) and value.get("enabled", True) is not False
        ]
        return None, f"Unknown MCP server '{name}'. Enabled servers: {available}"

    if raw.get("enabled", True) is False:
        return None, f"MCP server '{name}' is disabled in mcp.json."

    return raw, None


def _expand_env(value: Any) -> Any:
    """Expand ${NAME} placeholders without exposing unrelated environment values."""
    if isinstance(value, str):
        pattern = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
        return pattern.sub(lambda m: os.getenv(m.group(1), ""), value)
    if isinstance(value, list):
        return [_expand_env(item) for item in value]
    if isinstance(value, dict):
        return {key: _expand_env(item) for key, item in value.items()}
    return value


def _tool_is_blocked(tool_name: str, server: dict[str, Any]) -> bool:
    if str(server.get("mode", "read_write")).lower() != "read_only":
        return False

    patterns = list(server.get("blockedToolPatterns", []) or [])
    if not patterns:
        patterns = DEFAULT_BLOCKED_MUTATION_PATTERNS

    value = str(tool_name or "").strip().lower()
    for pattern in patterns:
        try:
            if re.search(str(pattern), value, flags=re.IGNORECASE):
                return True
        except re.error:
            if str(pattern).lower() in value:
                return True
    return False


def get_enabled_mcp_aliases() -> list[str]:
    """Return lowercase server names/aliases for lightweight request routing."""
    loaded = _load_config()
    if not loaded.get("success"):
        return []

    aliases: list[str] = []
    for name, server in loaded["mcpServers"].items():
        if not isinstance(server, dict) or server.get("enabled", True) is False:
            continue
        aliases.append(str(name).lower())
        for alias in server.get("aliases", []) or []:
            alias = str(alias or "").strip().lower()
            if alias:
                aliases.append(alias)

    # longest first prevents a broad alias from shadowing a more specific one
    return sorted(set(aliases), key=lambda item: (-len(item), item))


def mcp_list_servers() -> dict[str, Any]:
    loaded = _load_config()
    if not loaded.get("success"):
        return loaded

    result = []
    for name, server in loaded["mcpServers"].items():
        if not isinstance(server, dict) or server.get("enabled", True) is False:
            continue
        result.append({
            "name": name,
            "description": str(server.get("description", "") or ""),
            "transport": str(server.get("transport", "stdio") or "stdio"),
            "mode": str(server.get("mode", "read_write") or "read_write"),
            "aliases": list(server.get("aliases", []) or []),
        })

    return {
        "success": True,
        "config_path": loaded.get("path"),
        "servers": result,
    }


def _resolve_command(command: str) -> str:
    command = str(command or "").strip()
    if not command:
        return command

    if os.name == "nt" and command.lower() in {"npm", "npx"}:
        resolved = shutil.which(command + ".cmd")
        if resolved:
            return resolved

    return shutil.which(command) or command


def _serialize_model(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(k): _serialize_model(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_serialize_model(item) for item in value]
    if hasattr(value, "model_dump"):
        return _serialize_model(value.model_dump(mode="json"))
    return str(value)


async def _with_client(server: dict[str, Any], operation):
    try:
        from mcp import Client, StdioServerParameters
    except Exception as error:
        raise RuntimeError(
            "The MCP Python SDK is not installed. Install dependency 'mcp>=2,<3'. "
            f"Import error: {error}"
        ) from error

    transport = str(server.get("transport", "stdio") or "stdio").lower()

    if transport in {"http", "streamable_http", "streamable-http"}:
        url = str(server.get("url", "") or "").strip()
        if not url:
            raise ValueError("HTTP MCP server configuration requires 'url'.")
        client_target = _expand_env(url)
    elif transport == "stdio":
        command = _resolve_command(_expand_env(server.get("command", "")))
        args = _expand_env(list(server.get("args", []) or []))
        env = _expand_env(dict(server.get("env", {}) or {})) or None
        cwd = _expand_env(server.get("cwd")) if server.get("cwd") else None
        if not command:
            raise ValueError("stdio MCP server configuration requires 'command'.")
        client_target = StdioServerParameters(
            command=command,
            args=[str(item) for item in args],
            env={str(k): str(v) for k, v in env.items()} if env else None,
            cwd=str(cwd) if cwd else None,
            encoding="utf-8",
            encoding_error_handler="replace",
        )
    else:
        raise ValueError(f"Unsupported MCP transport: {transport}")

    async with Client(client_target) as client:
        return await operation(client)


def _run_async(coro):
    """Run an async MCP operation from Streamlit's synchronous worker safely."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    container: dict[str, Any] = {}
    failure: dict[str, BaseException] = {}

    def runner():
        try:
            container["value"] = asyncio.run(coro)
        except BaseException as error:  # re-raised in caller thread
            failure["error"] = error

    thread = threading.Thread(target=runner, daemon=True)
    thread.start()
    thread.join()

    if "error" in failure:
        raise failure["error"]
    return container.get("value")


def mcp_list_tools(server_name: str) -> dict[str, Any]:
    server, error = _server_config(server_name)
    if error:
        return {"success": False, "error": error, "server_name": server_name}

    async def operation(client):
        all_tools = []
        cursor = None
        while True:
            page = await client.list_tools(cursor=cursor)
            all_tools.extend(page.tools)
            cursor = getattr(page, "next_cursor", None)
            if cursor is None:
                break
        return all_tools

    try:
        tools = _run_async(_with_client(server, operation))
    except Exception as error:
        return {
            "success": False,
            "server_name": server_name,
            "error": str(error),
        }

    visible = []
    blocked = []
    for tool in tools:
        item = {
            "name": str(getattr(tool, "name", "") or ""),
            "title": str(getattr(tool, "title", "") or ""),
            "description": str(getattr(tool, "description", "") or ""),
            "input_schema": _serialize_model(getattr(tool, "input_schema", {}) or {}),
        }
        if _tool_is_blocked(item["name"], server):
            blocked.append(item["name"])
        else:
            visible.append(item)

    return {
        "success": True,
        "server_name": server_name,
        "mode": str(server.get("mode", "read_write") or "read_write"),
        "tools": visible,
        "blocked_tools": blocked,
    }


def mcp_call_tool(
    server_name: str,
    tool_name: str,
    arguments: dict | None = None,
) -> dict[str, Any]:
    server, error = _server_config(server_name)
    if error:
        return {"success": False, "error": error, "server_name": server_name}

    tool_name = str(tool_name or "").strip()
    if not tool_name:
        return {"success": False, "error": "tool_name is required.", "server_name": server_name}

    if _tool_is_blocked(tool_name, server):
        return {
            "success": False,
            "blocked": True,
            "server_name": server_name,
            "tool_name": tool_name,
            "error": "This MCP tool is blocked by the server's read-only safety policy.",
        }

    arguments = arguments or {}
    if not isinstance(arguments, dict):
        return {"success": False, "error": "arguments must be an object/dictionary."}

    async def operation(client):
        # Validate against the live server rather than trusting the LLM/config.
        known = []
        cursor = None
        while True:
            page = await client.list_tools(cursor=cursor)
            known.extend(page.tools)
            cursor = getattr(page, "next_cursor", None)
            if cursor is None:
                break

        names = {str(getattr(item, "name", "") or "") for item in known}
        if tool_name not in names:
            return {
                "validation_error": f"Unknown live MCP tool '{tool_name}'.",
                "available_tools": sorted(name for name in names if name and not _tool_is_blocked(name, server)),
            }

        result = await client.call_tool(tool_name, arguments)
        return result

    try:
        result = _run_async(_with_client(server, operation))
    except Exception as error:
        return {
            "success": False,
            "server_name": server_name,
            "tool_name": tool_name,
            "error": str(error),
        }

    if isinstance(result, dict) and "validation_error" in result:
        return {
            "success": False,
            "server_name": server_name,
            "tool_name": tool_name,
            **result,
        }

    is_error = bool(getattr(result, "is_error", False))
    return {
        "success": not is_error,
        "server_name": server_name,
        "tool_name": tool_name,
        "is_error": is_error,
        "structured_content": _serialize_model(getattr(result, "structured_content", None)),
        "content": _serialize_model(getattr(result, "content", []) or []),
    }
