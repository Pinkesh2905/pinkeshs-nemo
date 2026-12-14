"""Native standalone Windows desktop window for Pinkesh's Nemo (via WebView2)."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from pathlib import Path
import sys
import time
import webbrowser

from nemo.config import NemoConfig, get_data_dir
from nemo.service import is_port_listening
from nemo.tray import WebServerRunner
from nemo.web.server import ensure_web_token

APP_TITLE = "Pinkesh's Nemo"
APP_USER_MODEL_ID = "Pinkesh.Nemo.DesktopApp"


def set_windows_app_user_model_id(app_id: str = APP_USER_MODEL_ID) -> None:
    """Assign a dedicated Windows Taskbar identity so Nemo gets its own icon & pinning."""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)  # type: ignore[attr-defined]
    except Exception:
        pass


def focus_existing_app_window(title: str = APP_TITLE) -> bool:
    """Bring an already-open visible Nemo desktop window to focus; ignore hidden tray windows."""
    if sys.platform != "win32":
        return False
    try:
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        found_hwnd: list[int] = []
        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _enum_cb(hwnd: int, _lparam: int) -> bool:
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            if buf.value == title:
                found_hwnd.append(hwnd)
                return False
            return True

        cb = WNDENUMPROC(_enum_cb)
        user32.EnumWindows(cb, 0)
        if not found_hwnd:
            return False

        hwnd = found_hwnd[0]
        # SW_RESTORE = 9 restores minimized windows cleanly
        user32.ShowWindow(hwnd, 9)
        user32.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return False


def _ensure_local_server(cfg: NemoConfig, token: str) -> WebServerRunner | None:
    """Connect to already-running Nemo server, or start an in-process one if needed."""
    if is_port_listening("127.0.0.1", cfg.web_port):
        return None
    runner = WebServerRunner(cfg, token)
    if not runner.start():
        return None
    deadline = time.monotonic() + 6.0
    while time.monotonic() < deadline and not is_port_listening("127.0.0.1", cfg.web_port):
        time.sleep(0.05)
    return runner


def launch_desktop_app(
    config: NemoConfig | None = None,
    width: int = 1160,
    height: int = 780,
) -> int:
    """Open Pinkesh's Nemo inside its own lightweight standalone desktop app window."""
    set_windows_app_user_model_id()
    if focus_existing_app_window():
        return 0

    cfg, token = (
        (config, config.web_token)
        if (config and config.web_token)
        else ensure_web_token()
    )
    url = f"http://127.0.0.1:{cfg.web_port}/?token={token}"
    owned_runner = _ensure_local_server(cfg, token)

    ico_path = Path(__file__).resolve().parent / "web" / "static" / "nemo.ico"
    storage_dir = get_data_dir() / "webview"
    storage_dir.mkdir(parents=True, exist_ok=True)

    try:
        import webview  # type: ignore[import-not-found]
    except ImportError:
        webbrowser.open(url)
        return 0

    try:
        webview.create_window(
            APP_TITLE,
            url=url,
            width=width,
            height=height,
            min_size=(460, 560),
            background_color="#F8F6F1",
        )
        webview.start(
            gui="edgechromium" if sys.platform == "win32" else None,
            icon=str(ico_path) if ico_path.is_file() else None,
            private_mode=False,
            storage_path=str(storage_dir),
        )
        return 0
    finally:
        if owned_runner is not None:
            owned_runner.stop()
