"""Append-only JSONL audit logging for tool decisions."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

from nemo.config import get_data_dir
from nemo.safety import redact_args


def get_audit_log_path() -> Path:
    """Return the path to the append-only JSONL audit log."""
    return get_data_dir() / "audit.jsonl"


class AuditLogger:
    """Append-only JSONL logger recording tool authorization decisions."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or get_audit_log_path()

    def log_decision(
        self,
        session_id: str,
        tool_name: str,
        args: dict[str, Any] | None,
        decision: str,
        reason: str = "",
    ) -> None:
        """Append one redacted audit record to audit.jsonl."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "time": datetime.now(timezone.utc).isoformat(),
            "session": session_id,
            "tool": tool_name,
            "args": redact_args(args or {}, max_str_len=120),
            "decision": decision,
            "reason": reason[:200] if reason else "",
        }
        line = json.dumps(record, ensure_ascii=False)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")

    def read_recent(self, limit: int = 50) -> list[dict[str, Any]]:
        """Read up to the last `limit` parsed audit records."""
        if not self.path.exists():
            return []
        lines = self.path.read_text(encoding="utf-8", errors="replace").splitlines()
        out: list[dict[str, Any]] = []
        for raw in lines[-limit:]:
            raw = raw.strip()
            if not raw:
                continue
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    out.append(parsed)
            except json.JSONDecodeError:
                continue
        return out
