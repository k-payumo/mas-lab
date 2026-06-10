"""Schema for ``mas-workspace.yaml`` — CLI configuration file.

``mas-workspace.yaml`` is not a YAML manifest in the OASF sense (it has no
``api_version`` / ``kind``).  It stores per-project CLI defaults for
``mas-ctl`` and ``mas-lab``, discovered automatically from the working
directory upward.

Reference: ``docs/manifests/mas-manifest-reference.md # mas-workspace.yaml``
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

# ---------------------------------------------------------------------------
# mas_ctl section
# ---------------------------------------------------------------------------


@dataclass
class MasCtlConfig:
    """``mas_ctl:`` block — defaults for ``mas-ctl`` commands."""

    manifest: str = "mas.yaml"
    """MAS entry manifest path, relative to this file."""

    flavour: str = "local"
    """Default flavour name (stem of a file in ``flavours/``).
    ``local`` → real LLM via proxy (default).
    ``mock`` → offline testing only (no API key required).  Must be set explicitly."""

    scenario: str = "baseline"
    """Default overlay stem (e.g. ``baseline``, ``full``).
    Resolved to ``overlays/<scenario>.yaml`` relative to the manifest."""

    env: str = ".env.local"
    """Path to the secrets file (gitignored).  Relative to this workspace file."""

    runs_dir: str = "logs/"
    """Root directory for run session outputs.
    Falls back to ``~/.mas-lab/runs/<mas_id>/`` when absent or empty."""

    patches: List[str] = field(default_factory=list)
    """Ordered list of patch names or paths applied before every run.
    Workspace defaults are prepended; ``--patch`` CLI flags are appended.

    Example::

        mas_ctl:
          patches:
            - observe-sdk          # named patch from mas-library-standard
            - patches/my-patch.yaml  # path relative to this file
    """

    infra: Optional[str] = None
    """Optional infra bundle name or path that overrides the flavour's
    ``infra_refs``.  Useful when the same flavour must point at a different
    tool registry in different environments."""

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "MasCtlConfig":
        raw_patches = data.get("patches") or []
        return cls(
            manifest=data.get("manifest", "mas.yaml"),
            flavour=data.get("flavour", "local"),
            scenario=data.get("scenario", "baseline"),
            env=data.get("env", ".env.local"),
            runs_dir=data.get("runs_dir", "logs/"),
            patches=[raw_patches] if isinstance(raw_patches, str) else list(raw_patches),
            infra=data.get("infra") or None,
        )


# ---------------------------------------------------------------------------
# mas_lab section
# ---------------------------------------------------------------------------


@dataclass
class MasLabConfig:
    """``mas_lab:`` block — defaults for ``mas-lab`` commands.

    Optional.  When absent, ``mas-lab`` falls back to ``mas_ctl`` values
    where applicable.
    """

    manifest: str = "mas.yaml"
    flavour: str = "local"
    benchmark_flavour: str = "local-benchmark"
    """Flavour used by ``mas-lab benchmark run``."""

    scenario: str = "baseline"
    use_case: str = ""
    """Use-case label for ``mas-lab demo`` discovery.
    Resolved against ``<workspace>/configs/`` or ``examples/<use_case>/configs/``."""

    demo_port: int = 8088
    """Port for the ``mas-lab demo`` UI server."""

    report: str = "results.json"
    """Default output file for ``mas-lab check-run``."""

    patches: List[str] = field(default_factory=list)
    """Ordered list of patch names or paths applied before every check-run.
    Same resolution as ``mas_ctl.patches``."""

    infra: Optional[str] = None
    """Optional infra bundle override (name or path)."""

    labs_search_paths: List[str] = field(default_factory=lambda: ["labs"])
    """Directories (relative to workspace root) scanned for ``*.lab`` libraries."""

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "MasLabConfig":
        raw_patches = data.get("patches") or []
        raw_labs_paths = data.get("labs_search_paths") or ["labs"]
        return cls(
            manifest=data.get("manifest", "mas.yaml"),
            flavour=data.get("flavour", "local"),
            benchmark_flavour=data.get("benchmark_flavour", "local-benchmark"),
            scenario=data.get("scenario", "baseline"),
            use_case=data.get("use_case", ""),
            demo_port=int(data.get("demo_port", 8088)),
            report=data.get("report", "results.json"),
            patches=[raw_patches] if isinstance(raw_patches, str) else list(raw_patches),
            infra=data.get("infra") or None,
            labs_search_paths=(
                [raw_labs_paths] if isinstance(raw_labs_paths, str) else list(raw_labs_paths)
            ),
        )


# ---------------------------------------------------------------------------
# defaults section (logical agent defaults)
# ---------------------------------------------------------------------------


@dataclass
class WorkspaceDefaults:
    """``defaults:`` block — logical agent defaults for this workspace.

    These are application-level choices (which model, which design pattern),
    not infrastructure coordinates.  Override in ``mas-workspace.yaml``::

        defaults:
          model: gpt-4o-mini
          design_pattern: react
    """

    model: str = "gpt-4o-mini"
    design_pattern: str = "react"

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "WorkspaceDefaults":
        if not data:
            return cls()
        return cls(
            model=data.get("model", "gpt-4o-mini"),
            design_pattern=data.get("design_pattern", "react"),
        )


# ---------------------------------------------------------------------------
# Top-level document
# ---------------------------------------------------------------------------


@dataclass
class WorkspaceDocument:
    """Parsed ``mas-workspace.yaml`` document.

    Unlike OASF manifests, this file has no ``api_version`` / ``kind``.
    It is discovered by ``mas-ctl`` and ``mas-lab`` walking up from the
    current working directory to the git root.

    Usage::

        import yaml
        from mas.runtime.manifest.schema import WorkspaceDocument

        with open("mas-workspace.yaml") as f:
            doc = WorkspaceDocument.from_dict(yaml.safe_load(f))
        print(doc.mas_ctl.flavour)    # "mock"
        print(doc.mas_ctl.runs_dir)   # "logs/"
    """

    mas_ctl: MasCtlConfig = field(default_factory=MasCtlConfig)
    mas_lab: MasLabConfig = field(default_factory=MasLabConfig)
    defaults: WorkspaceDefaults = field(default_factory=WorkspaceDefaults)

    manifest_libraries: Dict[str, str] = field(default_factory=dict)
    """Library alias → relative path mapping.  Used to resolve ``lib:sub/path``
    references in ``flavour.spec.infra_refs``.

    Example::

        manifest_libraries:
          team: ../../../config/infra
    """

    infra_refs: List[str] = field(default_factory=list)
    """Default infrastructure references for all commands in this workspace.

    Each entry is resolved by :func:`resolve_infra_ref_to_manifest`:

    * ``http://`` or ``https://`` — inline LLM endpoint URL (no YAML file).
      ``http://localhost:11434/v1`` → Ollama, ``https://api.openai.com/v1`` → OpenAI.
    * ``lib:name`` (e.g. ``claris:llm-proxy``) — bundle from an installed library.
      Any library that registers a ``mas.runtime.manifest_libraries`` entry point
      is auto-discovered when installed in editable mode (``uv pip install -e``).
    * ``path/to/file.yaml`` — relative to the workspace file location.

    CLI ``--infra-ref`` flags are **appended** to this list (workspace defaults
    first, then CLI overrides).  The merged list is applied in order — later
    entries win on conflicting fields (``proxy.api_base``, ``models.defaults``).

    When multiple libraries are installed, the one listed here (or passed on the
    CLI) takes precedence.  When none is listed, the flavour's own auto-discovery
    (``flavours/../infra/*.yaml``) is used as a fallback.

    Example::

        infra_refs:
          - claris:llm-proxy        # Cisco team library (must be installed)
          # - http://localhost:11434/v1  # or inline Ollama for local testing
    """

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "WorkspaceDocument":
        ctller_raw = data.get("mas_ctl", {}) or {}
        lab_raw = data.get("mas_lab", {}) or {}
        raw_infra_refs = data.get("infra_refs") or []
        return cls(
            mas_ctl=MasCtlConfig.from_dict(ctller_raw),
            mas_lab=MasLabConfig.from_dict(lab_raw),
            defaults=WorkspaceDefaults.from_dict(data.get("defaults") or {}),
            manifest_libraries=data.get("manifest_libraries", {}),
            infra_refs=[raw_infra_refs] if isinstance(raw_infra_refs, str) else list(raw_infra_refs),
        )
