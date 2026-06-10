"""Manifest validator — versioned validation for MAS manifests.

Architecture
------------
Validation is dispatched through a **factory + versioned-validator** pattern:

  1. :class:`ValidatorFactory` inspects ``api_version`` from the manifest dict
     and returns the matching :class:`VersionedValidator` subclass.
  2. Each :class:`VersionedValidator` subclass handles all four validation
     steps for manifests that declare a particular ``api_version`` family.
  3. Unknown or legacy ``api_version`` values are caught at factory time:
     missing → always raises; legacy format → warns (or raises in strict mode).

To add support for a new api_version family, register a new subclass::

    @ValidatorFactory.register
    class V2Validator(VersionedValidator):
        is_latest = True

        @classmethod
        def matches(cls, api_version: str) -> bool:
            return str(api_version).strip().endswith("/v2")

        def validate(self, data, source, kind, *, strict, base_dir, resolve_refs):
            ...

Validation steps (current V1 pipeline)
---------------------------------------
  1. **api_version check** — factory rejects missing / unrecognised versions.
     Legacy formats always emit a warning; strict mode raises instead.

  2. **JSON Schema validation** (raises in strict mode, warns otherwise):
     Validates against ``manifest/schema/<kind>.schema.yaml`` (Draft-07).
     Catches unknown fields, wrong types, missing required keys.

  3. **Separation rules** (raises in strict mode, warns otherwise):
     Model / access concerns must live in the right manifest kind.

  4. **Reference availability** (raises in strict mode, warns otherwise):
     Files referenced in the manifest (``spec.agency.agents[*].ref``,
     ``spec.workflow``, ``spec.tools_ref``) must exist on disk.
     Requires *base_dir*; disabled via ``MAS_MANIFEST_RESOLVE_REFS=0``.

Field ownership:
  agent.yaml    → model name + inference params  (NOT api_base / api_key_env / provider)
  flavour.yaml  → access layer                   (NOT model names)
  mas.yaml      → topology only                  (NOT model names, NOT access config)
  overlay.yaml  → behaviour patches only         (NOT model names, NOT access config)
  infra/*.yaml  → access layer (unrestricted)

Usage::

    from mas.runtime.manifest.validator import validate_manifest
    validate_manifest(data, source="agents/sre.yaml", kind="agent")
    validate_manifest(data, source="mas.yaml", kind="mas", strict=False)

Environment variables:
  ``MAS_MANIFEST_VALIDATE=0``       — disable all validation (tests / CI only).
  ``MAS_MANIFEST_STRICT=0``         — downgrade all violations to warnings (default is strict-on).
  ``MAS_MANIFEST_RESOLVE_REFS=0``   — skip file-existence checks (step 4).
"""

from __future__ import annotations

import logging
import os
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, ClassVar, Dict, List, Optional, Type

import jsonschema
import yaml

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Schema files (JSON Schema Draft-07, YAML format)
# ---------------------------------------------------------------------------

_SCHEMA_DIR = Path(__file__).parent / "schema"

#: Maps the ``kind`` parameter used in :func:`validate_manifest` to the
#: corresponding ``.schema.yaml`` file in ``manifest/schema/``.
_KIND_SCHEMA: Dict[str, str] = {
    "agent":         "agent.schema.yaml",
    "mas":           "mas.schema.yaml",
    "overlay":       "overlay.schema.yaml",
    "patch":         "overlay.schema.yaml",   # legacy alias for overlay
    "infra":         "infra.schema.yaml",
    "workflow":      "workflow.schema.yaml",
    "flavour":       "flavour.schema.yaml",
    "tool":          "tool.schema.yaml",
    "prompt_bundle": "prompt_bundle.schema.yaml",
    "promptbundle":  "prompt_bundle.schema.yaml",
    "tool_bundle":   "tool_bundle.schema.yaml",
    "toolbundle":    "tool_bundle.schema.yaml",
}

#: Maps YAML ``kind`` field values (capitalized) to the lowercase kind keys
#: used in :func:`validate_manifest` and ``_KIND_SCHEMA``.
_YAML_KIND_LOWER: Dict[str, str] = {
    "Agent":        "agent",
    "MAS":          "mas",
    "Overlay":      "overlay",
    "Patch":        "overlay",    # legacy alias — canonical kind is Overlay
    "Workflow":     "workflow",
    "Flavour":      "flavour",
    "Tool":         "tool",
    "PromptBundle": "prompt_bundle",
    "ToolBundle":   "tool_bundle",
    "InfraBundle":  "infra",
    "LLMProxy":     "infra",
    "LLMLocal":     "infra",
    "MCPRegistry":  "infra",
    "PersonalSecrets": "infra",
    "Application":  "infra",
    "ToolRegistry": "infra",
    "ToolProvider": "infra",
    "Datastore":    "infra",
    "SecretsProvider": "infra",
    "Infrastructure": "infra",
}

_DISABLED = os.environ.get("MAS_MANIFEST_VALIDATE", "1").strip() in ("0", "false", "no")

# Strict mode is ON by default.  Set MAS_MANIFEST_STRICT=0 to disable globally
# (e.g. test fixtures or partial manifests loaded during migration).
_STRICT_MODE = os.environ.get("MAS_MANIFEST_STRICT", "1").strip() not in ("0", "false", "no")

# Reference resolution is ON by default.  Set MAS_MANIFEST_RESOLVE_REFS=0 to skip
# file-existence checks (template manifests, CI without full repo checkout).
_RESOLVE_REFS = os.environ.get("MAS_MANIFEST_RESOLVE_REFS", "1").strip() not in ("0", "false", "no")

# ---------------------------------------------------------------------------
# Exception
# ---------------------------------------------------------------------------


class ManifestValidationError(ValueError):
    """Raised when a manifest fails validation (schema, separation or unknown fields)."""

    def __init__(self, source: str, violations: List[str]) -> None:
        self.source = source
        self.violations = violations
        bullet = "\n  - ".join(violations)
        super().__init__(
            f"Manifest validation failed for '{source}':\n  - {bullet}\n\n"
            "See docs/manifests/manifest-reference.md for the v1 schema."
        )


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _is_set(val: Any) -> bool:
    """Return True if *val* represents a meaningful (non-empty) value."""
    return val is not None and val != "" and val is not False


def _iter_paths(obj: Any, prefix: str = "") -> List[tuple[str, Any]]:
    """Yield (dotted.path, value) for every leaf in a nested dict/list."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            p = f"{prefix}.{k}" if prefix else k
            yield from _iter_paths(v, p)
    elif isinstance(obj, list):
        for i, item in enumerate(obj):
            yield from _iter_paths(item, f"{prefix}[{i}]")
    else:
        yield prefix, obj


# ---------------------------------------------------------------------------
# JSON Schema validation (step 2)
# ---------------------------------------------------------------------------


def _validate_against_schema(
    data: Dict[str, Any],
    kind: str,
    api_version: str = "",
) -> List[str]:
    """Validate *data* against the JSON Schema Draft-07 file for *kind*.

    Returns a list of human-readable violation messages (empty = valid).
    No schema file for *kind* → returns ``[]`` (no-op).

    Validation is performed by the ``jsonschema`` package against the
    co-located ``<kind>.schema.yaml`` file in ``manifest/schema/``.
    ``additionalProperties: false`` in those schemas means unknown fields
    are caught here — no hand-maintained frozenset needed.

    Args:
        data:        Parsed YAML dict (output of ``yaml.safe_load``).
        kind:        Manifest kind — ``"agent"``, ``"mas"``, ``"overlay"``,
                     ``"workflow"``.
        api_version: The manifest's api_version string, used to scope the
                     schema lookup.  ``workflow.schema.yaml`` only applies to
                     ``workflow/v1`` manifests; ``mas/v1 kind: Workflow``
                     agent manifests have no JSON Schema yet.
    """
    # workflow.schema.yaml describes the workflow/v1 topology format (nodes +
    # edges).  The mas/v1 kind: Workflow format (agents + orchestration) is
    # structurally different and has no JSON Schema defined yet — skip.
    if kind == "workflow" and not str(api_version).startswith("workflow/"):
        return []
    schema_filename = _KIND_SCHEMA.get(kind)
    if schema_filename is None:
        return []  # no schema defined for this kind

    schema_path = _SCHEMA_DIR / schema_filename
    if not schema_path.is_file():
        logger.debug("[manifest] schema file not found: %s — skipping schema validation", schema_path)
        return []

    schema = yaml.safe_load(schema_path.read_text())
    validator = jsonschema.Draft7Validator(schema)
    violations: List[str] = []
    for error in sorted(validator.iter_errors(data), key=lambda e: list(e.absolute_path)):
        path = ".".join(str(p) for p in error.absolute_path) or "(root)"
        violations.append(
            f"{path}: {error.message}  "
            f"[schema: {schema_filename}]"
        )
    return violations


# ---------------------------------------------------------------------------
# Reference availability check (step 4)
# ---------------------------------------------------------------------------


def _check_refs(
    data: Dict[str, Any],
    kind: str,
    base_dir: Path,
) -> List[str]:
    """Check that files referenced in the manifest actually exist on disk and
    that identifiers cross-reference correctly within the manifest.

    Two categories of checks are performed:

    **Path refs** (``_ref`` navigation) — fields whose value is a filesystem
    path relative to the manifest directory.  The file must exist on disk.

    **ID cross-refs** (``id`` navigation) — fields whose value must match an
    ``id`` declared elsewhere in the same manifest (e.g. ``workflow.entry``
    must name a node in ``workflow.nodes``).

    Checked by kind:

    ``mas``:
      - ``spec.agency.agents[*].ref``  — each agent YAML must be a readable file.
      - ``spec.workflow``              — when a string, must resolve to a file.
      - ``spec.workflow.entry``        — must match a ``spec.workflow.nodes[*].id``.
      - ``spec.workflow.nodes[*].delegates_to[*]`` — each target must be a known
        node ``id`` in ``spec.workflow.nodes``.

    ``agent``:
      - ``spec.tools_ref``              — must be a logical name, not a file path.
      - ``spec.role.instructions_ref``  — local path form must exist on disk.
      - ``spec.examples[*].ref``        — local path form must exist on disk.
      - ``spec.design_pattern.ref``     — ``./``-prefixed form must exist on disk.
      - ``spec.collaboration.ref``      — ``./``-prefixed form must exist on disk.
      - ``spec.context_manager.ref``    — ``./``-prefixed form must exist on disk.

    Args:
        data:     Parsed YAML dict.
        kind:     Manifest kind (``"mas"``, ``"agent"``, …).
        base_dir: Directory against which relative paths are resolved.  When
                  this is not a real directory on disk (e.g. the manifest came
                  from a string buffer) the check is silently skipped.
    """
    if not base_dir.is_dir():
        return []  # can't resolve refs without a real base directory

    violations: List[str] = []
    spec = data.get("spec") or {}

    if kind == "mas":
        # spec.agency.agents[*].ref — path refs
        for i, agent_entry in enumerate(spec.get("agents") or []):
            ref = agent_entry.get("ref") if isinstance(agent_entry, dict) else None
            if not ref:
                continue
            path = base_dir / ref
            if not path.is_file():
                violations.append(
                    f"spec.agency.agents[{i}].ref = {ref!r} — file not found: {path}"
                )

        # spec.workflow (string form only; inline dicts are not path refs)
        workflow = spec.get("workflow")
        if isinstance(workflow, str) and workflow:
            path = base_dir / workflow
            if not path.is_file():
                violations.append(
                    f"spec.workflow = {workflow!r} — file not found: {path}"
                )

        # workflow cross-reference checks (id navigation)
        if isinstance(workflow, dict):
            nodes = workflow.get("nodes") or []
            node_ids: set = {
                n.get("id") for n in nodes
                if isinstance(n, dict) and n.get("id")
            }

            # workflow.entry must be a known node id
            entry = workflow.get("entry")
            if entry and node_ids and entry not in node_ids:
                violations.append(
                    f"spec.workflow.entry = {entry!r} — no matching node id in "
                    f"spec.workflow.nodes.  Known ids: {sorted(node_ids)}"
                )

            # delegates_to targets must be known node ids
            for i, node in enumerate(nodes):
                if not isinstance(node, dict):
                    continue
                node_id = node.get("id", f"[{i}]")
                for j, target in enumerate(node.get("delegates_to") or []):
                    if node_ids and target not in node_ids:
                        violations.append(
                            f"spec.workflow.nodes[{i}] ({node_id!r}).delegates_to[{j}] "
                            f"= {target!r} — no matching node id in spec.workflow.nodes.  "
                            f"Known ids: {sorted(node_ids)}"
                        )

    elif kind == "agent":
        # spec.tools_ref — must be a logical name, not a file path.
        # The infra manifest ToolRegistry maps logical names to file paths.
        tools_ref = spec.get("tools_ref")
        if tools_ref:
            if "/" in tools_ref or "\\" in tools_ref or tools_ref.endswith(".json"):
                violations.append(
                    f"spec.tools_ref = {tools_ref!r} — must be a logical name "
                    f"(e.g. 'sre-tools'), not a file path. "
                    f"The infra ToolRegistry maps logical names to file paths."
                )

        # spec.role.instructions_ref — local file form must exist on disk.
        # bundle:// refs are resolved at runtime, not checked here.
        role = spec.get("role") or {}
        if isinstance(role, dict):
            instructions_ref = role.get("instructions_ref")
            if (
                instructions_ref
                and isinstance(instructions_ref, str)
                and not instructions_ref.startswith("bundle://")
            ):
                ref_path = (base_dir / instructions_ref).resolve()
                if not ref_path.is_file():
                    violations.append(
                        f"spec.role.instructions_ref = {instructions_ref!r} "
                        f"— file not found: {ref_path}"
                    )

        # spec.examples[].ref — local file form must exist on disk.
        # bundle:// refs are resolved at runtime, not checked here.
        for i, ex in enumerate(spec.get("examples") or []):
            if not isinstance(ex, dict):
                continue
            ex_ref = ex.get("ref")
            if (
                ex_ref
                and isinstance(ex_ref, str)
                and not ex_ref.startswith("bundle://")
            ):
                ref_path = (base_dir / ex_ref).resolve()
                if not ref_path.is_file():
                    violations.append(
                        f"spec.examples[{i}].ref = {ex_ref!r} "
                        f"— file not found: {ref_path}"
                    )

        # Plugin locator path refs: design_pattern.ref / collaboration.ref /
        # context_manager.ref.  Only the path form (starts with "./" or "../")
        # is checked here — module:// and oci:// refs are resolved at runtime.
        for spec_key in ("design_pattern", "collaboration", "context_manager"):
            plugin_spec = spec.get(spec_key) or {}
            if not isinstance(plugin_spec, dict):
                continue
            plugin_ref = plugin_spec.get("ref")
            if (
                plugin_ref
                and isinstance(plugin_ref, str)
                and (plugin_ref.startswith("./") or plugin_ref.startswith("../"))
            ):
                ref_path = (base_dir / plugin_ref).resolve()
                if not ref_path.exists():
                    violations.append(
                        f"spec.{spec_key}.ref = {plugin_ref!r} "
                        f"— path not found: {ref_path}"
                    )

    return violations


# ---------------------------------------------------------------------------
# Separation validators (step 3)
#
# One concrete SeparationValidator per manifest kind.  Each enforces that
# model-selection and access concerns live in the right file type.
# ---------------------------------------------------------------------------


class SeparationValidator(ABC):
    """Abstract base for per-kind separation-rule validators.

    Subclasses are used internally by :class:`V1Validator` (step 3) and are
    also available for direct use when only separation validation is needed::

        FlavourSeparationValidator.validate(data, source="flavours/local.yaml")
        OverlaySeparationValidator.validate(data, source="overlays/full.yaml", strict=False)
    """

    kind: ClassVar[str]  # declared by each subclass

    @classmethod
    def validate(
        cls,
        data: Dict[str, Any],
        source: str,
        *,
        strict: bool = True,
    ) -> None:
        """Run separation rules for this kind.

        Parameters
        ----------
        data:    Parsed YAML dict.
        source:  Human-readable origin (file path) for error messages.
        strict:  ``True`` → raise; ``False`` → log WARNING.
        """
        if _DISABLED:
            return
        violations = cls._collect_violations(data)
        if not violations:
            return
        if strict:
            raise ManifestValidationError(source, violations)
        for v in violations:
            logger.warning("[manifest][%s] %s: %s", cls.kind, source, v)

    @classmethod
    @abstractmethod
    def _collect_violations(cls, data: Dict[str, Any]) -> List[str]:
        """Return human-readable violation messages (empty = valid)."""


class AgentSeparationValidator(SeparationValidator):
    """Agent manifests must not carry access config or conflicting prompt fields.

    Forbidden inside ``spec.models[*]``: ``api_base``, ``api_key_env``,
    ``provider``.  Those belong in workspace/CLI infra refs.

    Prompt fields: ``role.instructions`` and ``role.instructions_ref`` are
    mutually exclusive — set exactly one.

    Removed fields: ``spec.system_prompt`` and ``spec.prompt_ref`` no longer
    exist.  Use ``role.instructions`` (inline) or ``role.instructions_ref``
    (external).
    """

    kind = "agent"

    @classmethod
    def _collect_violations(cls, data: Dict[str, Any]) -> List[str]:
        spec = data.get("spec", {}) or {}
        models = spec.get("models", []) or []
        violations: List[str] = []
        for i, entry in enumerate(models):
            if not isinstance(entry, dict):
                continue
            if "api_base" in entry:
                violations.append(
                    f"spec.models[{i}].api_base is an access concern — move it to the"
                    " workspace/CLI infra refs (e.g. mas-workspace.yaml infra_refs)"
                )
            if "api_key_env" in entry:
                violations.append(
                    f"spec.models[{i}].api_key_env is an access concern — move it to the"
                    " workspace/CLI infra refs"
                )
            if "provider" in entry:
                violations.append(
                    f"spec.models[{i}].provider is an access concern — remove it from the"
                    " agent manifest (provider is resolved by workspace/CLI infra refs)"
                )

        # Removed fields
        if "system_prompt" in spec:
            violations.append(
                "spec.system_prompt is no longer valid — use spec.role.instructions (inline)"
                " or spec.role.instructions_ref (external) instead"
            )
        if "prompt_ref" in spec:
            violations.append(
                "spec.prompt_ref is no longer valid — use spec.role.instructions_ref instead"
            )

        # Mutual exclusivity: role.instructions XOR role.instructions_ref
        role = spec.get("role", {}) or {}
        if isinstance(role, dict):
            has_inline = _is_set(role.get("instructions"))
            has_ref = _is_set(role.get("instructions_ref"))
            if has_inline and has_ref:
                violations.append(
                    "spec.role.instructions and spec.role.instructions_ref are mutually"
                    " exclusive — set one or the other, not both"
                )

        return violations


class FlavourSeparationValidator(SeparationValidator):
    """Flavour manifests must not embed secrets or infrastructure references.

    Architecture reminder
    ---------------------
    A Flavour is a **plugin loader and runtime configurator** — it does NOT
    own model names, infrastructure coordinates, or infra bundle pointers:

    * ``spec.llm.model``   → belongs in ``kind: Agent`` (``spec.models``)
    * ``spec.llm.api_base``→ belongs in ``infra/v1 LLMProxy`` (``spec.proxy.api_base``)
    * ``spec.infra_refs``  → belongs in workspace defaults (``mas-workspace.yaml``)
                             or CLI flag (``--infra-ref``), NOT in the flavour file.

    What IS forbidden:

    1. **Raw secret values** (``api_key = sk-...``).  Use ``api_key_env`` to
       reference the env-var *name* instead.
    2. **Infrastructure references** (``infra_refs`` / ``infra_ref``).  These
       couple the flavour to a specific deployment — use workspace-level
       ``infra_refs`` in ``mas-workspace.yaml`` or ``--infra-ref`` on the CLI.
    """

    kind = "flavour"

    @classmethod
    def _collect_violations(cls, data: Dict[str, Any]) -> List[str]:
        spec = data.get("spec", {}) or {}
        llm = spec.get("llm", {}) or {}
        violations: List[str] = []
        if isinstance(llm, dict):
            # Raw api_key value is forbidden — only env-var name references allowed.
            api_key = llm.get("api_key")
            if _is_set(api_key):
                violations.append(
                    "spec.llm.api_key contains a raw secret — use api_key_env "
                    "to reference the env-var NAME instead (e.g. api_key_env: OPENAI_API_KEY)"
                )
            # model belongs in kind: Agent (spec.models[*].model), NOT in a Flavour.
            if _is_set(llm.get("model")):
                violations.append(
                    "spec.llm.model is a model-selection concern — it must live in "
                    "kind: Agent (spec.models[*].model), NOT in a Flavour. "
                    "Remove 'model' from this flavour file."
                )
            # api_base belongs in infra/v1 or spec.providers[*].api_base.
            if _is_set(llm.get("api_base")):
                violations.append(
                    "spec.llm.api_base is an infrastructure concern — it must live in "
                    "an infra/v1 LLMProxy manifest (resolved via --infra-ref or "
                    "workspace infra_refs), or in spec.providers[*].api_base. "
                    "Remove 'api_base' from spec.llm in this flavour file."
                )
        # infra_refs / infra_ref belong in workspace defaults or CLI --infra-ref,
        # not inside the flavour file (composability & reusability).
        if spec.get("infra_refs"):
            violations.append(
                "spec.infra_refs is forbidden in a Flavour — infrastructure "
                "references belong in mas-workspace.yaml (infra_refs) or on the "
                "CLI (--infra-ref team:llm-proxy)"
            )
        if _is_set(spec.get("infra_ref")):
            violations.append(
                "spec.infra_ref is forbidden in a Flavour — infrastructure "
                "references belong in mas-workspace.yaml (infra_refs) or on the "
                "CLI (--infra-ref team:llm-proxy)"
            )
        return violations


class MASSeparationValidator(SeparationValidator):
    """MAS manifests must not contain model names or access config anywhere.

    ``mas.yaml`` describes topology and behaviour — not model selection or
    infrastructure coordinates.
    """

    kind = "mas"

    _ACCESS_KEYS: ClassVar[frozenset] = frozenset({"api_base", "api_key_env"})

    @classmethod
    def _collect_violations(cls, data: Dict[str, Any]) -> List[str]:
        return cls._scan(data)

    @classmethod
    def _scan(cls, data: Dict[str, Any]) -> List[str]:
        violations: List[str] = []
        for path, val in _iter_paths(data):
            key = path.rsplit(".", 1)[-1].split("[")[0]
            if key in cls._ACCESS_KEYS and _is_set(val):
                violations.append(
                    f"{path} = {val!r} is an access concern — move it to a flavour /"
                    " infra bundle"
                )
            if key == "model" and _is_set(val):
                violations.append(
                    f"{path} = {val!r} is a model-selection concern — move it to each"
                    " agent's spec.models block"
                )
        return violations


class OverlaySeparationValidator(MASSeparationValidator):
    """Overlay manifests share the same separation rules as MAS manifests.

    Overlays patch agent behaviour — they must not introduce model selection
    or access config.
    """

    kind = "overlay"


# Backward-compatible aliases — these names were part of the public API before
# the SeparationValidator rename.  External code importing them still works.
ManifestValidator = SeparationValidator
AgentManifestValidator = AgentSeparationValidator
FlavourManifestValidator = FlavourSeparationValidator
MASManifestValidator = MASSeparationValidator
OverlayManifestValidator = OverlaySeparationValidator

# Maps kind → SeparationValidator subclass (used by V1Validator step 3).
_SEPARATION_VALIDATORS: Dict[str, Type[SeparationValidator]] = {
    "agent":   AgentSeparationValidator,
    "flavour": FlavourSeparationValidator,
    "mas":     MASSeparationValidator,
    "overlay": OverlaySeparationValidator,
}


# ---------------------------------------------------------------------------
# Versioned validators + factory
#
# Each VersionedValidator subclass handles all four validation steps for
# manifests that declare a particular api_version family.
#
# Registration order matters: the factory iterates _REGISTRY in insertion
# order and returns the first match.  Register more specific patterns first.
# ---------------------------------------------------------------------------


class VersionedValidator(ABC):
    """Abstract base for api_version-specific manifest validators.

    One concrete subclass per supported ``api_version`` family.  Subclasses
    self-register with :class:`ValidatorFactory` via the ``@register``
    decorator::

        @ValidatorFactory.register
        class V2Validator(VersionedValidator):
            is_latest = True

            @classmethod
            def matches(cls, api_version: str) -> bool:
                return str(api_version).strip().endswith("/v2")

            def validate(self, data, source, kind, *, strict, base_dir, resolve_refs):
                ...

    Attributes
    ----------
    is_latest:
        Set to ``True`` on the current canonical validator.  The factory
        emits a deprecation warning when a non-latest validator handles a
        manifest.
    """

    is_latest: ClassVar[bool] = False

    @classmethod
    @abstractmethod
    def matches(cls, api_version: str) -> bool:
        """Return True if this validator handles *api_version*."""

    @abstractmethod
    def validate(
        self,
        data: Dict[str, Any],
        source: str,
        kind: str,
        *,
        strict: bool,
        base_dir: Optional[Path],
        resolve_refs: bool,
    ) -> None:
        """Run all validation steps appropriate for this api_version family.

        Parameters
        ----------
        data:         Parsed YAML dict.
        source:       Human-readable origin (file path) for error messages.
        kind:         Manifest kind (``"agent"``, ``"mas"``, ``"overlay"``, …).
        strict:       ``True`` → raise; ``False`` → log warnings.
        base_dir:     Directory for resolving relative paths (ref checks).
        resolve_refs: Whether to run file-existence checks (step 4).
        """


class ValidatorFactory:
    """Dispatches to the appropriate :class:`VersionedValidator` subclass.

    Subclasses self-register via the ``@ValidatorFactory.register`` decorator.
    The factory iterates ``_REGISTRY`` in registration order and returns the
    first matching validator instance.

    Usage::

        validator = ValidatorFactory.for_manifest(data, source="agents/sre.yaml")
        validator.validate(data, source, kind="agent", strict=True, ...)
    """

    _REGISTRY: ClassVar[List[Type[VersionedValidator]]] = []

    @classmethod
    def register(cls, validator_cls: Type[VersionedValidator]) -> Type[VersionedValidator]:
        """Register *validator_cls* and return it (usable as a class decorator)."""
        cls._REGISTRY.append(validator_cls)
        return validator_cls

    @classmethod
    def for_manifest(cls, data: Dict[str, Any], source: str) -> VersionedValidator:
        """Return a :class:`VersionedValidator` instance for the manifest.

        Raises
        ------
        ManifestValidationError
            If ``api_version`` is missing or no registered validator matches.
        """
        api_version = data.get("apiVersion", "")
        if not api_version:
            raise ManifestValidationError(source, [
                "apiVersion is missing — every manifest must declare 'apiVersion: mas/v1'"
            ])

        for vcls in cls._REGISTRY:
            if vcls.matches(api_version):
                if not vcls.is_latest:
                    logger.warning(
                        "[manifest] %s: api_version %r is not the current format — "
                        "consider migrating to 'apiVersion: mas/v1'. "
                        "See docs/manifests/mas-manifest-reference.md.",
                        source,
                        api_version,
                    )
                return vcls()

        raise ManifestValidationError(source, [
            f"api_version {str(api_version)!r} is not recognised — no registered "
            "validator handles this version.  "
            "See docs/manifests/mas-manifest-reference.md for supported versions."
        ])


@ValidatorFactory.register
class V1Validator(VersionedValidator):
    """Validator for the current ``*/v1`` api_version family.

    Handles ``apiVersion: mas/v1`` — the canonical version for all manifest kinds.
    Also matches any ``*/v1`` suffix for forward-compatibility with sub-versioned forms.

    Runs steps 2-4 (step 1 is handled by the factory):

    2. JSON Schema validation against ``manifest/schema/<kind>.schema.yaml``.
    3. Model / access separation rules.
    4. File-existence checks for manifest-referenced paths.
    """

    is_latest = True

    @classmethod
    def matches(cls, api_version: str) -> bool:
        """Match any api_version ending in ``/v1``."""
        return str(api_version).strip().endswith("/v1")

    def validate(
        self,
        data: Dict[str, Any],
        source: str,
        kind: str,
        *,
        strict: bool,
        base_dir: Optional[Path],
        resolve_refs: bool,
    ) -> None:
        api_version = data.get("apiVersion", "")
        # Step 2: JSON Schema
        schema_violations = _validate_against_schema(data, kind, api_version)
        if schema_violations:
            if strict:
                raise ManifestValidationError(source, schema_violations)
            for msg in schema_violations:
                logger.warning("[manifest][%s] %s: %s", kind, source, msg)

        # Step 3: model / access separation
        sep_cls = _SEPARATION_VALIDATORS.get(kind)
        if sep_cls is not None:
            sep_cls.validate(data, source, strict=strict)

        # Step 4: reference availability
        if resolve_refs and base_dir is not None:
            ref_violations = _check_refs(data, kind, base_dir)
            if ref_violations:
                if strict:
                    raise ManifestValidationError(source, ref_violations)
                for msg in ref_violations:
                    logger.warning("[manifest][%s] %s: %s", kind, source, msg)


@ValidatorFactory.register
class LegacyValidator(VersionedValidator):
    """Validator for legacy ``api_version`` formats (``oasf.*`` or ``v1alpha1``).

    In **strict** mode: raises :class:`ManifestValidationError` with a
    migration message — legacy manifests must be updated before use.

    In **non-strict** mode: emits a deprecation warning and runs
    :class:`V1Validator` in non-strict mode as a best-effort check.
    """

    is_latest = False

    _LEGACY_PATTERNS = ("oasf.", "v1alpha1")

    @classmethod
    def matches(cls, api_version: str) -> bool:
        s = str(api_version).strip()
        return any(p in s for p in cls._LEGACY_PATTERNS)

    def validate(
        self,
        data: Dict[str, Any],
        source: str,
        kind: str,
        *,
        strict: bool,
        base_dir: Optional[Path],
        resolve_refs: bool,
    ) -> None:
        api_version = data.get("apiVersion", "")
        migration_msg = (
            f"api_version {api_version!r} is a legacy format — migrate to "
            "'apiVersion: mas/v1'. "
            "See docs/manifests/mas-manifest-reference.md."
        )
        if strict:
            raise ManifestValidationError(source, [migration_msg])
        # Non-strict: warn and continue with best-effort V1 validation.
        logger.warning("[manifest][legacy] %s: %s", source, migration_msg)
        V1Validator().validate(
            data, source, kind,
            strict=False,
            base_dir=base_dir,
            resolve_refs=resolve_refs,
        )

# ---------------------------------------------------------------------------
# Public entry points
# ---------------------------------------------------------------------------


def validate_manifest(
    data: Dict[str, Any],
    source: str,
    kind: str,
    *,
    strict: bool = True,
    base_dir: Optional[Path] = None,
    resolve_refs: Optional[bool] = None,
) -> None:
    """Run all validation layers for *kind*.

    Dispatches to the :class:`VersionedValidator` that matches the manifest's
    ``api_version``, then delegates all four steps to that validator.

    Parameters
    ----------
    data:
        Parsed YAML dict.
    source:
        Human-readable origin (file path) for error messages.
    kind:
        One of ``"agent"``, ``"flavour"``, ``"mas"``, ``"overlay"``.
    strict:
        ``True`` (default) → raise :class:`ManifestValidationError`.
        ``False`` → log WARNING and continue.
        ``MAS_MANIFEST_STRICT=0`` overrides this to ``False`` globally.
    base_dir:
        Directory used to resolve relative paths in reference checks (step 4).
        Defaults to the parent directory of *source* when *source* is an
        existing file path.
    resolve_refs:
        Override the ``MAS_MANIFEST_RESOLVE_REFS`` env var for this call.
        ``None`` (default) → use env var.
    """
    if _DISABLED:
        return

    # _STRICT_MODE can only *disable* strict globally (MAS_MANIFEST_STRICT=0);
    # it never forces strict on a call that explicitly passed strict=False.
    effective_strict = strict and _STRICT_MODE

    # Resolve base_dir from source path when not provided explicitly.
    _base_dir: Optional[Path] = base_dir
    if _base_dir is None and source:
        candidate = Path(source)
        if candidate.is_file():
            _base_dir = candidate.parent

    # Effective ref-resolution flag: caller > env var.
    _do_resolve = _RESOLVE_REFS if resolve_refs is None else resolve_refs

    validator = ValidatorFactory.for_manifest(data, source)
    validator.validate(
        data, source, kind,
        strict=effective_strict,
        base_dir=_base_dir,
        resolve_refs=_do_resolve,
    )


def validate_separation(
    data: Dict[str, Any],
    source: str,
    kind: str,
    *,
    strict: bool = True,
) -> None:
    """Run separation-only validation (model/access ownership).

    Prefer :func:`validate_manifest` in new code.

    Parameters
    ----------
    data:
        Parsed YAML dict.
    source:
        Human-readable origin (file path) for error messages.
    kind:
        One of ``"agent"``, ``"flavour"``, ``"mas"``, ``"overlay"``.
        Any other value is a no-op (e.g. ``"infra"`` is unrestricted).
    strict:
        ``True`` (default) → raise :class:`ManifestValidationError`.
        ``False`` → log a WARNING and continue.
    """
    validator_cls = _SEPARATION_VALIDATORS.get(kind)
    if validator_cls is None:
        return  # infra / unknown — no restrictions
    validator_cls.validate(data, source, strict=strict)


def validate_data(
    data: Dict[str, Any],
    source: str,
    *,
    kind_hint: Optional[str] = None,
    strict: bool = True,
    base_dir: Optional[Path] = None,
    resolve_refs: Optional[bool] = None,
) -> None:
    """Validate a parsed YAML dict, auto-detecting ``kind`` from ``data["kind"]``.

    This is a convenience wrapper around :func:`validate_manifest` that reads
    the ``kind`` field from the data dict so callers do not have to pass it
    explicitly.  Useful for standalone file validation (e.g. the CLI).

    Parameters
    ----------
    data:
        Parsed YAML dict.
    source:
        Human-readable origin (file path) for error messages.
    kind_hint:
        Override the auto-detected kind (useful when the ``kind`` field is
        absent or must be coerced to a different schema key).
    strict:
        Forwarded to :func:`validate_manifest`.
    base_dir:
        Forwarded to :func:`validate_manifest`.
    resolve_refs:
        Forwarded to :func:`validate_manifest`.
    """
    yaml_kind = data.get("kind", "")
    kind = kind_hint or _YAML_KIND_LOWER.get(yaml_kind, yaml_kind.lower())
    validate_manifest(
        data, source, kind,
        strict=strict,
        base_dir=base_dir,
        resolve_refs=resolve_refs,
    )
