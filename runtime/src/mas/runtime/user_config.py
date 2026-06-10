"""User configuration management for MAS runtime.

Provides a unified configuration system via ~/.mas/config.yaml that references
library bundles by ID instead of copying manifest files.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import yaml

logger = logging.getLogger(__name__)


@dataclass
class UserConfig:
    """User-level configuration for MAS runtime.
    
    Loaded from ~/.mas/config.yaml. If the file doesn't exist, uses defaults.
    
    Example config file:
    
        apiVersion: mas.config/v1
        kind: UserConfig
        
        # Default infra bundle (resolved via library entry points)
        default_infra: standard:production
        
        # Optional: override default directories
        runs_dir: ~/.mas/runs
        cache_dir: ~/.mas/cache
        labs_dir: ~/.mas/labs
    """
    
    # Default infra bundle reference (format: "library:bundle-id")
    default_infra: Optional[str] = None
    
    # Directory overrides
    runs_dir: Path = field(default_factory=lambda: Path.home() / ".mas" / "runs")
    cache_dir: Path = field(default_factory=lambda: Path.home() / ".mas" / "cache")
    labs_dir: Path = field(default_factory=lambda: Path.home() / ".mas" / "labs")
    
    # Internal: track if config file exists
    _config_exists: bool = False
    
    @classmethod
    def load(cls) -> "UserConfig":
        """Load user config from ~/.mas/config.yaml.
        
        If the file doesn't exist, returns default configuration.
        Automatically runs migration on first load if needed.
        """
        config_path = Path.home() / ".mas" / "config.yaml"
        
        # Check if migration is needed (old directories exist but new config doesn't)
        if not config_path.exists():
            from mas.runtime.migration import run_migration_if_needed
            run_migration_if_needed()
        
        # Now load config (may have been created by migration)
        if not config_path.exists():
            logger.debug("No user config found at %s, using defaults", config_path)
            return cls()
        
        logger.debug("Loading user config from %s", config_path)
        
        try:
            with open(config_path) as f:
                data = yaml.safe_load(f) or {}
            
            # Extract directories with defaults
            runs_dir = data.get("runs_dir")
            cache_dir = data.get("cache_dir")
            labs_dir = data.get("labs_dir")
            
            return cls(
                default_infra=data.get("default_infra"),
                runs_dir=Path(runs_dir).expanduser() if runs_dir else cls.runs_dir,
                cache_dir=Path(cache_dir).expanduser() if cache_dir else cls.cache_dir,
                labs_dir=Path(labs_dir).expanduser() if labs_dir else cls.labs_dir,
                _config_exists=True,
            )
        except Exception as e:
            logger.error("Failed to load user config from %s: %s", config_path, e)
            logger.info("Using default configuration")
            return cls()
    
    def save(self) -> None:
        """Save current configuration to ~/.mas/config.yaml."""
        config_path = Path.home() / ".mas" / "config.yaml"
        config_path.parent.mkdir(parents=True, exist_ok=True)
        
        data = {
            "apiVersion": "mas.config/v1",
            "kind": "UserConfig",
        }
        
        if self.default_infra:
            data["default_infra"] = self.default_infra
        
        # Only save directory overrides if they differ from defaults
        default = UserConfig()
        if self.runs_dir != default.runs_dir:
            data["runs_dir"] = str(self.runs_dir)
        if self.cache_dir != default.cache_dir:
            data["cache_dir"] = str(self.cache_dir)
        if self.labs_dir != default.labs_dir:
            data["labs_dir"] = str(self.labs_dir)
        
        with open(config_path, "w") as f:
            yaml.dump(data, f, default_flow_style=False, sort_keys=False)
        
        logger.info("Saved user config to %s", config_path)
    
    @property
    def config_path(self) -> Path:
        """Path to the config file."""
        return Path.home() / ".mas" / "config.yaml"
    
    def ensure_directories(self) -> None:
        """Create all configured directories if they don't exist."""
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.labs_dir.mkdir(parents=True, exist_ok=True)
        
        # Create cache subdirectories
        (self.cache_dir / "traces").mkdir(exist_ok=True)
        (self.cache_dir / "agents").mkdir(exist_ok=True)
        (self.cache_dir / "artifacts").mkdir(exist_ok=True)


# Global singleton (lazy-loaded)
_user_config: Optional[UserConfig] = None


def get_user_config() -> UserConfig:
    """Get the global user configuration (singleton).
    
    Loads from ~/.mas/config.yaml on first call, then caches.
    """
    global _user_config
    if _user_config is None:
        _user_config = UserConfig.load()
    return _user_config


def reset_user_config() -> None:
    """Reset the cached user config (useful for tests)."""
    global _user_config
    _user_config = None
