"""AsyncDynamicWorkflow — concurrent sub-agent dispatch.

Like ``DynamicWorkflow`` but uses ``asyncio`` for non-blocking transport.
When the entry agent issues multiple ``delegate_to_*`` tool calls in a
single LLM turn, they are dispatched concurrently via ``asyncio.gather()``
instead of sequentially.

Latency improvement:  sequential = sum(latencies)
                      concurrent = max(latencies)

Usage::

    workflow: async_dynamic    # in agent.yaml or flavour overlay
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict

from mas.runtime.contracts.coordination_contract import CoordinationContract, CoordinationRuntimeContext

from ..core_plugins import TypeAPlugin

logger = logging.getLogger(__name__)


class AsyncDynamicWorkflow(TypeAPlugin, CoordinationContract):
    """Async workflow — enables concurrent sub-agent fan-out.

    Behaviour:
    1. Sends task to the entry agent via ``bus.send()`` (sync, first turn).
    2. If the runtime's tool executor detects multiple ``delegate_to_*`` calls
       in one LLM turn, it can use ``bus.send_async()`` + ``gather()`` for
       concurrent dispatch.

    The workflow itself runs in an asyncio event loop.  If no loop is running
    (CLI context), one is created transparently.
    """

    plugin_id: str = "workflow:async_dynamic@v1"
    implements = ["workflow"]

    def run(self, runtime: CoordinationRuntimeContext, task: Dict[str, Any]) -> Dict[str, Any]:
        """Entry point — delegates to the async implementation."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None

        if loop and loop.is_running():
            # Already inside an event loop (e.g. Jupyter, FastAPI).
            # Create a new thread to avoid "cannot run nested event loop".
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(asyncio.run, self._run_async(runtime, task))
                return future.result()
        else:
            return asyncio.run(self._run_async(runtime, task))

    async def _run_async(
        self, runtime: CoordinationRuntimeContext, task: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Async implementation — uses ``send_async`` for the entry agent."""
        entry_agent = runtime.config.get("mas", {}).get("entry_agent", "coordinator")
        bus = runtime.bus

        if hasattr(bus, "send_async"):
            logger.debug("[async_dynamic_workflow] dispatching to %s via send_async", entry_agent)
            return await bus.send_async(entry_agent, task)
        else:
            # Fallback: wrap sync send in a thread
            logger.debug("[async_dynamic_workflow] fallback to sync send for %s", entry_agent)
            return await asyncio.to_thread(bus.send, entry_agent, task)

    async def gather_delegations(
        self,
        bus: Any,
        delegations: list[Dict[str, Any]],
    ) -> list[Dict[str, Any]]:
        """Fan-out multiple delegations concurrently.

        Called by the runtime's tool executor when it detects N > 1
        ``delegate_to_*`` calls in a single LLM turn.

        Args:
            bus: Transport bus with ``send_async(agent_id, task)`` method.
            delegations: List of ``{agent_id, task}`` dicts.

        Returns:
            List of results in the same order as *delegations*.
        """
        if not hasattr(bus, "send_async"):
            # Sync fallback — sequential
            return [bus.send(d["agent_id"], d["task"]) for d in delegations]

        coros = [bus.send_async(d["agent_id"], d["task"]) for d in delegations]
        results = await asyncio.gather(*coros, return_exceptions=True)

        # Convert exceptions to error dicts
        final = []
        for i, r in enumerate(results):
            if isinstance(r, Exception):
                agent_id = delegations[i]["agent_id"]
                logger.error("[async_dynamic_workflow] delegation to %s failed: %s", agent_id, r)
                final.append({
                    "status": "error",
                    "agent_id": agent_id,
                    "error": str(r),
                })
            else:
                final.append(r)
        return final


# Register so _build_workflow can find it by name.
CoordinationContract.register_impl("async_dynamic", AsyncDynamicWorkflow)
