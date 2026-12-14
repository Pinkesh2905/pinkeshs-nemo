"""Health diagnostics for `nemo doctor`."""

from __future__ import annotations

from dataclasses import dataclass
from importlib import metadata
import os
from pathlib import Path
import shutil
import sys

from nemo.config import (
    NemoConfig,
    get_api_key,
    get_api_key_source,
    get_config_path,
    get_mcp_config_path,
    get_skills_dirs,
    load_config,
)
from nemo.llm import NemotronClient
from nemo.mcp_manager import MCPManager, load_mcp_servers_config
from nemo.skills import SkillRegistry

PLAYWRIGHT_EXTENSION_ID = "mmlmfjhmonkocbjadbfplnigmagldckm"


@dataclass
class DoctorCheck:
    """Outcome of a single diagnostic check."""

    name: str
    passed: bool
    detail: str
    fix: str = ""
    warning: bool = False


def get_chrome_user_data_dir() -> Path:
    """Return the default Chrome User Data directory on Windows."""
    if override := os.environ.get("NEMO_CHROME_USER_DATA"):
        return Path(override).expanduser()
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        return Path(local_app) / "Google" / "Chrome" / "User Data"
    return Path.home() / "AppData" / "Local" / "Google" / "Chrome" / "User Data"


def scan_chrome_profiles(user_data_dir: Path | None = None) -> tuple[list[str], list[str]]:
    """Return (all_profile_names, profiles_with_playwright_extension)."""
    root = user_data_dir or get_chrome_user_data_dir()
    if not root.is_dir():
        return [], []

    profiles: list[str] = []
    with_ext: list[str] = []
    for entry in sorted(root.iterdir(), key=lambda p: p.name.lower()):
        if not entry.is_dir():
            continue
        is_profile = (
            entry.name == "Default"
            or entry.name.startswith("Profile ")
            or (entry / "Preferences").is_file()
            or (entry / "Extensions").is_dir()
        )
        if not is_profile:
            continue
        profiles.append(entry.name)
        ext_dir = entry / "Extensions" / PLAYWRIGHT_EXTENSION_ID
        if ext_dir.is_dir():
            with_ext.append(entry.name)
    return profiles, with_ext


def _check_python() -> DoctorCheck:
    ver = sys.version_info
    ok = (ver.major, ver.minor) >= (3, 10)
    return DoctorCheck(
        name="Python version",
        passed=ok,
        detail=f"{ver.major}.{ver.minor}.{ver.micro} ({sys.executable})",
        fix="" if ok else "Install Python 3.10 or newer.",
    )


def _check_packages() -> DoctorCheck:
    required = ["openai", "mcp", "fastapi", "uvicorn", "websockets", "keyring", "pytest"]
    missing: list[str] = []
    versions: list[str] = []
    for pkg in required:
        try:
            ver = metadata.version(pkg)
            versions.append(f"{pkg}=={ver}")
        except metadata.PackageNotFoundError:
            missing.append(pkg)

    if missing:
        return DoctorCheck(
            name="Python packages",
            passed=False,
            detail=f"Missing: {', '.join(missing)}",
            fix='Run: pip install -e ".[dev]"',
        )
    return DoctorCheck(
        name="Python packages",
        passed=True,
        detail=", ".join(versions),
    )


def _check_node_npx() -> DoctorCheck:
    node = shutil.which("node")
    npx = shutil.which("npx")
    if node and npx:
        return DoctorCheck(
            name="Node.js & npx",
            passed=True,
            detail=f"node={node}, npx={npx}",
        )
    return DoctorCheck(
        name="Node.js & npx",
        passed=False,
        detail="node or npx not found on PATH",
        fix="Install Node.js LTS (https://nodejs.org/) and restart PowerShell.",
    )


def _check_config() -> tuple[DoctorCheck, NemoConfig | None]:
    cfg_path = get_config_path()
    try:
        cfg = load_config(cfg_path)
    except Exception as exc:
        return (
            DoctorCheck(
                name="Config file",
                passed=False,
                detail=f"{cfg_path}: {exc}",
                fix=f"Fix or delete {cfg_path} and rerun `nemo doctor`.",
            ),
            None,
        )
    try:
        exists = cfg_path.exists()
    except OSError:
        exists = False
    status = "loaded" if exists else "using defaults (no file yet)"
    return (
        DoctorCheck(
            name="Config file",
            passed=True,
            detail=(
                f"{cfg_path} ({status}; model={cfg.model}, mode={cfg.mode}, "
                f"chrome_profile={cfg.chrome_profile!r})"
            ),
        ),
        cfg,
    )


def _check_chrome_profiles(
    cfg: NemoConfig | None, user_data_dir: Path | None = None
) -> list[DoctorCheck]:
    checks: list[DoctorCheck] = []
    root = user_data_dir or get_chrome_user_data_dir()
    profiles, with_ext = scan_chrome_profiles(root)
    configured = cfg.chrome_profile if cfg else "Profile 2"

    if not root.is_dir():
        checks.append(
            DoctorCheck(
                name="Chrome profiles",
                passed=False,
                detail=f"Chrome User Data folder not found: {root}",
                fix="Install Google Chrome and sign in with your work profile.",
            )
        )
    elif not profiles:
        checks.append(
            DoctorCheck(
                name="Chrome profiles",
                passed=False,
                detail=f"No Chrome profiles found under {root}.",
                fix="Open Google Chrome at least once to create a profile.",
            )
        )
    elif not with_ext:
        checks.append(
            DoctorCheck(
                name="Chrome & Playwright extension",
                passed=False,
                detail=(
                    f"Profiles found ({', '.join(profiles)}), but none have "
                    f"Playwright MCP Bridge ({PLAYWRIGHT_EXTENSION_ID})."
                ),
                fix=(
                    "Install 'Playwright MCP Bridge' from Chrome Web Store "
                    f"(id: {PLAYWRIGHT_EXTENSION_ID}) in your Clappia-signed-in profile."
                ),
            )
        )
    elif configured in with_ext:
        checks.append(
            DoctorCheck(
                name="Chrome & Playwright extension",
                passed=True,
                detail=(
                    f"Profiles: {', '.join(profiles)}; extension found in: {', '.join(with_ext)}; "
                    f"active chrome_profile={configured!r} matches."
                ),
            )
        )
    else:
        recommended = with_ext[0]
        checks.append(
            DoctorCheck(
                name="Chrome & Playwright extension",
                passed=False,
                detail=(
                    f"Extension found in {', '.join(with_ext)}, but chrome_profile is set to "
                    f"{configured!r}."
                ),
                fix=f'Run: nemo config set chrome_profile "{recommended}"',
            )
        )

    if os.environ.get("PLAYWRIGHT_MCP_EXTENSION_TOKEN"):
        checks.append(
            DoctorCheck(
                name="PLAYWRIGHT_MCP_EXTENSION_TOKEN",
                passed=True,
                warning=True,
                detail=(
                    "PLAYWRIGHT_MCP_EXTENSION_TOKEN is set in environment; a wrong token causes "
                    "'Invalid token provided' on the Chrome extension connect page."
                ),
                fix=(
                    "If Chrome shows 'Invalid token provided', unset it "
                    "(Remove-Item Env:PLAYWRIGHT_MCP_EXTENSION_TOKEN) or match the extension's exact token."
                ),
            )
        )
    return checks


def _check_skills(cfg: NemoConfig | None) -> DoctorCheck:
    dirs = get_skills_dirs(cfg)
    registry = SkillRegistry(dirs)
    skills = registry.list_skills()
    names = ", ".join(s.name for s in skills) or "none"
    return DoctorCheck(
        name="Skills",
        passed=bool(skills),
        detail=f"{len(skills)} skill(s) loaded ({names}) from {', '.join(str(d) for d in dirs)}.",
        fix="" if skills else f"Add markdown skill files under {dirs[0]}.",
    )


async def _check_mcp_servers(cfg: NemoConfig | None, check_mcp: bool) -> DoctorCheck:
    mcp_path = get_mcp_config_path(cfg)
    if not mcp_path.exists():
        return DoctorCheck(
            name="MCP config & servers",
            passed=False,
            detail=f"Missing MCP config file: {mcp_path}",
            fix=f"Create {mcp_path} with a 'mcpServers' object.",
        )

    try:
        servers = load_mcp_servers_config(mcp_path)
    except Exception as exc:
        return DoctorCheck(
            name="MCP config & servers",
            passed=False,
            detail=f"Invalid {mcp_path}: {exc}",
            fix=f"Fix JSON/schema errors in {mcp_path}.",
        )

    enabled = [s for s in servers.values() if s.enabled]
    if not enabled:
        return DoctorCheck(
            name="MCP config & servers",
            passed=True,
            detail=f"{mcp_path} valid (0 enabled servers).",
        )

    if not check_mcp:
        return DoctorCheck(
            name="MCP config & servers",
            passed=True,
            detail=f"{mcp_path} valid; enabled: {', '.join(s.name for s in enabled)} (startup skipped).",
        )

    use_cfg = cfg or NemoConfig()
    manager = MCPManager(use_cfg, servers=servers, mcp_config_path=mcp_path)
    try:
        tools = await manager.ensure_started(timeout=25.0)
        if manager.server_errors:
            err_parts = "; ".join(f"{k}: {v}" for k, v in manager.server_errors.items())
            return DoctorCheck(
                name="MCP config & servers",
                passed=False,
                detail=f"Failed to start enabled MCP server(s): {err_parts}",
                fix="Check Node/npx, server args in mcp_servers.json, and chrome_profile setting.",
            )
        return DoctorCheck(
            name="MCP config & servers",
            passed=True,
            detail=(
                f"Started {', '.join(s.name for s in enabled)} cleanly "
                f"({len(tools)} tool(s) discovered)."
            ),
        )
    finally:
        await manager.close()


async def run_doctor(
    check_api: bool = True,
    check_mcp: bool = True,
    chrome_user_data_dir: Path | None = None,
) -> list[DoctorCheck]:
    """Run all diagnostic checks and return their results."""
    results: list[DoctorCheck] = [
        _check_python(),
        _check_packages(),
        _check_node_npx(),
    ]

    cfg_check, cfg = _check_config()
    results.append(cfg_check)

    results.extend(_check_chrome_profiles(cfg, user_data_dir=chrome_user_data_dir))
    results.append(_check_skills(cfg))
    results.append(await _check_mcp_servers(cfg, check_mcp=check_mcp))

    api_key = get_api_key()
    key_source = get_api_key_source()
    if api_key:
        results.append(
            DoctorCheck(
                name="NVIDIA API key",
                passed=True,
                detail=f"Present via {key_source} (redacted).",
            )
        )
    else:
        results.append(
            DoctorCheck(
                name="NVIDIA API key",
                passed=False,
                detail="No NVIDIA_API_KEY in environment, .env, or Windows Credential Manager.",
                fix='Run `nemo login`, paste it in .env, or set `$env:NVIDIA_API_KEY="nvapi-..."`.',
            )
        )

    if check_api and cfg is not None and api_key:
        client = NemotronClient(cfg, api_key=api_key)
        try:
            reply = await client.ping(model=cfg.model)
            results.append(
                DoctorCheck(
                    name="NVIDIA API & model",
                    passed=True,
                    detail=f"{cfg.model} reachable (reply: {reply!r}).",
                )
            )
        except Exception as exc:
            results.append(
                DoctorCheck(
                    name="NVIDIA API & model",
                    passed=False,
                    detail=f"Model {cfg.model} check failed: {exc}",
                    fix=(
                        "Verify your API key with `nemo login`/.env, or test the fallback model with "
                        "`nemo config set model nvidia/nemotron-3.5-super-vl-120b-a12b`."
                    ),
                )
            )
    elif check_api:
        results.append(
            DoctorCheck(
                name="NVIDIA API & model",
                passed=False,
                detail="Skipped because API key or config is invalid.",
                fix="Fix the NVIDIA API key / config checks above, then rerun `nemo doctor`.",
            )
        )

    return results
