"""Workspace-level configuration file support for mas-framework CLIs.

Any project directory can place a ``mas-workspace.yaml`` alongside its
``mas.yaml`` to declare per-tool CLI defaults.  The file is found
discovered in this order:

1. ``MAS_WORKSPACE_ROOT`` — when set (e.g. Docker ``/workspace`` mount), load
   ``mas-workspace.yaml`` from that directory before any other location.
2. Walk up from the current working directory (stops at the nearest ``.git``
   root or filesystem root).
3. Global fallback at ``~/.mas/mas-workspace.yaml`` (only when step 1 did not
   apply).

Format::

    # mas-workspace.yaml

    # Optional: named roots for infra manifest libraries.  Paths are resolved
    # relative to this file's directory.  Flavours then use  ``lib:sub/path``
    # in infra_refs instead of fragile relative paths.
    manifest_libraries:
      team: config/infra   # team:base  → config/infra/base.yaml
                             # team:apps/my-bundle → config/infra/apps/aether-bundle.yaml

    # Optional: extra Python paths loaded before any tool runs (editable installs,
    # local libraries not yet packaged).  Resolved relative to this file.
    libraries:
      - ../../my-local-lib

    mas_ctl:
      manifest: mas.yaml      # resolved relative to this file's directory
      flavour: local          # name resolved to flavours/<name>.yaml nearby
      scenario: baseline      # default scenario overlay
      env: .env               # secrets file (gitignored); resolved relative to this file
      infra: team:base   # infra reference — uses manifest_libraries above
      runs_dir: ~/experiments/my-project  # root for run session folders (outside git)

    mas.lab:
      manifest: mas.yaml      # resolved relative to this file's directory
      flavour: local          # same flavour resolution as mas_ctl
      scenario: baseline      # default scenario for check-run and demo
      use_case: sre-triage    # default use-case name for ``mas-lab demo``
      demo_port: 8088         # UI server port for ``mas-lab demo``
      report: results.json    # default report output path for ``mas-lab check-run``
      infra: team:base
      runs_dir: ~/experiments/my-project  # same root for benchmark runs
      # Ordered list of directories where ``mas-lab demo`` searches for named
      # use cases.  Paths are resolved relative to this file's directory;
      # ``~`` is expanded.  The ``~/.mas-lab/config.yaml`` global file accepts
      # the same key.  A folder named ``<name>.lab`` is preferred over ``<name>``.
      example_paths:
        - cognitive-mas/examples    # named examples (legacy layout)
        - examples                    # .lab folders at the top level

    mas.runtime:
      flavour: local

Rules:

* Only **non-secret** defaults belong here (proxy URLs, model names, scenario
  names, relative paths).  Secrets (API keys, tokens) must remain in ``.env``
  files or environment variables — the ``env`` key above points to the *path*
  of that file, not to the secrets themselves.
* Path values are resolved relative to the directory that contains
  ``mas-workspace.yaml``, making the config portable as long as the project
  structure is intact.
* The file is completely optional — if absent, each tool falls back to its
  own hard-coded defaults.
* Every field is individually optional; list only the keys you want to
  override.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Optional

_FILENAME = "mas-workspace.yaml"


def _global_config_path() -> Path:
    """Return the global workspace config path (evaluated at call time)."""
    return Path.home() / ".mas" / _FILENAME


class WorkspaceConfig:
    """Thin wrapper around a loaded ``mas-workspace.yaml``.

    Usage::

        ws = WorkspaceConfig.load()             # discover from CWD
        manifest = ws.resolve_path("mas_ctl", "manifest")  # → Path or None
        flavour  = ws.get("mas_ctl", "flavour", "local")   # → str
    """

    def __init__(self, data: dict, config_path: Optional[Path] = None):
        self._data = data
        self._path = config_path  # directory containing the file

    # ------------------------------------------------------------------
    # Construction
    # ------------------------------------------------------------------

    @classmethod
    def load(cls, start: Optional[Path] = None) -> "WorkspaceConfig":
        """Discover and load ``mas-workspace.yaml`` walking up from *start*.

        When no file is found an empty (no-op) config is returned — callers
        can always call ``get()`` / ``resolve_path()`` without a None check.
        """
        path = _find_config(start or Path.cwd())
        if path is None:
            return cls({})
        try:
            import yaml
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except Exception:
            return cls({})
        return cls(data, path.parent)

    # ------------------------------------------------------------------
    # Accessors
    # ------------------------------------------------------------------

    def get(self, tool: str, key: str, fallback: Any = None) -> Any:
        """Return a per-tool default value.

        Args:
            tool: section name — ``mas_ctl``, ``mas.lab``, or
                  ``mas.runtime``.
            key:  field name within that section.
            fallback: value returned when the key is absent.
        """
        return self._data.get(tool, {}).get(key, fallback)

    def resolve_path(self, tool: str, key: str) -> Optional[Path]:
        """Return a path value resolved relative to the config file's directory.

        Returns ``None`` when the key is absent or the config was not loaded
        from a file.
        """
        raw = self.get(tool, key)
        if raw is None or self._path is None:
            return None
        p = Path(raw)
        if p.is_absolute():
            return p
        return (self._path / p).resolve()

    @property
    def found(self) -> bool:
        """True when a ``mas-workspace.yaml`` was actually discovered."""
        return self._path is not None

    def __repr__(self) -> str:
        loc = str(self._path) if self._path else "<not found>"
        return f"WorkspaceConfig({loc})"


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------

def _walk_for_config(root: Path) -> Optional[Path]:
    """Walk up from *root* looking for ``mas-workspace.yaml``."""
    current = root.resolve()
    for directory in [current, *current.parents]:
        candidate = directory / _FILENAME
        if candidate.exists():
            return candidate
        if (directory / ".git").exists():
            break
    return None


def _find_config(start: Path) -> Optional[Path]:
    """Discover ``mas-workspace.yaml`` (mounted workspace > CWD walk > ~/.mas)."""
    explicit = os.environ.get("MAS_WORKSPACE_ROOT", "").strip()
    if explicit:
        found = _walk_for_config(Path(explicit).expanduser())
        if found is not None:
            return found
        # Explicit root set (Docker) — do not fall back to ~/.mas on the host.
        return None

    found = _walk_for_config(start)
    if found is not None:
        return found

    _global = _global_config_path()
    if _global.exists():
        return _global
    return None
