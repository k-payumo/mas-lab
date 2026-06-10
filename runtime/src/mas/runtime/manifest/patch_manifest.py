"""``kind: Overlay`` manifest — JSON Merge Patch (RFC 7396) for any OASF resource.

An overlay applies incremental changes to a MAS, Flavour, or Agent manifest
**without replacing it entirely**.  ``kind: Patch`` is accepted as a legacy alias.
It follows JSON Merge Patch semantics (RFC 7396):

* A ``null`` / ``~`` value **removes** the corresponding key.
* A mapping value is **recursively merged** (not replaced).
* Any other value **replaces** the target entry.

YAML example::

    apiVersion: mas/v1
    kind: Overlay
    metadata:
      name: observe-sdk
    spec:
      target:
        kind: Flavour   # MAS | Flavour | Agent | any  (default: any)
        name: local     # optional — omit to apply to every matching kind
      patch:
        spec:
          telemetry:
            backend: otel
            endpoint: http://collector:4317
"""
from __future__ import annotations

from pathlib import Path

from mas.runtime.manifest.composition import apply_merge_patch as _merge_patch
from mas.runtime.manifest.overlay_kinds import is_overlay_kind

# ---------------------------------------------------------------------------
# PatchManifest
# ---------------------------------------------------------------------------

class PatchManifest:
    """Loaded representation of a ``kind: Overlay`` YAML file (legacy: Patch).

    Attributes:
        name:        Metadata name of this patch.
        target_kind: Which resource kind this patch targets
                     (``"MAS"``, ``"Flavour"``, ``"Agent"``, or ``"any"``).
                     ``"any"`` means the patch is applied regardless of kind.
        target_name: Optional logical name; when set, the patch only applies
                     to resources that carry that exact name.
        patch_data:  The raw dict from ``spec.patch`` — the merge-patch payload.
    """

    def __init__(
        self,
        name: str,
        target_kind: str,
        target_name: str | None,
        patch_data: dict,
    ) -> None:
        self.name = name
        self.target_kind = target_kind.lower() if target_kind else "any"
        self.target_name = target_name
        self.patch_data = patch_data

    # ------------------------------------------------------------------
    # Factory
    # ------------------------------------------------------------------

    @classmethod
    def load(cls, path: Path) -> "PatchManifest":
        """Load a ``kind: Overlay`` (or legacy Patch) YAML file."""
        import yaml
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        return cls.from_dict(data)

    @classmethod
    def from_dict(cls, data: dict) -> "PatchManifest":
        """Construct from a parsed YAML dict."""
        kind = (data.get("kind") or "").strip()
        if kind and not is_overlay_kind(kind):
            raise ValueError(f"expected kind Overlay (or legacy Patch), got {kind!r}")
        spec = data.get("spec") or {}
        meta = data.get("metadata") or {}
        name = meta.get("name") or data.get("name") or "unnamed-patch"

        target = spec.get("target") or {}
        target_kind = (target.get("kind") or "any").lower()
        target_name = target.get("name") or None

        patch_data = spec.get("patch") or {}
        return cls(name=name, target_kind=target_kind,
                   target_name=target_name, patch_data=patch_data)

    # ------------------------------------------------------------------
    # Application
    # ------------------------------------------------------------------

    def matches(self, kind: str, name: str | None = None) -> bool:
        """Return True when this patch applies to a resource of *kind* / *name*.

        *kind* should be ``"mas"``, ``"flavour"``, or ``"agent"`` (case-insensitive).
        When ``self.target_kind`` is ``"any"``, always matches regardless of kind.
        When ``self.target_name`` is set, also checks *name*.
        """
        kind_ok = self.target_kind == "any" or self.target_kind == kind.lower()
        if not kind_ok:
            return False
        if self.target_name and name:
            return self.target_name.lower() == name.lower()
        return True

    def apply(self, data: dict) -> dict:
        """Apply this patch to *data* in-place and return the result."""
        return _merge_patch(data, self.patch_data)

    def __repr__(self) -> str:
        return (
            f"PatchManifest(name={self.name!r}, "
            f"target_kind={self.target_kind!r}, "
            f"target_name={self.target_name!r})"
        )
