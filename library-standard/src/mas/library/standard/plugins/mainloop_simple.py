"""SimpleMainLoop — single-shot execution topology.

The default main-loop: invoke the entry agent once.  All multi-agent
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

from mas.runtime.contracts.mainloop_contract import MainLoopContract, MainLoopRuntimeContext
from .core_plugins import TypeAPlugin


class SimpleMainLoop(TypeAPlugin, MainLoopContract):
    """One bus.send() — the DP handles everything internally."""

    plugin_id: str = "main_loop:simple@v1"
    implements = ["main_loop"]

    def run(self, runtime: MainLoopRuntimeContext, task: Dict[str, Any]) -> Dict[str, Any]:
        entry_agent = runtime.config.get("mas", {}).get("entry_agent", "coordinator")
        return runtime.bus.send(entry_agent, task)


# Register with the MainLoopContract factory so that _build_main_loop can
# find this implementation by name without a hard-coded local dict.
MainLoopContract.register_impl("simple", SimpleMainLoop)
