"""Tests for path confinement, mode enforcement, approvals, and built-in tools."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
import subprocess
import sys

import pytest

from nemo.safety import ApprovalRequest, PathSafetyError, SafetyPolicy, resolve_in_roots
from nemo.tools import build_builtin_tools


def test_path_escape_attempts_are_blocked(tmp_path: Path) -> None:
    root = tmp_path / "workspace"
    root.mkdir()
    sibling = tmp_path / "workspace_evil"
    sibling.mkdir()
    outside_file = sibling / "secret.txt"
    outside_file.write_text("nope", encoding="utf-8")

    # Direct traversal
    with pytest.raises(PathSafetyError):
        resolve_in_roots("../workspace_evil/secret.txt", [root])

    # Prefix-collision sibling folder
    with pytest.raises(PathSafetyError):
        resolve_in_roots(str(outside_file), [root])

    # Empty path
    with pytest.raises(PathSafetyError):
        resolve_in_roots("   ", [root])

    # Inside root succeeds
    inside = resolve_in_roots("sub/ok.txt", [root])
    assert inside == (root / "sub" / "ok.txt").resolve()

    # Symlink / Windows junction escape test
    link_path = root / "escape_link"
    created_link = False
    try:
        os.symlink(sibling, link_path, target_is_directory=True)
        created_link = True
    except OSError:
        if sys.platform == "win32":
            res = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link_path), str(sibling)],
                capture_output=True,
                text=True,
            )
            created_link = res.returncode == 0
    if created_link:
        with pytest.raises(PathSafetyError):
            resolve_in_roots("escape_link/secret.txt", [root])


def test_readonly_hides_and_blocks_write_tools(tmp_path: Path) -> None:
    async def _run() -> None:
        safety = SafetyPolicy(mode="readonly", allowed_roots=[tmp_path])
        tools = build_builtin_tools(safety)

        visible = [name for name, spec in tools.items() if safety.is_tool_visible(spec.is_write)]
        assert set(visible) == {"list_dir", "read_file"}

        allowed, msg = await safety.authorize("write_file", {"path": "a.txt"}, is_write_tool=True)
        assert not allowed
        assert "readonly" in msg.lower()

    asyncio.run(_run())


def test_write_file_and_run_command_require_approval(tmp_path: Path) -> None:
    async def _run() -> None:
        requests: list[ApprovalRequest] = []

        async def deny(req: ApprovalRequest) -> bool:
            requests.append(req)
            return False

        safety = SafetyPolicy(mode="edit", allowed_roots=[tmp_path], approve_fn=deny)
        tools = build_builtin_tools(safety)

        allowed, msg = await safety.authorize(
            "write_file", {"path": "note.txt", "content": "hi"}, is_write_tool=True
        )
        assert not allowed
        assert "denied" in msg.lower()
        assert len(requests) == 1
        assert not (tmp_path / "note.txt").exists()

        async def approve(req: ApprovalRequest) -> bool:
            requests.append(req)
            return True

        safety.approve_fn = approve
        allowed2, _ = await safety.authorize(
            "write_file", {"path": "note.txt", "content": "hi"}, is_write_tool=True
        )
        assert allowed2
        write_res = await tools["write_file"].handler({"path": "note.txt", "content": "hello nemo"})
        assert "Wrote 10 characters" in write_res
        assert (tmp_path / "note.txt").read_text(encoding="utf-8") == "hello nemo"

        list_res = await tools["list_dir"].handler({"path": "."})
        assert "note.txt" in list_res

        read_res = await tools["read_file"].handler({"path": "note.txt"})
        assert read_res == "hello nemo"

        cmd_res = await tools["run_command"].handler({"command": "echo nemo-ok"})
        assert "Exit code: 0" in cmd_res
        assert "nemo-ok" in cmd_res

    asyncio.run(_run())


def test_secret_files_blocked_and_output_redacted(tmp_path: Path) -> None:
    async def _run() -> None:
        (tmp_path / ".env").write_text("NVIDIA_API_KEY=nvapi-supersecret123456\nMYSQL_PASS=topsecret\n", encoding="utf-8")
        (tmp_path / ".env.example").write_text("NVIDIA_API_KEY=\nMYSQL_PASS=\n", encoding="utf-8")
        (tmp_path / "config.toml").write_text('web_token = "tok123"\n', encoding="utf-8")
        (tmp_path / "private.key").write_text("SECRETKEY", encoding="utf-8")
        (tmp_path / "notes.txt").write_text(
            "Leaked key nvapi-supersecret123456\nMYSQL_PASS=hunter2\nok line\n",
            encoding="utf-8",
        )

        safety = SafetyPolicy(mode="edit", allowed_roots=[tmp_path], session_allow_edits=True)
        tools = build_builtin_tools(safety)

        for secret_name in (".env", "config.toml", "private.key"):
            pre = tools["read_file"].preflight({"path": secret_name})
            assert pre is not None and "Blocked:" in pre
            res = await tools["read_file"].handler({"path": secret_name})
            assert "Blocked:" in res
            assert "supersecret" not in res
            assert "topsecret" not in res
            wres = await tools["write_file"].handler({"path": secret_name, "content": "x"})
            assert "Blocked:" in wres

        # Template .env.example stays readable
        ex = await tools["read_file"].handler({"path": ".env.example"})
        assert "NVIDIA_API_KEY=" in ex

        # Normal files mask accidental secret values
        notes = await tools["read_file"].handler({"path": "notes.txt"})
        assert "nvapi-***REDACTED***" in notes
        assert "MYSQL_PASS=***REDACTED***" in notes
        assert "supersecret" not in notes
        assert "hunter2" not in notes
        assert "ok line" in notes

    asyncio.run(_run())
