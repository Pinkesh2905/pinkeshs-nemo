"""Shared pytest fixtures isolating Nemo tests from user APPDATA and .env."""

from __future__ import annotations

from pathlib import Path
import pytest


@pytest.fixture(autouse=True)
def _isolate_nemo_dirs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_dir = tmp_path / "nemo_appdata"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("NEMO_DATA_DIR", str(data_dir))
    monkeypatch.setenv("NEMO_CONFIG_PATH", str(data_dir / "config.toml"))
    monkeypatch.setenv("NEMO_ENV_FILE", str(data_dir / "missing.env"))
