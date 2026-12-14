"""Phase 6 hardening tests: Clappia edit mode, secret-input blocking, and shipped skills."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from nemo.agent import AgentSession
from nemo.config import NemoConfig, get_repo_root
from nemo.llm import NemotronClient
from nemo.ratelimit import SharedRateLimiter
from nemo.safety import ApprovalRequest, SafetyPolicy
from nemo.skills import SkillRegistry, build_load_skill_tool
from nemo.tools.builtin import ToolSpec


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


def test_edit_mode_blocks_password_and_api_key_inputs(tmp_path: Path) -> None:
    async def _run() -> None:
        approvals_asked: list[str] = []

        async def always_yes(req: ApprovalRequest) -> bool:
            approvals_asked.append(req.tool_name)
            return True

        safety = SafetyPolicy(
            mode="edit",
            allowed_roots=[tmp_path],
            allowed_hosts=["clappia.com", "app.vezapp.com"],
            approve_fn=always_yes,
            session_allow_edits=True,
        )

        # Password field must be blocked in code without even asking approval
        ok, msg = await safety.authorize(
            "playwright__browser_type",
            {"element": "Password input", "text": "hunter2"},
            is_write_tool=True,
        )
        assert not ok
        assert "never enters passwords" in msg
        assert approvals_asked == []

        # Form fill containing an API Key field must be blocked
        ok2, msg2 = await safety.authorize(
            "playwright__browser_fill_form",
            {"fields": [{"name": "API Key", "value": "secret-123"}]},
            is_write_tool=True,
        )
        assert not ok2
        assert "never enters passwords" in msg2

        # Typing an nvapi-... key into any field must be blocked
        ok3, msg3 = await safety.authorize(
            "playwright__browser_type",
            {"element": "Header value", "text": "nvapi-abcdefghijklmno"},
            is_write_tool=True,
        )
        assert not ok3
        assert "API key" in msg3

        # URL allowlist remains enforced in edit mode
        ok4, msg4 = await safety.authorize(
            "playwright__browser_navigate",
            {"url": "https://evil.com/login"},
            is_write_tool=False,
        )
        assert not ok4
        assert "Blocked:" in msg4

        # Non-secret field in edit mode succeeds
        ok5, _ = await safety.authorize(
            "playwright__browser_type",
            {"element": "App Name input", "text": "Dispatch Tracker"},
            is_write_tool=True,
        )
        assert ok5

    asyncio.run(_run())


def test_clappia_edit_mode_workflow_building_with_approvals(tmp_path: Path) -> None:
    async def _run() -> None:
        executed: list[tuple[str, dict[str, Any]]] = []
        prompted: list[str] = []

        async def handler(name: str, args: dict[str, Any]) -> str:
            executed.append((name, args))
            return f"ok:{name}"

        tools = {
            "playwright__browser_click": ToolSpec(
                name="playwright__browser_click",
                description="Click element",
                parameters={"type": "object", "properties": {}},
                is_write=False,
                handler=lambda a: handler("click", a),
            ),
            "playwright__browser_type": ToolSpec(
                name="playwright__browser_type",
                description="Type text",
                parameters={"type": "object", "properties": {}},
                is_write=True,
                handler=lambda a: handler("type", a),
            ),
        }

        async def selective_approve(req: ApprovalRequest) -> bool:
            prompted.append(req.tool_name)
            # Approve '+' click and browser_type, deny 'Publish' click
            if req.tool_name == "playwright__browser_click" and "Publish" in str(req.args.get("element", "")):
                return False
            return True

        streams = [
            [
                _chunk(
                    tool_calls=[
                        _tc(0, "c1", "playwright__browser_click", '{"element": "Workflows tab"}'),
                        _tc(1, "c2", "playwright__browser_click", '{"element": "+"}'),
                        _tc(2, "c3", "playwright__browser_type", '{"element": "Step Name", "text": "Notify Admin"}'),
                        _tc(3, "c4", "playwright__browser_click", '{"element": "Publish App"}'),
                    ]
                )
            ],
            [_chunk(content="Added Notify Admin step; Publish App was denied by user.")],
        ]

        class FakeCompletions:
            async def create(self, **kwargs: Any):
                return _aiter(streams.pop(0))

        cfg = NemoConfig(allowed_roots=[str(tmp_path)], mode="edit")
        llm = NemotronClient(
            cfg,
            api_key="test",
            rate_limiter=SharedRateLimiter(min_gap=0.0),
            client=SimpleNamespace(chat=SimpleNamespace(completions=FakeCompletions())),  # type: ignore[arg-type]
        )
        safety = SafetyPolicy(
            mode="edit",
            allowed_roots=[tmp_path],
            approve_fn=selective_approve,
        )
        session = AgentSession(config=cfg, llm=llm, safety=safety, tools=tools)

        res = await session.run_turn("Add Notify Admin node and publish")
        assert res.stopped_reason == "completed"
        # 'Workflows tab' ran without prompt; '+', 'browser_type', and 'Publish App' prompted
        assert len(prompted) == 3
        assert executed == [
            ("click", {"element": "Workflows tab"}),
            ("click", {"element": "+"}),
            ("type", {"element": "Step Name", "text": "Notify Admin"}),
        ]

    asyncio.run(_run())


def test_all_shipped_skills_load_cleanly() -> None:
    reg = SkillRegistry([get_repo_root() / "skills"])
    skills = reg.list_skills()
    names = {s.name for s in skills}
    assert {
        "clappia-workflow-log-audit",
        "clappia-app-design-and-workflows",
        "workspace-file-check",
        "mcp-mysql-query",
    } <= names

    tool = build_load_skill_tool(reg)
    for name in (
        "clappia-workflow-log-audit",
        "clappia-app-design-and-workflows",
        "workspace-file-check",
        "mcp-mysql-query",
    ):
        body = asyncio.run(tool.handler({"name": name}))
        assert len(body) > 100
        assert not body.startswith("Error:")
