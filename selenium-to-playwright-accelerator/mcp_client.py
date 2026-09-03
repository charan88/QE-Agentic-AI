"""
Playwright MCP client.

Provides a thin, portable wrapper around the Playwright MCP server so other
agents (Locator Intelligence, Validation, Healing) can inspect a real browser,
validate locators and collect evidence without coupling to a specific
transport implementation.

The client is transport-agnostic: it speaks the Model Context Protocol
(JSON-RPC 2.0 over stdio) to a child process spawned from `npx playwright-mcp`.
If the MCP server is unavailable, the client degrades to a "best-effort" mode
so the rest of the pipeline can still operate.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from migration_state import Evidence

logger = logging.getLogger(__name__)


# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #


@dataclass
class MCPConfig:
    """Configuration for the Playwright MCP client."""

    enabled: bool = True
    command: str = "npx"
    args: List[str] = field(default_factory=lambda: ["-y", "playwright-mcp"])
    startup_timeout_sec: float = 20.0
    request_timeout_sec: float = 60.0
    browser: str = "chromium"
    headless: bool = True
    env: Dict[str, str] = field(default_factory=dict)


# --------------------------------------------------------------------------- #
# Exceptions
# --------------------------------------------------------------------------- #


class MCPUnavailableError(RuntimeError):
    """Raised when the Playwright MCP server cannot be reached."""


# --------------------------------------------------------------------------- #
# Transport
# --------------------------------------------------------------------------- #


class _StdioTransport:
    """Minimal JSON-RPC 2.0 transport over stdio."""

    def __init__(self, command: str, args: List[str], env: Dict[str, str]):
        if not shutil.which(command.split()[0]):
            raise MCPUnavailableError(f"Executable not found: {command}")
        full_env = os.environ.copy()
        full_env.update(env)
        try:
            self._proc = subprocess.Popen(
                [command, *args],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=full_env,
                text=True,
                bufsize=1,
            )
        except OSError as exc:
            raise MCPUnavailableError(f"Failed to spawn MCP server: {exc}") from exc
        self._lock = asyncio.Lock()

    async def request(self, method: str, params: Dict[str, Any], timeout: float) -> Dict[str, Any]:
        if self._proc.stdin is None or self._proc.stdout is None:
            raise MCPUnavailableError("MCP transport not initialised")

        request_id = str(uuid.uuid4())
        payload = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}

        async with self._lock:
            try:
                self._proc.stdin.write(json.dumps(payload) + "\n")
                self._proc.stdin.flush()
            except (BrokenPipeError, OSError) as exc:
                raise MCPUnavailableError(f"MCP server stdin closed: {exc}") from exc

            return await asyncio.wait_for(self._read_response(request_id), timeout=timeout)

    async def _read_response(self, request_id: str) -> Dict[str, Any]:
        loop = asyncio.get_running_loop()
        while True:
            line = await loop.run_in_executor(None, self._proc.stdout.readline)
            if not line:
                raise MCPUnavailableError("MCP server closed stdout unexpectedly")
            line = line.strip()
            if not line:
                continue
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                logger.debug("Discarding non-JSON line from MCP server: %s", line)
                continue
            if message.get("id") == request_id:
                if "error" in message:
                    raise MCPUnavailableError(f"MCP error: {message['error']}")
                return message.get("result", {})

    async def close(self) -> None:
        if self._proc and self._proc.poll() is None:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._proc.kill()
            except OSError:
                pass
        if self._proc and self._proc.stderr:
            try:
                self._proc.stderr.close()
            except OSError:
                pass


# --------------------------------------------------------------------------- #
# Client
# --------------------------------------------------------------------------- #


class PlaywrightMCPClient:
    """High-level async client used by agents."""

    def __init__(self, config: Optional[MCPConfig] = None):
        self.config = config or MCPConfig()
        self._transport: Optional[_StdioTransport] = None
        self._available: bool = False
        self._session_id: Optional[str] = None

    # -- lifecycle --------------------------------------------------------- #

    async def start(self) -> bool:
        if not self.config.enabled:
            logger.info("Playwright MCP client disabled by configuration")
            self._available = False
            return False
        try:
            self._transport = _StdioTransport(
                self.config.command,
                self.config.args,
                self.config.env,
            )
            await self._initialize()
            self._available = True
            logger.info("Playwright MCP client started")
            return True
        except MCPUnavailableError as exc:
            logger.warning("Playwright MCP unavailable, continuing in degraded mode: %s", exc)
            self._available = False
            return False

    async def stop(self) -> None:
        if self._transport:
            try:
                if self._session_id:
                    await self._transport.request(
                        "session/close", {"sessionId": self._session_id}, 5.0
                    )
            except Exception:  # noqa: BLE001
                pass
            await self._transport.close()
            self._transport = None
            self._session_id = None
            self._available = False

    async def __aenter__(self) -> "PlaywrightMCPClient":
        await self.start()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.stop()

    # -- core helpers ------------------------------------------------------ #

    @property
    def is_available(self) -> bool:
        return self._available

    async def _call(self, method: str, params: Dict[str, Any]) -> Dict[str, Any]:
        if not self._transport:
            raise MCPUnavailableError("MCP client not started")
        return await self._transport.request(method, params, self.config.request_timeout_sec)

    async def _initialize(self) -> None:
        result = await self._call(
            "initialize",
            {
                "clientInfo": {"name": "selenium-to-playwright-accelerator", "version": "0.1.0"},
                "capabilities": {"browser": self.config.browser, "headless": self.config.headless},
            },
        )
        self._session_id = result.get("sessionId") or str(uuid.uuid4())

    # -- public API -------------------------------------------------------- #

    async def open_page(self, url: str) -> Optional[Dict[str, Any]]:
        if not self._available:
            return None
        try:
            return await self._call(
                "browser/open",
                {"sessionId": self._session_id, "url": url, "browser": self.config.browser},
            )
        except MCPUnavailableError as exc:
            logger.warning("open_page failed: %s", exc)
            return None

    async def validate_locator(self, url: str, selector: str) -> Dict[str, Any]:
        """Validate a Playwright locator against a live page."""
        if not self._available:
            return {"selector": selector, "status": "SKIPPED", "reason": "MCP unavailable"}

        await self.open_page(url)
        try:
            result = await self._call(
                "locator/query",
                {"sessionId": self._session_id, "selector": selector},
            )
        except MCPUnavailableError as exc:
            return {"selector": selector, "status": "ERROR", "reason": str(exc)}

        matches = result.get("matches", 0)
        if matches > 1:
            status = "AMBIGUOUS"
        elif matches == 1:
            status = "UNIQUE"
        else:
            status = "MISSING"
        return {
            "selector": selector,
            "status": status,
            "matches": matches,
            "sample": result.get("sample"),
        }

    async def capture_screenshot(self, url: str, name: str) -> Optional[Evidence]:
        if not self._available:
            return None
        await self.open_page(url)
        try:
            result = await self._call(
                "page/screenshot",
                {"sessionId": self._session_id, "type": "png", "fullPage": False},
            )
        except MCPUnavailableError as exc:
            logger.warning("screenshot failed: %s", exc)
            return None

        path = result.get("path") or f"/tmp/{name}.png"
        return Evidence(
            id=f"evidence-{uuid.uuid4().hex[:8]}",
            type="SCREENSHOT",
            description=f"Screenshot captured during {name}",
            source=path,
            timestamp=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        )

    async def collect_console_logs(self, url: str) -> List[Evidence]:
        if not self._available:
            return []
        await self.open_page(url)
        try:
            result = await self._call(
                "console/collect",
                {"sessionId": self._session_id, "durationMs": 1500},
            )
        except MCPUnavailableError as exc:
            logger.warning("console collection failed: %s", exc)
            return []
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        return [
            Evidence(
                id=f"evidence-{uuid.uuid4().hex[:8]}",
                type="LOG",
                description=str(entry.get("message", ""))[:500],
                source="browser-console",
                timestamp=now,
            )
            for entry in result.get("entries", [])
        ]

    async def health_check(self) -> Dict[str, Any]:
        return {
            "available": self._available,
            "session": self._session_id,
            "browser": self.config.browser,
            "headless": self.config.headless,
        }