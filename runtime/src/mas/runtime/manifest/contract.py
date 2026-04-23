"""ManifestContract — plugin-based loader interface for agent and MAS manifests.

This contract follows the same pattern as ToolContract and PromptContract:
different implementations (loaders) can read different source formats while
producing the same normalized output (AgentManifest / MASManifest).

Current implementations
-----------------------
- ``AgentLoader``   — reads ``api_version: agent/v1`` YAML files
- ``JSONMASLoader``  — reads the legacy ``configs/*.json`` MAS format
- ``YAMLMASLoader``  — reads ``api_version: mas/v1`` YAML MAS manifests

Design: plugins as data loaders
---------------------------------
Manifest loading is intentionally NOT a runtime hook (no pre/post interception).
It is a pure data transformation: source bytes → typed Python objects.

A ManifestLoader is therefore a plain Python class, not a BasePlugin subclass,
to avoid entangling the manifest loading lifecycle with the agent execution
pipeline.  This keeps each concern separate:
  - Manifest system  → load declarative config into typed objects
  - Agent plugins    → govern runtime behaviour (tools, prompts, models, …)

Usage::

    from mas.runtime.manifest.contract import get_mas_loader, get_agent_loader

    mas = get_mas_loader("yaml").load_mas("mas.yaml")
    agent = get_agent_loader("yaml").load_agent("agents/sre.yaml")
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Dict, Union

from mas.runtime.manifest.agent_manifest import AgentManifest
from mas.runtime.manifest.mas_manifest import MASManifest


# ---------------------------------------------------------------------------
# Abstract loader interfaces
# ---------------------------------------------------------------------------

class AgentManifestLoader(ABC):
    """Loader that produces an AgentManifest from a source."""

    @abstractmethod
    def load_agent(self, source: Union[str, Path, Dict[str, Any]]) -> AgentManifest:
        """Load an AgentManifest from *source* (file path or raw dict)."""


class MASManifestLoader(ABC):
    """Loader that produces a MASManifest from a source."""

    @abstractmethod
    def load_mas(self, source: Union[str, Path, Dict[str, Any]]) -> MASManifest:
        """Load a MASManifest from *source* (file path or raw dict)."""


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

_AGENT_LOADERS: Dict[str, type] = {}
_MAS_LOADERS: Dict[str, type] = {}


def register_agent_loader(format_name: str, cls: type) -> None:
    """Register an AgentManifestLoader under *format_name*."""
    _AGENT_LOADERS[format_name] = cls


def register_mas_loader(format_name: str, cls: type) -> None:
    """Register a MASManifestLoader under *format_name*."""
    _MAS_LOADERS[format_name] = cls


def get_agent_loader(format_name: str = "yaml") -> AgentManifestLoader:
    """Return an AgentManifestLoader instance for *format_name*.

    Args:
        format_name: ``"yaml"`` (default) or any registered format name.
    """
    _ensure_defaults_registered()
    if format_name not in _AGENT_LOADERS:
        raise ValueError(
            f"Unknown agent manifest format: '{format_name}'. "
            f"Available: {sorted(_AGENT_LOADERS)}"
        )
    return _AGENT_LOADERS[format_name]()


def get_mas_loader(format_name: str = "json") -> MASManifestLoader:
    """Return a MASManifestLoader instance for *format_name*.

    Args:
        format_name: ``"json"`` (default, current MAS format) or any registered name.
    """
    _ensure_defaults_registered()
    if format_name not in _MAS_LOADERS:
        raise ValueError(
            f"Unknown MAS manifest format: '{format_name}'. "
            f"Available: {sorted(_MAS_LOADERS)}"
        )
    return _MAS_LOADERS[format_name]()


def _ensure_defaults_registered() -> None:
    """Lazily register the built-in loaders on first use."""
    if not _AGENT_LOADERS:
        from mas.runtime.manifest.loaders.agent_loader import AgentLoader
        register_agent_loader("yaml", AgentLoader)
    if not _MAS_LOADERS:
        from mas.runtime.manifest.loaders.json_mas import JSONMASLoader
        register_mas_loader("json", JSONMASLoader)
        from mas.runtime.manifest.loaders.yaml_mas import YAMLMASLoader
        register_mas_loader("yaml", YAMLMASLoader)
