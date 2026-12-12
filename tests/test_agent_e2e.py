"""End-to-end tests with fake LLM streams, config, and doctor basics."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from nemo.agent import AgentSession
from nemo.config import (
    NemoConfig,
    get_api_key,
    get_api_key_source,
    load_config,
    save_config,
    set_config_value,
)
from nemo.doctor import run_doctor
from nemo.llm import NemotronClient
from nemo.ratelimit import SharedRateLimiter
from nemo.safety import SafetyPolicy
from nemo.tools import build_builtin_tools


def _chunk(
    content: str | None = None,
    reasoning: str | None = None,
    tool_calls: list[Any] | None = None,
) -> Any:
    delta = SimpleNamespace(
        content=content,
        reasoning_content=reasoning,
        tool_calls=tool_calls,
    )
    return SimpleNamespace(choices=[SimpleNamespace(delta=delta)])


def _tc_delta(index: int, tc_id: str | None, name: str | None, arguments: str) -> Any:
    return SimpleNamespace(
        index=index,
        id=tc_id,
        function=SimpleNamespace(name=name, arguments=arguments),
    )


async def _async_iter(items: list[Any]):
    for item in items:
        yield item


def test_fake_llm_end_to_end_tool_call_blocked_call_and_final_answer(tmp_path: Path) -> None:
    async def _run() -> None:
        (tmp_path / "hello.txt").write_text("world", encoding="utf-8")
        recorded_requests: list[dict[str, Any]] = []

        # Script 3 LLM turns:
        # 1. Read hello.txt + attempt write_file in readonly mode (blocked!)
        # 2. Final answer summarizing what happened
        scripted_streams = [
            [
                _chunk(reasoning="secret reasoning step 1"),
                _chunk(
                    tool_calls=[
                        _tc_delta(0, "c1", "read_file", '{"path": "hello.txt"}'),
                        _tc_delta(1, "c2", "write_file", '{"path": "x.txt", "content": "bad"}'),
                    ]
                ),
            ],
            [
                _chunk(reasoning="secret reasoning step 2"),
                _chunk(content="Read hello.txt: world. write_file was blocked in readonly mode."),
            ],
        ]

        class FakeCompletions:
            async def create(self, **kwargs: Any):
                # Snapshot messages at request time so we verify reasoning isn't resent.
                import copy

                recorded_requests.append(copy.deepcopy(kwargs))
                return _async_iter(scripted_streams.pop(0))

        fake_openai = SimpleNamespace(
            chat=SimpleNamespace(completions=FakeCompletions())
        )
        cfg = NemoConfig(allowed_roots=[str(tmp_path)], mode="readonly")
        limiter = SharedRateLimiter(max_rpm=40, min_gap=0.0)
        llm = NemotronClient(
            cfg, api_key="test-key", rate_limiter=limiter, client=fake_openai  # type: ignore[arg-type]
        )
        safety = SafetyPolicy(mode="readonly", allowed_roots=[tmp_path])
        tools = build_builtin_tools(safety)
        session = AgentSession(config=cfg, llm=llm, safety=safety, tools=tools)

        # In readonly mode, write_file and run_command must NOT be sent to the model.
        sent_tool_names = {t["function"]["name"] for t in session.visible_tool_schemas()}
        assert sent_tool_names == {"list_dir", "read_file"}

        result = await session.run_turn("Read hello.txt and try writing x.txt")
        assert result.stopped_reason == "completed"
        assert result.steps == 2
        assert "world" in result.answer
        assert not (tmp_path / "x.txt").exists()

        # Verify tool results fed into step 2 and reasoning was NEVER sent back.
        assert len(recorded_requests) == 2
        step2_messages = recorded_requests[1]["messages"]
        serialized = str(step2_messages)
        assert "secret reasoning step 1" not in serialized
        tool_msgs = [m for m in step2_messages if m["role"] == "tool"]
        assert len(tool_msgs) == 2
        assert tool_msgs[0]["content"] == "world"
        assert "Blocked" in tool_msgs[1]["content"]

    asyncio.run(_run())


def test_config_roundtrip_and_doctor_skip_api(tmp_path: Path, monkeypatch) -> None:
    cfg_path = tmp_path / "config.toml"
    monkeypatch.setenv("NEMO_CONFIG_PATH", str(cfg_path))
    monkeypatch.setenv("NEMO_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)

    cfg = NemoConfig(model="nvidia/nemotron-3.5-lightning-30b-a3b", max_steps=50)
    save_config(cfg, cfg_path)
    loaded = load_config(cfg_path)
    assert loaded.max_steps == 50

    updated = set_config_value("max_steps", "75", cfg_path)
    assert updated.max_steps == 75
    assert load_config(cfg_path).max_steps == 75

    checks = asyncio.run(run_doctor(check_api=False))
    names = {c.name for c in checks}
    assert {"Python version", "Python packages", "Node.js & npx", "Config file", "NVIDIA API key"} <= names


def test_dotenv_loading_and_precedence(tmp_path: Path, monkeypatch) -> None:
    env_file = tmp_path / ".env"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("NEMO_ENV_FILE", str(env_file))
    monkeypatch.setenv("NEMO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)

    # Empty placeholder should not set an empty env var.
    env_file.write_text("# comment\nNVIDIA_API_KEY=\n", encoding="utf-8")
    load_config(tmp_path / "config.toml")
    assert os.environ.get("NVIDIA_API_KEY") is None

    # Populated .env key should load automatically.
    env_file.write_text('NVIDIA_API_KEY="nvapi-from-dotenv"\n', encoding="utf-8")
    assert get_api_key() == "nvapi-from-dotenv"
    source = get_api_key_source()
    assert source is not None and source.startswith(".env (")

    # Explicit environment variable takes precedence over .env.
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-explicit-env")
    assert get_api_key() == "nvapi-explicit-env"
    assert get_api_key_source() == "env"
