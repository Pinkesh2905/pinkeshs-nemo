"""Native standalone Windows desktop window for Pinkesh's Nemo (via WebView2)."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from pathlib import Path
import sys
import time
import webbrowser

from nemo.config import NemoConfig, get_data_dir
from nemo.service import get_desktop_launcher_path, get_python_exe, is_port_listening, prepare_shortcut_icon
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


def apply_window_taskbar_identity(
    hwnd: int,
    relaunch_command: str,
    display_name: str,
    icon_location: str,
    app_id: str = APP_USER_MODEL_ID,
) -> bool:
    """Bind AppUserModelID + RelaunchCommand/Icon so Windows 11 Taskbar pinning keeps Nemo's icon."""
    if sys.platform != "win32" or not hwnd:
        return False
    try:
        class GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", wintypes.DWORD),
                ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8),
            ]

        class PROPERTYKEY(ctypes.Structure):
            _fields_ = [("fmtid", GUID), ("pid", wintypes.DWORD)]

        class PROPVARIANT(ctypes.Structure):
            _fields_ = [
                ("vt", wintypes.USHORT),
                ("r1", wintypes.USHORT),
                ("r2", wintypes.USHORT),
                ("r3", wintypes.USHORT),
                ("pwszVal", wintypes.LPWSTR),
                ("pad", ctypes.c_size_t),
            ]

        fmtid_aum = GUID(
            0x9F4C2855,
            0x9F79,
            0x4B39,
            (ctypes.c_ubyte * 8)(0xA8, 0xD0, 0xE1, 0xD4, 0x2D, 0xE1, 0xD5, 0xF3),
        )
        iid_store = GUID(
            0x886D8EEB,
            0x8CF2,
            0x4446,
            (ctypes.c_ubyte * 8)(0x8D, 0x02, 0xCD, 0xBA, 0x1D, 0xBD, 0xCF, 0x99),
        )
        store = ctypes.c_void_p()
        hr = ctypes.windll.shell32.SHGetPropertyStoreForWindow(  # type: ignore[attr-defined]
            wintypes.HWND(hwnd),
            ctypes.byref(iid_store),
            ctypes.byref(store),
        )
        if hr != 0 or not store.value:
            return False

        vtbl = ctypes.cast(
            ctypes.cast(store, ctypes.POINTER(ctypes.c_void_p))[0],
            ctypes.POINTER(ctypes.c_void_p),
        )
        set_value = ctypes.WINFUNCTYPE(
            ctypes.c_long,
            ctypes.c_void_p,
            ctypes.POINTER(PROPERTYKEY),
            ctypes.POINTER(PROPVARIANT),
        )(vtbl[6])
        commit = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p)(vtbl[7])
        release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtbl[2])

        props = [
            (5, app_id),             # PKEY_AppUserModel_ID
            (2, relaunch_command),   # PKEY_AppUserModel_RelaunchCommand
            (4, display_name),       # PKEY_AppUserModel_RelaunchDisplayNameResource
            (3, icon_location),      # PKEY_AppUserModel_RelaunchIconResource
        ]
        try:
            for pid, val in props:
                if not val:
                    continue
                pk = PROPERTYKEY(fmtid_aum, pid)
                pv = PROPVARIANT(31, 0, 0, 0, val, 0)  # VT_LPWSTR = 31
                set_value(store, ctypes.byref(pk), ctypes.byref(pv))
            commit(store)
        finally:
            release(store)
        return True
    except Exception:
        return False


def _find_visible_hwnd(title: str = APP_TITLE) -> int:
    """Return HWND of visible Nemo desktop window (0 if none), ignoring hidden tray window."""
    if sys.platform != "win32":
        return 0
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
        return found_hwnd[0] if found_hwnd else 0
    except Exception:
        return 0


def focus_existing_app_window(title: str = APP_TITLE) -> bool:
    """Bring an already-open visible Nemo desktop window to focus; ignore hidden tray windows."""
    hwnd = _find_visible_hwnd(title)
    if not hwnd:
        return False
    try:
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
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
        win = webview.create_window(
            APP_TITLE,
            url=url,
            width=width,
            height=height,
            min_size=(460, 560),
            background_color="#F8F6F1",
        )
        if sys.platform == "win32" and win is not None and hasattr(win, "events"):
            launcher_exe = get_desktop_launcher_path()
            if launcher_exe.is_file():
                relaunch = f'"{launcher_exe}"'
            else:
                relaunch = f'"{get_python_exe(gui=True)}" -m nemo.cli app'
            hashed_ico = prepare_shortcut_icon(ico_path) if ico_path.is_file() else ico_path
            ico_loc = f"{hashed_ico},0" if hashed_ico.is_file() else ""

            def _bind_taskbar_props() -> None:
                hwnd = 0
                try:
                    native = getattr(win, "native", None)
                    if native is not None and hasattr(native, "Handle"):
                        hwnd = int(native.Handle.ToInt64())
                except Exception:
                    hwnd = 0
                if not hwnd:
                    hwnd = _find_visible_hwnd(APP_TITLE)
                if hwnd:
                    apply_window_taskbar_identity(hwnd, relaunch, APP_TITLE, ico_loc)

            win.events.shown += _bind_taskbar_props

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
