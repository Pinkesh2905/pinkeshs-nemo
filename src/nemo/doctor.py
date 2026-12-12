"""Health diagnostics for `nemo doctor`."""

from __future__ import annotations

from dataclasses import dataclass
from importlib import metadata
import shutil
import sys

from nemo.config import (
    NemoConfig,
    get_api_key,
    get_api_key_source,
    get_config_path,
    load_config,
)
from nemo.llm import NemotronClient


@dataclass
class DoctorCheck:
    """Outcome of a single diagnostic check."""

    name: str
    passed: bool
    detail: str
    fix: str = ""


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
    required = ["openai", "mcp", "fastapi", "uvicorn", "keyring", "pytest"]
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
    status = "loaded" if cfg_path.exists() else "using defaults (no file yet)"
    return (
        DoctorCheck(
            name="Config file",
            passed=True,
            detail=f"{cfg_path} ({status}; model={cfg.model}, mode={cfg.mode})",
        ),
        cfg,
    )


async def run_doctor(check_api: bool = True) -> list[DoctorCheck]:
    """Run all Phase 1 diagnostic checks and return their results."""
    results: list[DoctorCheck] = [
        _check_python(),
        _check_packages(),
        _check_node_npx(),
    ]

    cfg_check, cfg = _check_config()
    results.append(cfg_check)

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
                detail="No NVIDIA_API_KEY in environment or Windows Credential Manager.",
                fix='Run `nemo login` or set `$env:NVIDIA_API_KEY="nvapi-..."`.',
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
                        "Verify your API key with `nemo login`, or test the fallback model with "
                        "`nemo config set model nvidia/nemotron-3-super-120b-a12b`."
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
