"""Context Facets — declarative, composable prompt sections.

A ``ContextFacet`` declares ONE section of the agent's prompt:
**what** to load, **from where**, and **where** to place it.

The existing ``ContextPart`` is the *runtime artifact* (resolved content +
metadata).  A facet is the *declaration* that produces a part at assembly
time.  This separation enables:

- **Manifest-level composition**: ``spec.context[]`` declares facets in YAML.
- **Universal mapping**: OpenClaw ``IDENTITY.md``, MAS ``role.instructions``,
  design-pattern templates all become facets with different sources.
- **Semantic roles**: well-known roles (identity, intent, agents, memory…)
  carry default placement + priority, overridable per-facet.

Architecture
------------
::

    ContextFacet          ─(declares)─→  FacetSource
         │                                   │
         │ resolve(ctx)                      │ resolve(ctx)
         ↓                                   ↓
    ContextPart           ←─────────────  str content

Well-known semantic roles
-------------------------
Each role maps to a default (placement, priority, pinned) triple:

+--------------+-------------------+----------+--------+
| Role         | Placement         | Priority | Pinned |
+==============+===================+==========+========+
| identity     | SYSTEM_HEADER     | 0        | True   |
| intent       | SYSTEM_HEADER     | 1        | True   |
| persona      | SYSTEM_HEADER     | 2        | True   |
| pattern      | SYSTEM_PATTERN    | 10       | False  |
| agents       | SYSTEM_AGENTS     | 25       | False  |
| tools        | SYSTEM_TOOLS      | 35       | False  |
| skills       | SYSTEM_SKILLS     | 45       | False  |
| ontology     | SYSTEM_ONTOLOGY   | 55       | False  |
| guidelines   | SYSTEM_BODY       | 60       | False  |
| examples     | SYSTEM_BODY       | 70       | False  |
| memory       | SYSTEM_MEMORY     | 95       | False  |
+--------------+-------------------+----------+--------+

These defaults are just starting points — any field can be overridden.

OpenClaw mapping
----------------
::

    IDENTITY.md  →  ContextFacet(id="identity", role="identity",
                        source=WorkspaceSource("IDENTITY.md"))
    AGENTS.md    →  ContextFacet(id="agents", role="agents",
                        source=WorkspaceSource("AGENTS.md"))
    MEMORY.md    →  ContextFacet(id="memory", role="memory",
                        source=WorkspaceSource("MEMORY.md"))

MAS manifest mapping
--------------------
::

    spec.role.instructions  →  ContextFacet(id="role_instructions",
                                   role="identity",
                                   source=InlineSource(text))

    spec.context:
      - id: incident_guidelines
        role: guidelines
        source:
          file: ./prompts/guidelines.md

Manifest YAML syntax
---------------------
::

    spec:
      context:
        - id: identity
          role: identity
          source:
            inline: "You are a SRE triage agent."

        - id: guidelines
          role: guidelines
          source:
            file: ./prompts/guidelines.md

        - id: team
          role: agents
          source:
            workspace: AGENTS.md

        - id: custom
          placement: system_body
          priority: 65
          pinned: false
          source:
            inline: "Always respond in JSON."
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from mas.runtime.contracts.context_contract import (
    ContextPart,
    ContextPlacement,
)

logger = logging.getLogger(__name__)


# =====================================================================
# Well-known semantic roles → default placement
# =====================================================================

@dataclass(frozen=True)
class _RoleDefaults:
    """Default placement, priority, pinned for a semantic role."""
    placement: ContextPlacement
    priority: int
    pinned: bool


ROLE_DEFAULTS: Dict[str, _RoleDefaults] = {
    "identity":   _RoleDefaults(ContextPlacement.SYSTEM_HEADER,   0,  True),
    "intent":     _RoleDefaults(ContextPlacement.SYSTEM_HEADER,   1,  True),
    "persona":    _RoleDefaults(ContextPlacement.SYSTEM_HEADER,   2,  True),
    "pattern":    _RoleDefaults(ContextPlacement.SYSTEM_PATTERN,  10, False),
    "agents":     _RoleDefaults(ContextPlacement.SYSTEM_AGENTS,   25, False),
    "tools":      _RoleDefaults(ContextPlacement.SYSTEM_TOOLS,    35, False),
    "skills":     _RoleDefaults(ContextPlacement.SYSTEM_SKILLS,   45, False),
    "ontology":   _RoleDefaults(ContextPlacement.SYSTEM_ONTOLOGY, 55, False),
    "guidelines": _RoleDefaults(ContextPlacement.SYSTEM_BODY,     60, False),
    "examples":   _RoleDefaults(ContextPlacement.SYSTEM_BODY,     70, False),
    "memory":     _RoleDefaults(ContextPlacement.SYSTEM_MEMORY,   95, False),
}


# =====================================================================
# FacetSource — where the content comes from
# =====================================================================

class FacetSource(ABC):
    """Abstract source of a facet's content."""

    @abstractmethod
    def resolve(self, ctx: Dict[str, Any]) -> Optional[str]:
        """Resolve the source to a text string.

        Parameters
        ----------
        ctx:
            Resolution context — may contain ``manifest_dir``, ``workspace``,
            ``agent_id``, ``variables``, etc.  Each source type uses only the
            keys it needs.

        Returns None if the source is unavailable (file missing, etc.).
        """
        ...

    @abstractmethod
    def describe(self) -> str:
        """Human-readable description for logs / observability."""
        ...


class InlineSource(FacetSource):
    """Hardcoded text content."""

    def __init__(self, text: str) -> None:
        self._text = text

    def resolve(self, ctx: Dict[str, Any]) -> Optional[str]:
        return self._text if self._text and self._text.strip() else None

    def describe(self) -> str:
        preview = self._text[:40] + "…" if len(self._text) > 40 else self._text
        return f"inline({preview!r})"


class FileSource(FacetSource):
    """Load from a file path, resolved relative to manifest_dir."""

    def __init__(self, path: str) -> None:
        self._path = path

    def resolve(self, ctx: Dict[str, Any]) -> Optional[str]:
        manifest_dir = ctx.get("manifest_dir")
        if manifest_dir:
            full = (Path(manifest_dir) / self._path).resolve()
        else:
            full = Path(self._path).resolve()
        if not full.is_file():
            logger.debug("FileSource: %s not found", full)
            return None
        text = full.read_text(encoding="utf-8").strip()
        return text if text else None

    def describe(self) -> str:
        return f"file({self._path})"


class WorkspaceSource(FacetSource):
    """Load from a workspace prompt file (IDENTITY.md, AGENTS.md, etc.)."""

    def __init__(self, filename: str) -> None:
        self._filename = filename

    def resolve(self, ctx: Dict[str, Any]) -> Optional[str]:
        workspace = ctx.get("workspace")
        agent_id = ctx.get("agent_id", "default")
        if workspace is None:
            return None
        try:
            # Try prompt file helpers first (RunWorkspace)
            if hasattr(workspace, "read_prompt_file"):
                content = workspace.read_prompt_file(self._filename, agent_id)
                if content and content.strip():
                    return content.strip()
                return None
            # Fall back to memory file (FileWorkspace / InMemoryWorkspace)
            mf = workspace.read_memory_file(agent_id, self._filename)
            if mf.content and mf.content.strip():
                return mf.content.strip()
            return None
        except Exception as exc:
            logger.debug("WorkspaceSource: %s read failed: %s", self._filename, exc)
            return None

    def describe(self) -> str:
        return f"workspace({self._filename})"


class RefSource(FacetSource):
    """Load via instructions_ref (local file, bundle://, @library)."""

    def __init__(self, ref: str) -> None:
        self._ref = ref

    def resolve(self, ctx: Dict[str, Any]) -> Optional[str]:
        manifest_dir = ctx.get("manifest_dir")
        if manifest_dir is None:
            manifest_dir = "."
        try:
            from mas.runtime.manifest.bundle_loader import resolve_instructions_ref
            return resolve_instructions_ref(self._ref, Path(manifest_dir))
        except (FileNotFoundError, ValueError) as exc:
            logger.warning("RefSource: %s resolution failed: %s", self._ref, exc)
            return None

    def describe(self) -> str:
        return f"ref({self._ref})"


class TemplateSource(FacetSource):
    """String template with variable substitution."""

    def __init__(self, template: str, variables: Optional[Dict[str, str]] = None) -> None:
        self._template = template
        self._variables = variables or {}

    def resolve(self, ctx: Dict[str, Any]) -> Optional[str]:
        merged = {**self._variables, **ctx.get("variables", {})}
        try:
            text = self._template.format_map(merged)
            return text.strip() if text.strip() else None
        except (KeyError, ValueError) as exc:
            logger.warning("TemplateSource: substitution failed: %s", exc)
            return None

    def describe(self) -> str:
        preview = self._template[:40] + "…" if len(self._template) > 40 else self._template
        return f"template({preview!r})"


# =====================================================================
# ContextFacet — the declaration
# =====================================================================

@dataclass
class ContextFacet:
    """A declarative prompt section.

    Declares: what content to load (``source``), what semantic role it plays,
    and where to place it in assembled context.

    Parameters
    ----------
    id:
        Unique identifier within the facet set (e.g. ``"identity"``,
        ``"incident_guidelines"``).
    source:
        How to obtain the content (inline, file, workspace, ref, template).
    role:
        Semantic role — if it matches a well-known role, default placement/
        priority/pinned are inherited.  Can be any string for custom roles.
    placement:
        Override placement band.  If None, inherited from role defaults.
    priority:
        Override priority within placement.  If None, inherited from role.
    pinned:
        Override pinned flag.  If None, inherited from role.
    enabled:
        Set to False to skip this facet without removing it.
    metadata:
        Extra metadata passed through to the emitted ContextPart.
    """

    id: str
    source: FacetSource
    role: str = ""
    placement: Optional[ContextPlacement] = None
    priority: Optional[int] = None
    pinned: Optional[bool] = None
    enabled: bool = True
    metadata: Dict[str, Any] = field(default_factory=dict)

    def effective_placement(self) -> ContextPlacement:
        """Resolve placement: explicit > role default > SYSTEM_BODY."""
        if self.placement is not None:
            return self.placement
        defaults = ROLE_DEFAULTS.get(self.role)
        if defaults:
            return defaults.placement
        return ContextPlacement.SYSTEM_BODY

    def effective_priority(self) -> int:
        """Resolve priority: explicit > role default > 60."""
        if self.priority is not None:
            return self.priority
        defaults = ROLE_DEFAULTS.get(self.role)
        if defaults:
            return defaults.priority
        return 60

    def effective_pinned(self) -> bool:
        """Resolve pinned: explicit > role default > False."""
        if self.pinned is not None:
            return self.pinned
        defaults = ROLE_DEFAULTS.get(self.role)
        if defaults:
            return defaults.pinned
        return False

    def resolve(self, ctx: Dict[str, Any]) -> Optional[ContextPart]:
        """Resolve this facet into a ContextPart (or None if source is empty)."""
        if not self.enabled:
            return None
        content = self.source.resolve(ctx)
        if not content:
            return None
        _src_desc = self.source.describe()
        return ContextPart(
            content=content,
            placement=self.effective_placement(),
            priority=self.effective_priority(),
            source=f"facet:{self.id}",
            section_id=f"facet/{self.id}",
            role=self.role or self.id,
            pinned=self.effective_pinned(),
            metadata={
                **self.metadata,
                "facet_id": self.id,
                "facet_source": _src_desc,
            },
            provenance={
                "mechanism": "inject",
                "trigger": "runtime_default",
                "actor": "context_facet",
                "source_type": "skill_catalog" if self.role == "skills" else "facet",
                "source_id": _src_desc,
                "via": "collect_context",
            },
        )


# =====================================================================
# OpenClaw preset — well-known workspace facets
# =====================================================================

def openclaw_facets() -> List[ContextFacet]:
    """Return the canonical OpenClaw workspace facets.

    Maps OpenClaw's workspace files to facets with semantic roles:
    - IDENTITY.md → identity (SYSTEM_HEADER, priority 0, pinned)
    - SOUL.md     → persona  (SYSTEM_HEADER, priority 2)
    - USER.md     → guidelines (SYSTEM_HEADER, priority 8, custom placement)
    - AGENTS.md   → agents   (SYSTEM_AGENTS, priority 25)
    - TOOLS.md    → tools    (SYSTEM_TOOLS, priority 35)
    - MEMORY.md   → memory   (SYSTEM_MEMORY, priority 95)
    """
    return [
        ContextFacet(
            id="identity",
            role="identity",
            source=WorkspaceSource("IDENTITY.md"),
        ),
        ContextFacet(
            id="soul",
            role="persona",
            source=WorkspaceSource("SOUL.md"),
        ),
        ContextFacet(
            id="user_profile",
            role="guidelines",
            placement=ContextPlacement.SYSTEM_HEADER,
            priority=8,
            source=WorkspaceSource("USER.md"),
        ),
        ContextFacet(
            id="agents",
            role="agents",
            source=WorkspaceSource("AGENTS.md"),
        ),
        ContextFacet(
            id="tools",
            role="tools",
            source=WorkspaceSource("TOOLS.md"),
        ),
        ContextFacet(
            id="memory",
            role="memory",
            source=WorkspaceSource("MEMORY.md"),
        ),
    ]


# =====================================================================
# Manifest parsing — spec.context[] → List[ContextFacet]
# =====================================================================

def parse_facets_from_manifest(
    context_entries: List[Dict[str, Any]],
) -> List[ContextFacet]:
    """Parse ``spec.context`` YAML entries into ContextFacet objects.

    Each entry::

        id: string (required)
        role: string (optional — well-known role for defaults)
        placement: string (optional — override)
        priority: int (optional — override)
        pinned: bool (optional — override)
        enabled: bool (optional, default true)
        source:
          inline: string
          # OR
          file: string (relative to manifest_dir)
          # OR
          workspace: string (workspace filename)
          # OR
          ref: string (instructions_ref)
          # OR
          template: string
          variables: dict
    """
    facets: List[ContextFacet] = []
    for entry in context_entries:
        facet_id = entry.get("id")
        if not facet_id:
            logger.warning("spec.context entry missing 'id' — skipped: %s", entry)
            continue

        # Parse source
        source_spec = entry.get("source", {})
        source = _parse_source(source_spec)
        if source is None:
            logger.warning(
                "spec.context[%s]: no valid source — skipped", facet_id,
            )
            continue

        # Parse optional placement override
        placement_str = entry.get("placement")
        placement = None
        if placement_str:
            try:
                placement = ContextPlacement(placement_str)
            except ValueError:
                logger.warning(
                    "spec.context[%s]: unknown placement %r — using role default",
                    facet_id, placement_str,
                )

        facets.append(ContextFacet(
            id=facet_id,
            source=source,
            role=entry.get("role", ""),
            placement=placement,
            priority=entry.get("priority"),
            pinned=entry.get("pinned"),
            enabled=entry.get("enabled", True),
            metadata=entry.get("metadata", {}),
        ))

    return facets


def _parse_source(spec: Dict[str, Any]) -> Optional[FacetSource]:
    """Parse a source specification dict into a FacetSource."""
    if not spec:
        return None
    if "inline" in spec:
        return InlineSource(spec["inline"])
    if "file" in spec:
        return FileSource(spec["file"])
    if "workspace" in spec:
        return WorkspaceSource(spec["workspace"])
    if "ref" in spec:
        return RefSource(spec["ref"])
    if "template" in spec:
        return TemplateSource(spec["template"], spec.get("variables", {}))
    return None


# =====================================================================
# Skill facets — auto-inject skills into SYSTEM_SKILLS band
# =====================================================================

def skill_facets(skill_files: Dict[str, str]) -> List[ContextFacet]:
    """Create facets that auto-inject skill markdown files into the prompt.

    This is the *context path* for skills — the alternative to the
    *tool path* (``SkillPlugin`` exposing ``consult_skills``).  Both
    approaches are composable: an agent can have both skill facets
    (auto-injected context) and SkillPlugin (on-demand tool).

    Parameters
    ----------
    skill_files:
        Mapping of ``{stem: absolute_path}`` — typically produced by
        the builder's ``_resolve_skill_file()`` proximity search.

    Returns
    -------
    One facet per skill file, each with role ``"skills"``
    (inherits ``SYSTEM_SKILLS`` placement, priority 45).
    """
    facets: List[ContextFacet] = []
    for stem, fpath in sorted(skill_files.items()):
        facets.append(ContextFacet(
            id=f"skill/{stem}",
            role="skills",
            source=FileSource(fpath),
        ))
    return facets
