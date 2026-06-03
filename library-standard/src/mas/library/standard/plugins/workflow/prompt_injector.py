"""WorkflowPromptInjector — injects agent directory into the orchestrator's system prompt.

Migrated to ContextContract
----------------------------
This plugin now implements ``ContextContract`` instead of modifying
``messages[]`` directly in ``on_pre_llm_call``.

It contributes a ``ContextPart`` (placement: SYSTEM_AGENTS, priority: 20)
that lists sub-agent tool names and descriptions.  The ``ContextAssemblerPlugin``
is responsible for inserting this section into the final system message.

Relationship to DelegationContract
-----------------------------------
``DelegationContract`` (``LocalAgentDelegate``, or a remote transport delegate) is a
pure ``ToolContract`` — it provides ``delegate_to_{id}`` tools but does NOT
inject context.  Register a ``WorkflowPromptInjector`` alongside it to add
the "Available Agents" section to the system prompt.

Use this class when you want to describe available agents in the prompt
*without* wiring up actual delegation (e.g. a reasoning-only orchestrator
that delegates via hand-written instructions rather than LLM function calls).

Example injection (via ContextAssembler in the system message)::

    ## Available Agents

    You can delegate sub-tasks by calling these tools:

    ### delegate_to_telemetry
    **TelemetryAnalyst** — Analyses infrastructure metrics and traces.
    Capabilities: metrics, telemetry, anomaly_detection
"""

from __future__ import annotations

import logging
from typing import Any, List, Optional

from mas.runtime.contracts.context_contract import ContextContract, ContextPart

logger = logging.getLogger(__name__)


class WorkflowPromptInjector(ContextContract):
    """Contributes sub-agent descriptions as a system-prompt context section.

    Implements ``ContextContract.collect_context()`` — returns a single
    ``ContextPart`` with the agent directory, placed in the SYSTEM_AGENTS band.

    The ``ContextAssemblerPlugin`` will merge this part into the system message.
    No direct mutation of ``messages[]`` is performed.

    Parameters
    ----------
    agent_infos:
        List of delegate agent info objects to describe.
    inject_header:
        Header text for the injected block.
    """

    def __init__(
        self,
        agent_infos: List[Any],
        inject_header: str = "## Available Agents\n\nYou can delegate sub-tasks by calling these tools:\n",
    ) -> None:
        super().__init__()
        self._delegates = agent_infos
        self._inject_header = inject_header
        self._block: Optional[str] = None  # built lazily

    # ------------------------------------------------------------------
    # ContextContract
    # ------------------------------------------------------------------

    def collect_context(self, request: Any = None, **_kwargs: Any) -> List[ContextPart]:
        """Return an agent-directory ContextPart for the system prompt."""
        if not self._delegates:
            return []
        block = self._build_block()
        if not block:
            return []
        return [ContextPart.agents(
            content=block,
            source="agents",
            section_id=f"agents/directory/{id(self)}",
            pinned=True,
        )]

    # ------------------------------------------------------------------
    # Block builder
    # ------------------------------------------------------------------

    def _build_block(self) -> str:
        if self._block is not None:
            return self._block
        if not self._delegates:
            self._block = ""
            return ""
        lines: List[str] = [self._inject_header]
        for delegate in self._delegates:
            tool_name = f"delegate_to_{delegate.agent_id}"
            lines.append(f"### {tool_name}")
            lines.append(f"**{delegate.name}** — {delegate.description}")
            if delegate.capabilities:
                lines.append(f"Capabilities: {', '.join(delegate.capabilities)}")
            lines.append("")
        self._block = "\n".join(lines)
        return self._block

    # ------------------------------------------------------------------
    # Factory helper
    # ------------------------------------------------------------------

    @classmethod
    def from_mas_manifest(
        cls,
        agent_id: str,
        mas: Any,  # MASManifest
        **kwargs: Any,
    ) -> "WorkflowPromptInjector":
        """Build from a MASManifest for a given orchestrator agent."""
        workflow = mas.ensure_workflow()
        delegates: List[Any] = []
        for node in workflow.delegates_of(agent_id):
            manifest = mas.get_agent(node.agent_id)
            if manifest:
                delegates.append(manifest.get_card())
        return cls(agent_infos=delegates, **kwargs)

