"""Built-in file and command tools confined to allowed root directories."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
import locale
import sys
from typing import Any

from nemo.safety import (
    PathSafetyError,
    SafetyPolicy,
    check_sensitive_file_access,
    redact_secrets_in_text,
)


@dataclass
class ToolSpec:
    """Definition and runtime handler for a tool exposed to the model."""

    name: str
    description: str
    parameters: dict[str, Any]
    is_write: bool
    handler: Callable[[dict[str, Any]], Awaitable[str]]
    preflight: Callable[[dict[str, Any]], str | None] | None = None

    def to_openai_schema(self) -> dict[str, Any]:
        """Convert to OpenAI function-calling tool schema."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description[:800],
                "parameters": self.parameters,
            },
        }


def _truncate(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    return f"{text[:max_chars]}\n...[truncated at {max_chars} chars]"


def build_builtin_tools(
    safety: SafetyPolicy,
    max_tool_chars: int = 15000,
    command_timeout: int = 60,
) -> dict[str, ToolSpec]:
    """Create the built-in filesystem and command tools bound to a SafetyPolicy."""

    def _preflight_path(args: dict[str, Any], default: str | None = None) -> str | None:
        raw = args.get("path")
        if raw is None or (default is not None and not str(raw).strip()):
            if default is None:
                return "Error: 'path' argument is required."
            raw = default
        try:
            resolved = safety.resolve_path(str(raw))
        except PathSafetyError as exc:
            return str(exc)
        if sensitive_err := check_sensitive_file_access(resolved):
            return sensitive_err
        return None

    def _preflight_command(args: dict[str, Any]) -> str | None:
        cmd = str(args.get("command", "")).strip()
        if not cmd:
            return "Error: 'command' argument must not be empty."
        cwd_raw = str(args.get("cwd", ".") or ".")
        try:
            resolved = safety.resolve_path(cwd_raw)
        except PathSafetyError as exc:
            return str(exc)
        if not resolved.is_dir():
            return f"Error: working directory does not exist or is not a folder: {resolved}"
        return None

    async def list_dir(args: dict[str, Any]) -> str:
        raw_path = str(args.get("path") or "").strip() or "."
        target = safety.resolve_path(raw_path)
        if not target.exists():
            return f"Error: path does not exist: {target}"
        if not target.is_dir():
            return f"Error: path is not a directory: {target}"
        entries = sorted(
            target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())
        )
        if not entries:
            return "(empty directory)"
        lines = [
            f"{'[dir] ' if entry.is_dir() else ''}{entry.name}" for entry in entries
        ]
        return _truncate("\n".join(lines), max_tool_chars)

    async def read_file(args: dict[str, Any]) -> str:
        raw_path = str(args.get("path", ""))
        target = safety.resolve_path(raw_path)
        if sensitive_err := check_sensitive_file_access(target):
            return sensitive_err
        if not target.exists():
            return f"Error: file does not exist: {target}"
        if not target.is_file():
            return f"Error: path is not a file: {target}"
        text = target.read_text(encoding="utf-8", errors="replace")

        start_line = args.get("start_line")
        end_line = args.get("end_line")
        if start_line is not None or end_line is not None:
            lines = text.splitlines()
            start = max(1, int(start_line or 1))
            end = min(len(lines), int(end_line or len(lines)))
            if start > end and lines:
                return f"Error: start_line ({start}) > end_line ({end})."
            numbered = [
                f"{idx}: {lines[idx - 1]}" for idx in range(start, end + 1)
            ]
            text = "\n".join(numbered)
        text = redact_secrets_in_text(text)
        return _truncate(text, max_tool_chars) if text else "(empty file)"

    async def write_file(args: dict[str, Any]) -> str:
        raw_path = str(args.get("path", ""))
        if "content" not in args or args["content"] is None:
            return "Error: 'content' argument is required."
        content = str(args["content"])
        target = safety.resolve_path(raw_path)
        if sensitive_err := check_sensitive_file_access(target):
            return sensitive_err
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return f"Wrote {len(content)} characters to {target}"

    async def run_command(args: dict[str, Any]) -> str:
        command = str(args.get("command", "")).strip()
        cwd_raw = str(args.get("cwd", ".") or ".")
        cwd = safety.resolve_path(cwd_raw)

        if sys.platform == "win32":
            proc = await asyncio.create_subprocess_exec(
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                command,
                cwd=str(cwd),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        else:
            proc = await asyncio.create_subprocess_shell(
                command,
                cwd=str(cwd),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )

        try:
            stdout_b, stderr_b = await asyncio.wait_for(
                proc.communicate(), timeout=command_timeout
            )
        except asyncio.TimeoutError:
            proc.kill()
            await proc.communicate()
            return f"Error: command timed out after {command_timeout}s."
        except asyncio.CancelledError:
            proc.kill()
            await proc.communicate()
            raise

        enc = locale.getpreferredencoding(False) or "utf-8"
        stdout = stdout_b.decode("utf-8", errors="ignore") if _looks_utf8(stdout_b) else stdout_b.decode(enc, errors="replace")
        stderr = stderr_b.decode("utf-8", errors="ignore") if _looks_utf8(stderr_b) else stderr_b.decode(enc, errors="replace")

        parts: list[str] = []
        if stdout.strip():
            parts.append(stdout.rstrip())
        if stderr.strip():
            parts.append(f"[stderr]\n{stderr.rstrip()}")
        combined = "\n".join(parts) or "(no output)"
        output = redact_secrets_in_text(f"Exit code: {proc.returncode}\n{combined}")
        return _truncate(output, max_tool_chars)

    specs = [
        ToolSpec(
            name="list_dir",
            description="List files and subdirectories inside an allowed folder.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Relative or absolute path inside allowed roots (default '.').",
                    }
                },
            },
            is_write=False,
            handler=list_dir,
            preflight=lambda args: _preflight_path(args, default="."),
        ),
        ToolSpec(
            name="read_file",
            description="Read a UTF-8 text file inside an allowed folder.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "File path to read."},
                    "start_line": {
                        "type": "integer",
                        "description": "Optional 1-based start line.",
                    },
                    "end_line": {
                        "type": "integer",
                        "description": "Optional 1-based inclusive end line.",
                    },
                },
                "required": ["path"],
            },
            is_write=False,
            handler=read_file,
            preflight=lambda args: _preflight_path(args, default=None),
        ),
        ToolSpec(
            name="write_file",
            description="Create or overwrite a UTF-8 text file inside an allowed folder (requires user approval).",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "File path to write."},
                    "content": {"type": "string", "description": "Full text content to write."},
                },
                "required": ["path", "content"],
            },
            is_write=True,
            handler=write_file,
            preflight=lambda args: _preflight_path(args, default=None),
        ),
        ToolSpec(
            name="run_command",
            description="Run a shell command inside an allowed folder (requires user approval).",
            parameters={
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "Command to execute."},
                    "cwd": {
                        "type": "string",
                        "description": "Optional working directory inside allowed roots.",
                    },
                },
                "required": ["command"],
            },
            is_write=True,
            handler=run_command,
            preflight=_preflight_command,
        ),
    ]
    result = {spec.name: spec for spec in specs}
    from nemo.tools.reports import build_report_tools

    result.update(build_report_tools(safety, max_tool_chars=max_tool_chars))
    return result


def _looks_utf8(data: bytes) -> bool:
    try:
        data.decode("utf-8")
        return True
    except UnicodeDecodeError:
        return False
