"""ContextFacetProvider — generic plugin that resolves facets → ContextParts.

Replaces the need for per-concern providers (RoleInstructionsProvider,
WorkspaceContextProvider, etc.) with a single, data-driven provider that
resolves a list of ``ContextFacet`` declarations.

Usage
-----
::

    from mas.runtime.contracts.context_facet import (
        ContextFacet, InlineSource, openclaw_facets, parse_facets_from_manifest,
    )

    # From manifest
    facets = parse_facets_from_manifest(spec.get("context", []))
    provider = ContextFacetProvider(facets, manifest_dir="/path/to/manifest")

    # From OpenClaw workspace
    facets = openclaw_facets()
    provider = ContextFacetProvider(facets, workspace=ws, agent_id="sre")

    # Mixed — manifest + workspace + inline
    provider = ContextFacetProvider(
        facets=[
            ContextFacet(id="identity", role="identity",
                         source=InlineSource("You are the SRE agent.")),
            *openclaw_facets(),
        ],
        workspace=ws,
    )

The provider calls ``facet.resolve(ctx)`` for each facet with a context dict
containing ``workspace``, ``agent_id``, ``manifest_dir``, ``variables``.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from mas.runtime.contracts.context_contract import (
    ContextContract,
    ContextPart,
)
from mas.runtime.contracts.context_facet import ContextFacet

logger = logging.getLogger(__name__)


class ContextFacetProvider(ContextContract):
    """Resolves a list of ContextFacet declarations into ContextParts.

    Parameters
    ----------
    facets:
        List of facet declarations to resolve.
    workspace:
        Optional workspace for WorkspaceSource resolution.
    agent_id:
        Agent identifier for workspace path resolution.
    manifest_dir:
        Directory for FileSource / RefSource resolution.
    variables:
        Template variables for TemplateSource resolution.
    """

    def __init__(
        self,
        facets: Optional[List[ContextFacet]] = None,
        workspace: Optional[Any] = None,
        agent_id: str = "default",
        manifest_dir: Optional[str] = None,
        variables: Optional[Dict[str, str]] = None,
    ) -> None:
        super().__init__()
        self._facets: List[ContextFacet] = list(facets or [])
        self._workspace = workspace
        self._agent_id = agent_id
        self._manifest_dir = manifest_dir
        self._variables = variables or {}
        # Cache resolved parts (facet content is static within a session)
        self._cached: Optional[List[ContextPart]] = None

    @property
    def facets(self) -> List[ContextFacet]:
        return list(self._facets)

    def add_facet(self, facet: ContextFacet) -> None:
        """Add a facet after construction (invalidates cache)."""
        self._facets.append(facet)
        self._cached = None

    def collect_context(self, request: Any = None, **_kwargs: Any) -> List[ContextPart]:
        if self._cached is not None:
            return list(self._cached)

        ctx: Dict[str, Any] = {
            "workspace": self._workspace,
            "agent_id": self._agent_id,
            "manifest_dir": self._manifest_dir,
            "variables": self._variables,
        }

        parts: List[ContextPart] = []
        for facet in self._facets:
            try:
                part = facet.resolve(ctx)
                if part is not None:
                    parts.append(part)
                    logger.debug(
                        "Facet[%s] resolved: %s → %s (priority=%d, pinned=%s)",
                        facet.id,
                        facet.source.describe(),
                        part.placement.value,
                        part.priority,
                        part.pinned,
                    )
            except Exception as exc:
                logger.warning(
                    "Facet[%s] resolution failed: %s — skipped",
                    facet.id, exc,
                )

        self._cached = parts
        return list(parts)
