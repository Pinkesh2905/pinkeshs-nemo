"""Tests for SQLite sessions, memory.md, and JSONL audit log."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from nemo.agent import AgentSession
from nemo.audit import AuditLogger
from nemo.config import NemoConfig
from nemo.llm import NemotronClient
from nemo.memory import (
    SessionStore,
    append_memory_line,
    load_memory_text,
)
from nemo.ratelimit import SharedRateLimiter
from nemo.safety import ApprovalRequest, SafetyPolicy
from nemo.tools import build_builtin_tools


def _chunk(content: str | None = None, tool_calls: list[Any] | None = None) -> Any:
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                delta=SimpleNamespace(
                    content=content, reasoning_content=None, tool_calls=tool_calls
                )
            )
        ]
    )


def _tc(index: int, tc_id: str, name: str, arguments: str) -> Any:
    return SimpleNamespace(
        index=index,
        id=tc_id,
        function=SimpleNamespace(name=name, arguments=arguments),
    )


async def _aiter(items: list[Any]):
    for item in items:
        yield item


def test_session_store_crud_search_prefix_and_purge(tmp_path: Path) -> None:
    db_path = tmp_path / "nemo.db"
    store = SessionStore(db_path)

    sid1 = store.create_session(mode="readonly", model="model-a", session_id="20261212-111111-aaaaaa")
    sid2 = store.create_session(mode="edit", model="model-b", session_id="20261212-222222-bbbbbb")

    store.save_messages(
        sid1,
        [
            {"role": "system", "content": "ignored"},
            {"role": "user", "content": "Check Vezapp logs for PJG"},
            {"role": "assistant", "content": "Found 2 REST API errors."},
        ],
    )
    store.save_messages(
        sid2,
        [
            {"role": "user", "content": "List files in agent-test"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_0",
                        "type": "function",
                        "function": {"name": "list_dir", "arguments": '{"path": "."}'},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "call_0", "content": "hello.txt"},
            {"role": "assistant", "content": "Files: hello.txt"},
        ],
    )

    listed = store.list_sessions()
    assert len(listed) == 2
    assert {s.id for s in listed} == {sid1, sid2}

    # Search by message content
    hits = store.search_sessions("REST API")
    assert [h.id for h in hits] == [sid1]

    # Resume by unique prefix
    loaded = store.load_session("20261212-222222")
    assert loaded is not None
    summary, msgs = loaded
    assert summary.id == sid2
    assert summary.message_count == 4
    assert msgs[1]["tool_calls"][0]["function"]["name"] == "list_dir"

    assert store.delete_session(sid1) is True
    assert store.load_session(sid1) is None

    purged = store.purge_sessions()
    assert purged == 1
    assert store.list_sessions() == []


def test_memory_md_and_audit_log_integration(tmp_path: Path) -> None:
    async def _run() -> None:
        work_dir = tmp_path / "work"
        work_dir.mkdir()
        (work_dir / "note.txt").write_text("hello", encoding="utf-8")

        mem_path = tmp_path / "memory.md"
        db_path = tmp_path / "nemo.db"
        audit_path = tmp_path / "audit.jsonl"

        append_memory_line("User works in IST timezone.", mem_path)
        assert "IST timezone" in load_memory_text(mem_path)

        store = SessionStore(db_path)
        audit = AuditLogger(audit_path)

        streams = [
            [
                _chunk(
                    tool_calls=[
                        _tc(0, "c1", "read_file", '{"path": "note.txt"}'),
                        _tc(1, "c2", "write_file", '{"path": "out.txt", "content": "secret_body"}'),
                    ]
                )
            ],
            [_chunk(content="Read hello; write was denied.")],
            [_chunk(content="Resumed turn completed.")],
        ]

        class FakeCompletions:
            async def create(self, **kwargs: Any):
                return _aiter(streams.pop(0))

        cfg = NemoConfig(allowed_roots=[str(work_dir)], mode="edit")
        llm = NemotronClient(
            cfg,
            api_key="test",
            rate_limiter=SharedRateLimiter(min_gap=0.0),
            client=SimpleNamespace(chat=SimpleNamespace(completions=FakeCompletions())),  # type: ignore[arg-type]
        )

        async def deny_writes(req: ApprovalRequest) -> bool:
            return False

        safety = SafetyPolicy(
            mode="edit", allowed_roots=[work_dir], approve_fn=deny_writes
        )
        tools = build_builtin_tools(safety)
        session = AgentSession(
            config=cfg,
            llm=llm,
            safety=safety,
            tools=tools,
            session_store=store,
            audit_logger=audit,
            memory_path=mem_path,
        )
        session.remember("Clappia workplace is apsl.clappia.com.")
        assert "apsl.clappia.com" in session.messages[0]["content"]

        res = await session.run_turn("Read note.txt and write out.txt")
        assert res.stopped_reason == "completed"

        # Audit log captured both decisions with no secrets
        audit.log_decision(
            session.session_id,
            "fake_auth",
            {"api_key": "nvapi-12345", "path": "a"},
            "blocked",
            "test redaction",
        )
        records = audit.read_recent()
        assert len(records) == 3
        assert records[0]["tool"] == "read_file"
        assert records[0]["decision"] == "allowed"
        assert records[1]["tool"] == "write_file"
        assert records[1]["decision"] == "denied"
        assert records[2]["args"]["api_key"] == "***REDACTED***"
        raw_audit = audit_path.read_text(encoding="utf-8")
        assert "nvapi-12345" not in raw_audit
        assert all(json.loads(line) for line in raw_audit.splitlines())

        # Resume in a brand new AgentSession from SQLite
        resumed_session = AgentSession(
            config=cfg,
            llm=llm,
            safety=safety,
            tools=tools,
            session_id=session.session_id,
            session_store=store,
            audit_logger=audit,
            memory_path=mem_path,
        )
        assert len(resumed_session.messages) == len(session.messages)
        res2 = await resumed_session.run_turn("Continue")
        assert res2.answer == "Resumed turn completed."

        loaded = store.load_session(session.session_id)
        assert loaded is not None
        assert loaded[0].message_count > 4

    asyncio.run(_run())
