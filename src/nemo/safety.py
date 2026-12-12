"""Code-enforced safety policy: modes, path confinement, and approvals."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any, Literal

Mode = Literal["readonly", "edit"]

_SENSITIVE_KEY_PARTS = (
    "password",
    "passwd",
    "secret",
    "token",
    "api_key",
    "apikey",
    "authorization",
    "cookie",
    "credential",
)


class PathSafetyError(ValueError):
    """Raised when a path escapes the allowed root directories."""


@dataclass
class ApprovalRequest:
    """Details presented to the user when an action requires approval."""

    tool_name: str
    args: dict[str, Any]
    reason: str
    summary: str


ApprovalCallback = Callable[[ApprovalRequest], Awaitable[bool]]


def resolve_in_roots(raw_path: str, allowed_roots: list[Path]) -> Path:
    """Resolve raw_path and ensure it stays inside one of allowed_roots.

    Resolves '..' segments and symlinks/junctions so escapes are rejected.
    """
    if not raw_path or not str(raw_path).strip():
        raise PathSafetyError("Path must not be empty.")
    if not allowed_roots:
        raise PathSafetyError("No allowed root directories are configured.")

    resolved_roots = [r.expanduser().resolve() for r in allowed_roots]
    candidate = Path(raw_path).expanduser()
    if not candidate.is_absolute():
        candidate = resolved_roots[0] / candidate

    resolved = candidate.resolve()
    for root in resolved_roots:
        if resolved == root or root in resolved.parents:
            return resolved

    roots_display = ", ".join(str(r) for r in resolved_roots)
    raise PathSafetyError(
        f"Blocked: {raw_path!r} resolves to {resolved}, outside allowed roots ({roots_display})."
    )


def redact_args(args: dict[str, Any], max_str_len: int = 200) -> dict[str, Any]:
    """Return a copy of args safe to display or log (secrets redacted, long text clipped)."""
    redacted: dict[str, Any] = {}
    for k, v in args.items():
        lowered = k.lower()
        if any(part in lowered for part in _SENSITIVE_KEY_PARTS):
            redacted[k] = "***REDACTED***"
        elif isinstance(v, str) and len(v) > max_str_len:
            redacted[k] = f"{v[:max_str_len]}... ({len(v)} chars)"
        elif isinstance(v, dict):
            redacted[k] = redact_args(v, max_str_len=max_str_len)
        else:
            redacted[k] = v
    return redacted


class SafetyPolicy:
    """Enforces mode-based tool visibility, path bounds, and user approvals."""

    def __init__(
        self,
        mode: Mode = "readonly",
        allowed_roots: list[Path] | None = None,
        approve_fn: ApprovalCallback | None = None,
        session_allow_edits: bool = False,
    ) -> None:
        if mode not in ("readonly", "edit"):
            raise ValueError(f"Invalid mode {mode!r}; expected 'readonly' or 'edit'.")
        self.mode: Mode = mode
        self.allowed_roots: list[Path] = [
            r.expanduser().resolve() for r in (allowed_roots or [Path.cwd()])
        ]
        self.approve_fn = approve_fn
        self.session_allow_edits = session_allow_edits

    def is_tool_visible(self, is_write_tool: bool) -> bool:
        """Return True if a tool may be exposed and called under the current mode."""
        if self.mode == "readonly" and is_write_tool:
            return False
        return True

    def resolve_path(self, raw_path: str) -> Path:
        """Resolve a user/model-supplied path inside allowed_roots."""
        return resolve_in_roots(raw_path, self.allowed_roots)

    async def authorize(
        self,
        tool_name: str,
        args: dict[str, Any],
        is_write_tool: bool,
        reason: str = "",
    ) -> tuple[bool, str]:
        """Authorize a tool call. Never auto-approves writes unless session_allow_edits=True."""
        if not self.is_tool_visible(is_write_tool):
            return (
                False,
                f"Blocked: tool '{tool_name}' is disabled in readonly mode.",
            )

        if not is_write_tool:
            return True, ""

        if self.session_allow_edits:
            return True, ""

        if self.approve_fn is None:
            return False, "Blocked: no approval handler is available."

        safe_args = redact_args(args)
        summary = f"{tool_name}({json.dumps(safe_args, ensure_ascii=False)})"
        req = ApprovalRequest(
            tool_name=tool_name,
            args=safe_args,
            reason=reason or "Action modifies files or executes a command.",
            summary=summary,
        )
        res = self.approve_fn(req)
        approved = await res if asyncio.iscoroutine(res) else bool(res)
        if not approved:
            return False, f"User denied {tool_name}."
        return True, ""
