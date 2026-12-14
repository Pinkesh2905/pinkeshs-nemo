"""Windows global CLI shim, Task Scheduler startup service, and Desktop shortcut."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
from xml.sax.saxutils import escape as xml_escape

from nemo.config import get_data_dir, get_repo_root

TASK_NAME = "NemoWebService"
SHORTCUT_NAME = "Pinkesh's Nemo.lnk"


@dataclass
class ServiceStatus:
    """Snapshot of Nemo's always-available components."""

    task_installed: bool
    task_state: str
    web_listening: bool
    shim_path: Path | None
    shortcut_path: Path | None


def is_port_listening(host: str, port: int, timeout: float = 0.4) -> bool:
    """Return True if a TCP server is already listening on host:port."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def get_python_exe(gui: bool = False) -> Path:
    """Return the active venv's python.exe (or pythonw.exe when gui=True)."""
    exe = Path(sys.executable).resolve()
    if gui and sys.platform == "win32":
        pythonw = exe.with_name("pythonw.exe")
        if pythonw.exists():
            return pythonw
    return exe


def default_shim_dir() -> Path:
    """Return preferred user bin directory (preferring one already on User PATH)."""
    local_bin = Path.home() / ".local" / "bin"
    user_bin = Path.home() / "bin"
    user_path = _get_user_path()
    path_entries = {p.strip().lower().rstrip("\\") for p in user_path.split(";") if p.strip()}
    if str(local_bin).lower() in path_entries or local_bin.exists():
        return local_bin
    if str(user_bin).lower() in path_entries or user_bin.exists():
        return user_bin
    return local_bin


def _get_user_path() -> str:
    if sys.platform != "win32":
        return os.environ.get("PATH", "")
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ
        ) as key:
            val, _ = winreg.QueryValueEx(key, "Path")
            return str(val)
    except OSError:
        return os.environ.get("PATH", "")


def ensure_dir_in_user_path(directory: Path) -> bool:
    """Add `directory` to Windows User PATH if missing. Returns True if modified."""
    target = str(directory.resolve())
    if sys.platform != "win32":
        return False
    import ctypes
    import winreg

    with winreg.OpenKey(
        winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ | winreg.KEY_SET_VALUE
    ) as key:
        try:
            current, reg_type = winreg.QueryValueEx(key, "Path")
        except FileNotFoundError:
            current, reg_type = "", winreg.REG_EXPAND_SZ

        parts = [p.strip() for p in str(current).split(";") if p.strip()]
        normalized = {p.lower().rstrip("\\") for p in parts}
        if target.lower().rstrip("\\") in normalized:
            return False
        new_path = ";".join([*parts, target]) if parts else target
        winreg.SetValueEx(key, "Path", 0, reg_type, new_path)

    # Notify running shells of environment change (best effort)
    try:
        ctypes.windll.user32.SendMessageTimeoutW(  # type: ignore[attr-defined]
            0xFFFF, 0x001A, 0, "Environment", 0x0002, 1000, None
        )
    except Exception:
        pass
    return True


def build_shim_content(python_exe: Path | None = None) -> str:
    """Return the Windows batch shim script invoking `python -m nemo.cli`."""
    py = python_exe or get_python_exe(gui=False)
    return f'@echo off\r\n"{py}" -m nemo.cli %*\r\n'


def install_shim(target_dir: Path | None = None) -> tuple[Path, bool]:
    """Create `nemo.cmd` in target_dir and ensure it is on User PATH."""
    bin_dir = (target_dir or default_shim_dir()).expanduser().resolve()
    bin_dir.mkdir(parents=True, exist_ok=True)
    shim_path = bin_dir / "nemo.cmd"
    shim_path.write_text(build_shim_content(), encoding="utf-8")
    path_updated = ensure_dir_in_user_path(bin_dir)
    return shim_path, path_updated


def uninstall_shim(target_dir: Path | None = None) -> bool:
    """Remove `nemo.cmd` if present."""
    bin_dir = (target_dir or default_shim_dir()).expanduser().resolve()
    shim_path = bin_dir / "nemo.cmd"
    if shim_path.exists():
        shim_path.unlink()
        return True
    return False


def find_installed_shim() -> Path | None:
    """Return path to an existing nemo.cmd shim if found in standard user bin dirs."""
    for candidate_dir in (Path.home() / ".local" / "bin", Path.home() / "bin"):
        shim = candidate_dir / "nemo.cmd"
        try:
            if shim.is_file():
                return shim
        except OSError:
            continue
    return None


def get_desktop_dir() -> Path:
    """Return the user's real Desktop path (handling OneDrive redirection on Windows)."""
    if sys.platform == "win32":
        res = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-Command",
                "[Environment]::GetFolderPath('Desktop')",
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        out = res.stdout.strip()
        if out:
            return Path(out)
    return Path.home() / "Desktop"


def prepare_shortcut_icon(ico_path: Path, cache_dir: Path | None = None) -> Path:
    """Return a content-hashed .ico copy so Windows Explorer never serves a stale cached icon."""
    digest = hashlib.sha256(ico_path.read_bytes()).hexdigest()[:8]
    icon_dir = cache_dir or (get_data_dir() / "icons")
    icon_dir.mkdir(parents=True, exist_ok=True)
    hashed_path = icon_dir / f"nemo-{digest}.ico"
    for old in icon_dir.glob("nemo-*.ico"):
        if old != hashed_path:
            old.unlink(missing_ok=True)
    if not hashed_path.exists() or hashed_path.stat().st_size != ico_path.stat().st_size:
        shutil.copy2(ico_path, hashed_path)
    return hashed_path


def _notify_shell_icon_update() -> None:
    """Ask Windows Explorer to refresh cached shortcut icons."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        # SHCNE_ASSOCCHANGED = 0x08000000, SHCNF_IDLIST = 0x0000
        ctypes.windll.shell32.SHChangeNotify(0x08000000, 0x0000, None, None)  # type: ignore[attr-defined]
    except Exception:
        pass


def get_desktop_launcher_path() -> Path:
    """Return path to the tiny native Win32 launcher executable."""
    return get_data_dir() / "Pinkesh's Nemo.exe"


def _find_csc_exe() -> Path | None:
    if sys.platform != "win32":
        return None
    win_dir = Path(os.environ.get("WINDIR", r"C:\Windows"))
    for rel in (
        r"Microsoft.NET\Framework64\v4.0.30319\csc.exe",
        r"Microsoft.NET\Framework\v4.0.30319\csc.exe",
        r"Microsoft.NET\Framework64\v2.0.50727\csc.exe",
    ):
        cand = win_dir / rel
        if cand.is_file():
            return cand
    return None


def build_desktop_launcher(
    pythonw_exe: Path,
    repo_root: Path,
    ico_path: Path | None = None,
    out_exe: Path | None = None,
) -> Path | None:
    """Compile a tiny Win32 GUI .exe wrapper with embedded mochi icon for clean Taskbar pinning."""
    csc = _find_csc_exe()
    if csc is None:
        return None

    target_exe = out_exe or get_desktop_launcher_path()
    target_exe.parent.mkdir(parents=True, exist_ok=True)
    cs_path = target_exe.with_suffix(".cs")

    py_esc = str(pythonw_exe).replace("\\", "\\\\").replace('"', '\\"')
    wd_esc = str(repo_root).replace("\\", "\\\\").replace('"', '\\"')
    cs_code = f'''using System.Diagnostics;
using System.Reflection;

[assembly: AssemblyTitle("Pinkesh's Nemo")]
[assembly: AssemblyProduct("Pinkesh's Nemo")]

class NemoLauncher {{
    static void Main() {{
        ProcessStartInfo p = new ProcessStartInfo();
        p.FileName = "{py_esc}";
        p.Arguments = "-m nemo.cli app";
        p.WorkingDirectory = "{wd_esc}";
        p.UseShellExecute = false;
        p.CreateNoWindow = true;
        Process.Start(p);
    }}
}}
'''
    cs_path.write_text(cs_code, encoding="utf-8")
    args = [str(csc), "/nologo", "/target:winexe", f"/out:{target_exe}"]
    if ico_path and ico_path.is_file():
        args.append(f"/win32icon:{ico_path}")
    args.append(str(cs_path))
    try:
        res = subprocess.run(args, capture_output=True, text=True, timeout=20)
        cs_path.unlink(missing_ok=True)
        if res.returncode == 0 and target_exe.is_file():
            return target_exe
    except Exception:
        cs_path.unlink(missing_ok=True)
    return None


def _create_windows_shortcut(
    lnk_path: Path,
    target_path: Path,
    arguments: str,
    working_dir: Path,
    ico_path: Path | None,
) -> None:
    lnk_path.parent.mkdir(parents=True, exist_ok=True)
    lnk_path.unlink(missing_ok=True)
    icon_line = (
        f"$sc.IconLocation = '{str(ico_path).replace(chr(39), chr(39)*2)},0'; "
        if ico_path and ico_path.is_file()
        else ""
    )
    args_esc = arguments.replace("'", "''")
    ps_script = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$sc = $ws.CreateShortcut('{str(lnk_path).replace(chr(39), chr(39)*2)}'); "
        f"$sc.TargetPath = '{str(target_path).replace(chr(39), chr(39)*2)}'; "
        f"$sc.Arguments = '{args_esc}'; "
        f"$sc.WorkingDirectory = '{str(working_dir).replace(chr(39), chr(39)*2)}'; "
        f"{icon_line}"
        "$sc.Description = 'Open Pinkesh''s Nemo AI Agent'; "
        "$sc.Save()"
    )
    res = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", ps_script],
        capture_output=True,
        text=True,
        timeout=15,
    )
    if res.returncode != 0:
        raise RuntimeError(f"Failed to create shortcut: {res.stderr.strip() or res.stdout.strip()}")


def install_desktop_shortcut(desktop_dir: Path | None = None) -> Path:
    """Create Desktop & Start Menu shortcuts launching Pinkesh's Nemo standalone app."""
    if sys.platform != "win32":
        raise RuntimeError("Desktop .lnk shortcuts are only supported on Windows.")
    target_dir = desktop_dir or get_desktop_dir()
    lnk_path = target_dir / SHORTCUT_NAME

    pythonw = get_python_exe(gui=True)
    repo_root = get_repo_root()
    src_ico = Path(__file__).resolve().parent / "web" / "static" / "nemo.ico"
    ico_path = prepare_shortcut_icon(src_ico) if src_ico.is_file() else None
    launcher_exe = build_desktop_launcher(pythonw, repo_root, ico_path=src_ico if src_ico.is_file() else None)

    target_path = launcher_exe or pythonw
    args_str = "" if launcher_exe is not None else "-m nemo.cli app"

    _create_windows_shortcut(lnk_path, target_path, args_str, repo_root, ico_path)

    # Also keep Start Menu shortcut synced when installing to default desktop
    if desktop_dir is None:
        appdata = os.environ.get("APPDATA")
        if appdata:
            start_lnk = Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / SHORTCUT_NAME
            try:
                _create_windows_shortcut(start_lnk, target_path, args_str, repo_root, ico_path)
            except Exception:
                pass

    _notify_shell_icon_update()
    return lnk_path


def uninstall_desktop_shortcut(desktop_dir: Path | None = None) -> bool:
    """Remove the Desktop shortcut if present."""
    target_dir = desktop_dir or get_desktop_dir()
    lnk_path = target_dir / SHORTCUT_NAME
    if lnk_path.exists():
        lnk_path.unlink()
        return True
    return False


def current_windows_user() -> str:
    """Return DOMAIN\\username for current-user Windows Task Scheduler registration."""
    user = os.environ.get("USERNAME", "")
    domain = os.environ.get("USERDOMAIN", "")
    if domain and user:
        return f"{domain}\\{user}"
    return user


def build_task_xml(
    python_exe: Path,
    working_dir: Path,
    use_tray: bool = True,
    user_id: str | None = None,
) -> str:
    """Generate Windows Task Scheduler XML for hidden logon auto-start + crash restart."""
    args = "-m nemo.cli tray" if use_tray else "-m nemo.cli web --no-open"
    cmd_escaped = xml_escape(str(python_exe))
    args_escaped = xml_escape(args)
    wd_escaped = xml_escape(str(working_dir))
    uid = xml_escape(user_id if user_id is not None else current_windows_user())
    user_elem = f"      <UserId>{uid}</UserId>\n" if uid else ""
    principal_block = (
        "  <Principals>\n"
        '    <Principal id="Author">\n'
        f"      <UserId>{uid}</UserId>\n"
        "      <LogonType>InteractiveToken</LogonType>\n"
        "      <RunLevel>LeastPrivilege</RunLevel>\n"
        "    </Principal>\n"
        "  </Principals>\n"
        if uid
        else ""
    )
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.3" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Pinkesh's Nemo local AI Web UI background service</Description>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
{user_elem}    </LogonTrigger>
  </Triggers>
{principal_block}  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>true</Hidden>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <RestartOnFailure>
      <Interval>PT1M</Interval>
      <Count>3</Count>
    </RestartOnFailure>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{cmd_escaped}</Command>
      <Arguments>{args_escaped}</Arguments>
      <WorkingDirectory>{wd_escaped}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def install_service(
    use_tray: bool = True,
    xml_dir: Path | None = None,
) -> None:
    """Register the hidden Nemo logon Task Scheduler task."""
    if sys.platform != "win32":
        raise RuntimeError("Windows Task Scheduler service is only supported on Windows.")

    pythonw = get_python_exe(gui=True)
    repo_root = get_repo_root()
    xml_text = build_task_xml(pythonw, repo_root, use_tray=use_tray)

    temp_dir = xml_dir or (Path(os.environ.get("TEMP", str(repo_root))))
    temp_dir.mkdir(parents=True, exist_ok=True)
    xml_path = temp_dir / "nemo_task.xml"
    xml_path.write_text(xml_text, encoding="utf-16")
    try:
        res = subprocess.run(
            ["schtasks.exe", "/Create", "/TN", TASK_NAME, "/XML", str(xml_path), "/F"],
            capture_output=True,
            text=True,
            timeout=20,
        )
        if res.returncode != 0:
            raise RuntimeError(
                f"schtasks /Create failed: {res.stderr.strip() or res.stdout.strip()}"
            )
    finally:
        try:
            xml_path.unlink()
        except OSError:
            pass


def start_service_now() -> None:
    """Trigger the registered Task Scheduler task immediately."""
    if sys.platform != "win32":
        return
    subprocess.run(
        ["schtasks.exe", "/Run", "/TN", TASK_NAME],
        capture_output=True,
        text=True,
        timeout=15,
    )


def uninstall_service() -> bool:
    """Stop (if running) and unregister the Nemo Task Scheduler task."""
    if sys.platform != "win32":
        return False
    subprocess.run(
        ["schtasks.exe", "/End", "/TN", TASK_NAME],
        capture_output=True,
        text=True,
        timeout=15,
    )
    res = subprocess.run(
        ["schtasks.exe", "/Delete", "/TN", TASK_NAME, "/F"],
        capture_output=True,
        text=True,
        timeout=15,
    )
    return res.returncode == 0


def get_service_status(host: str = "127.0.0.1", port: int = 8765) -> ServiceStatus:
    """Inspect Task Scheduler registration, web listener, shim, and Desktop shortcut."""
    task_installed = False
    task_state = "Not installed"
    if sys.platform == "win32":
        res = subprocess.run(
            ["schtasks.exe", "/Query", "/TN", TASK_NAME, "/V", "/FO", "LIST"],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if res.returncode == 0:
            task_installed = True
            task_state = "Installed"
            for line in res.stdout.splitlines():
                if line.strip().lower().startswith("status:"):
                    task_state = line.split(":", 1)[1].strip()
                    break

    shortcut: Path | None = None
    try:
        candidate = get_desktop_dir() / SHORTCUT_NAME
        if candidate.is_file():
            shortcut = candidate
    except Exception:
        pass

    return ServiceStatus(
        task_installed=task_installed,
        task_state=task_state,
        web_listening=is_port_listening(host, port),
        shim_path=find_installed_shim(),
        shortcut_path=shortcut,
    )
