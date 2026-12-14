"""Code-enforced safety policy: modes, path confinement, URL allowlist, and approvals."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
import json
from pathlib import Path
import re
from typing import Any, Literal
from urllib.parse import urlparse

Mode = Literal["readonly", "edit"]
ApprovalPolicy = Literal["strict", "critical"]

READ_BROWSER_TOOLS: frozenset[str] = frozenset(
    {
        "browser_navigate",
        "browser_navigate_back",
        "browser_snapshot",
        "browser_click",
        "browser_hover",
        "browser_tabs",
        "browser_wait_for",
        "browser_find",
        "browser_take_screenshot",
        "browser_console_messages",
        "browser_network_requests",
        "browser_resize",
    }
)

# Routine browser UI editing tools (skipped from prompting when approval_policy == "critical").
_ROUTINE_EDIT_TOOLS: frozenset[str] = frozenset(
    {
        "browser_type",
        "browser_fill_form",
        "browser_select_option",
        "browser_press_key",
        "browser_check",
        "browser_uncheck",
        "browser_drag",
        "generate_chart",
        "generate_report",
    }
)

DANGER_CLICK_RE = re.compile(
    r"\b(rerun|re-run|stop|delete|remove|restore|roll ?back|save|publish|archive|"
    r"clone|copy workflow|export|download|submit|confirm|discard|undo|redo|trial|"
    r"generate|api key|add|start|turn off|turn on|disable|enable|bulk|upload)\b|^\s*\+\s*$",
    re.IGNORECASE,
)

# High-impact / irreversible clicks that always require user confirmation under critical policy.
CRITICAL_CLICK_RE = re.compile(
    r"\b(delete|remove|drop|destroy|purge|wipe|discard|publish|deploy|"
    r"rerun|re-run|archive|disable|turn off|revoke|reset|submit|confirm|"
    r"export|download|upload|bulk|pay|purchase|generate|api key|logout|sign out)\b",
    re.IGNORECASE,
)

SENSITIVE_FIELD_RE = re.compile(
    r"\b(password|passwd|passcode|secret|api[ _-]?key|access[ _-]?token|"
    r"auth[ _-]?token|bearer|otp|pin code|private[ _-]?key|client[ _-]?secret)\b",
    re.IGNORECASE,
)

_SECRET_VALUE_RE = re.compile(r"\bnvapi-[A-Za-z0-9_-]{10,}\b")
_SECRET_LINE_RE = re.compile(
    r"(?im)^(\s*(?:export\s+)?[A-Z0-9_]*(?:PASSWORD|PASS|SECRET|TOKEN|API_KEY|APIKEY|PRIVATE_KEY)\s*[=:]\s*)([^\r\n]+)$"
)
_ALLOWED_ENV_TEMPLATES = frozenset({".env.example", ".env.sample", ".env.template"})
_SENSITIVE_FILENAMES = frozenset(
    {
        "config.toml",
        "credentials.json",
        "secrets.json",
        "id_rsa",
        "id_ed25519",
        "id_ecdsa",
    }
)
_SENSITIVE_SUFFIXES = (".pem", ".key", ".p12", ".pfx")

_SQL_MUTATION_RE = re.compile(
    r"\b(insert|update|delete|drop|alter|truncate|create|replace|grant|revoke|"
    r"rename|load\s+data|into\s+outfile|into\s+dumpfile|set\s+global|call)\b",
    re.IGNORECASE,
)
_SQL_CREDENTIAL_TABLE_RE = re.compile(
    r"\bmysql\.(user|db|tables_priv|columns_priv|global_grants|role_edges|password_history)\b",
    re.IGNORECASE,
)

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


def is_url_allowed(url: str, allowed_hosts: list[str]) -> tuple[bool, str]:
    """Check whether URL uses http(s) and its hostname matches allowed_hosts."""
    parsed = urlparse(str(url or "").strip())
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()

    if scheme not in {"http", "https"} or not host:
        return False, (
            f"Blocked: {url or 'that URL'} is not an allowed http(s) URL. "
            f"Allowed hosts: {', '.join(allowed_hosts)}."
        )

    normalized = [h.strip().lower().lstrip(".") for h in allowed_hosts if h.strip()]
    if any(host == h or host.endswith("." + h) for h in normalized):
        return True, ""

    return False, (
        f"Blocked: {host} is not an allowed site. "
        f"Allowed: {', '.join(normalized)}."
    )


def is_dangerous_click(element_label: str) -> bool:
    """Return True if a browser_click element description looks mutating/risky."""
    return bool(DANGER_CLICK_RE.search(str(element_label or "")))


def is_critical_click(element_label: str) -> bool:
    """Return True only if a browser_click target is destructive, live-publishing, or high-risk."""
    return bool(CRITICAL_CLICK_RE.search(str(element_label or "")))


def check_sensitive_browser_input(tool_name: str, args: dict[str, Any]) -> str | None:
    """Block typing or filling passwords, API keys, or tokens into web forms."""
    base_name = tool_name.split("__", 1)[-1]
    if base_name not in {"browser_type", "browser_fill_form"}:
        return None

    candidates: list[str] = []
    for key in ("element", "name", "label", "ref", "text", "value"):
        if key in args and args[key] is not None:
            candidates.append(str(args[key]))

    fields = args.get("fields")
    if isinstance(fields, list):
        for item in fields:
            if isinstance(item, dict):
                for fk in ("name", "label", "element", "type", "value"):
                    if fk in item and item[fk] is not None:
                        candidates.append(str(item[fk]))

    joined_labels = " ".join(
        str(args.get(k, "")) for k in ("element", "name", "label")
    )
    if isinstance(fields, list):
        for item in fields:
            if isinstance(item, dict):
                joined_labels += " " + " ".join(
                    str(item.get(fk, "")) for fk in ("name", "label", "element", "type")
                )

    if SENSITIVE_FIELD_RE.search(joined_labels):
        return (
            "Blocked: Nemo never enters passwords, OTPs, API keys, or tokens into web pages. "
            "Ask the user to sign in or enter credentials themselves."
        )

    for val in candidates:
        if _SECRET_VALUE_RE.search(val):
            return "Blocked: refusing to type or reveal an API key into a web page."
    return None


def _strip_sql_strings(sql: str) -> str:
    """Replace single/double-quoted SQL literals with spaces for keyword scanning."""
    out: list[str] = []
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch in {"'", '"'}:
            quote = ch
            out.append(" ")
            i += 1
            while i < n:
                if sql[i] == "\\" and i + 1 < n:
                    i += 2
                    continue
                if sql[i] == quote:
                    if i + 1 < n and sql[i + 1] == quote:
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def check_mysql_query_safety(
    tool_name: str, args: dict[str, Any], mode: Mode
) -> str | None:
    """Enforce read-only SQL, single-statement discipline, and credential-table blocking."""
    base_name = tool_name.split("__", 1)[-1].lower()
    if base_name not in {"mysql_query", "query", "execute_sql"} and "mysql" not in tool_name.lower():
        return None

    sql = str(args.get("sql") or args.get("query") or "").strip()
    if not sql:
        return "Blocked: SQL query must not be empty."

    cleaned = _strip_sql_strings(sql).strip().rstrip(";").strip()
    if ";" in cleaned:
        return "Blocked: only one SQL statement per query is allowed."

    if _SQL_CREDENTIAL_TABLE_RE.search(cleaned):
        return "Blocked: querying MySQL user/credential system tables is forbidden."

    if mode == "readonly" and _SQL_MUTATION_RE.search(cleaned):
        return "Blocked: mutating SQL statements are disabled in readonly mode."
    return None


def redact_secrets_in_text(text: str) -> str:
    """Mask NVIDIA API keys and common credential assignment values in tool output."""
    if not text:
        return text
    masked = _SECRET_VALUE_RE.sub("nvapi-***REDACTED***", text)
    masked = _SECRET_LINE_RE.sub(r"\1***REDACTED***", masked)
    return masked


def check_sensitive_file_access(path: Path) -> str | None:
    """Block reading or writing secret/credential files (.env, keys, Nemo config.toml)."""
    name = path.name.lower()
    if name not in _ALLOWED_ENV_TEMPLATES:
        if name == ".env" or name.startswith(".env."):
            return (
                f"Blocked: access to secret file '{path.name}' is forbidden for security."
            )
    if name in _SENSITIVE_FILENAMES or any(name.endswith(ext) for ext in _SENSITIVE_SUFFIXES):
        return f"Blocked: access to sensitive file '{path.name}' is forbidden for security."
    return None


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
    """Enforces mode-based tool visibility, path/URL bounds, click guards, and approvals."""

    def __init__(
        self,
        mode: Mode = "readonly",
        allowed_roots: list[Path] | None = None,
        allowed_hosts: list[str] | None = None,
        approve_fn: ApprovalCallback | None = None,
        session_allow_edits: bool = False,
        approval_policy: ApprovalPolicy = "strict",
    ) -> None:
        if mode not in ("readonly", "edit"):
            raise ValueError(f"Invalid mode {mode!r}; expected 'readonly' or 'edit'.")
        if approval_policy not in ("strict", "critical"):
            raise ValueError(
                f"Invalid approval_policy {approval_policy!r}; expected 'strict' or 'critical'."
            )
        self.mode: Mode = mode
        self.approval_policy: ApprovalPolicy = approval_policy
        self.allowed_roots: list[Path] = [
            r.expanduser().resolve() for r in (allowed_roots or [Path.cwd()])
        ]
        self.allowed_hosts: list[str] = [
            h.strip().lower()
            for h in (
                allowed_hosts
                if allowed_hosts is not None
                else ["clappia.com", "app.vezapp.com"]
            )
            if h.strip()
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

    async def _request_approval(
        self, tool_name: str, args: dict[str, Any], reason: str
    ) -> bool:
        if self.approve_fn is None:
            return False
        safe_args = redact_args(args)
        summary = f"{tool_name}({json.dumps(safe_args, ensure_ascii=False)})"
        req = ApprovalRequest(
            tool_name=tool_name,
            args=safe_args,
            reason=reason,
            summary=summary,
        )
        res = self.approve_fn(req)
        return await res if asyncio.iscoroutine(res) else bool(res)

    def requires_approval(
        self, tool_name: str, args: dict[str, Any], is_write_tool: bool
    ) -> bool:
        """Return True when this call would prompt the user under the active policy."""
        if self.session_allow_edits:
            return False
        base_name = tool_name.split("__", 1)[-1]
        if base_name == "browser_click":
            label = str(args.get("element", ""))
            if self.approval_policy == "critical":
                return is_critical_click(label)
            return is_dangerous_click(label)
        if not is_write_tool:
            return False
        if self.approval_policy == "critical" and base_name in _ROUTINE_EDIT_TOOLS:
            return False
        return True

    async def authorize(
        self,
        tool_name: str,
        args: dict[str, Any],
        is_write_tool: bool,
        reason: str = "",
    ) -> tuple[bool, str]:
        """Authorize a tool call with mode, URL allowlist, click guard, and approvals."""
        if not self.is_tool_visible(is_write_tool):
            return (
                False,
                f"Blocked: tool '{tool_name}' is disabled in readonly mode.",
            )

        base_name = tool_name.split("__", 1)[-1]

        if base_name == "browser_navigate":
            ok, url_msg = is_url_allowed(str(args.get("url", "")), self.allowed_hosts)
            if not ok:
                return False, url_msg

        if sensitive_msg := check_sensitive_browser_input(tool_name, args):
            return False, sensitive_msg

        if sql_msg := check_mysql_query_safety(tool_name, args, self.mode):
            return False, sql_msg

        if base_name == "browser_click":
            label = str(args.get("element", ""))
            flagged = (
                is_critical_click(label)
                if self.approval_policy == "critical"
                else is_dangerous_click(label)
            )
            if flagged and not self.session_allow_edits:
                approved = await self._request_approval(
                    tool_name,
                    args,
                    reason=f"Critical action {label!r} requires your confirmation.",
                )
                if not approved:
                    return (
                        False,
                        "User denied this click. Do not retry it; continue read-only.",
                    )
                return True, ""

        if not is_write_tool:
            return True, ""

        if self.session_allow_edits:
            return True, ""

        if self.approval_policy == "critical" and base_name in _ROUTINE_EDIT_TOOLS:
            return True, ""

        if self.approve_fn is None:
            return False, "Blocked: no approval handler is available."

        approved = await self._request_approval(
            tool_name,
            args,
            reason=reason or "Critical action modifies files, runs commands, or executes sensitive operations.",
        )
        if not approved:
            return False, f"User denied {tool_name}."
        return True, ""
