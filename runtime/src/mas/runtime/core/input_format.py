"""Input format detection — identify what kind of input a path represents.

Used by both ``agent-runtime run-agent`` and ``mas-ctl run-mas`` to auto-detect
the type of input provided (file, directory, OpenClaw workspace, etc.) and route
to the correct loading pipeline.

Supported formats
-----------------
+--------------------+------------------------------------------------------------+
| Format             | Detection heuristic                                        |
+====================+============================================================+
| ``openclaw``       | Directory with ``agents/`` subdir & OC signature files     |
| ``mas-yaml``       | YAML file with ``kind: MAS`` or ``agents:`` key            |
| ``agent-yaml``     | YAML file with ``kind: Agent`` or ``spec.role`` key        |
| ``agent-md``       | Markdown file with YAML frontmatter (``---`` header)       |
| ``legacy-json``    | JSON file (legacy MAS scenario config)                     |
| ``mas-directory``  | Directory containing ``mas.yaml`` / ``mas.yml``            |
| ``agent-directory``| Directory containing ``AGENT.md`` / ``agent.yaml``         |
+--------------------+------------------------------------------------------------+
"""

from __future__ import annotations

import json
import logging
from enum import Enum
from pathlib import Path
from typing import NamedTuple, Optional

logger = logging.getLogger(__name__)


class InputFormat(str, Enum):
    """Recognized input formats for MAS / agent loading."""

    AUTO = "auto"
    OPENCLAW_WORKSPACE = "openclaw"
    MAS_YAML = "mas-yaml"
    MAS_DIRECTORY = "mas-directory"
    AGENT_YAML = "agent-yaml"
    AGENT_MARKDOWN = "agent-md"
    AGENT_DIRECTORY = "agent-directory"
    LEGACY_JSON = "legacy-json"


class DetectionResult(NamedTuple):
    """Result of input format detection."""

    format: InputFormat
    resolved_path: Path
    """The canonical path to load from.

    For directories this is the directory itself; for files it is the
    file path.  When the input was a directory and a manifest file was
    found inside it, ``resolved_path`` points to that file.
    """

    detail: str
    """Human-readable description of what was detected."""


def detect_input_format(
    path: Path,
    *,
    hint: InputFormat = InputFormat.AUTO,
) -> DetectionResult:
    """Detect the input format of *path*.

    Parameters
    ----------
    path:
        Filesystem path (file or directory) to inspect.
    hint:
        When not ``AUTO``, skip heuristic detection and validate that *path*
        is compatible with the requested format.

    Returns
    -------
    DetectionResult
        Includes the detected format, the canonical path to pass into the
        appropriate loader, and a human-readable explanation.

    Raises
    ------
    FileNotFoundError
        If *path* does not exist.
    ValueError
        If *hint* is set but *path* is incompatible with that format.
    """
    path = Path(path).expanduser().resolve()

    if not path.exists():
        raise FileNotFoundError(f"Input path does not exist: {path}")

    # ── Explicit hint (non-AUTO) ──────────────────────────────────────────
    if hint is not InputFormat.AUTO:
        return _validate_hint(path, hint)

    # ── AUTO detection ────────────────────────────────────────────────────
    if path.is_dir():
        return _detect_directory(path)
    return _detect_file(path)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _validate_hint(path: Path, hint: InputFormat) -> DetectionResult:
    """Validate that *path* matches the explicit *hint* format."""
    if hint == InputFormat.OPENCLAW_WORKSPACE:
        if not path.is_dir():
            raise ValueError(f"Expected directory for openclaw format, got file: {path}")
        from mas.library.openclaw.oc_workspace_loader import is_openclaw_workspace
        if not is_openclaw_workspace(path):
            raise ValueError(
                f"Directory does not look like an OpenClaw workspace "
                f"(no agents/ sub-directory with signature files): {path}"
            )
        return DetectionResult(InputFormat.OPENCLAW_WORKSPACE, path, f"OpenClaw workspace (explicit): {path}")

    if hint == InputFormat.MAS_DIRECTORY:
        if not path.is_dir():
            raise ValueError(f"Expected directory for mas-directory format, got file: {path}")
        mas_yaml = _find_mas_yaml(path)
        if mas_yaml is None:
            raise ValueError(f"No mas.yaml found in directory: {path}")
        return DetectionResult(InputFormat.MAS_DIRECTORY, mas_yaml, f"MAS directory (explicit): {mas_yaml}")

    if hint == InputFormat.AGENT_DIRECTORY:
        if not path.is_dir():
            raise ValueError(f"Expected directory for agent-directory format, got file: {path}")
        return DetectionResult(InputFormat.AGENT_DIRECTORY, path, f"Agent directory (explicit): {path}")

    if hint == InputFormat.MAS_YAML:
        if not path.is_file():
            raise ValueError(f"Expected file for mas-yaml format: {path}")
        return DetectionResult(InputFormat.MAS_YAML, path, f"MAS YAML (explicit): {path}")

    if hint == InputFormat.AGENT_YAML:
        if not path.is_file():
            raise ValueError(f"Expected file for agent-yaml format: {path}")
        return DetectionResult(InputFormat.AGENT_YAML, path, f"Agent YAML (explicit): {path}")

    if hint == InputFormat.AGENT_MARKDOWN:
        if not path.is_file():
            raise ValueError(f"Expected file for agent-md format: {path}")
        return DetectionResult(InputFormat.AGENT_MARKDOWN, path, f"Agent markdown (explicit): {path}")

    if hint == InputFormat.LEGACY_JSON:
        if not path.is_file():
            raise ValueError(f"Expected file for legacy-json format: {path}")
        return DetectionResult(InputFormat.LEGACY_JSON, path, f"Legacy JSON (explicit): {path}")

    # Shouldn't reach here
    return DetectionResult(hint, path, f"{hint.value} (explicit): {path}")


def _detect_directory(path: Path) -> DetectionResult:
    """Auto-detect format when *path* is a directory."""
    # 1. OpenClaw workspace? (agents/ + signature files)
    from mas.library.openclaw.oc_workspace_loader import is_openclaw_workspace
    if is_openclaw_workspace(path):
        return DetectionResult(
            InputFormat.OPENCLAW_WORKSPACE,
            path,
            f"Auto-detected OpenClaw workspace: {path}",
        )

    # 2. MAS project directory? (contains mas.yaml)
    mas_yaml = _find_mas_yaml(path)
    if mas_yaml is not None:
        return DetectionResult(
            InputFormat.MAS_DIRECTORY,
            mas_yaml,
            f"Auto-detected MAS directory: {mas_yaml}",
        )

    # 3. Agent directory? (contains AGENT.md, agent.yaml, etc.)
    agent_candidates = [
        path / "AGENT.md",
        path / "agent.md",
        path / "agent.yaml",
        path / "metadata" / "agent.md",
        path / "metadata" / "agent.yaml",
    ]
    for c in agent_candidates:
        if c.is_file():
            return DetectionResult(
                InputFormat.AGENT_DIRECTORY,
                path,
                f"Auto-detected agent directory (found {c.name}): {path}",
            )

    raise ValueError(
        f"Cannot auto-detect input format for directory: {path}. "
        f"Expected an OpenClaw workspace (agents/), a MAS project (mas.yaml), "
        f"or an agent directory (AGENT.md / agent.yaml)."
    )


def _detect_file(path: Path) -> DetectionResult:
    """Auto-detect format when *path* is a file."""
    suffix = path.suffix.lower()

    # JSON → legacy config
    if suffix == ".json":
        return DetectionResult(
            InputFormat.LEGACY_JSON,
            path,
            f"Auto-detected legacy JSON config: {path.name}",
        )

    # Markdown → agent markdown with frontmatter
    if suffix == ".md":
        return DetectionResult(
            InputFormat.AGENT_MARKDOWN,
            path,
            f"Auto-detected agent markdown: {path.name}",
        )

    # YAML → inspect content to determine MAS vs Agent
    if suffix in (".yaml", ".yml"):
        return _detect_yaml_kind(path)

    raise ValueError(
        f"Cannot auto-detect input format for file: {path}. "
        f"Expected .yaml, .yml, .json, or .md extension."
    )


def _detect_yaml_kind(path: Path) -> DetectionResult:
    """Distinguish MAS YAML from Agent YAML by inspecting content."""
    try:
        import yaml
        with open(path, "r", encoding="utf-8") as f:
            doc = yaml.safe_load(f)
    except Exception:
        # If we can't parse it, assume MAS YAML (the runner will report the error)
        return DetectionResult(InputFormat.MAS_YAML, path, f"YAML (unparseable, assuming MAS): {path.name}")

    if not isinstance(doc, dict):
        return DetectionResult(InputFormat.MAS_YAML, path, f"YAML (non-dict, assuming MAS): {path.name}")

    kind = doc.get("kind", "").lower()

    if kind == "mas":
        return DetectionResult(InputFormat.MAS_YAML, path, f"Auto-detected MAS YAML (kind: MAS): {path.name}")

    if kind == "agent":
        return DetectionResult(InputFormat.AGENT_YAML, path, f"Auto-detected Agent YAML (kind: Agent): {path.name}")

    # Heuristic: presence of "agents:" key (with list of agent configs) → MAS
    if "agents" in doc and isinstance(doc.get("agents"), (list, dict)):
        return DetectionResult(InputFormat.MAS_YAML, path, f"Auto-detected MAS YAML (has agents key): {path.name}")

    # Heuristic: has spec.role → Agent
    spec = doc.get("spec", {})
    if isinstance(spec, dict) and "role" in spec:
        return DetectionResult(InputFormat.AGENT_YAML, path, f"Auto-detected Agent YAML (has spec.role): {path.name}")

    # Default for YAML with mas.yaml-like name
    if path.stem.lower() in ("mas", "mas-config"):
        return DetectionResult(InputFormat.MAS_YAML, path, f"Auto-detected MAS YAML (filename): {path.name}")

    # Default: agent YAML (single agent manifest is the common form)
    return DetectionResult(InputFormat.AGENT_YAML, path, f"YAML (defaulting to Agent): {path.name}")


def _find_mas_yaml(directory: Path) -> Optional[Path]:
    """Look for a MAS manifest in *directory*."""
    for name in ("mas.yaml", "mas.yml"):
        candidate = directory / name
        if candidate.is_file():
            return candidate
    return None
