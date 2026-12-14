"""Configuration and credential management for Nemo."""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

try:
    import tomllib  # Python 3.11+
except ModuleNotFoundError:  # pragma: no cover - Python 3.10 fallback
    import tomli as tomllib  # type: ignore[no-redef]

import keyring
from keyring.errors import PasswordDeleteError

APP_NAME = "nemo"
KEYRING_SERVICE = "nemo-agent"
KEYRING_USERNAME = "nvidia_api_key"
DEFAULT_BASE_URL = "https://integrate.api.nvidia.com/v1"
DEFAULT_MODEL = "nvidia/nemotron-3.5-lightning-30b-a3b"
ALT_MODEL = "nvidia/nemotron-3.5-super-vl-120b-a12b"
_RETIRED_MODEL_MAP = {
    "nvidia/nemotron-3-super-120b-a12b": ALT_MODEL,
}
_REPO_ROOT = Path(__file__).resolve().parents[2]
_ENV_LOADED_KEYS: dict[str, tuple[Path, str]] = {}


def _candidate_env_files() -> list[Path]:
    """Return candidate .env paths in priority order (first non-empty key wins)."""
    if env_override := os.environ.get("NEMO_ENV_FILE"):
        return [Path(env_override).expanduser().resolve()]

    candidates: list[Path] = [
        Path.cwd() / ".env",
        get_data_dir() / ".env",
        _REPO_ROOT / ".env",
    ]

    seen: set[Path] = set()
    unique: list[Path] = []
    for path in candidates:
        resolved = path.resolve()
        if resolved not in seen:
            seen.add(resolved)
            unique.append(resolved)
    return unique


def load_env_files() -> None:
    """Load non-empty KEY=VALUE entries from .env into os.environ without overriding."""
    for env_path in _candidate_env_files():
        try:
            if not env_path.is_file():
                continue
            lines = env_path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for raw_line in lines:
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[7:].strip()
            if "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in {'"', "'"}:
                val = val[1:-1]
            if not key or not val:
                continue
            if key not in os.environ or not os.environ[key].strip():
                os.environ[key] = val
                _ENV_LOADED_KEYS[key] = (env_path, val)


def get_data_dir() -> Path:
    """Return the persistent user data directory (%APPDATA%\\nemo)."""
    override = os.environ.get("NEMO_DATA_DIR")
    if override:
        return Path(override).expanduser().resolve()
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / APP_NAME
    return Path.home() / ".config" / APP_NAME


def get_config_path() -> Path:
    """Return the path to config.toml."""
    override = os.environ.get("NEMO_CONFIG_PATH")
    if override:
        return Path(override).expanduser().resolve()
    return get_data_dir() / "config.toml"


@dataclass
class NemoConfig:
    """Runtime configuration for Nemo."""

    base_url: str = DEFAULT_BASE_URL
    model: str = DEFAULT_MODEL
    alt_model: str = ALT_MODEL
    temperature: float = 1.0
    top_p: float = 0.95
    max_tokens: int = 8192
    reasoning_budget: int = 1024
    enable_thinking: bool = True
    max_steps: int = 80
    max_continuations: int = 2
    max_tool_chars: int = 15000
    keep_full_tool_results: int = 3
    history_char_budget: int = 60000
    rpm_limit: int = 40
    min_request_gap: float = 1.6
    mode: str = "readonly"
    approval_policy: str = "critical"  # "critical" or "strict"
    allowed_roots: list[str] = field(default_factory=list)
    allowed_hosts: list[str] = field(
        default_factory=lambda: ["clappia.com", "app.vezapp.com"]
    )
    allowed_extension_ids: list[str] = field(default_factory=list)
    chrome_profile: str = "Profile 2"
    skills_dir: str = ""
    mcp_config_path: str = ""
    command_timeout: int = 60
    max_runtime_seconds: int = 900
    web_host: str = "127.0.0.1"
    web_port: int = 8765
    web_token: str = ""

    def resolved_roots(self, fallback_dir: Path | None = None) -> list[Path]:
        """Return resolved allowed root paths, defaulting to cwd."""
        if self.allowed_roots:
            return [Path(p).expanduser().resolve() for p in self.allowed_roots]
        return [(fallback_dir or Path.cwd()).expanduser().resolve()]

    def to_safe_dict(self) -> dict[str, Any]:
        """Return config dictionary with secrets redacted."""
        data = asdict(self)
        if data.get("web_token"):
            data["web_token"] = "***redacted***"
        return data


_INT_FIELDS = {
    "max_tokens",
    "reasoning_budget",
    "max_steps",
    "max_continuations",
    "max_tool_chars",
    "keep_full_tool_results",
    "history_char_budget",
    "rpm_limit",
    "command_timeout",
    "max_runtime_seconds",
    "web_port",
}
_FLOAT_FIELDS = {"temperature", "top_p", "min_request_gap"}
_BOOL_FIELDS = {"enable_thinking"}
_LIST_FIELDS = {"allowed_roots", "allowed_hosts", "allowed_extension_ids"}
_SETTABLE_FIELDS = set(NemoConfig.__dataclass_fields__.keys()) - {"web_token"}


def _parse_bool(value: str) -> bool:
    lowered = value.strip().lower()
    if lowered in {"1", "true", "yes", "on"}:
        return True
    if lowered in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"Invalid boolean value: {value!r}")


def load_config(config_path: Path | None = None) -> NemoConfig:
    """Load configuration from config.toml and apply environment overrides."""
    load_env_files()
    path = config_path or get_config_path()
    data: dict[str, Any] = {}
    try:
        if path.exists():
            with path.open("rb") as f:
                raw = tomllib.load(f)
            if isinstance(raw, dict):
                data.update(raw)
    except OSError:
        pass

    cfg = NemoConfig()
    for key, val in data.items():
        if hasattr(cfg, key):
            setattr(cfg, key, val)

    # Environment overrides
    if env_model := (os.environ.get("NEMO_MODEL") or os.environ.get("NVIDIA_MODEL")):
        cfg.model = env_model.strip()
    if env_url := os.environ.get("NEMO_BASE_URL"):
        cfg.base_url = env_url.strip()
    if env_mode := os.environ.get("NEMO_MODE"):
        mode_val = env_mode.strip().lower()
        if mode_val in {"readonly", "edit"}:
            cfg.mode = mode_val
    if "SHOW_THINKING" in os.environ:
        cfg.enable_thinking = os.environ["SHOW_THINKING"].strip() == "1"
    if env_budget := os.environ.get("REASONING_BUDGET"):
        cfg.reasoning_budget = int(env_budget)
    if env_tokens := os.environ.get("MAX_TOKENS"):
        cfg.max_tokens = int(env_tokens)
    if env_steps := os.environ.get("MAX_STEPS"):
        cfg.max_steps = int(env_steps)
    if env_chars := os.environ.get("MAX_TOOL_CHARS"):
        cfg.max_tool_chars = int(env_chars)
    if env_profile := (os.environ.get("NEMO_CHROME_PROFILE") or os.environ.get("PW_PROFILE")):
        cfg.chrome_profile = env_profile.strip()
    if env_hosts := os.environ.get("ALLOWED_HOSTS"):
        cfg.allowed_hosts = [
            h.strip().lower() for h in env_hosts.split(",") if h.strip()
        ]

    if cfg.mode not in {"readonly", "edit"}:
        raise ValueError(f"Invalid mode {cfg.mode!r}; expected 'readonly' or 'edit'.")
    if cfg.approval_policy not in {"critical", "strict"}:
        raise ValueError(
            f"Invalid approval_policy {cfg.approval_policy!r}; expected 'critical' or 'strict'."
        )
    cfg.model = _RETIRED_MODEL_MAP.get(cfg.model, cfg.model)
    cfg.alt_model = _RETIRED_MODEL_MAP.get(cfg.alt_model, cfg.alt_model)
    return cfg


def _format_toml_value(val: Any) -> str:
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, (int, float)):
        return repr(val)
    if isinstance(val, str):
        escaped = val.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    if isinstance(val, list):
        items = ", ".join(_format_toml_value(str(item)) for item in val)
        return f"[{items}]"
    raise TypeError(f"Unsupported TOML value type: {type(val).__name__}")


def save_config(cfg: NemoConfig, config_path: Path | None = None) -> Path:
    """Persist configuration to config.toml."""
    path = config_path or get_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["# Nemo configuration file", ""]
    for key, val in asdict(cfg).items():
        lines.append(f"{key} = {_format_toml_value(val)}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def set_config_value(
    key: str, raw_value: str, config_path: Path | None = None
) -> NemoConfig:
    """Update one config key from CLI input and persist config.toml."""
    if key not in _SETTABLE_FIELDS:
        valid = ", ".join(sorted(_SETTABLE_FIELDS))
        raise ValueError(f"Unknown or non-settable config key {key!r}. Valid: {valid}")

    cfg = load_config(config_path)
    if key in _INT_FIELDS:
        parsed: Any = int(raw_value)
    elif key in _FLOAT_FIELDS:
        parsed = float(raw_value)
    elif key in _BOOL_FIELDS:
        parsed = _parse_bool(raw_value)
    elif key in _LIST_FIELDS:
        parsed = [item.strip() for item in raw_value.split(",") if item.strip()]
    else:
        parsed = raw_value.strip()

    if key == "mode" and parsed not in {"readonly", "edit"}:
        raise ValueError("mode must be 'readonly' or 'edit'")
    if key == "rpm_limit" and parsed <= 0:
        raise ValueError("rpm_limit must be positive")
    if key == "max_steps" and parsed <= 0:
        raise ValueError("max_steps must be positive")

    setattr(cfg, key, parsed)
    save_config(cfg, config_path)
    return cfg


def get_api_key() -> str | None:
    """Read NVIDIA API key from NVIDIA_API_KEY env/.env or Windows Credential Manager."""
    load_env_files()
    env_key = os.environ.get("NVIDIA_API_KEY", "").strip()
    if env_key:
        return env_key
    try:
        stored = keyring.get_password(KEYRING_SERVICE, KEYRING_USERNAME)
    except Exception:
        return None
    return stored.strip() if stored and stored.strip() else None


def get_api_key_source() -> str | None:
    """Return where the active API key comes from ('env', '.env', 'keyring', or None)."""
    load_env_files()
    env_val = os.environ.get("NVIDIA_API_KEY", "").strip()
    if env_val:
        loaded = _ENV_LOADED_KEYS.get("NVIDIA_API_KEY")
        if loaded and loaded[1] == env_val:
            return f".env ({loaded[0]})"
        return "env"
    try:
        stored = keyring.get_password(KEYRING_SERVICE, KEYRING_USERNAME)
    except Exception:
        return None
    if stored and stored.strip():
        return "keyring"
    return None


def save_api_key(api_key: str) -> None:
    """Store the NVIDIA API key in Windows Credential Manager."""
    cleaned = api_key.strip()
    if not cleaned:
        raise ValueError("API key cannot be empty.")
    keyring.set_password(KEYRING_SERVICE, KEYRING_USERNAME, cleaned)


def get_repo_root() -> Path:
    """Return the repository root directory."""
    return _REPO_ROOT


def get_mcp_config_path(cfg: NemoConfig | None = None) -> Path:
    """Return path to mcp_servers.json."""
    if env_mcp := os.environ.get("NEMO_MCP_CONFIG"):
        return Path(env_mcp).expanduser().resolve()
    if cfg and cfg.mcp_config_path:
        return Path(cfg.mcp_config_path).expanduser().resolve()
    data_cfg = get_data_dir() / "mcp_servers.json"
    try:
        if data_cfg.exists():
            return data_cfg
    except OSError:
        pass
    return _REPO_ROOT / "mcp_servers.json"


def get_skills_dirs(cfg: NemoConfig | None = None) -> list[Path]:
    """Return skill directories in load order."""
    if env_dir := os.environ.get("NEMO_SKILLS_DIR"):
        return [Path(env_dir).expanduser().resolve()]
    dirs: list[Path] = []
    if cfg and cfg.skills_dir:
        dirs.append(Path(cfg.skills_dir).expanduser().resolve())
    dirs.append(_REPO_ROOT / "skills")
    user_skills = get_data_dir() / "skills"
    if user_skills not in dirs:
        dirs.append(user_skills)
    return dirs


def delete_api_key() -> bool:
    """Remove the NVIDIA API key from Windows Credential Manager."""
    try:
        keyring.delete_password(KEYRING_SERVICE, KEYRING_USERNAME)
        return True
    except PasswordDeleteError:
        return False
