"""Secret provider abstraction — resolve named credentials at runtime.

Decouples credential resolution from environment variable assumptions.
Three built-in providers:

  env    (default) — os.getenv(name); same as the hard-coded behaviour before
  file   — reads a YAML or ``.env`` file on disk and looks up the key by name
  vault  — stub; raises NotImplementedError (implement with hvac or requests)

Usage in code
-------------
    from mas.runtime.secrets import resolve_secret

    api_key = resolve_secret("OPENAI_API_KEY")   # uses current global provider

Switching provider (e.g. during startup from a FlavourManifest)
---------------------------------------------------------------
    from mas.runtime.secrets import set_provider, FileSecretProvider
    set_provider(FileSecretProvider("~/.secrets/mas-tokens.yaml"))

Declarative configuration (loaded automatically from InfraManifest when
the flavour includes a ``kind: SecretsProvider`` block)
--------------------------------------------------------------------
    # infrastructure/secrets-provider.yaml
    api_version: infra/v1
    kind: SecretsProvider
    spec:
      provider: file
      params:
        path: ~/.secrets/mas-tokens.yaml

Factory
-------
    provider = SecretProvider.from_config({"provider": "file", "params": {"path": "..."}})
"""
from __future__ import annotations

import logging
import os
import threading
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Abstract base
# ---------------------------------------------------------------------------

class SecretProvider(ABC):
    """Resolve a secret by its *key name* (typically an env-var name)."""

    @abstractmethod
    def resolve(self, key_name: str) -> str:
        """Return the secret value for *key_name*, or empty string if absent."""
        ...

    @classmethod
    def from_config(cls, config: Dict[str, Any]) -> "SecretProvider":
        """Build a SecretProvider from a config dict.

        ``config`` shape::
            {
              "provider": "env" | "file" | "vault",
              "params": { ... }          # provider-specific
            }
        """
        provider_type = (config.get("provider") or "env").lower()
        params = config.get("params") or {}

        if provider_type == "env":
            return EnvSecretProvider()
        if provider_type == "file":
            path = params.get("path", "")
            if not path:
                raise ValueError("SecretsProvider file: 'params.path' is required")
            return FileSecretProvider(path)
        if provider_type == "vault":
            return VaultSecretProvider(
                address=params.get("address", ""),
                mount=params.get("mount", "secret"),
                path_prefix=params.get("path_prefix", ""),
            )
        raise ValueError(f"Unknown secret provider type: {provider_type!r}")


# ---------------------------------------------------------------------------
# Concrete implementations
# ---------------------------------------------------------------------------

class EnvSecretProvider(SecretProvider):
    """Resolve secrets from environment variables (default behaviour)."""

    def resolve(self, key_name: str) -> str:
        return os.getenv(key_name, "")

    def __repr__(self) -> str:
        return "EnvSecretProvider()"


class FileSecretProvider(SecretProvider):
    """Resolve secrets from a YAML or ``.env`` file on disk.

    File format options
    -------------------
    YAML (recommended)::

        OPENAI_API_KEY: sk-...
        AETHER_API_KEY: abc123

    ``.env`` (key=value, ``#`` comments, quoted values stripped)::

        OPENAI_API_KEY=sk-...
        # comment
        AETHER_API_KEY="abc123"

    The file is loaded once on first use and cached in memory.
    """

    def __init__(self, path: str) -> None:
        self._path = Path(path).expanduser()
        self._cache: Optional[Dict[str, str]] = None

    def _load(self) -> Dict[str, str]:
        if self._cache is not None:
            return self._cache
        if not self._path.exists():
            logger.warning("[FileSecretProvider] file not found: %s", self._path)
            self._cache = {}
            return self._cache
        text = self._path.read_text(encoding="utf-8")
        if self._path.suffix in (".yaml", ".yml"):
            try:
                import yaml
                raw = yaml.safe_load(text) or {}
                self._cache = {k: str(v) for k, v in raw.items()}
            except Exception as exc:
                logger.error("[FileSecretProvider] YAML parse error in %s: %s", self._path, exc)
                self._cache = {}
        else:
            # .env or plain key=value
            result: Dict[str, str] = {}
            for line in text.splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if "=" in line:
                    k, _, v = line.partition("=")
                    result[k.strip()] = v.strip().strip("\"'")
            self._cache = result
        logger.debug("[FileSecretProvider] loaded %d keys from %s", len(self._cache), self._path)
        return self._cache

    def resolve(self, key_name: str) -> str:
        return self._load().get(key_name, "")

    def __repr__(self) -> str:
        return f"FileSecretProvider({self._path})"


class VaultSecretProvider(SecretProvider):
    """Vault secret provider stub — implements the interface, not yet functional.

    Install ``hvac`` and replace the body of ``resolve()`` with a real
    Vault API call to activate.
    """

    def __init__(self, address: str, mount: str = "secret", path_prefix: str = "") -> None:
        self._address = address
        self._mount = mount
        self._path_prefix = path_prefix

    def resolve(self, key_name: str) -> str:
        raise NotImplementedError(
            f"VaultSecretProvider is not yet implemented. "
            f"Install hvac and implement resolve() for vault at {self._address}. "
            f"Key requested: {key_name!r}"
        )

    def __repr__(self) -> str:
        return f"VaultSecretProvider(address={self._address!r}, mount={self._mount!r})"


# ---------------------------------------------------------------------------
# Module-level singleton
# ---------------------------------------------------------------------------

_lock = threading.Lock()
_provider: SecretProvider = EnvSecretProvider()


def get_provider() -> SecretProvider:
    """Return the current global secret provider."""
    with _lock:
        return _provider


def set_provider(provider: SecretProvider) -> None:
    """Replace the global secret provider.

    Call this during application startup (e.g. when loading FlavourManifest)
    to switch from the default EnvSecretProvider to a file or vault backend.
    """
    global _provider
    with _lock:
        logger.info("[secrets] provider switched to %r", provider)
        _provider = provider


def resolve_secret(key_name: str) -> str:
    """Resolve *key_name* using the current global provider.

    Drop-in replacement for ``os.getenv(key_name, "")``.
    """
    with _lock:
        return _provider.resolve(key_name)
