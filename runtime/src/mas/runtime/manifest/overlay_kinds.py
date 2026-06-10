"""Canonical overlay kind names (``kind: Overlay``)."""
from __future__ import annotations

OVERLAY_KIND = "Overlay"
LEGACY_PATCH_KIND = "Patch"  # accepted at load time; migrate files to Overlay
OVERLAY_KINDS = frozenset({OVERLAY_KIND, LEGACY_PATCH_KIND})


def is_overlay_kind(kind: str | None) -> bool:
    return (kind or "").strip() in OVERLAY_KINDS


def normalize_overlay_kind(kind: str | None) -> str:
    k = (kind or "").strip()
    if k == LEGACY_PATCH_KIND:
        return OVERLAY_KIND
    return k
