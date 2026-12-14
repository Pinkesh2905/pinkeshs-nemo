"""SQLite session persistence and plain-text memory.md management."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any
import uuid

from nemo.config import get_data_dir


def get_db_path() -> Path:
    """Return the path to Nemo's SQLite session database."""
    return get_data_dir() / "nemo.db"


def get_memory_md_path() -> Path:
    """Return the path to the editable persistent memory.md file."""
    return get_data_dir() / "memory.md"


def load_memory_text(path: Path | None = None, max_chars: int = 6000) -> str:
    """Read persistent user memory from memory.md if present."""
    mem_path = path or get_memory_md_path()
    try:
        if not mem_path.is_file():
            return ""
        text = mem_path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""
    if len(text) > max_chars:
        return text[:max_chars] + "\n...[memory truncated]"
    return text


def append_memory_line(text: str, path: Path | None = None) -> Path:
    """Append a plain-text note line to memory.md."""
    cleaned = text.strip()
    if not cleaned:
        raise ValueError("Memory note cannot be empty.")
    mem_path = path or get_memory_md_path()
    mem_path.parent.mkdir(parents=True, exist_ok=True)
    if not mem_path.exists():
        mem_path.write_text("# Nemo Memory\n\n", encoding="utf-8")
    line = cleaned if cleaned.startswith("- ") else f"- {cleaned}"
    with mem_path.open("a", encoding="utf-8") as f:
        f.write(line + "\n")
    return mem_path


def new_session_id() -> str:
    """Generate a short, readable, unique session ID."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    suffix = uuid.uuid4().hex[:6]
    return f"{stamp}-{suffix}"


@dataclass
class SessionSummary:
    """Metadata summary of a saved conversation session."""

    id: str
    title: str
    mode: str
    model: str
    allowed_roots: list[str]
    created_at: str
    updated_at: str
    message_count: int = 0


class SessionStore:
    """SQLite-backed store for conversation history and metadata."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path or get_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    model TEXT NOT NULL,
                    allowed_roots TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS messages (
                    session_id TEXT NOT NULL,
                    seq INTEGER NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    tool_calls_json TEXT,
                    tool_call_id TEXT,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (session_id, seq),
                    FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_sessions_updated ON sessions(updated_at DESC);
                """
            )

    def create_session(
        self,
        title: str = "",
        mode: str = "readonly",
        model: str = "",
        allowed_roots: list[str] | None = None,
        session_id: str | None = None,
    ) -> str:
        """Create a new session record and return its ID."""
        sid = session_id or new_session_id()
        now = datetime.now(timezone.utc).isoformat()
        roots_json = json.dumps(allowed_roots or [])
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO sessions (id, title, mode, model, allowed_roots, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (sid, title, mode, model, roots_json, now, now),
            )
        return sid

    def save_messages(
        self,
        session_id: str,
        messages: list[dict[str, Any]],
        title: str | None = None,
        mode: str | None = None,
        model: str | None = None,
        allowed_roots: list[str] | None = None,
    ) -> None:
        """Persist non-system conversation messages for a session."""
        non_system = [m for m in messages if m.get("role") != "system"]
        now = datetime.now(timezone.utc).isoformat()

        derived_title = title
        if not derived_title:
            for m in non_system:
                if m.get("role") == "user" and str(m.get("content", "")).strip():
                    raw = " ".join(str(m["content"]).split())
                    derived_title = raw[:60] + ("..." if len(raw) > 60 else "")
                    break

        with self._connect() as conn:
            row = conn.execute(
                "SELECT title, mode, model, allowed_roots FROM sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
            if row is None:
                conn.execute(
                    """
                    INSERT INTO sessions (id, title, mode, model, allowed_roots, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        session_id,
                        derived_title or "(untitled)",
                        mode or "readonly",
                        model or "",
                        json.dumps(allowed_roots or []),
                        now,
                        now,
                    ),
                )
            else:
                final_title = derived_title or row["title"] or "(untitled)"
                final_mode = mode or row["mode"]
                final_model = model or row["model"]
                final_roots = (
                    json.dumps(allowed_roots)
                    if allowed_roots is not None
                    else row["allowed_roots"]
                )
                conn.execute(
                    """
                    UPDATE sessions
                    SET title = ?, mode = ?, model = ?, allowed_roots = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (final_title, final_mode, final_model, final_roots, now, session_id),
                )

            conn.execute("DELETE FROM messages WHERE session_id = ?", (session_id,))
            for seq, msg in enumerate(non_system):
                tc = msg.get("tool_calls")
                tc_json = json.dumps(tc, ensure_ascii=False) if tc else None
                conn.execute(
                    """
                    INSERT INTO messages (session_id, seq, role, content, tool_calls_json, tool_call_id, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        session_id,
                        seq,
                        str(msg.get("role", "")),
                        str(msg.get("content") or ""),
                        tc_json,
                        msg.get("tool_call_id"),
                        now,
                    ),
                )

    def _row_to_summary(self, row: sqlite3.Row) -> SessionSummary:
        try:
            roots = json.loads(row["allowed_roots"] or "[]")
        except json.JSONDecodeError:
            roots = []
        return SessionSummary(
            id=row["id"],
            title=row["title"],
            mode=row["mode"],
            model=row["model"],
            allowed_roots=roots,
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            message_count=int(row["message_count"]),
        )

    def resolve_session_id(self, session_id_or_prefix: str) -> str | None:
        """Resolve an exact session ID or unique ID prefix."""
        needle = session_id_or_prefix.strip()
        if not needle:
            return None
        with self._connect() as conn:
            exact = conn.execute(
                "SELECT id FROM sessions WHERE id = ?", (needle,)
            ).fetchone()
            if exact:
                return str(exact["id"])
            matches = conn.execute(
                "SELECT id FROM sessions WHERE id LIKE ?", (f"{needle}%",)
            ).fetchall()
            if len(matches) == 1:
                return str(matches[0]["id"])
            if len(matches) > 1:
                raise ValueError(
                    f"Ambiguous session prefix {needle!r}; matches {len(matches)} sessions."
                )
            return None

    def load_session(
        self, session_id_or_prefix: str
    ) -> tuple[SessionSummary, list[dict[str, Any]]] | None:
        """Load a session's metadata and message list."""
        resolved = self.resolve_session_id(session_id_or_prefix)
        if resolved is None:
            return None

        with self._connect() as conn:
            srow = conn.execute(
                """
                SELECT s.*, COUNT(m.seq) AS message_count
                FROM sessions s
                LEFT JOIN messages m ON m.session_id = s.id
                WHERE s.id = ?
                GROUP BY s.id
                """,
                (resolved,),
            ).fetchone()
            if srow is None:
                return None

            mrows = conn.execute(
                """
                SELECT role, content, tool_calls_json, tool_call_id
                FROM messages
                WHERE session_id = ?
                ORDER BY seq ASC
                """,
                (resolved,),
            ).fetchall()

        messages: list[dict[str, Any]] = []
        for mr in mrows:
            msg: dict[str, Any] = {"role": mr["role"], "content": mr["content"]}
            if mr["tool_calls_json"]:
                msg["tool_calls"] = json.loads(mr["tool_calls_json"])
            if mr["tool_call_id"]:
                msg["tool_call_id"] = mr["tool_call_id"]
            messages.append(msg)
        return self._row_to_summary(srow), messages

    def list_sessions(self, limit: int = 30) -> list[SessionSummary]:
        """List recent sessions ordered by last update descending."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT s.*, COUNT(m.seq) AS message_count
                FROM sessions s
                LEFT JOIN messages m ON m.session_id = s.id
                GROUP BY s.id
                ORDER BY s.updated_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [self._row_to_summary(r) for r in rows]

    def search_sessions(self, query: str, limit: int = 20) -> list[SessionSummary]:
        """Search sessions by title or message content."""
        pattern = f"%{query.strip()}%"
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT s.*, COUNT(m.seq) AS message_count
                FROM sessions s
                LEFT JOIN messages m ON m.session_id = s.id
                WHERE s.title LIKE ?
                   OR EXISTS (
                       SELECT 1 FROM messages m2
                       WHERE m2.session_id = s.id AND m2.content LIKE ?
                   )
                GROUP BY s.id
                ORDER BY s.updated_at DESC
                LIMIT ?
                """,
                (pattern, pattern, limit),
            ).fetchall()
        return [self._row_to_summary(r) for r in rows]

    def delete_session(self, session_id_or_prefix: str) -> bool:
        """Delete one session and its messages."""
        resolved = self.resolve_session_id(session_id_or_prefix)
        if resolved is None:
            return False
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM sessions WHERE id = ?", (resolved,))
            return cur.rowcount > 0

    def purge_sessions(self) -> int:
        """Delete all saved sessions and messages and reclaim disk space."""
        with self._connect() as conn:
            count_row = conn.execute("SELECT COUNT(*) AS c FROM sessions").fetchone()
            count = int(count_row["c"]) if count_row else 0
            conn.execute("DELETE FROM messages")
            conn.execute("DELETE FROM sessions")
        with self._connect() as conn:
            conn.isolation_level = None
            conn.execute("VACUUM")
        return count
