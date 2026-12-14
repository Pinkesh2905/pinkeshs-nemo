"""Ultra-lightweight Win32 tray icon + global hotkey (0% idle CPU, zero extra deps)."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from pathlib import Path
import subprocess
import sys
import threading
import webbrowser

import uvicorn

from nemo.config import NemoConfig
from nemo.service import get_python_exe, is_port_listening
from nemo.web.server import create_app, ensure_web_token

# Win32 constants
WM_DESTROY = 0x0002
WM_COMMAND = 0x0111
WM_USER = 0x0400
WM_TRAYICON = WM_USER + 20
WM_LBUTTONUP = 0x0202
WM_RBUTTONUP = 0x0205
WM_HOTKEY = 0x0312

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004

TPM_RIGHTALIGN = 0x0008
TPM_BOTTOMALIGN = 0x0020
TPM_RETURNCMD = 0x0100
MF_STRING = 0x0000
MF_SEPARATOR = 0x0800

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

ID_OPEN = 1001
ID_PAUSE_RESUME = 1002
ID_QUIT = 1003
HOTKEY_ID = 1


def parse_hotkey(spec: str) -> tuple[int, int]:
    """Parse a hotkey string like 'Ctrl+Alt+N' into Win32 (modifiers, virtual_key)."""
    parts = [p.strip().lower() for p in spec.split("+") if p.strip()]
    if not parts:
        raise ValueError("Hotkey cannot be empty.")

    mods = MOD_NOREPEAT
    key_part = ""
    for part in parts:
        if part in {"ctrl", "control"}:
            mods |= MOD_CONTROL
        elif part == "alt":
            mods |= MOD_ALT
        elif part == "shift":
            mods |= MOD_SHIFT
        elif part in {"win", "super"}:
            mods |= MOD_WIN
        else:
            if key_part:
                raise ValueError(f"Multiple main keys in hotkey: {spec!r}")
            key_part = part

    if len(key_part) != 1 or not key_part.isalnum():
        raise ValueError(f"Unsupported hotkey key {key_part!r} in {spec!r}; use A-Z or 0-9.")
    return mods, ord(key_part.upper())


class WebServerRunner:
    """Manages the embedded low-memory uvicorn server on a background thread."""

    def __init__(self, config: NemoConfig, token: str) -> None:
        self.config = config
        self.token = token
        self._server: uvicorn.Server | None = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self.paused = False

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.config.web_port}/?token={self.token}"

    def start(self) -> bool:
        """Start uvicorn in a daemon thread. Returns False if port already in use."""
        with self._lock:
            if self._thread and self._thread.is_alive():
                self.paused = False
                return True
            if is_port_listening("127.0.0.1", self.config.web_port):
                return False

            app = create_app(config=self.config)
            uv_cfg = uvicorn.Config(
                app,
                host="127.0.0.1",
                port=self.config.web_port,
                log_level="warning",
                access_log=False,
                timeout_keep_alive=30,
                ws_ping_interval=30.0,
                ws_ping_timeout=90.0,
                limit_concurrency=20,
            )
            server = uvicorn.Server(uv_cfg)
            server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
            self._server = server
            self.paused = False
            thread = threading.Thread(target=server.run, name="nemo-uvicorn", daemon=True)
            self._thread = thread
            thread.start()
            return True

    def stop(self) -> None:
        """Stop the embedded uvicorn server cleanly."""
        with self._lock:
            if self._server is not None:
                self._server.should_exit = True
            t = self._thread
        if t and t.is_alive():
            t.join(timeout=5.0)
        with self._lock:
            self._server = None
            self._thread = None
            self.paused = True


def _create_orb_icon(user32: ctypes.WinDLL, gdi32: ctypes.WinDLL) -> int:
    """Create a 16x16 indigo-violet orb HICON in memory; fallback to system icon."""
    try:
        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [
                ("biSize", wintypes.DWORD),
                ("biWidth", wintypes.LONG),
                ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD),
                ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD),
            ]

        class ICONINFO(ctypes.Structure):
            _fields_ = [
                ("fIcon", wintypes.BOOL),
                ("xHotspot", wintypes.DWORD),
                ("yHotspot", wintypes.DWORD),
                ("hbmMask", wintypes.HBITMAP),
                ("hbmColor", wintypes.HBITMAP),
            ]

        size = 16
        bmi = BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.biWidth = size
        bmi.biHeight = -size
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = 0  # BI_RGB

        pixels_ptr = ctypes.c_void_p()
        hdc = user32.GetDC(0)
        hbm_color = gdi32.CreateDIBSection(
            hdc, ctypes.byref(bmi), 0, ctypes.byref(pixels_ptr), None, 0
        )
        user32.ReleaseDC(0, hdc)
        if not hbm_color or not pixels_ptr.value:
            return user32.LoadIconW(0, 32512)

        buf = (ctypes.c_uint32 * (size * size)).from_address(pixels_ptr.value)
        cx = cy = (size - 1) / 2.0
        r_max = 7.0
        for y in range(size):
            for x in range(size):
                dx, dy = x - cx, y - cy
                dist = (dx * dx + dy * dy) ** 0.5
                if dist <= r_max:
                    t = (x + y) / (2.0 * (size - 1))
                    r = int(79 + t * (192 - 79))
                    g = int(70 + t * (38 - 70))
                    b = int(229 + t * (211 - 229))
                    if dist < 2.2 and dx < 0 and dy < 0:
                        r, g, b = min(255, r + 90), min(255, g + 90), min(255, b + 40)
                    buf[y * size + x] = (0xFF << 24) | (r << 16) | (g << 8) | b
                else:
                    buf[y * size + x] = 0x00000000

        hbm_mask = gdi32.CreateBitmap(size, size, 1, 1, None)
        ii = ICONINFO(True, 0, 0, hbm_mask, hbm_color)
        hicon = user32.CreateIconIndirect(ctypes.byref(ii))
        gdi32.DeleteObject(hbm_color)
        gdi32.DeleteObject(hbm_mask)
        return hicon or user32.LoadIconW(0, 32512)
    except Exception:
        return user32.LoadIconW(0, 32512)


def _load_tray_icon(user32: ctypes.WinDLL, gdi32: ctypes.WinDLL) -> int:
    ico_path = Path(__file__).resolve().parent / "web" / "static" / "nemo.ico"
    if ico_path.is_file():
        try:
            user32.LoadImageW.argtypes = [
                wintypes.HINSTANCE,
                wintypes.LPCWSTR,
                wintypes.UINT,
                ctypes.c_int,
                ctypes.c_int,
                wintypes.UINT,
            ]
            user32.LoadImageW.restype = wintypes.HICON
            loaded = user32.LoadImageW(None, str(ico_path), 1, 16, 16, 0x0010)
            if loaded:
                return loaded
        except Exception:
            pass
    return _create_orb_icon(user32, gdi32)


def run_tray(config: NemoConfig | None = None, hotkey: str = "Ctrl+Alt+N") -> int:
    """Run the Nemo Web UI with a Windows system tray icon and global hotkey."""
    if sys.platform != "win32":
        raise RuntimeError("System tray mode is only supported on Windows.")

    cfg, token = (
        (config, config.web_token)
        if (config and config.web_token)
        else ensure_web_token()
    )
    runner = WebServerRunner(cfg, token)
    if not runner.start():
        # Already running in another process; open browser directly and exit.
        webbrowser.open(runner.url)
        return 0

    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    shell32 = ctypes.windll.shell32  # type: ignore[attr-defined]
    gdi32 = ctypes.windll.gdi32  # type: ignore[attr-defined]

    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(
        LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
    )

    user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.DefWindowProcW.restype = LRESULT

    class WNDCLASSEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.UINT),
            ("style", wintypes.UINT),
            ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HANDLE),
            ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
            ("hIconSm", wintypes.HICON),
        ]

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("hWnd", wintypes.HWND),
            ("uID", wintypes.UINT),
            ("uFlags", wintypes.UINT),
            ("uCallbackMessage", wintypes.UINT),
            ("hIcon", wintypes.HICON),
            ("szTip", wintypes.WCHAR * 128),
        ]

    def _open_ui() -> None:
        if runner.paused:
            runner.start()
        try:
            py_exe = get_python_exe(gui=True)
            subprocess.Popen(
                [str(py_exe), "-m", "nemo.cli", "app"],
                cwd=str(Path(__file__).resolve().parents[2]),
            )
        except Exception:
            webbrowser.open(runner.url)

    def _show_menu(hwnd: int) -> None:
        hmenu = user32.CreatePopupMenu()
        user32.AppendMenuW(hmenu, MF_STRING, ID_OPEN, f"Open Nemo ({hotkey})")
        pause_label = "Resume Nemo" if runner.paused else "Pause Nemo"
        user32.AppendMenuW(hmenu, MF_STRING, ID_PAUSE_RESUME, pause_label)
        user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(hmenu, MF_STRING, ID_QUIT, "Quit")

        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(hwnd)
        cmd = user32.TrackPopupMenu(
            hmenu,
            TPM_RIGHTALIGN | TPM_BOTTOMALIGN | TPM_RETURNCMD,
            pt.x,
            pt.y,
            0,
            hwnd,
            None,
        )
        user32.DestroyMenu(hmenu)

        if cmd == ID_OPEN:
            _open_ui()
        elif cmd == ID_PAUSE_RESUME:
            if runner.paused:
                runner.start()
                _update_tip(hwnd, "Pinkesh's Nemo (Running)")
            else:
                runner.stop()
                _update_tip(hwnd, "Pinkesh's Nemo (Paused)")
        elif cmd == ID_QUIT:
            user32.DestroyWindow(hwnd)

    hicon = _load_tray_icon(user32, gdi32)

    def _update_tip(hwnd: int, tip: str) -> None:
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = 1
        nid.uFlags = NIF_TIP
        nid.szTip = tip[:127]
        shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))

    def _wnd_proc(hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        if msg == WM_TRAYICON:
            if lparam == WM_LBUTTONUP:
                _open_ui()
                return 0
            if lparam == WM_RBUTTONUP:
                _show_menu(hwnd)
                return 0
        elif msg == WM_HOTKEY and wparam == HOTKEY_ID:
            _open_ui()
            return 0
        elif msg == WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    wndproc_cb = WNDPROC(_wnd_proc)
    hinstance = kernel32.GetModuleHandleW(None)
    class_name = "PinkeshNemoTrayWindow"

    wc = WNDCLASSEXW()
    wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
    wc.lpfnWndProc = wndproc_cb
    wc.hInstance = hinstance
    wc.lpszClassName = class_name
    user32.RegisterClassExW(ctypes.byref(wc))

    hwnd = user32.CreateWindowExW(
        0, class_name, "Pinkesh's Nemo", 0, 0, 0, 0, 0, None, None, hinstance, None
    )
    if not hwnd:
        runner.stop()
        return 1

    nid = NOTIFYICONDATAW()
    nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
    nid.hWnd = hwnd
    nid.uID = 1
    nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
    nid.uCallbackMessage = WM_TRAYICON
    nid.hIcon = hicon
    nid.szTip = "Pinkesh's Nemo (Running)"
    shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))

    try:
        mods, vk = parse_hotkey(hotkey)
        user32.RegisterHotKey(hwnd, HOTKEY_ID, mods, vk)
    except Exception:
        pass

    msg = wintypes.MSG()
    try:
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
    finally:
        user32.UnregisterHotKey(hwnd, HOTKEY_ID)
        shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
        runner.stop()
    return 0
