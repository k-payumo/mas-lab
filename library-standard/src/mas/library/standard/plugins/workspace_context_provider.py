"""WorkspaceContextProvider — loads prompt files from agent workspace into context.

Reads well-known Markdown files from the agent's workspace directory and
contributes them as ``ContextPart`` objects at the appropriate placement bands:

+-----------------+--------------------+-----------+
| File            | Placement          | Priority  |
+=================+====================+===========+
| IDENTITY.md     | SYSTEM_HEADER      | 5         |
| SOUL.md         | SYSTEM_HEADER      | 7         |
| USER.md         | SYSTEM_HEADER      | 8         |
| AGENTS.md       | SYSTEM_AGENTS      | 25        |
| TOOLS.md        | SYSTEM_TOOLS       | 35        |
| MEMORY.md       | SYSTEM_MEMORY      | 95        |
| memory/*.md     | SYSTEM_MEMORY      | 96+       |
+-----------------+--------------------+-----------+

These files are the *workspace-level* context — distinct from the manifest-level
``role.instructions`` (which is injected by ``RoleInstructionsProvider``).

OpenClaw equivalence
--------------------
- IDENTITY.md → OpenClaw ``IDENTITY.md`` (base identity prompt)
- SOUL.md     → OpenClaw ``SOUL.md``     (personality, decision posture, voice)
- USER.md     → OpenClaw ``USER.md``     (human operator profile)
- AGENTS.md   → OpenClaw ``AGENTS.md``   (team directory for delegation)
- TOOLS.md    → OpenClaw ``TOOLS.md``    (capability map, routing rules, restrictions)
- MEMORY.md   → OpenClaw ``MEMORY.md``   (persistent agent notes)

The workspace can be any ``Workspace`` implementation:
- ``RunWorkspace`` for real runs (auto-created under ``~/.mas/runs``)
- ``InMemoryWorkspace`` for tests / lab
- ``FileWorkspace`` for explicit paths
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from mas.library.standard.plugins.memory._workspace import (
    RunWorkspace,
    Workspace,
)
from mas.runtime.contracts.context_contract import (
    ContextContract,
    ContextPart,
    ContextPlacement,
)

logger = logging.getLogger(__name__)

# Mapping: filename → (placement, priority, section_id, role)
_FILE_PLACEMENT_MAP: Dict[str, tuple] = {
    "IDENTITY.md": (ContextPlacement.SYSTEM_HEADER, 5, "workspace/identity", "instruction"),
    "SOUL.md":     (ContextPlacement.SYSTEM_HEADER, 7, "workspace/soul", "instruction"),
    "USER.md":     (ContextPlacement.SYSTEM_HEADER, 8, "workspace/user", "shared_context"),
    "AGENTS.md":   (ContextPlacement.SYSTEM_AGENTS, 25, "workspace/agents", "shared_context"),
    "TOOLS.md":    (ContextPlacement.SYSTEM_TOOLS,  35, "workspace/tools", "instruction"),
    "MEMORY.md":   (ContextPlacement.SYSTEM_MEMORY, 95, "workspace/memory", "memory"),
}


class WorkspaceContextProvider(ContextContract):
    """Loads workspace prompt files and contributes them as context parts.

    Parameters
    ----------
    workspace:
        The agent workspace to read files from.
    agent_id:
        Agent identifier for path resolution.
    load_identity:
        Load IDENTITY.md.  Default: True.
    load_soul:
        Load SOUL.md (personality / decision posture).  Default: True.
    load_user:
        Load USER.md (human operator profile).  Default: True.
    load_agents:
        Load AGENTS.md.  Default: True.
    load_tools:
        Load TOOLS.md (capability map / routing rules).  Default: True.
    load_memory:
        Load MEMORY.md and memory/*.md.  Default: True.
    """

    def __init__(
        self,
        workspace: Optional[Workspace] = None,
        agent_id: str = "default",
        load_identity: bool = True,
        load_soul: bool = True,
        load_user: bool = True,
        load_agents: bool = True,
        load_tools: bool = True,
        load_memory: bool = True,
    ) -> None:
        super().__init__()
        self._workspace = workspace
        self._agent_id = agent_id
        self._load_identity = load_identity
        self._load_soul = load_soul
        self._load_user = load_user
        self._load_agents = load_agents
        self._load_tools = load_tools
        self._load_memory = load_memory

    @property
    def workspace(self) -> Optional[Workspace]:
        return self._workspace

    def collect_context(self, request: Any = None, **_kwargs: Any) -> List[ContextPart]:
        if self._workspace is None:
            return []

        parts: List[ContextPart] = []

        # Load well-known files
        _skip_map = {
            "IDENTITY.md": not self._load_identity,
            "SOUL.md": not self._load_soul,
            "USER.md": not self._load_user,
            "AGENTS.md": not self._load_agents,
            "TOOLS.md": not self._load_tools,
            "MEMORY.md": not self._load_memory,
        }
        for filename, (placement, priority, section_id, role) in _FILE_PLACEMENT_MAP.items():
            if _skip_map.get(filename, False):
                continue

            content = self._read_file(filename)
            if content:
                parts.append(ContextPart(
                    content=content,
                    placement=placement,
                    priority=priority,
                    source=f"workspace:{filename}",
                    section_id=section_id,
                    role=role,
                    pinned=(filename == "IDENTITY.md"),  # Identity is always pinned
                    metadata={"workspace_file": filename},
                ))

        # Load additional memory/*.md files
        if self._load_memory and isinstance(self._workspace, RunWorkspace):
            extra_files = self._workspace.list_prompt_files(self._agent_id)
            for fname in extra_files:
                if fname.startswith("memory/") and fname.endswith(".md"):
                    content = self._workspace.read_prompt_file(fname, self._agent_id)
                    if content:
                        parts.append(ContextPart(
                            content=content,
                            placement=ContextPlacement.SYSTEM_MEMORY,
                            priority=96,
                            source=f"workspace:{fname}",
                            section_id=f"workspace/{fname}",
                            role="memory",
                            pinned=False,
                            metadata={"workspace_file": fname},
                        ))

        return parts

    def _read_file(self, filename: str) -> Optional[str]:
        """Read a workspace file, returning None if absent or empty."""
        try:
            if isinstance(self._workspace, RunWorkspace):
                content = self._workspace.read_prompt_file(filename, self._agent_id)
            else:
                content = self._workspace.read_memory_file(self._agent_id, filename).content
            if content and content.strip():
                return content.strip()
        except Exception as exc:
            logger.debug("WorkspaceContextProvider: failed to read %s: %s", filename, exc)
        return None
