"""mas-lab manifest validator — two-layer validation for experiment/pipeline/lab-config YAML.

Two layers of validation are enforced in order:

  1. **JSON Schema validation** (raises in strict mode, warns otherwise):
     The document is validated against the JSON Schema Draft-07 YAML file
     co-located with this module in ``manifests/schema/``::

         mas-lab/bench/src/mas/lab/manifests/schema/experiment.schema.yaml
         mas-lab/bench/src/mas/lab/manifests/schema/pipeline.schema.yaml
         mas-lab/bench/src/mas/lab/manifests/schema/lab-config.schema.yaml

     This catches unknown fields (``additionalProperties: false``), wrong
     types, missing required keys, and invalid enum values.

  2. **Reference availability** (raises in strict mode, warns otherwise):
     Paths referenced in the document (``mas.manifest``, ``dataset.path``,
     scenario overlay files) must exist on disk, resolved relative to the
     manifest's own directory.
     Disabled via ``MAS_LAB_MANIFEST_RESOLVE_REFS=0`` or when no ``base_dir``
     is provided.

Usage::

    from mas.lab.manifests.validator import validate_manifest, ManifestValidationError

    validate_manifest(data, source="experiments/01/experiment.yaml", kind="experiment")
    validate_manifest(data, source="pipelines/01-plots/pipeline.yaml", kind="pipeline")
    validate_manifest(data, source="configs/lab-config.yaml", kind="lab-config")

    # Non-strict (warnings only):
    validate_manifest(data, source="...", kind="experiment", strict=False)

    # Skip ref checks:
    validate_manifest(data, source="...", kind="experiment", resolve_refs=False)

    # CLI:
    mas-lab validate experiment.yaml
    mas-lab validate pipeline.yaml --no-resolve-refs

Environment variables:
  ``MAS_LAB_MANIFEST_VALIDATE=0``      — disable all validation (tests / CI only).
  ``MAS_LAB_MANIFEST_STRICT=0``        — demote schema violations to warnings instead of errors.
                                         Default is strict-on.
  ``MAS_LAB_MANIFEST_RESOLVE_REFS=0``  — skip reference availability checks (step 2).
                                         Useful for template manifests or CI without a full repo.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

import jsonschema
from mas.runtime.package_refs import resolve_path_ref
import yaml

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Schema files (JSON Schema Draft-07, YAML format)
# ---------------------------------------------------------------------------

_SCHEMA_DIR = Path(__file__).parent / "schema"

#: Maps the ``kind`` parameter to the corresponding ``.schema.yaml`` file.
_KIND_SCHEMA: Dict[str, str] = {
    "experiment":  "experiment.schema.yaml",
    "pipeline":    "pipeline.schema.yaml",
    "lab-config":  "lab-config.schema.yaml",
}

# ---------------------------------------------------------------------------
# Environment-variable gates
# ---------------------------------------------------------------------------

_DISABLED = os.environ.get("MAS_LAB_MANIFEST_VALIDATE", "1").strip() in ("0", "false", "no")
_STRICT_MODE = os.environ.get("MAS_LAB_MANIFEST_STRICT", "1").strip() not in ("0", "false", "no")
_RESOLVE_REFS = os.environ.get("MAS_LAB_MANIFEST_RESOLVE_REFS", "1").strip() not in ("0", "false", "no")

# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class ManifestValidationError(ValueError):
    """Raised when a mas-lab manifest fails validation in strict mode."""

    def __init__(self, source: str, violations: List[str]) -> None:
        self.source = source
        self.violations = violations
        lines = "\n  ".join(violations)
        super().__init__(f"Manifest validation failed for '{source}':\n  {lines}")


# ---------------------------------------------------------------------------
# Kind auto-detection
# ---------------------------------------------------------------------------


def detect_kind(data: Dict[str, Any]) -> Optional[str]:
    """Return the manifest kind detected from the top-level key.

    Returns ``"experiment"``, ``"pipeline"``, or ``"lab-config"``; or ``None``
    when the document does not match any known shape.
    """
    if "experiment" in data:
        return "experiment"
    if "pipeline" in data:
        return "pipeline"
    if "lab" in data:
        return "lab-config"
    return None


# ---------------------------------------------------------------------------
# Step 1 — JSON Schema validation
# ---------------------------------------------------------------------------


def _validate_against_schema(data: Dict[str, Any], kind: str) -> List[str]:
    """Validate *data* against the JSON Schema for *kind*.

    Returns a list of human-readable violation strings (empty → valid).
    """
    schema_file = _SCHEMA_DIR / _KIND_SCHEMA.get(kind, "")
    if not schema_file.exists():
        logger.warning("[manifest][%s] schema file not found: %s — skipping schema validation", kind, schema_file)
        return []

    with schema_file.open(encoding="utf-8") as fh:
        schema = yaml.safe_load(fh)

    validator = jsonschema.Draft7Validator(schema)
    violations: List[str] = []
    for error in sorted(validator.iter_errors(data), key=lambda e: list(e.absolute_path)):
        path = " → ".join(str(p) for p in error.absolute_path) or "(root)"
        violations.append(f"{path}: {error.message}")
    return violations


# ---------------------------------------------------------------------------
# Step 2 — Reference availability
# ---------------------------------------------------------------------------


def _check_refs(data: Dict[str, Any], kind: str, base_dir: Path) -> List[str]:
    """Check that files referenced inside *data* exist on disk.

    Uses *base_dir* for resolving relative paths.  Returns a list of
    human-readable violation strings (empty → all refs present).
    """
    if not base_dir.is_dir():
        return []

    violations: List[str] = []

    # Extract the payload block (unwrap the top-level key if present)
    if kind == "experiment":
        payload = data.get("experiment", data)
    elif kind == "pipeline":
        payload = data.get("pipeline", data)
    elif kind == "lab-config":
        payload = data.get("lab", data)
    else:
        return []

    # applications: list of MAS pointers (canonical); mas: single pointer (legacy)
    _configs_dir_path: Optional[Path] = None
    _app_entries: list = []
    if "applications" in payload:
        _app_entries = payload["applications"] if isinstance(payload["applications"], list) else []
    elif "mas" in payload:
        _app_entries = [payload["mas"]] if isinstance(payload["mas"], dict) else []

    for _app in _app_entries:
        if not isinstance(_app, dict):
            continue
        manifest_ref = _app.get("manifest")
        if manifest_ref:
            p = resolve_path_ref(str(manifest_ref), base_dir)
            if not p.is_file():
                violations.append(
                    f"applications[].manifest = {manifest_ref!r} — file not found: {p}"
                )
        configs_ref = _app.get("configs_dir")
        if configs_ref:
            _cd = resolve_path_ref(str(configs_ref), base_dir)
            if not _cd.is_dir():
                violations.append(
                    f"applications[].configs_dir = {configs_ref!r} — directory not found: {_cd}"
                )
            else:
                _configs_dir_path = _configs_dir_path or _cd
        elif manifest_ref and _configs_dir_path is None:
            # Auto-derive: experiment-local overlays/ first (canonical), then
            # manifest-sibling overlays/ (legacy fallback).
            _candidate = base_dir / "overlays"
            if _candidate.is_dir():
                _configs_dir_path = _candidate
            else:
                _manifest_path = resolve_path_ref(str(manifest_ref), base_dir)
                _candidate = _manifest_path.parent / "overlays"
                if _candidate.is_dir():
                    _configs_dir_path = _candidate

    # Scenario overlay file existence + metadata.name consistency
    if _configs_dir_path is not None and kind == "experiment":
        for i, scenario in enumerate(payload.get("scenarios", [])):
            overlay_names = scenario.get("overlays") or [scenario.get("id")]
            for ov_name in overlay_names:
                if not ov_name:
                    continue
                ov_file = _configs_dir_path / f"{ov_name}.yaml"
                if not ov_file.is_file():
                    violations.append(
                        f"scenarios[{i}] overlay {ov_name!r} — file not found: {ov_file}"
                    )
                else:
                    try:
                        with ov_file.open(encoding="utf-8") as _fh:
                            ov_data = yaml.safe_load(_fh) or {}
                        declared_name = (ov_data.get("metadata") or {}).get("name")
                        if declared_name is None:
                            violations.append(
                                f"scenarios[{i}] overlay {ov_name!r} — missing metadata.name"
                                f" in {ov_file.name} (kind: Overlay requires it)"
                            )
                        elif declared_name != ov_name:
                            violations.append(
                                f"scenarios[{i}] overlay {ov_name!r} — metadata.name mismatch:"
                                f" expected {ov_name!r}, got {declared_name!r} in {ov_file.name}"
                            )
                    except Exception:
                        pass  # parse errors are reported by the schema pass

    # dataset.path
    dataset_block = payload.get("dataset", {})
    if isinstance(dataset_block, dict):
        ds_path = dataset_block.get("path")
        if ds_path:
            p = base_dir / ds_path
            if not p.is_file():
                violations.append(
                    f"dataset.path = {ds_path!r} — file not found: {p}"
                )

    # pipeline steps: log_path, events_jsonl, trajectory_csv (best-effort)
    if kind == "pipeline":
        for i, step in enumerate(payload.get("steps", [])):
            for key in ("log_path", "events_jsonl", "trajectory_csv"):
                val = (step.get("config") or {}).get(key)
                if val:
                    p = base_dir / val
                    if not p.is_file():
                        violations.append(
                            f"steps[{i}].config.{key} = {val!r} — file not found: {p}"
                        )

    return violations


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def validate_manifest(
    data: Dict[str, Any],
    source: str,
    kind: Optional[str] = None,
    *,
    strict: bool = True,
    base_dir: Optional[Path] = None,
    resolve_refs: Optional[bool] = None,
) -> None:
    """Validate a mas-lab manifest dict.

    Parameters
    ----------
    data:
        Parsed YAML content (output of ``yaml.safe_load()``).
    source:
        File path or label used in error/warning messages.
    kind:
        ``"experiment"``, ``"pipeline"``, or ``"lab-config"``.
        When ``None``, auto-detected from the top-level key.
    strict:
        When ``True`` (default), violations raise :class:`ManifestValidationError`.
        When ``False``, violations are logged as warnings.  Combined with the
        ``MAS_LAB_MANIFEST_STRICT`` env var — if either is ``False``, non-strict
        mode applies.
    base_dir:
        Base directory for resolving relative paths in reference checks.
        When ``None``, derived from ``source`` if it is an existing file path.
    resolve_refs:
        Override the ``MAS_LAB_MANIFEST_RESOLVE_REFS`` env var for this call.
        ``None`` means "use the env var default".

    Raises
    ------
    ManifestValidationError
        When *strict* is ``True`` and violations are found.
    """
    if _DISABLED:
        return

    # Auto-detect kind
    if kind is None:
        kind = detect_kind(data)
    if kind is None:
        msg = f"Cannot detect manifest kind from top-level keys in '{source}'. Expected one of: experiment, pipeline, lab."
        if strict and _STRICT_MODE:
            raise ManifestValidationError(source, [msg])
        logger.warning("[manifest] %s", msg)
        return

    effective_strict = strict and _STRICT_MODE

    # Resolve base_dir from source path when not given explicitly
    _base_dir: Optional[Path] = base_dir
    if _base_dir is None and source:
        candidate = Path(source)
        if candidate.is_file():
            _base_dir = candidate.parent

    _do_resolve = _RESOLVE_REFS if resolve_refs is None else resolve_refs

    # ── Step 1: JSON Schema ────────────────────────────────────────────────
    schema_violations = _validate_against_schema(data, kind)
    if schema_violations:
        if effective_strict:
            raise ManifestValidationError(source, schema_violations)
        for msg in schema_violations:
            logger.warning("[manifest][%s] %s: %s", kind, source, msg)

    # ── Step 2: Reference availability ────────────────────────────────────
    if _do_resolve and _base_dir is not None:
        ref_violations = _check_refs(data, kind, _base_dir)
        if ref_violations:
            if effective_strict:
                raise ManifestValidationError(source, ref_violations)
            for msg in ref_violations:
                logger.warning("[manifest][%s] %s: %s", kind, source, msg)
