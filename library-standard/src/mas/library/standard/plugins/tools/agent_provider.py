"""AgentToolProvider — exposes workflow sub-agents as ToolContract tools.

Inspired by Wayflow/AgentSpec "Toolification":
    An orchestrator agent's complexity is hidden behind an AgentCard.
    Other agents (brokers) see a sub-agent as a single tool:
    ``delegate_to_<agent_id>(task: str, context: dict) → {result: str}``

For the "Available Agents" section in the system prompt, register a
separate ``WorkflowPromptInjector`` alongside this plugin.

For new code, prefer ``LocalAgentDelegate`` from
``mas.runtime.contracts.delegation_contract``, which provides the same
capabilities with a cleaner and more extensible interface.  ``AgentToolProvider``
is kept for backward compatibility with existing ``_build_agents_from_config()``
call sites.

Delegation flavors
------------------
``AgentToolProvider`` is the **local** flavor — sub-agents are built and called
in the same Python process via callbacks.  For the **A2A/remote** flavor, use
``A2AAgentDelegate`` from the same module.

How it works
------------
1. At construction, the provider receives the current agent's ID, the
   WorkflowSpec, and agent manifests for all sub-agents the current agent
   can delegate to.

2. ``list_tools()`` returns one tool spec per sub-agent (using AgentCard).

3. ``call_tool("delegate_to_telemetry", args)`` builds a fresh sub-agent in
   the current process (via ``agent_factory``) and calls ``handle_task()``.
"""

from __future__ import annotations

import logging
import uuid
from typing import Annotated, Any, Callable, Dict, List, Optional

from pydantic import BaseModel, BeforeValidator, ConfigDict

from mas.runtime.contracts.tool_contract import _to_json_str

from mas.runtime.contracts.tool_contract import ToolContract
from mas.runtime.manifest.agent_manifest import AgentManifest
from mas.runtime.manifest.workflow import WorkflowSpec


class _DelegationArgs(BaseModel):
    """Validated arguments for a ``delegate_to_<agent_id>`` tool call.

    The LLM occasionally sends a structured dict for the ``task`` field even
    though the schema declares ``task: string``.  The ``BeforeValidator``
    serialises any non-string value to JSON so the sub-agent always receives
    a plain string prompt.
    """

    model_config = ConfigDict(extra="allow")

    task: Annotated[
        str,
        BeforeValidator(_to_json_str),
    ] = ""
    context: Dict[str, Any] = {}

logger = logging.getLogger(__name__)


class AgentToolProvider(ToolContract):
    """Exposes sub-agents declared in a WorkflowSpec as delegate_to_ tools.

    For the agent directory in the system prompt, register a
    ``WorkflowPromptInjector`` alongside this plugin.

    Parameters
    ----------
    agent_id:
        ID of the current (orchestrator) agent.  Used to look up which
        sub-agents it can delegate to in the workflow.
    workflow:
        WorkflowSpec loaded from the MAS manifest.
    sub_agent_manifests:
        Dict mapping agent_id → AgentManifest for all potential delegates.
    agent_factory:
        Callable ``(agent_id: str, manifest: AgentManifest) → Any`` that
        builds and returns a ready-to-call agent instance.  Must expose a
        ``handle_task(task: dict) → dict`` method.
    """

    def __init__(
        self,
        agent_id: str,
        workflow: WorkflowSpec,
        sub_agent_manifests: Dict[str, AgentManifest],
        agent_factory: Callable[[str, AgentManifest], Any],
    ) -> None:
        super().__init__()
        self._orchestrator_id = agent_id
        self._workflow = workflow
        self._manifests = sub_agent_manifests
        self._factory = agent_factory
        # Tool spec cache (built once on first call to list_tools)
        self._tool_specs: Optional[List[Dict[str, Any]]] = None

    # ------------------------------------------------------------------
    # ToolContract interface
    # ------------------------------------------------------------------

    def list_tools(self) -> List[Dict[str, Any]]:
        """Return one delegate_to_<id> tool spec per accessible sub-agent."""
        if self._tool_specs is not None:
            return self._tool_specs

        specs: List[Dict[str, Any]] = []
        for delegate_node in self._workflow.delegates_of(self._orchestrator_id):
            manifest = self._manifests.get(delegate_node.agent_id)
            if manifest is None:
                logger.warning(
                    "AgentToolProvider: no manifest for delegate '%s', skipped",
                    delegate_node.agent_id,
                )
                continue
            delegate = manifest.get_card()
            specs.append({
                "name": f"delegate_to_{delegate.agent_id}",
                "description": f"Delegate a task to {delegate.name}. {delegate.description}",
                "parameters": delegate.input_schema,
                "tool_category": "delegation",
            })

        self._tool_specs = specs
        logger.debug(
            "AgentToolProvider[%s]: registered %d delegate tools: %s",
            self._orchestrator_id,
            len(specs),
            [s["name"] for s in specs],
        )
        return specs

    def call_tool(self, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute a delegation tool call.

        Tool name format: ``delegate_to_<agent_id>``
        Arguments:        ``{task: str, context?: dict}``

        The call is routed to a freshly-constructed sub-agent via the
        agent_factory.  The communication envelope wraps the task in a
        MessageContract-compatible shape for traceability.
        """
        if not tool_name.startswith("delegate_to_"):
            raise ValueError(
                f"AgentToolProvider: unexpected tool name '{tool_name}'. "
                "Expected 'delegate_to_<agent_id>'."
            )

        target_id = tool_name[len("delegate_to_"):]
        manifest = self._manifests.get(target_id)
        if manifest is None:
            return {
                "status": "error",
                "error": f"Agent '{target_id}' not found in manifest registry.",
                "tool": tool_name,
            }

        args = _DelegationArgs.model_validate(arguments)
        task_text: str = args.task
        context: Dict[str, Any] = args.context
        correlation_id: str = str(uuid.uuid4())

        # MessageContract-compatible envelope (for traceability / future transport swap)
        message_envelope: Dict[str, Any] = {
            "intent_type": "task",
            "schema_version": "v1.0",
            "correlation_id": correlation_id,
            "from_agent": self._orchestrator_id,
            "to_agent": target_id,
            "payload": {
                "task": task_text,
                "context": context,
            },
        }

        logger.info(
            "AgentToolProvider: %s → %s [correlation=%s] task=%r",
            self._orchestrator_id,
            target_id,
            correlation_id[:8],
            task_text[:100],
        )

        try:
            sub_agent = self._factory(target_id, manifest)
            # Normalize task for handle_task() API
            task_payload: Dict[str, Any] = {
                "prompt": task_text,
                "task_id": correlation_id,
                "context": context,
                "from_agent": self._orchestrator_id,
            }
            result = sub_agent.handle_task(task_payload)
            response = result.get("response") or result.get("content") or ""

            logger.info(
                "AgentToolProvider: %s ← %s [correlation=%s] response=%r",
                self._orchestrator_id,
                target_id,
                correlation_id[:8],
                str(response)[:100],
            )

            return {
                "status": "success",
                "result": response,
                "agent_id": target_id,
                "correlation_id": correlation_id,
                "metadata": result.get("metadata", {}),
            }

        except Exception as exc:
            logger.error(
                "AgentToolProvider: delegation to '%s' failed: %s",
                target_id,
                exc,
                exc_info=True,
            )
            return {
                "status": "error",
                "error": str(exc),
                "agent_id": target_id,
                "correlation_id": correlation_id,
                "tool": tool_name,
            }

    # ------------------------------------------------------------------
    # Factory helper — convenience method to build the provider from a MASManifest
    # ------------------------------------------------------------------

    @classmethod
    def from_mas_manifest(
        cls,
        agent_id: str,
        mas,  # MASManifest — avoid circular import with type hint
        agent_factory: Callable[[str, AgentManifest], Any],
    ) -> "AgentToolProvider":
        """Build an ``AgentToolProvider`` from a MASManifest.

        Args:
            agent_id:     Current (orchestrator) agent ID.
            mas:          MASManifest instance.
            agent_factory: Callable that builds a sub-agent given its ID and manifest.
        """
        workflow = mas.ensure_workflow()
        # Build manifest registry for all delegates of this agent
        delegate_nodes = workflow.delegates_of(agent_id)
        delegate_ids = {n.agent_id for n in delegate_nodes}
        sub_agent_manifests = {
            m.agent_id: m for m in mas.agents if m.agent_id in delegate_ids
        }
        return cls(
            agent_id=agent_id,
            workflow=workflow,
            sub_agent_manifests=sub_agent_manifests,
            agent_factory=agent_factory,
        )
