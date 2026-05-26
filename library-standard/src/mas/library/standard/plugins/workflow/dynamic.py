"""DynamicWorkflow — single-shot execution topology.

The default workflow: invoke the entry agent once.  All multi-agent
coordination (if any) happens *inside* that agent's ``handle_task()`` via the
active DesignPattern (e.g. ReAct tool-calls that delegate to sub-agents).

OTel topology produced::

    {app}.workflow
      └── orchestrator.agent          ← one AGENT span
            ├── llm_call              ← N internal LLM turns
            ├── tool_call(delegate_to_sre)
            │     └── sre.agent
            └── tool_call(delegate_to_comms)
                  └── comms.agent
"""
from __future__ import annotations

from typing import Any, Dict

from mas.runtime.contracts.coordination_contract import CoordinationContract, CoordinationRuntimeContext

from ..core_plugins import TypeAPlugin


class DynamicWorkflow(TypeAPlugin, CoordinationContract):
    """One bus.send() — the DP handles everything internally."""

    plugin_id: str = "workflow:dynamic@v1"
    implements = ["workflow"]

    def run(self, runtime: CoordinationRuntimeContext, task: Dict[str, Any]) -> Dict[str, Any]:
        entry_agent = runtime.config.get("mas", {}).get("entry_agent", "coordinator")
        return runtime.bus.send(entry_agent, task)


# Register with the CoordinationContract factory so that _build_workflow can
# find this implementation by name without a hard-coded local dict.
CoordinationContract.register_impl("dynamic", DynamicWorkflow)
