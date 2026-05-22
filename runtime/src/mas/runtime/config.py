import json
import os
from pathlib import Path


def load_config(config_path: str) -> dict:
    """Load MAS config as a plain dict to keep the skeleton lightweight."""
    path = Path(config_path)
    if not path.exists():
        raise FileNotFoundError(f"Config not found: {config_path}")
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def load_config_from_dir(config_dir: str, scenario: str) -> dict:
    """Load a scenario config from a directory."""
    path = Path(config_dir) / f"{scenario}.json"
    if not path.exists():
        raise FileNotFoundError(f"Scenario config not found: {path}")
    return load_config(str(path))


def resolve_scenario_env(env_key: str = "MAS_SCENARIO") -> str | None:
    """Return scenario name from environment, if set."""
    value = os.getenv(env_key)
    if value:
        return value.strip()
    return None


def load_env_file(path: str, override: bool = False) -> None:
    """Load KEY=VALUE pairs from a bash-style env file into os.environ."""
    env_path = Path(os.path.expanduser(path))
    if not env_path.exists():
        return
    with env_path.open("r", encoding="utf-8") as handle:
        for raw_line in handle:
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[len("export "):].strip()
            if "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip()
            # Remove surrounding quotes (single or double) if matched
            if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
                value = value[1:-1]
            if not override and key in os.environ:
                continue
            os.environ[key] = value


def resolve_env_file_path() -> str | None:
    """Return env file path if configured or present."""
    env_path = os.getenv("MAS_ENV_FILE")
    if env_path:
        return env_path
    default_path = os.path.expanduser("~/.secrets/mas")
    if Path(default_path).exists():
        return default_path
    return None


def resolve_ref(base_dir: Path, ref: str) -> Path:
    """Resolve artifact references relative to the config file."""
    ref_path = Path(ref)
    if ref_path.is_absolute():
        return ref_path
    return base_dir / ref_path
