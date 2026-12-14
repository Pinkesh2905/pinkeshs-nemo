"""Tests for Web UI token auth, Origin checks, and WebSocket approval flow."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

from fastapi.testclient import TestClient
import pytest

from nemo.audit import AuditLogger
from nemo.config import NemoConfig
from nemo.llm import NemotronClient
from nemo.memory import SessionStore
from nemo.ratelimit import SharedRateLimiter
from nemo.web.server import create_app, ensure_web_token, is_allowed_origin


def _chunk(
    content: str | None = None,
    reasoning: str | None = None,
    tool_calls: list[Any] | None = None,
) -> Any:
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                delta=SimpleNamespace(
                    content=content,
                    reasoning_content=reasoning,
                    tool_calls=tool_calls,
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


def test_origin_validation_and_token_generation(tmp_path: Path) -> None:
    assert is_allowed_origin(None, expected_port=8765) is True
    assert is_allowed_origin("http://127.0.0.1:8765", expected_port=8765) is True
    assert is_allowed_origin("http://localhost:8765", expected_port=8765) is True
    assert is_allowed_origin("https://evil.com", expected_port=8765) is False
    assert is_allowed_origin("http://127.0.0.1:9999", expected_port=8765) is False
    assert is_allowed_origin("null", expected_port=8765) is False
    assert is_allowed_origin("file://", expected_port=8765) is False

    cfg_path = tmp_path / "config.toml"
    cfg, token = ensure_web_token(cfg_path)
    assert len(token) >= 20
    cfg2, token2 = ensure_web_token(cfg_path)
    assert token2 == token
    assert cfg2.web_token == token


def test_web_http_auth_and_rejected_ws_origin(tmp_path: Path) -> None:
    cfg = NemoConfig(allowed_roots=[str(tmp_path)], web_token="secret-tok-123", web_port=8765)
    app = create_app(
        config=cfg,
        session_store=SessionStore(tmp_path / "nemo.db"),
        audit_logger=AuditLogger(tmp_path / "audit.jsonl"),
        memory_path=tmp_path / "memory.md",
        rate_limiter=SharedRateLimiter(min_gap=0.0),
        llm_client=NemotronClient(cfg, api_key="k", client=SimpleNamespace()),  # type: ignore[arg-type]
        disable_mcp=True,
    )

    with TestClient(app) as client:
        assert client.get("/").status_code == 401
        assert client.get("/?token=wrong").status_code == 401
        assert client.get("/api/health").status_code == 401

        ok = client.get("/?token=secret-tok-123")
        assert ok.status_code == 200
        assert "Pinkesh's Nemo" in ok.text
        assert "jump-bottom-btn" in ok.text
        assert "ABT Stock &amp; Charts" in ok.text
        assert "Export PDF / Excel Report" in ok.text
        assert 'id="mode-select"' in ok.text
        assert 'id="thinking-select"' in ok.text
        assert 'id="model-dropdown"' in ok.text
        assert 'id="mode-menu"' in ok.text
        assert 'id="thinking-menu"' in ok.text
        assert 'id="xmas-toggle-btn"' in ok.text
        assert 'id="xmas-snow-canvas"' in ok.text
        assert "/static/app.js?v=" in ok.text
        assert "no-store" in ok.headers.get("cache-control", "")

        js = client.get("/static/app.js")
        assert js.status_code == 200
        assert "no-store" in js.headers.get("cache-control", "")

        # Cookie set by GET / grants access to API and logo static assets
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["rpm_limit"] == 40

        for asset in (
            "nemo-logo.svg",
            "nemo-icon.svg",
            "nemo-hero.svg",
            "nemo-icon-xmas.svg",
            "nemo-hero-xmas.svg",
        ):
            svg = client.get(f"/static/{asset}")
            assert svg.status_code == 200
            assert "image/svg+xml" in svg.headers["content-type"]

        ico = client.get("/static/nemo.ico")
        assert ico.status_code == 200
        assert "icon" in ico.headers["content-type"]

        # Bad token rejected on WebSocket
        with pytest.raises(Exception):
            with client.websocket_connect("/ws?token=wrong"):
                pass

        # Disallowed Origin rejected on WebSocket
        with pytest.raises(Exception):
            with client.websocket_connect(
                "/ws?token=secret-tok-123",
                headers={"Origin": "https://evil.com"},
            ):
                pass


def test_web_approval_flow_approve_and_deny(tmp_path: Path) -> None:
    streams = [
        # Turn 1 (approved write)
        [
            _chunk(reasoning="Planning write"),
            _chunk(
                tool_calls=[
                    _tc(
                        0,
                        "c1",
                        "write_file",
                        '{"path": "approved.txt", "content": "hello web"}',
                    )
                ]
            ),
        ],
        [_chunk(content="Wrote approved.txt")],
        # Turn 2 (denied write)
        [
            _chunk(
                tool_calls=[
                    _tc(
                        0,
                        "c2",
                        "write_file",
                        '{"path": "denied.txt", "content": "should not exist"}',
                    )
                ]
            )
        ],
        [_chunk(content="Skipped denied.txt")],
    ]

    class FakeCompletions:
        async def create(self, **kwargs: Any):
            return _aiter(streams.pop(0))

    cfg = NemoConfig(
        allowed_roots=[str(tmp_path)],
        mode="edit",
        web_token="tok-web-test",
        web_port=8765,
    )
    limiter = SharedRateLimiter(max_rpm=40, min_gap=0.0)
    llm = NemotronClient(
        cfg,
        api_key="k",
        rate_limiter=limiter,
        client=SimpleNamespace(chat=SimpleNamespace(completions=FakeCompletions())),  # type: ignore[arg-type]
    )
    audit = AuditLogger(tmp_path / "audit.jsonl")
    app = create_app(
        config=cfg,
        session_store=SessionStore(tmp_path / "nemo.db"),
        audit_logger=audit,
        memory_path=tmp_path / "memory.md",
        rate_limiter=limiter,
        llm_client=llm,
        disable_mcp=True,
    )

    with TestClient(app) as client:
        with client.websocket_connect(
            "/ws?token=tok-web-test",
            headers={"Origin": "http://127.0.0.1:8765"},
        ) as ws:
            ready = ws.receive_json()
            assert ready["type"] == "ready"
            assert ready["mode"] == "edit"

            # Turn 1: approve write_file
            ws.send_json({"type": "chat", "text": "Write approved.txt"})
            events1: list[dict[str, Any]] = []
            while True:
                ev = ws.receive_json()
                events1.append(ev)
                if ev["type"] == "approval_request":
                    assert ev["tool"] == "write_file"
                    assert ev["args"]["path"] == "approved.txt"
                    ws.send_json(
                        {
                            "type": "approval_response",
                            "request_id": ev["request_id"],
                            "approved": True,
                        }
                    )
                if ev["type"] == "turn_end":
                    break

            assert (tmp_path / "approved.txt").read_text(encoding="utf-8") == "hello web"
            assert any(e["type"] == "reasoning" for e in events1)
            assert any(e["type"] == "content" for e in events1)

            # Turn 2: deny write_file
            ws.send_json({"type": "chat", "text": "Write denied.txt"})
            events2: list[dict[str, Any]] = []
            while True:
                ev = ws.receive_json()
                events2.append(ev)
                if ev["type"] == "approval_request":
                    ws.send_json(
                        {
                            "type": "approval_response",
                            "request_id": ev["request_id"],
                            "approved": False,
                        }
                    )
                if ev["type"] == "turn_end":
                    break

            assert not (tmp_path / "denied.txt").exists()
            tool_ends = [e for e in events2 if e["type"] == "tool_end"]
            assert any("User denied" in e["result"] for e in tool_ends)

            # Thinking preset switch updates session budget
            ws.send_json({"type": "set_thinking", "level": "fast"})
            state_ev = ws.receive_json()
            assert state_ev["type"] == "state"
            assert state_ev["thinking"] == "fast"

    audit_records = audit.read_recent()
    decisions = [(r["tool"], r["decision"]) for r in audit_records]
    assert decisions == [("write_file", "approved"), ("write_file", "denied")]


def test_chrome_extension_origin_cors_csp_and_cli(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from nemo.cli import main as cli_main
    from nemo.config import load_config

    allowed_id = "abcdefghijklmnopabcdefghijklmnop"
    unknown_id = "zzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzz"

    assert is_allowed_origin(f"chrome-extension://{allowed_id}", expected_port=8765) is False
    assert (
        is_allowed_origin(
            f"chrome-extension://{allowed_id}",
            expected_port=8765,
            allowed_extension_ids=[allowed_id],
        )
        is True
    )
    assert (
        is_allowed_origin(
            f"chrome-extension://{unknown_id}",
            expected_port=8765,
            allowed_extension_ids=[allowed_id],
        )
        is False
    )

    cfg = NemoConfig(
        allowed_roots=[str(tmp_path)],
        web_token="ext-tok-456",
        web_port=8765,
        allowed_extension_ids=[allowed_id],
    )
    app = create_app(
        config=cfg,
        session_store=SessionStore(tmp_path / "nemo.db"),
        audit_logger=AuditLogger(tmp_path / "audit.jsonl"),
        memory_path=tmp_path / "memory.md",
        rate_limiter=SharedRateLimiter(min_gap=0.0),
        llm_client=NemotronClient(cfg, api_key="k", client=SimpleNamespace()),  # type: ignore[arg-type]
        disable_mcp=True,
    )

    allowed_origin = f"chrome-extension://{allowed_id}"
    unknown_origin = f"chrome-extension://{unknown_id}"

    with TestClient(app) as client:
        # GET / allows extension iframe embedding via frame-ancestors
        root_res = client.get("/?token=ext-tok-456&embed=1")
        assert root_res.status_code == 200
        csp = root_res.headers.get("content-security-policy", "")
        assert "frame-ancestors 'self' chrome-extension://*" in csp

        # Clear cookies so /api/health relies purely on X-Nemo-Token header
        client.cookies.clear()
        health = client.get(
            "/api/health",
            headers={"Origin": allowed_origin, "X-Nemo-Token": "ext-tok-456"},
        )
        assert health.status_code == 200
        assert health.headers.get("access-control-allow-origin") == allowed_origin

        # Unlisted extension origin does not get CORS Allow-Origin
        health_other = client.get(
            "/api/health",
            headers={"Origin": unknown_origin, "X-Nemo-Token": "ext-tok-456"},
        )
        assert health_other.headers.get("access-control-allow-origin") is None

        # OPTIONS preflight allowed vs blocked
        preflight_ok = client.options(
            "/api/health",
            headers={"Origin": allowed_origin},
        )
        assert preflight_ok.status_code == 204
        assert preflight_ok.headers.get("access-control-allow-origin") == allowed_origin
        assert "X-Nemo-Token" in preflight_ok.headers.get("access-control-allow-headers", "")

        preflight_bad = client.options(
            "/api/health",
            headers={"Origin": unknown_origin},
        )
        assert preflight_bad.status_code in (403, 405)
        assert preflight_bad.headers.get("access-control-allow-origin") is None

        # Allowed extension origin can connect over WebSocket; unlisted cannot
        with client.websocket_connect(
            "/ws?token=ext-tok-456",
            headers={"Origin": allowed_origin},
        ) as ws:
            ready = ws.receive_json()
            assert ready["type"] == "ready"

        with pytest.raises(Exception):
            with client.websocket_connect(
                "/ws?token=ext-tok-456",
                headers={"Origin": unknown_origin},
            ):
                pass

    # CLI extension allow / list / remove round-trip in isolated config
    cfg_path = tmp_path / "config.toml"
    monkeypatch.setenv("NEMO_CONFIG_PATH", str(cfg_path))
    monkeypatch.setenv("NEMO_DATA_DIR", str(tmp_path))

    assert cli_main(["--no-color", "extension", "allow", allowed_id.upper()]) == 0
    assert load_config(cfg_path).allowed_extension_ids == [allowed_id]

    capsys.readouterr()
    assert cli_main(["--no-color", "extension", "list"]) == 0
    assert allowed_id in capsys.readouterr().out

    assert cli_main(["--no-color", "extension", "remove", allowed_id]) == 0
    assert load_config(cfg_path).allowed_extension_ids == []


def test_ws_ping_pong_and_session_id_reconnect(tmp_path: Path) -> None:
    async def async_create(**kw):
        return _aiter([_chunk(content="Hi back")])

    store = SessionStore(tmp_path / "nemo.db")
    cfg = NemoConfig(allowed_roots=[str(tmp_path)], web_token="keepalive-tok", web_port=8765)
    app = create_app(
        config=cfg,
        session_store=store,
        audit_logger=AuditLogger(tmp_path / "audit.jsonl"),
        memory_path=tmp_path / "memory.md",
        rate_limiter=SharedRateLimiter(min_gap=0.0),
        llm_client=NemotronClient(
            cfg,
            api_key="k",
            client=SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=async_create))),  # type: ignore[arg-type]
        ),
        disable_mcp=True,
    )

    with TestClient(app) as client:
        with client.websocket_connect(
            "/ws?token=keepalive-tok",
            headers={"Origin": "http://127.0.0.1:8765"},
        ) as ws:
            ready = ws.receive_json()
            sid = ready["session_id"]

            ws.send_json({"type": "ping"})
            pong = ws.receive_json()
            assert pong["type"] == "pong"

            ws.send_json({"type": "chat", "text": "Hello"})
            while True:
                ev = ws.receive_json()
                if ev["type"] == "turn_end":
                    break

        # Reconnect with &session_id= and verify it resumes the exact same session
        with client.websocket_connect(
            f"/ws?token=keepalive-tok&session_id={sid}",
            headers={"Origin": "http://127.0.0.1:8765"},
        ) as ws2:
            ready2 = ws2.receive_json()
            assert ready2["session_id"] == sid
