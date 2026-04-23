"""Skill-scoped tool policy (SK4) — per-skill tool allow/deny boundary.

When a skill is activated, it may restrict which tools are available
to the agent during that skill's execution. This plugin enforces
skill-level tool boundaries.

OC equivalent: Layer 8 of the 9-layer tool policy.

Usage in skill YAML frontmatter::

    ---
    name: code-review
    requires:
      tools:
        allow: [read_file, search_code]
        deny: [write_file, run_command]
    ---
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Dict, FrozenSet, List, Optional, Set

from mas.runtime.contracts.base import BasePlugin

logger = logging.getLogger(__name__)


@dataclass
class SkillToolPolicy:
    """Tool policy scoped to a single skill."""
    skill_name: str
    allowed_tools: Optional[FrozenSet[str]] = None   # None = all allowed
    denied_tools: FrozenSet[str] = field(default_factory=frozenset)

    def is_tool_permitted(self, tool_name: str) -> bool:
        """Check if a tool is permitted under this skill's policy."""
        if tool_name in self.denied_tools:
            return False
        if self.allowed_tools is not None and tool_name not in self.allowed_tools:
            return False
        return True


class SkillToolPolicyPlugin(BasePlugin):
    """Enforce skill-scoped tool boundaries (SK4).

    Activated skills register their tool policies. During tool selection,
    this plugin filters out tools that the active skill does not permit.
    """

    plugin_id: str = "skill_tool_policy@v1"

    def __init__(self) -> None:
        self._active_policies: Dict[str, SkillToolPolicy] = {}
        self._enforcement_log: List[Dict[str, Any]] = []

    def register_policy(self, policy: SkillToolPolicy) -> None:
        """Register a skill's tool policy."""
        self._active_policies[policy.skill_name] = policy
        logger.debug("SK4: registered tool policy for skill %s", policy.skill_name)

    def deregister_policy(self, skill_name: str) -> None:
        """Remove a skill's tool policy (skill deactivated)."""
        self._active_policies.pop(skill_name, None)

    def filter_tools(
        self, tools: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        """Filter tools according to all active skill policies.

        A tool is permitted only if ALL active policies allow it.
        """
        if not self._active_policies:
            return tools

        result = []
        for tool in tools:
            name = tool.get("name", "") if isinstance(tool, dict) else getattr(tool, "name", "")
            permitted = all(
                p.is_tool_permitted(name)
                for p in self._active_policies.values()
            )
            if permitted:
                result.append(tool)
            else:
                self._enforcement_log.append({
                    "tool": name,
                    "action": "denied",
                    "policies": [
                        p.skill_name
                        for p in self._active_policies.values()
                        if not p.is_tool_permitted(name)
                    ],
                })
        return result

    @property
    def enforcement_log(self) -> List[Dict[str, Any]]:
        """Log of enforcement decisions."""
        return list(self._enforcement_log)

    @property
    def active_skill_count(self) -> int:
        return len(self._active_policies)
