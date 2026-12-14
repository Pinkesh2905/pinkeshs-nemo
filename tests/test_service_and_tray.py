"""Tests for global CLI shim, Task Scheduler XML, single-instance port check, and tray runner."""

from __future__ import annotations

from pathlib import Path
import socket
import time
import xml.etree.ElementTree as ET

import pytest

from nemo.config import NemoConfig
from nemo.service import (
    build_shim_content,
    build_task_xml,
    install_shim,
    is_port_listening,
    prepare_shortcut_icon,
    uninstall_shim,
)
from nemo.tray import MOD_ALT, MOD_CONTROL, MOD_NOREPEAT, WebServerRunner, parse_hotkey


def test_shim_install_and_uninstall(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("nemo.service.ensure_dir_in_user_path", lambda _d: False)
    shim_path, updated = install_shim(tmp_path)
    assert updated is False
    assert shim_path == (tmp_path / "nemo.cmd").resolve()
    text = shim_path.read_text(encoding="utf-8")
    assert "-m nemo.cli %*" in text

    assert uninstall_shim(tmp_path) is True
    assert not shim_path.exists()
    assert uninstall_shim(tmp_path) is False


def test_task_scheduler_xml_is_valid_and_hidden(tmp_path: Path) -> None:
    pyw = tmp_path / "pythonw.exe"
    xml_tray = build_task_xml(pyw, tmp_path, use_tray=True, user_id="PC\\pinke")
    root = ET.fromstring(xml_tray)
    ns = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
    assert root.findtext(".//t:Hidden", namespaces=ns) == "true"
    assert root.findtext(".//t:ExecutionTimeLimit", namespaces=ns) == "PT0S"
    assert root.findtext(".//t:RestartOnFailure/t:Count", namespaces=ns) == "3"
    assert root.findtext(".//t:LogonTrigger/t:UserId", namespaces=ns) == "PC\\pinke"
    assert root.findtext(".//t:Exec/t:Command", namespaces=ns) == str(pyw)
    assert root.findtext(".//t:Exec/t:Arguments", namespaces=ns) == "-m nemo.cli tray"

    xml_headless = build_task_xml(pyw, tmp_path, use_tray=False)
    root2 = ET.fromstring(xml_headless)
    assert root2.findtext(".//t:Exec/t:Arguments", namespaces=ns) == "-m nemo.cli web --no-open"


def test_parse_hotkey() -> None:
    mods, vk = parse_hotkey("Ctrl+Alt+N")
    assert mods == (MOD_NOREPEAT | MOD_CONTROL | MOD_ALT)
    assert vk == ord("N")

    with pytest.raises(ValueError):
        parse_hotkey("Ctrl+Alt")
    with pytest.raises(ValueError):
        parse_hotkey("Ctrl+F12")


def test_web_server_runner_start_pause_resume(tmp_path: Path) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        free_port = s.getsockname()[1]

    assert is_port_listening("127.0.0.1", free_port) is False
    cfg = NemoConfig(
        allowed_roots=[str(tmp_path)],
        web_port=free_port,
        web_token="tray-test-token",
    )
    runner = WebServerRunner(cfg, "tray-test-token")
    assert runner.start() is True

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and not is_port_listening("127.0.0.1", free_port):
        time.sleep(0.05)
    assert is_port_listening("127.0.0.1", free_port) is True

    # Pause stops uvicorn cleanly and frees port
    runner.stop()
    assert runner.paused is True
    deadline2 = time.monotonic() + 5.0
    while time.monotonic() < deadline2 and is_port_listening("127.0.0.1", free_port):
        time.sleep(0.05)
    assert is_port_listening("127.0.0.1", free_port) is False


def test_build_shim_content_quotes_path(tmp_path: Path) -> None:
    py = tmp_path / "My Venv" / "python.exe"
    content = build_shim_content(py)
    assert f'"{py}" -m nemo.cli %*' in content


def test_cli_handles_none_streams_under_pythonw(monkeypatch) -> None:
    from nemo.cli import ConsoleStyle, _configure_utf8_streams

    monkeypatch.setattr("sys.stdout", None)
    monkeypatch.setattr("sys.stderr", None)
    _configure_utf8_streams()
    style = ConsoleStyle(use_color=True)
    assert style.use_color is False
    assert style.green("ok") == "ok"


def test_prepare_shortcut_icon_hashes_and_prunes_stale(tmp_path: Path) -> None:
    src_ico = tmp_path / "nemo.ico"
    cache_dir = tmp_path / "icons"
    src_ico.write_bytes(b"icon-v1")
    first = prepare_shortcut_icon(src_ico, cache_dir=cache_dir)
    assert first.exists()
    assert first.parent == cache_dir

    src_ico.write_bytes(b"icon-v2-updated")
    second = prepare_shortcut_icon(src_ico, cache_dir=cache_dir)
    assert second.exists()
    assert second != first
    assert not first.exists()


def test_desktop_app_reuses_existing_server_and_focuses_window(tmp_path: Path, monkeypatch) -> None:
    import types
    import sys
    from nemo.desktop_app import launch_desktop_app

    cfg = NemoConfig(allowed_roots=[str(tmp_path)], web_port=8765, web_token="desk-tok")

    # 1. If a visible window already exists, return immediately without opening another
    monkeypatch.setattr("nemo.desktop_app.focus_existing_app_window", lambda: True)
    assert launch_desktop_app(config=cfg) == 0

    # 2. If server is already listening, open pywebview window pointing to 127.0.0.1 without starting another server
    monkeypatch.setattr("nemo.desktop_app.focus_existing_app_window", lambda: False)
    monkeypatch.setattr("nemo.desktop_app.is_port_listening", lambda _h, _p: True)

    created: dict[str, object] = {}
    started: dict[str, object] = {}
    fake_webview = types.SimpleNamespace(
        create_window=lambda title, **kw: created.update({"title": title, **kw}),
        start=lambda **kw: started.update(kw),
    )
    monkeypatch.setitem(sys.modules, "webview", fake_webview)

    assert launch_desktop_app(config=cfg) == 0
    assert created["title"] == "Pinkesh's Nemo"
    assert created["url"] == "http://127.0.0.1:8765/?token=desk-tok"
    assert created["background_color"] == "#F8F6F1"
    assert str(started.get("icon", "")).endswith("nemo.ico")


def test_build_desktop_launcher_compiles_with_mochi_icon(tmp_path: Path) -> None:
    import sys
    from nemo.service import build_desktop_launcher

    if sys.platform != "win32":
        return
    src_ico = Path(__file__).resolve().parents[1] / "src" / "nemo" / "web" / "static" / "nemo.ico"
    out_exe = tmp_path / "Pinkesh's Nemo.exe"
    built = build_desktop_launcher(Path(sys.executable), tmp_path, ico_path=src_ico, out_exe=out_exe)
    assert built == out_exe
    assert out_exe.is_file()
    assert out_exe.stat().st_size > 10_000
    assert not out_exe.with_suffix(".cs").exists()
