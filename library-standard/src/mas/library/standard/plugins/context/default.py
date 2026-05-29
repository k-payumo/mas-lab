"""DefaultContextPlugin — assembles spec.context key-value sections into ContextParts.

This plugin is the standard context provider for MAS manifests.  It knows
two well-known keys (``intent``, ``role``) and their internal ordering.
Unknown keys are appended after the well-known ones, in manifest order.

Values can be:

- **Inline text** — string content injected directly.
- **File reference** — string starting with ``./`` or ``/``, loaded relative
  to *manifest_dir*.

The plugin produces one ``ContextPart(SYSTEM_HEADER)`` per key, with
priorities set internally (not exposed in the manifest).  This is an
implementation detail — different context plugins (e.g. OpenClaw) may use
a completely different ordering.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

from mas.runtime.contracts.context_contract import (
    ContextContract,
    ContextPart,
    ContextPlacement,
)

logger = logging.getLogger(__name__)

# Internal ordering — NOT a public contract.
# Keys listed here are placed first, in this order.
# Any other keys are appended after these, in manifest dict order.
# This ensures consistent prompt assembly regardless of overlay order.
_WELL_KNOWN_ORDER = ["intent", "role", "tool_usage", "memory_usage"]


class DefaultContextPlugin(ContextContract):
    """Produce ContextParts from a ``spec.context`` key-value dict.

    Parameters
    ----------
    sections:
        Dict mapping section name → content (inline text or file path).
    manifest_dir:
        Directory for resolving relative file paths.
    """

    def __init__(
        self,
        sections: Dict[str, Any],
        manifest_dir: Optional[str] = None,
    ) -> None:
        super().__init__()
        self._sections = dict(sections)
        self._manifest_dir = Path(manifest_dir) if manifest_dir else Path.cwd()

    def _resolve_value(self, value: Any) -> Optional[str]:
        """Resolve a section value to text.

        - Strings starting with ``./`` or ``/`` are treated as file paths.
        - Everything else is returned as-is (stringified).
        """
        if not value:
            return None
        s = str(value)
        if s.startswith("./") or s.startswith("/"):
            p = (self._manifest_dir / s).resolve()
            if p.is_file():
                return p.read_text(encoding="utf-8")
            logger.warning("DefaultContextPlugin: file not found: %s", p)
            return None
        return s

    def _ordered_keys(self) -> List[str]:
        """Return keys in internal ordering: well-known first, then the rest."""
        ordered: List[str] = []
        for k in _WELL_KNOWN_ORDER:
            if k in self._sections:
                ordered.append(k)
        for k in self._sections:
            if k not in ordered:
                ordered.append(k)
        return ordered

    def collect_context(self, request: Any = None, **_kwargs: Any) -> List[ContextPart]:
        parts: List[ContextPart] = []
        for priority, key in enumerate(self._ordered_keys()):
            text = self._resolve_value(self._sections[key])
            if not text:
                continue
            # Determine source_id: if the value is a file reference, use the path;
            # otherwise attribute it to the agent manifest.
            _raw = str(self._sections[key])
            if _raw.startswith("./") or _raw.startswith("/"):
                _src_id = str((self._manifest_dir / _raw).resolve())
            else:
                _src_id = f"manifest:{self._manifest_dir.name}"
            parts.append(
                ContextPart(
                    content=text.strip(),
                    placement=ContextPlacement.SYSTEM_HEADER,
                    priority=priority,
                    source=f"context/{key}",
                    section_id=f"context/{key}",
                    role=key,
                    pinned=True,
                    metadata={"provider": "DefaultContextPlugin"},
                    provenance={
                        "mechanism": "inject",
                        "trigger": "runtime_default",
                        "actor": "DefaultContextPlugin",
                        "source_type": "system_prompt",
                        "source_id": _src_id,
                        "via": "collect_context",
                    },
                )
            )
        if parts:
            logger.debug(
                "DefaultContextPlugin: %d section(s) — %s",
                len(parts),
                [p.section_id for p in parts],
            )
        return parts
