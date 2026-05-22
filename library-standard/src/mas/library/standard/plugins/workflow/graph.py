"""GraphWorkflow — unified heterogeneous graph execution topology.

Each node in the workflow graph declares its own **dispatch mode**:

- ``sequential``: execute children one-by-one in topological order (default).
- ``parallel``:   fan-out all eligible children concurrently.
- ``llm``:        the node's LLM decides which child(ren) to route to
  (via ``delegate_to_*`` tools — the DesignPattern drives internally).
- ``supervised``: external loop — re-invoke the node after each child,
  until the node outputs ``{"type": "done", ...}``.

This subsumes DynamicWorkflow, SequentialWorkflow, SupervisedWorkflow,
and AsyncDynamicWorkflow as special cases of a single graph where all
nodes share one dispatch mode.

Example ``mas.yaml``::

    workflow:
      type: graph
      entry: coordinator
      nodes:
        - id: coordinator
          agent: coordinator
          role: broker
          dispatch: llm
          delegates_to: [analyze, fallback]
        - id: analyze
          agent: analyze
          dispatch: sequential
        - id: review
          agent: review
          dispatch: parallel
        - id: critic_a
          agent: critic_a
        - id: critic_b
          agent: critic_b
      edges:
        - from: coordinator
          to: analyze
        - from: coordinator
          to: fallback
        - from: analyze
          to: review
        - from: review
          to: critic_a
        - from: review
          to: critic_b
          condition: "nodes.analyze.severity >= 3"

Configuration::

    mas:
      workflow: graph
      workflow_config:
        max_supervised_rounds: 10   # per supervised node
"""
from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from typing import Any, Dict, List, Optional

from mas.runtime.contracts.coordination_contract import CoordinationContract, CoordinationRuntimeContext
from mas.runtime.manifest.workflow import (
    DispatchMode,
    WorkflowEdge,
    WorkflowSpec,
)

from .helpers import extract_routing_decision, build_supervisor_prompt
from .sequential import _evaluate_condition, _topological_sort

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# GraphWorkflow
# ---------------------------------------------------------------------------

class GraphWorkflow(CoordinationContract):
    """Unified graph workflow with per-node dispatch modes."""

    plugin_id: str = "workflow:graph@v1"
    implements = ["workflow"]

    def __init__(self, max_supervised_rounds: int = 10) -> None:
        self._max_supervised_rounds = max_supervised_rounds

    def run(self, runtime: CoordinationRuntimeContext, task: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the graph starting from the entry node."""
        config = runtime.config
        wf_data = config.get("workflow", config.get("mas", {}).get("workflow_spec", {}))
        wf_config = config.get("mas", {}).get("workflow_config", {})

        if isinstance(wf_data, dict):
            spec = WorkflowSpec.from_dict(wf_data)
        else:
            spec = wf_data

        max_rounds = wf_config.get(
            "max_supervised_rounds",
            self._max_supervised_rounds,
        )

        # Build adjacency: node_id → list of outgoing edges
        outgoing: Dict[str, List[WorkflowEdge]] = defaultdict(list)
        for edge in spec.edges:
            outgoing[edge.from_node].append(edge)

        # Accumulated node outputs (for condition evaluation + context passing)
        outputs: Dict[str, Any] = {}

        result = self._execute_node(
            node_id=spec.entry,
            runtime=runtime,
            task=task,
            spec=spec,
            outgoing=outgoing,
            outputs=outputs,
            max_supervised_rounds=max_rounds,
        )
        return result

    def _execute_node(
        self,
        node_id: str,
        runtime: CoordinationRuntimeContext,
        task: Dict[str, Any],
        spec: WorkflowSpec,
        outgoing: Dict[str, List[WorkflowEdge]],
        outputs: Dict[str, Any],
        max_supervised_rounds: int,
    ) -> Dict[str, Any]:
        """Execute a single node, then dispatch to children based on its mode."""
        node = spec.get_node(node_id)
        if node is None:
            logger.warning("[graph-workflow] node %s not found — skipping", node_id)
            return None

        if node_id not in runtime.agents:
            logger.warning("[graph-workflow] node %s has no agent — skipping", node_id)
            return None

        dispatch = node.dispatch

        # For LLM dispatch: the node itself handles routing via DP tool-calls.
        # We just send the task and let the agent's DesignPattern drive.
        if dispatch == DispatchMode.LLM:
            return self._dispatch_llm(
                node_id, runtime, task, spec, outgoing, outputs,
                max_supervised_rounds,
            )

        # For supervised dispatch: external loop on this node.
        if dispatch == DispatchMode.SUPERVISED:
            return self._dispatch_supervised(
                node_id, runtime, task, spec, outgoing, outputs,
                max_supervised_rounds,
            )

        # For sequential/parallel: execute this node first, then its children.
        prompt = self._build_context_prompt(task, outputs)
        logger.info("[graph-workflow] executing node %s (dispatch=%s)", node_id, dispatch.value)
        result = runtime.bus.send(node_id, {**task, "prompt": prompt})
        outputs[node_id] = result

        # Determine eligible children via edge conditions
        children = self._eligible_children(node_id, outgoing, outputs, task)
        if not children:
            return result

        if dispatch == DispatchMode.PARALLEL:
            child_result = self._dispatch_parallel(
                children, runtime, task, spec, outgoing, outputs,
                max_supervised_rounds,
            )
        else:
            # SEQUENTIAL (default)
            child_result = self._dispatch_sequential(
                children, runtime, task, spec, outgoing, outputs,
                max_supervised_rounds,
            )
        # If no child produced output, return this node's own result.
        if child_result.get("content"):
            return child_result
        return result

    # ------------------------------------------------------------------
    # Dispatch strategies
    # ------------------------------------------------------------------

    def _dispatch_sequential(
        self,
        children: List[str],
        runtime: CoordinationRuntimeContext,
        task: Dict[str, Any],
        spec: WorkflowSpec,
        outgoing: Dict[str, List[WorkflowEdge]],
        outputs: Dict[str, Any],
        max_supervised_rounds: int,
    ) -> Dict[str, Any]:
        """Execute children one by one in topological order."""
        # Sort children respecting the subgraph topology
        all_nodes = [n.id for n in spec.nodes]
        try:
            topo_order = _topological_sort(all_nodes, spec.edges)
        except ValueError:
            topo_order = all_nodes
        ordered = [c for c in topo_order if c in children]

        last_result: Dict[str, Any] = {"content": ""}
        for child_id in ordered:
            child_result = self._execute_node(
                child_id, runtime, task, spec, outgoing, outputs,
                max_supervised_rounds,
            )
            if child_result is not None:
                last_result = child_result
        return last_result

    def _dispatch_parallel(
        self,
        children: List[str],
        runtime: CoordinationRuntimeContext,
        task: Dict[str, Any],
        spec: WorkflowSpec,
        outgoing: Dict[str, List[WorkflowEdge]],
        outputs: Dict[str, Any],
        max_supervised_rounds: int,
    ) -> Dict[str, Any]:
        """Fan-out: execute all children concurrently."""
        bus = runtime.bus

        if hasattr(bus, "send_async"):
            # True async path
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = None

            if loop and loop.is_running():
                import concurrent.futures
                with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                    future = pool.submit(
                        asyncio.run,
                        self._parallel_async(
                            children, runtime, task, spec, outgoing, outputs,
                            max_supervised_rounds,
                        ),
                    )
                    return future.result()
            else:
                return asyncio.run(
                    self._parallel_async(
                        children, runtime, task, spec, outgoing, outputs,
                        max_supervised_rounds,
                    ),
                )

        # Sync fallback: execute children sequentially (still marks as parallel)
        logger.debug("[graph-workflow] parallel fallback to sync for %s", children)
        return self._dispatch_sequential(
            children, runtime, task, spec, outgoing, outputs,
            max_supervised_rounds,
        )

    async def _parallel_async(
        self,
        children: List[str],
        runtime: CoordinationRuntimeContext,
        task: Dict[str, Any],
        spec: WorkflowSpec,
        outgoing: Dict[str, List[WorkflowEdge]],
        outputs: Dict[str, Any],
        max_supervised_rounds: int,
    ) -> Dict[str, Any]:
        """Async fan-out of children.

        Each child receives a snapshot of outputs to avoid race conditions
        when _build_context_prompt iterates outputs while siblings write.
        Results are merged back after all children complete.
        """
        prompt = self._build_context_prompt(task, outputs)
        # Each child gets its own copy to prevent concurrent dict mutation
        child_outputs = [dict(outputs) for _ in children]
        coros = [
            asyncio.to_thread(
                self._execute_node,
                child_id, runtime, {**task, "prompt": prompt},
                spec, outgoing, child_outputs[i], max_supervised_rounds,
            )
            for i, child_id in enumerate(children)
        ]
        results = await asyncio.gather(*coros, return_exceptions=True)

        last_result: Dict[str, Any] = {"content": ""}
        for i, r in enumerate(results):
            child_id = children[i]
            if isinstance(r, Exception):
                logger.error("[graph-workflow] parallel child %s failed: %s", child_id, r)
                outputs[child_id] = {"status": "error", "error": str(r)}
            elif r is not None:
                outputs[child_id] = r
                last_result = r
            # Merge any keys written by child subtrees back into outputs
            for k, v in child_outputs[i].items():
                if k not in outputs:
                    outputs[k] = v
        return last_result

    def _dispatch_llm(
        self,
        node_id: str,
        runtime: CoordinationRuntimeContext,
        task: Dict[str, Any],
        spec: WorkflowSpec,
        outgoing: Dict[str, List[WorkflowEdge]],
        outputs: Dict[str, Any],
        max_supervised_rounds: int,
    ) -> Dict[str, Any]:
        """LLM-driven dispatch — the agent's DP handles routing internally.

        The agent has delegate_to_* tools for its children; the DesignPattern
        (e.g. ReAct) decides which to call.  We just send the task and
        recursively process any children that were NOT invoked by the DP
        (they won't be — the DP drives it).
        """
        prompt = self._build_context_prompt(task, outputs)
        logger.info("[graph-workflow] executing node %s (dispatch=llm)", node_id)
        result = runtime.bus.send(node_id, {**task, "prompt": prompt})
        outputs[node_id] = result
        return result

    def _dispatch_supervised(
        self,
        node_id: str,
        runtime: CoordinationRuntimeContext,
        task: Dict[str, Any],
        spec: WorkflowSpec,
        outgoing: Dict[str, List[WorkflowEdge]],
        outputs: Dict[str, Any],
        max_supervised_rounds: int,
    ) -> Dict[str, Any]:
        """External supervisor loop on this node."""
        children = frozenset(
            edge.to_node for edge in outgoing.get(node_id, [])
        )
        original_prompt = task.get("prompt", "")
        history: List[Dict[str, Any]] = []

        for turn in range(max_supervised_rounds):
            prompt = build_supervisor_prompt(original_prompt, history, children)
            logger.info(
                "[graph-workflow] supervised node %s turn %d/%d",
                node_id, turn + 1, max_supervised_rounds,
            )
            response = runtime.bus.send(node_id, {**task, "prompt": prompt})
            outputs[node_id] = response

            content = response.get("content", "")
            routing = extract_routing_decision(content)

            if routing is None:
                logger.error(
                    "[graph-workflow] supervised node %s turn %d: parse_error",
                    node_id, turn + 1,
                )
                return {**response, "exit_reason": "parse_error"}

            if routing.get("type") == "done":
                logger.info("[graph-workflow] supervised node %s: DONE", node_id)
                final_content = routing.get("content", content)
                result = {**response, "content": final_content}
                outputs[node_id] = result
                return result

            next_agent = routing.get("next_agent", "")
            sub_task = routing.get("task", original_prompt)

            if next_agent not in children:
                logger.warning(
                    "[graph-workflow] supervised node %s: %s not in children — stopping",
                    node_id, next_agent,
                )
                return response

            # Execute the child (which may itself have children)
            sub_result = self._execute_node(
                next_agent, runtime, {"prompt": sub_task},
                spec, outgoing, outputs, max_supervised_rounds,
            )
            history.append({
                "agent": next_agent,
                "result": sub_result.get("content", str(sub_result)),
            })

        raise RuntimeError(
            f"GraphWorkflow: supervised node {node_id} exceeded "
            f"max_supervised_rounds={max_supervised_rounds}"
        )

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _eligible_children(
        self,
        node_id: str,
        outgoing: Dict[str, List[WorkflowEdge]],
        outputs: Dict[str, Any],
        task: Dict[str, Any],
    ) -> List[str]:
        """Return children reachable via edges with passing conditions."""
        ctx = {"nodes": outputs, "task": task}
        children = []
        for edge in outgoing.get(node_id, []):
            if _evaluate_condition(edge.condition, ctx):
                children.append(edge.to_node)
        return children

    def _build_context_prompt(
        self,
        task: Dict[str, Any],
        outputs: Dict[str, Any],
    ) -> str:
        """Build prompt enriched with predecessor outputs."""
        prompt = task.get("prompt", "")
        if not outputs:
            return prompt

        parts = [prompt, "\n\n## Previous Results\n"]
        for prev_id, output in outputs.items():
            content = (
                output.get("content", str(output))
                if isinstance(output, dict) else str(output)
            )
            parts.append(f"\n### {prev_id}\n{content}\n")
        return "".join(parts)


CoordinationContract.register_impl("graph", GraphWorkflow)
