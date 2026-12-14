"""Tests for streaming assembly, split tool calls, missing id, invalid JSON, and 429 retry."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

try:
    import httpx2 as httpx
except ModuleNotFoundError:  # pragma: no cover
    import httpx  # type: ignore[no-redef]
from pathlib import Path
from openai import APIStatusError, RateLimitError
import pytest

from nemo.config import ALT_MODEL, NemoConfig, load_config
from nemo.llm import (
    NemotronClient,
    StreamCallbacks,
    consume_stream,
    parse_tool_arguments,
)
from nemo.ratelimit import SharedRateLimiter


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


def _tc_delta(
    index: int | None,
    tc_id: str | None = None,
    name: str | None = None,
    arguments: str | None = None,
) -> Any:
    fn = (
        SimpleNamespace(name=name, arguments=arguments)
        if (name is not None or arguments is not None)
        else None
    )
    return SimpleNamespace(index=index, id=tc_id, function=fn)


async def _async_iter(items: list[Any]):
    for item in items:
        yield item


def test_stream_assembly_split_tool_calls_and_missing_id() -> None:
    async def _run() -> None:
        chunks = [
            _chunk(reasoning="Think "),
            _chunk(reasoning="more."),
            _chunk(content="Checking "),
            _chunk(
                tool_calls=[
                    _tc_delta(0, tc_id="call_abc", name="read_file", arguments='{"pa'),
                    _tc_delta(1, tc_id=None, name="list_dir", arguments='{"path":'),
                ]
            ),
            _chunk(
                tool_calls=[
                    # Repeated name should NOT duplicate ("read_fileread_file"); keep from first piece.
                    _tc_delta(0, tc_id=None, name="read_file", arguments='th": "a.txt"}'),
                    _tc_delta(1, tc_id=None, name=None, arguments=' "."}'),
                ]
            ),
        ]

        seen_reasoning: list[str] = []
        seen_content: list[str] = []
        cb = StreamCallbacks(
            on_reasoning=seen_reasoning.append,
            on_content=seen_content.append,
        )
        res = await consume_stream(_async_iter(chunks), callbacks=cb)

        assert res.reasoning == "Think more."
        assert res.content == "Checking "
        assert seen_reasoning == ["Think ", "more."]
        assert seen_content == ["Checking "]

        assert len(res.tool_calls) == 2
        assert res.tool_calls[0].id == "call_abc"
        assert res.tool_calls[0].name == "read_file"
        assert res.tool_calls[0].arguments == '{"path": "a.txt"}'

        # Missing id falls back to deterministic synthetic id
        assert res.tool_calls[1].id == "call_1"
        assert res.tool_calls[1].name == "list_dir"
        assert res.tool_calls[1].arguments == '{"path": "."}'

    asyncio.run(_run())


def test_parse_tool_arguments_handles_invalid_and_non_object_json() -> None:
    ok_args, err = parse_tool_arguments('{"path": "hello.txt"}')
    assert ok_args == {"path": "hello.txt"}
    assert err is None

    empty_args, err2 = parse_tool_arguments("")
    assert empty_args == {}
    assert err2 is None

    bad_args, bad_err = parse_tool_arguments('{"path": "unterminated')
    assert bad_args is None
    assert bad_err is not None and "not valid JSON" in bad_err

    arr_args, arr_err = parse_tool_arguments("[1, 2, 3]")
    assert arr_args is None
    assert arr_err is not None and "JSON object" in arr_err


def test_client_retries_on_429_with_countdown() -> None:
    async def _run() -> None:
        now = 0.0

        def clock() -> float:
            return now

        async def sleeper(sec: float) -> None:
            nonlocal now
            now += sec

        limiter = SharedRateLimiter(
            max_rpm=40, min_gap=0.0, clock=clock, sleeper=sleeper
        )

        attempts = 0

        class FakeCompletions:
            async def create(self, **kwargs: Any):
                nonlocal attempts
                attempts += 1
                if attempts == 1:
                    req = httpx.Request("POST", "https://example.com/v1/chat/completions")
                    resp = httpx.Response(429, request=req)
                    raise RateLimitError("Too many requests", response=resp, body=None)
                return _async_iter([_chunk(content="Recovered")])

        fake_openai = SimpleNamespace(
            chat=SimpleNamespace(completions=FakeCompletions())
        )
        cfg = NemoConfig()
        client = NemotronClient(
            cfg, api_key="test-key", rate_limiter=limiter, client=fake_openai  # type: ignore[arg-type]
        )

        ticks: list[tuple[int, int]] = []
        cb = StreamCallbacks(on_rate_limit=lambda s, a: ticks.append((s, a)))
        res = await client.chat_stream(
            messages=[{"role": "user", "content": "hi"}],
            callbacks=cb,
        )

        assert res.content == "Recovered"
        assert attempts == 2
        assert ticks == [(5, 1), (4, 1), (3, 1), (2, 1), (1, 1)]

    asyncio.run(_run())


def test_api_status_error_surfaces_detail_and_retired_model_migrates(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(
        'model = "nvidia/nemotron-3-super-120b-a12b"\n'
        'alt_model = "nvidia/nemotron-3-super-120b-a12b"\n',
        encoding="utf-8",
    )
    loaded = load_config(cfg_path)
    assert loaded.model == ALT_MODEL
    assert loaded.alt_model == ALT_MODEL

    async def _run() -> None:
        class FailingCompletions:
            async def create(self, **kwargs: Any):
                req = httpx.Request("POST", "https://example.com/v1/chat/completions")
                resp = httpx.Response(410, request=req)
                raise APIStatusError(
                    "Error code: 410",
                    response=resp,
                    body={"status": 410, "detail": "Model reached end of life."},
                )

        fake_openai = SimpleNamespace(
            chat=SimpleNamespace(completions=FailingCompletions())
        )
        client = NemotronClient(
            loaded,
            api_key="test-key",
            rate_limiter=SharedRateLimiter(max_rpm=40, min_gap=0.0),
            client=fake_openai,  # type: ignore[arg-type]
        )
        with pytest.raises(RuntimeError, match="HTTP 410.*Model reached end of life"):
            await client.chat_stream(messages=[{"role": "user", "content": "hi"}])

    asyncio.run(_run())
