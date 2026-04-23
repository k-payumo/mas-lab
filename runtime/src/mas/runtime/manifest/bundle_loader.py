"""Bundle and reference resolver utilities for manifest loading.

Resolves external references in agent manifests for two fields:

1.  ``role.instructions_ref`` →  text (string)
2.  ``role.examples[].ref``  →  list of ``{prompt, response}`` dicts

Ref forms
---------
Three ref forms are accepted wherever a ref appears:

* **Relative file** — ``./prompts/broker.md`` or ``./prompts/sre.yaml#broker-role``
  Resolved relative to the manifest's directory.

* **Absolute path** — ``/shared/libs/sre.yaml#broker-role``
  Equivalent to pointing directly at a library file.

* **Library ref** (``@``-prefix) — ``@sre-prompts#broker-role``
  Searches for ``sre-prompts.yaml`` in well-known library directories
  (``prompts/`` subdirectory, then the manifest directory itself).

XPointer fragment (``#key``)
----------------------------
The ``#`` fragment selects a named entry from a ``kind: PromptBundle`` YAML::

    ./prompts/sre-prompts.yaml#broker-role   →  system/intent prompt text
    @sre-prompts#broker-examples             →  few-shot items[]

Without a fragment, the file is read as plain text (``instructions_ref``)
or as a YAML list of ``{prompt, response}`` dicts (``examples[].ref``).
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

from mas.runtime.manifest.schema.prompt_bundle import PromptBundleDocument, PromptEntry

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Ref parsing helpers
# ---------------------------------------------------------------------------


def _parse_fragment_ref(ref: str) -> Tuple[str, Optional[str]]:
    """Split ``./path/file.yaml#key`` into ``('./path/file.yaml', 'key')``.

    Returns ``(ref, None)`` when no ``#`` fragment is present.
    """
    if '#' in ref:
        path_part, fragment = ref.split('#', 1)
        return path_part.strip(), fragment.strip() or None
    return ref, None


def _lookup_bundle_entry(file_path: Path, key: str) -> PromptEntry:
    """Load a ``kind: PromptBundle`` YAML file and return the entry for *key*.

    Raises
    ------
    FileNotFoundError
        When *file_path* does not exist on disk.
    ValueError
        When the file is not a valid PromptBundle, or *key* is not present.
    """
    if not file_path.is_file():
        raise FileNotFoundError(
            f"PromptBundle file not found: {file_path}"
        )
    try:
        raw = yaml.safe_load(file_path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise FileNotFoundError(f"Could not read bundle file {file_path}: {exc}") from exc

    if not isinstance(raw, dict) or raw.get("kind") != "PromptBundle":
        raise ValueError(
            f"{file_path} is not a valid kind: PromptBundle manifest "
            f"(got kind={raw.get('kind')!r})"
        )
    doc = PromptBundleDocument.from_dict(raw)
    entry = doc.get_entry(key)
    if entry is None:
        available = list(doc.spec.entries.keys())
        raise ValueError(
            f"Key {key!r} not found in PromptBundle {file_path.name!r}. "
            f"Available: {available}"
        )
    return entry


# ---------------------------------------------------------------------------
# Unified ref-path resolution
# ---------------------------------------------------------------------------


def _resolve_ref_path(
    ref: str,
    manifest_dir: Path,
    lib_search_dirs: Optional[List[Path]] = None,
) -> Tuple[Path, Optional[str]]:
    """Resolve a ref string to an absolute ``(file_path, fragment)`` tuple.

    Three forms are accepted:

    * **Relative file** — ``./prompts/sre.yaml#broker-role``
      Resolved relative to *manifest_dir*.

    * **Absolute path** — ``/shared/libs/sre.yaml#broker-role``
      Used as-is.

    * **Library ref** — ``@sre-prompts#broker-role``
      Searches for ``sre-prompts.yaml`` in *lib_search_dirs*
      (defaults to ``[manifest_dir/prompts, manifest_dir]``).

    Raises
    ------
    ValueError
        When the unsupported ``bundle://`` scheme is used.
    FileNotFoundError
        When a ``@lib-name`` cannot be found in any search directory.
    """
    if ref.startswith("bundle://"):
        raise ValueError(
            f"Ref {ref!r} uses the unsupported bundle:// scheme. "
            "Use XPointer syntax: ./path/to/bundle.yaml#entry-key "
            "or a library ref: @lib-name#entry-key"
        )

    # ── @lib-name#key ────────────────────────────────────────────────────────
    if ref.startswith("@"):
        lib_ref = ref[1:]
        lib_name, fragment = _parse_fragment_ref(lib_ref)
        search_dirs = lib_search_dirs or [manifest_dir / "prompts", manifest_dir]
        for d in search_dirs:
            candidate = (d / f"{lib_name}.yaml").resolve()
            if candidate.is_file():
                return candidate, fragment
        raise FileNotFoundError(
            f"Library {lib_name!r} not found in: "
            + ", ".join(str(d) for d in search_dirs)
        )

    # ── Relative or absolute path ─────────────────────────────────────────────
    path_str, fragment = _parse_fragment_ref(ref)
    path = Path(path_str)
    if not path.is_absolute():
        path = (manifest_dir / path_str).resolve()
    return path, fragment


# ---------------------------------------------------------------------------
# Public API: instructions_ref resolution
# ---------------------------------------------------------------------------


def resolve_instructions_ref(
    ref: str,
    manifest_dir: Path,
    lib_search_dirs: Optional[List[Path]] = None,
) -> str:
    """Resolve ``role.instructions_ref`` to a prompt text string.

    Accepted ref forms (see :func:`_resolve_ref_path`):

    * Plain text file — ``./prompts/broker.md``
    * XPointer — ``./prompts/sre-prompts.yaml#broker-role``
    * Library ref — ``@sre-prompts#broker-role``

    The bundle entry must have ``type: system`` or ``type: intent``.

    Raises
    ------
    ValueError
        On unsupported ref scheme or wrong entry type.
    FileNotFoundError
        When the referenced file does not exist.
    """
    file_path, fragment = _resolve_ref_path(ref, manifest_dir, lib_search_dirs)

    if not file_path.is_file():
        raise FileNotFoundError(
            f"instructions_ref {ref!r} — file not found: {file_path}"
        )

    if fragment is not None:
        entry = _lookup_bundle_entry(file_path, fragment)
        if entry.type not in ("system", "intent"):
            raise ValueError(
                f"instructions_ref {ref!r} points to a {entry.type!r} entry "
                "(expected type: system or intent)."
            )
        return entry.text or ""

    return file_path.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Public API: examples[].ref resolution
# ---------------------------------------------------------------------------


def resolve_example_entry(
    entry: Dict[str, Any],
    manifest_dir: Path,
    lib_search_dirs: Optional[List[Path]] = None,
) -> List[Dict[str, Any]]:
    """Resolve one ``role.examples[]`` entry to a flat list of ``{prompt, response}`` dicts.

    Three forms are accepted:

    * **Inline** — ``{prompt: ..., response: ...}`` → single-element list.
    * **Plain YAML list file** — ``{ref: ./examples/latency-spike.yaml}``
    * **XPointer or @lib** — ``{ref: ./prompts/sre.yaml#broker-examples}``
      or ``{ref: @sre-prompts#broker-examples}``
      (entry must have ``type: few-shot``; its ``items[]`` are expanded).

    Returns an empty list when the entry is empty or unresolvable (warns only).
    Never raises — callers always get a safe result.
    """
    ref = entry.get("ref")

    # ── Inline form ──────────────────────────────────────────────────────────
    if ref is None:
        prompt = entry.get("prompt")
        response = entry.get("response")
        if not prompt and not response:
            return []
        return [{"prompt": prompt or "", "response": response or ""}]

    # ── Ref form (relative, absolute, or @lib) ────────────────────────────────
    try:
        file_path, fragment = _resolve_ref_path(ref, manifest_dir, lib_search_dirs)
    except (ValueError, FileNotFoundError) as exc:
        logger.warning("examples[] ref %r — %s — skipped.", ref, exc)
        return []

    if not file_path.is_file():
        logger.warning("examples[] ref %r — file not found: %s — skipped.", ref, file_path)
        return []

    # ── XPointer / @lib → PromptBundle few-shot entry ─────────────────────────
    if fragment is not None:
        try:
            bundle_entry = _lookup_bundle_entry(file_path, fragment)
        except (FileNotFoundError, ValueError) as exc:
            logger.warning("examples[] ref %r — %s — skipped.", ref, exc)
            return []
        if bundle_entry.type != "few-shot":
            logger.warning(
                "examples[] ref %r points to a %r entry (expected few-shot) — skipped.",
                ref, bundle_entry.type,
            )
            return []
        return [
            {"prompt": item.get("prompt", ""), "response": item.get("response", "")}
            for item in (bundle_entry.items or [])
            if isinstance(item, dict)
        ]

    # ── Plain YAML list file ──────────────────────────────────────────────────
    try:
        raw = yaml.safe_load(file_path.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning("examples[] ref %r — failed to parse %s: %s — skipped.", ref, file_path, exc)
        return []
    if not isinstance(raw, list):
        logger.warning(
            "examples[] ref %r — expected YAML list in %s, got %s — skipped.",
            ref, file_path, type(raw).__name__,
        )
        return []
    return [
        {"prompt": item.get("prompt", ""), "response": item.get("response", "")}
        for item in raw
        if isinstance(item, dict)
    ]
