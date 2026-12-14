"""MCP server manager supporting Claude Desktop config and mcp 1.x/2.x SDKs."""

from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
import inspect
import json
import os
from pathlib import Path
import re
import shutil
import sys
from typing import Any

import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
try:
    from mcp.shared.exceptions import MCPError as McpError
except ImportError:  # pragma: no cover - mcp 1.x fallback
    from mcp.shared.exceptions import McpError  # type: ignore[no-redef, attr-defined]

from nemo.config import NemoConfig
from nemo.safety import READ_BROWSER_TOOLS
from nemo.tools.builtin import ToolSpec

_BASE_WIN_ENV_KEYS = (
    "SYSTEMROOT",
    "COMSPEC",
    "PATH",
    "PATHEXT",
    "APPDATA",
    "LOCALAPPDATA",
    "USERPROFILE",
    "TEMP",
    "TMP",
    "PROGRAMFILES",
    "PROGRAMFILES(X86)",
    "PROGRAMDATA",
    "HOMEDRIVE",
    "HOMEPATH",
)

_ENV_VAR_REF_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def get_tool_input_schema(tool: Any) -> dict[str, Any]:
    """Read tool JSON schema across mcp 1.x (inputSchema) and 2.x (input_schema)."""
    schema = getattr(tool, "inputSchema", None)
    if schema is None:
        schema = getattr(tool, "input_schema", None)
    if isinstance(schema, dict):
        return schema
    return {"type": "object", "properties": {}}


def is_result_error(result: Any) -> bool:
    """Read tool error flag across mcp 1.x (isError) and 2.x (is_error)."""
    return bool(getattr(result, "isError", False) or getattr(result, "is_error", False))


def extract_result_text(result: Any, max_chars: int = 15000) -> str:
    """Extract readable text from an MCP CallToolResult."""
    parts: list[str] = []
    for item in getattr(result, "content", None) or []:
        item_type = getattr(item, "type", "")
        if item_type == "text" or hasattr(item, "text"):
            text_val = getattr(item, "text", None)
            if text_val:
                parts.append(str(text_val))
        elif item_type:
            parts.append(f"[{item_type} content omitted]")

    text = "\n".join(parts).strip() or "(no text output)"
    if is_result_error(result) and not text.startswith("Error:"):
        text = f"Error: {text}"
    if len(text) > max_chars:
        text = f"{text[:max_chars]}\n...[truncated at {max_chars} chars]"
    return text


def get_mcp_server_class() -> Any:
    """Return MCPServer (mcp 2.x) or FastMCP (mcp 1.x) for server/test construction."""
    try:
        from mcp.server.mcpserver import MCPServer

        return MCPServer
    except ImportError:  # pragma: no cover - mcp 1.x fallback
        from mcp.server.fastmcp import FastMCP

        return FastMCP


@dataclass
class MCPServerConfig:
    """Parsed configuration for one MCP server entry."""

    name: str
    command: str
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    enabled: bool = True
    mode: str = "read"  # "read" or "write"
    tool_allowlist: list[str] | None = None
    read_tools: list[str] | None = None
    write_tools: list[str] | None = None


def load_mcp_servers_config(path: Path) -> dict[str, MCPServerConfig]:
    """Load mcp_servers.json (Claude Desktop mcpServers format)."""
    if not path.exists():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"{path} must contain a JSON object.")
    servers_obj = raw.get("mcpServers", {})
    if not isinstance(servers_obj, dict):
        raise ValueError(f"{path} 'mcpServers' must be an object.")

    parsed: dict[str, MCPServerConfig] = {}
    for name, entry in servers_obj.items():
        if not isinstance(entry, dict):
            raise ValueError(f"Server {name!r} in {path} must be an object.")
        command = str(entry.get("command", "")).strip()
        if not command:
            raise ValueError(f"Server {name!r} in {path} is missing 'command'.")
        mode = str(entry.get("mode", "read")).strip().lower()
        if mode not in {"read", "write"}:
            raise ValueError(f"Server {name!r} mode must be 'read' or 'write', got {mode!r}.")

        parsed[name] = MCPServerConfig(
            name=name,
            command=command,
            args=[str(a) for a in (entry.get("args") or [])],
            env={str(k): str(v) for k, v in (entry.get("env") or {}).items()},
            enabled=bool(entry.get("enabled", True)),
            mode=mode,
            tool_allowlist=(
                [str(x) for x in entry["tool_allowlist"]]
                if entry.get("tool_allowlist") is not None
                else None
            ),
            read_tools=(
                [str(x) for x in entry["read_tools"]]
                if entry.get("read_tools") is not None
                else None
            ),
            write_tools=(
                [str(x) for x in entry["write_tools"]]
                if entry.get("write_tools") is not None
                else None
            ),
        )
    return parsed


def _expand_env_value(val: str) -> str:
    return _ENV_VAR_REF_RE.sub(lambda m: os.environ.get(m.group(1), ""), val)


def build_server_env(server: MCPServerConfig) -> dict[str, str]:
    """Construct minimal environment dictionary for spawning an MCP server.

    Never passes unrelated secrets like NVIDIA_API_KEY, and never logs values.
    """
    env: dict[str, str] = {}
    if sys.platform == "win32":
        for key in _BASE_WIN_ENV_KEYS:
            if key in os.environ:
                env[key] = os.environ[key]
    else:
        for key in ("PATH", "HOME", "TMPDIR", "LANG", "LC_ALL"):
            if key in os.environ:
                env[key] = os.environ[key]

    if server.name == "playwright" or "playwright" in " ".join(server.args).lower():
        for k, v in os.environ.items():
            if k.startswith("PLAYWRIGHT_") and v:
                env[k] = v

    for k, v in server.env.items():
        expanded = _expand_env_value(v)
        if expanded:
            env[k] = expanded

    return env


def build_spawn_command(
    server: MCPServerConfig, config: NemoConfig
) -> tuple[str, list[str]]:
    """Build OS-appropriate command and args (cmd /c npx ... on Windows)."""
    args = list(server.args)
    if server.name == "playwright":
        if "--extension" not in args:
            args.append("--extension")
        has_profile = any(
            a == "--profile-dir-name" or a.startswith("--profile-dir-name=")
            for a in args
        )
        if not has_profile and config.chrome_profile:
            args.append(f"--profile-dir-name={config.chrome_profile}")

    cmd_lower = server.command.lower()
    if sys.platform == "win32" and cmd_lower in {"npx", "npx.cmd", "npm", "npm.cmd"}:
        base_cmd = "npx" if "npx" in cmd_lower else "npm"
        return "cmd", ["/c", base_cmd, *args]

    if sys.platform != "win32":
        resolved = shutil.which(server.command)
        if resolved:
            return resolved, args
    return server.command, args


def classify_mcp_tool_is_write(server: MCPServerConfig, raw_tool: Any) -> bool:
    """Determine whether an MCP tool should be treated as a write/mutating tool."""
    tool_name = str(getattr(raw_tool, "name", ""))
    if server.read_tools is not None and tool_name in server.read_tools:
        return False
    if server.write_tools is not None and tool_name in server.write_tools:
        return True
    if server.name == "playwright":
        return tool_name not in READ_BROWSER_TOOLS
    if server.mode == "write":
        return True

    annotations = getattr(raw_tool, "annotations", None)
    if annotations is not None:
        ro_hint = getattr(annotations, "readOnlyHint", None)
        if ro_hint is False:
            return True
        dest_hint = getattr(annotations, "destructiveHint", None)
        if dest_hint is True:
            return True
    return False


class MCPManager:
    """Manages lazy startup, tool registration, and clean shutdown of MCP servers."""

    def __init__(
        self,
        config: NemoConfig,
        servers: dict[str, MCPServerConfig] | None = None,
        mcp_config_path: Path | None = None,
    ) -> None:
        self.config = config
        self.mcp_config_path = mcp_config_path
        if servers is not None:
            self.servers = dict(servers)
        elif mcp_config_path is not None:
            self.servers = load_mcp_servers_config(mcp_config_path)
        else:
            self.servers = {}

        self._sessions: dict[str, ClientSession] = {}
        self._stacks: dict[str, AsyncExitStack] = {}
        self._tools: dict[str, ToolSpec] = {}
        self.server_errors: dict[str, str] = {}
        self._started = False
        self._lock = asyncio.Lock()

    @property
    def enabled_servers(self) -> list[MCPServerConfig]:
        return [s for s in self.servers.values() if s.enabled]

    async def start_server(
        self,
        server: MCPServerConfig,
        session_override: ClientSession | None = None,
        timeout: float = 30.0,
    ) -> list[ToolSpec]:
        """Start one MCP server (or attach an injected ClientSession) and register its tools."""
        if server.name in self._sessions:
            return [
                spec
                for name, spec in self._tools.items()
                if name.startswith(f"{server.name}__")
            ]

        stack = AsyncExitStack()
        try:
            if session_override is not None:
                session = session_override
            else:
                command, args = build_spawn_command(server, self.config)
                env = build_server_env(server)
                params = StdioServerParameters(command=command, args=args, env=env or None)
                stdio_kwargs: dict[str, Any] = {}
                if "errlog" in inspect.signature(stdio_client).parameters:
                    needs_devnull = True
                    if sys.stderr is not None and hasattr(sys.stderr, "fileno"):
                        try:
                            sys.stderr.fileno()
                            needs_devnull = False
                        except Exception:
                            needs_devnull = True
                    if needs_devnull:
                        err_f = stack.enter_context(open(os.devnull, "w", encoding="utf-8"))
                        stdio_kwargs["errlog"] = err_f
                read, write = await asyncio.wait_for(
                    stack.enter_async_context(stdio_client(params, **stdio_kwargs)),
                    timeout=timeout,
                )
                session = await asyncio.wait_for(
                    stack.enter_async_context(ClientSession(read, write)),
                    timeout=timeout,
                )
            await asyncio.wait_for(session.initialize(), timeout=timeout)
            listed = await asyncio.wait_for(session.list_tools(), timeout=timeout)
        except Exception as exc:
            await stack.aclose()
            self.server_errors[server.name] = str(exc)
            raise

        self._stacks[server.name] = stack
        self._sessions[server.name] = session
        self.server_errors.pop(server.name, None)

        specs: list[ToolSpec] = []
        raw_tools = getattr(listed, "tools", None) or []
        for raw_tool in raw_tools:
            bare_name = str(getattr(raw_tool, "name", ""))
            if not bare_name:
                continue
            if server.tool_allowlist is not None and bare_name not in server.tool_allowlist:
                continue

            namespaced = f"{server.name}__{bare_name}"
            is_write = classify_mcp_tool_is_write(server, raw_tool)
            schema = get_tool_input_schema(raw_tool)
            desc = str(getattr(raw_tool, "description", "") or "")

            async def _call(
                call_args: dict[str, Any],
                _srv: str = server.name,
                _tool: str = bare_name,
            ) -> str:
                return await self.call_server_tool(_srv, _tool, call_args)

            spec = ToolSpec(
                name=namespaced,
                description=f"[{server.name}] {desc}".strip(),
                parameters=schema,
                is_write=is_write,
                handler=_call,
            )
            self._tools[namespaced] = spec
            specs.append(spec)
        return specs

    async def _drop_server(self, server_name: str) -> None:
        """Remove and cleanly tear down a dead or stale MCP server session."""
        self._sessions.pop(server_name, None)
        stack = self._stacks.pop(server_name, None)
        if stack is not None:
            try:
                await stack.aclose()
            except BaseException as exc:
                if isinstance(exc, (KeyboardInterrupt, SystemExit, asyncio.CancelledError)):
                    raise

    async def call_server_tool(
        self,
        server_name: str,
        tool_name: str,
        call_args: dict[str, Any],
        max_chars: int | None = None,
    ) -> str:
        """Invoke an MCP tool, automatically reconnecting once if the server pipe closed."""
        limit = self.config.max_tool_chars if max_chars is None else max_chars
        for attempt in range(2):
            sess = self._sessions.get(server_name)
            if sess is None and attempt == 0:
                srv = self.servers.get(server_name)
                if srv is not None and srv.enabled:
                    async with self._lock:
                        if server_name not in self._sessions:
                            await self.start_server(srv, timeout=25.0)
                    sess = self._sessions.get(server_name)

            if sess is None:
                return f"Error: MCP server {server_name!r} is not connected."

            try:
                res = await sess.call_tool(tool_name, call_args)
                return extract_result_text(res, max_chars=limit)
            except (
                McpError,
                anyio.BrokenResourceError,
                anyio.ClosedResourceError,
                ConnectionError,
                EOFError,
                OSError,
            ) as exc:
                msg = str(exc)
                is_closed = (
                    not isinstance(exc, McpError)
                    or "closed" in msg.lower()
                    or "broken" in msg.lower()
                )
                if attempt == 0 and is_closed:
                    srv = self.servers.get(server_name)
                    async with self._lock:
                        await self._drop_server(server_name)
                        if srv is not None and srv.enabled:
                            try:
                                await self.start_server(srv, timeout=25.0)
                                continue
                            except Exception as restart_exc:
                                return f"Error: MCP server {server_name!r} reconnect failed: {restart_exc}"
                return f"Error: {msg or type(exc).__name__}"

        return f"Error: MCP server {server_name!r} is unavailable."

    async def ensure_started(
        self,
        timeout: float = 30.0,
        names: set[str] | None = None,
    ) -> dict[str, ToolSpec]:
        """Lazily start enabled MCP servers on first use; keep going on per-server failure."""
        async with self._lock:
            for server in self.enabled_servers:
                if names is not None and server.name not in names:
                    continue
                if server.name in self._sessions:
                    continue
                try:
                    await self.start_server(server, timeout=timeout)
                except Exception as exc:
                    self.server_errors[server.name] = str(exc)
            self._started = True
            return dict(self._tools)

    def get_tools(self) -> dict[str, ToolSpec]:
        """Return currently registered MCP tools."""
        return dict(self._tools)

    async def close(self) -> None:
        """Shut down all running MCP server subprocesses cleanly."""
        for name, stack in list(self._stacks.items()):
            try:
                await stack.aclose()
            except Exception:
                pass
            self._stacks.pop(name, None)
            self._sessions.pop(name, None)
        self._started = False
