"""Async NVIDIA Nemotron client with streaming and tool-call assembly."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterable, Awaitable, Callable
from dataclasses import dataclass, field
import json
from typing import Any

from openai import APIStatusError, AsyncOpenAI, RateLimitError

from nemo.config import NemoConfig
from nemo.ratelimit import SharedRateLimiter, get_shared_limiter


@dataclass
class AssembledToolCall:
    """Completed tool call assembled from streamed deltas."""

    id: str
    name: str
    arguments: str


@dataclass
class LLMResponse:
    """Result of one streamed chat completion call."""

    content: str
    reasoning: str
    tool_calls: list[AssembledToolCall] = field(default_factory=list)


@dataclass
class StreamCallbacks:
    """Optional callbacks invoked as tokens and status events stream in."""

    on_reasoning: Callable[[str], Awaitable[None] | None] | None = None
    on_content: Callable[[str], Awaitable[None] | None] | None = None
    on_rate_limit: Callable[[int, int], Awaitable[None] | None] | None = None


async def _emit(cb: Callable[..., Any] | None, *args: Any) -> None:
    if cb is None:
        return
    res = cb(*args)
    if asyncio.iscoroutine(res):
        await res


async def consume_stream(
    stream: AsyncIterable[Any], callbacks: StreamCallbacks | None = None
) -> LLMResponse:
    """Assemble content, reasoning_content, and split tool calls from an async stream."""
    content_parts: list[str] = []
    reasoning_parts: list[str] = []
    calls: dict[int, dict[str, str]] = {}

    async for chunk in stream:
        choices = getattr(chunk, "choices", None)
        if not choices:
            continue
        delta = choices[0].delta

        reasoning = getattr(delta, "reasoning_content", None)
        if reasoning:
            reasoning_parts.append(reasoning)
            if callbacks:
                await _emit(callbacks.on_reasoning, reasoning)

        delta_content = getattr(delta, "content", None)
        if delta_content:
            content_parts.append(delta_content)
            if callbacks:
                await _emit(callbacks.on_content, delta_content)

        for tc in getattr(delta, "tool_calls", None) or []:
            raw_idx = getattr(tc, "index", None)
            idx = 0 if raw_idx is None else int(raw_idx)
            entry = calls.setdefault(idx, {"id": "", "name": "", "arguments": ""})

            tc_id = getattr(tc, "id", None)
            if tc_id and not entry["id"]:
                entry["id"] = str(tc_id)

            fn = getattr(tc, "function", None)
            if fn is not None:
                fn_name = getattr(fn, "name", None)
                if fn_name and not entry["name"]:
                    entry["name"] = str(fn_name)
                fn_args = getattr(fn, "arguments", None)
                if fn_args:
                    entry["arguments"] += str(fn_args)

    assembled: list[AssembledToolCall] = []
    for idx in sorted(calls):
        entry = calls[idx]
        call_id = entry["id"] or f"call_{idx}"
        assembled.append(
            AssembledToolCall(
                id=call_id,
                name=entry["name"],
                arguments=entry["arguments"],
            )
        )

    return LLMResponse(
        content="".join(content_parts),
        reasoning="".join(reasoning_parts),
        tool_calls=assembled,
    )


def parse_tool_arguments(raw_arguments: str) -> tuple[dict[str, Any] | None, str | None]:
    """Parse tool-call JSON arguments safely without crashing on malformed output."""
    text = (raw_arguments or "").strip()
    if not text:
        return {}, None
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        return None, f"Error: tool arguments were not valid JSON ({exc.msg})."
    if not isinstance(parsed, dict):
        return None, "Error: tool arguments must decode to a JSON object."
    return parsed, None


def _extract_retry_after(exc: RateLimitError) -> float | None:
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    if not headers:
        return None
    raw = headers.get("retry-after") or headers.get("Retry-After")
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError:
        return None


class NemotronClient:
    """Async streaming client for NVIDIA Nemotron with shared rate limiting."""

    def __init__(
        self,
        config: NemoConfig,
        api_key: str,
        rate_limiter: SharedRateLimiter | None = None,
        client: AsyncOpenAI | None = None,
    ) -> None:
        self.config = config
        self.rate_limiter = rate_limiter or get_shared_limiter(
            max_rpm=config.rpm_limit, min_gap=config.min_request_gap
        )
        self._client = client or AsyncOpenAI(
            base_url=config.base_url, api_key=api_key
        )

    async def chat_stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        model: str | None = None,
        enable_thinking: bool | None = None,
        reasoning_budget: int | None = None,
        callbacks: StreamCallbacks | None = None,
        max_retries: int = 4,
    ) -> LLMResponse:
        """Execute one streamed chat completion with throttling and 429 backoff."""
        use_model = model or self.config.model
        thinking = (
            self.config.enable_thinking
            if enable_thinking is None
            else enable_thinking
        )
        budget = (
            self.config.reasoning_budget
            if reasoning_budget is None
            else max(0, int(reasoning_budget))
        )
        if budget == 0:
            thinking = False
        extra_body: dict[str, Any] = {
            "chat_template_kwargs": {"enable_thinking": thinking},
            "reasoning_budget": budget if thinking else 0,
        }

        kwargs: dict[str, Any] = {
            "model": use_model,
            "messages": messages,
            "temperature": self.config.temperature,
            "top_p": self.config.top_p,
            "max_tokens": self.config.max_tokens,
            "extra_body": extra_body,
            "stream": True,
        }
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"

        for attempt in range(max_retries + 1):
            await self.rate_limiter.acquire()
            try:
                stream = await self._client.chat.completions.create(**kwargs)
                return await consume_stream(stream, callbacks=callbacks)
            except RateLimitError as exc:
                if attempt >= max_retries:
                    raise RuntimeError(
                        "NVIDIA API rate limit (HTTP 429) persisted after retries."
                    ) from exc
                retry_after = _extract_retry_after(exc)

                async def _tick(sec: int) -> None:
                    if callbacks and callbacks.on_rate_limit:
                        await _emit(callbacks.on_rate_limit, sec, attempt + 1)

                await self.rate_limiter.wait_for_429(
                    attempt=attempt, retry_after=retry_after, on_tick=_tick
                )
            except APIStatusError as exc:
                detail = ""
                body = getattr(exc, "body", None)
                if isinstance(body, dict):
                    detail = str(body.get("detail") or body.get("message") or "").strip()
                msg = detail or str(exc)
                raise RuntimeError(f"NVIDIA API error (HTTP {exc.status_code}) for '{use_model}': {msg}") from exc

        raise RuntimeError("Unreachable retry state")  # pragma: no cover

    async def ping(self, model: str | None = None) -> str:
        """Perform one minimal call to verify API key and model reachability."""
        use_model = model or self.config.model
        await self.rate_limiter.acquire()
        resp = await self._client.chat.completions.create(
            model=use_model,
            messages=[{"role": "user", "content": "Reply with OK."}],
            temperature=0.0,
            max_tokens=8,
            extra_body={
                "chat_template_kwargs": {"enable_thinking": False},
                "reasoning_budget": 0,
            },
            stream=False,
        )
        choices = getattr(resp, "choices", None) or []
        if not choices:
            return "(empty response)"
        msg = choices[0].message
        return (getattr(msg, "content", None) or "").strip() or "(ok)"
