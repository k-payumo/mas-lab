"""SequentialWorkflow — deterministic DAG execution topology.

Executes agents in topological order following explicitly declared edges.
No LLM-decided routing: the workflow graph is fully determined at config time.

Each edge can have an optional condition expressed as a simple dotted-path
lookup (e.g. ``nodes.fetch_data.status == 'ok'``).  When a condition
evaluates to ``False``, the edge is skipped and the target node is not
executed.  Only simple comparisons are supported — no arbitrary code
execution.

Example ``mas.yaml``::

    workflow:
      type: sequential
      entry: fetch_data
      nodes:
        - id: fetch_data
          agent: fetch_data
          role: specialist
        - id: analyze
          agent: analyze
          role: specialist
        - id: report
          agent: report
          role: specialist
      edges:
        - from: fetch_data
          to: analyze
        - from: analyze
          to: report
          condition: "nodes.fetch_data.status == ok"

Configuration::

    mas:
      workflow: sequential
"""
from __future__ import annotations

import ast
import logging
import operator
from collections import defaultdict, deque
from typing import Any, Dict, List, Optional

from mas.runtime.contracts.coordination_contract import CoordinationContract, CoordinationRuntimeContext
from mas.runtime.manifest.workflow import WorkflowSpec, WorkflowEdge

logger = logging.getLogger(__name__)


def _topological_sort(nodes: List[str], edges: List[WorkflowEdge]) -> List[str]:
    """Kahn's algorithm — returns topological ordering of node IDs.

    Raises ``ValueError`` if the graph contains a cycle.
    """
    in_degree: Dict[str, int] = {n: 0 for n in nodes}
    adjacency: Dict[str, List[str]] = defaultdict(list)

    for edge in edges:
        if edge.from_node in in_degree and edge.to_node in in_degree:
            adjacency[edge.from_node].append(edge.to_node)
            in_degree[edge.to_node] += 1

    queue = deque(n for n, deg in in_degree.items() if deg == 0)
    order: List[str] = []

    while queue:
        node = queue.popleft()
        order.append(node)
        for neighbor in adjacency[node]:
            in_degree[neighbor] -= 1
            if in_degree[neighbor] == 0:
                queue.append(neighbor)

    if len(order) != len(nodes):
        remaining = set(nodes) - set(order)
        raise ValueError(
            f"SequentialWorkflow: cycle detected in workflow graph. "
            f"Nodes involved: {remaining}"
        )
    return order


def _resolve_dotted(path: str, context: Dict[str, Any]) -> Any:
    """Resolve a dotted path like ``nodes.fetch_data.status`` against context."""
    obj: Any = context
    for part in path.split("."):
        if isinstance(obj, dict):
            if part not in obj:
                raise KeyError(part)
            obj = obj[part]
        else:
            raise KeyError(part)
    return obj


_COMPARISON_OPS = [
    ("!=", operator.ne),
    (">=", operator.ge),
    ("<=", operator.le),
    ("==", operator.eq),
    (">", operator.gt),
    ("<", operator.lt),
]


def _evaluate_condition(condition: Optional[str], context: Dict[str, Any]) -> bool:
    """Evaluate a simple condition string against workflow context.

    Supports:
      - ``nodes.agent_id.key == value``  (dotted-path comparison)
      - ``nodes.agent_id.key``           (truthy check)

    Values on the right-hand side are parsed as Python literals (int, float,
    str, bool, None) via ``ast.literal_eval``.  Bare words without quotes are
    treated as strings.  No arbitrary code execution.

    Returns True if condition is None or empty.
    """
    if not condition:
        return True

    expr = condition.strip()
    # Strip optional {{ }} wrapper for backward compat with old configs
    if expr.startswith("{{") and expr.endswith("}}"):
        expr = expr[2:-2].strip()

    if not expr:
        return True

    # Try to find a comparison operator (longest first to avoid <= matching <)
    for op_str, op_fn in _COMPARISON_OPS:
        if op_str in expr:
            parts = expr.split(op_str, 1)
            if len(parts) == 2:
                lhs_path = parts[0].strip()
                rhs_raw = parts[1].strip()
                try:
                    lhs_val = _resolve_dotted(lhs_path, context)
                except KeyError:
                    logger.warning(
                        "[sequential-workflow] condition path %r not found — skipping edge",
                        lhs_path,
                    )
                    return False
                # Parse RHS as a literal
                try:
                    rhs_val = ast.literal_eval(rhs_raw)
                except (ValueError, SyntaxError):
                    rhs_val = rhs_raw  # treat as plain string
                return op_fn(lhs_val, rhs_val)

    # No comparison operator — truthy check on the resolved path
    try:
        return bool(_resolve_dotted(expr, context))
    except KeyError:
        logger.warning(
            "[sequential-workflow] condition path %r not found — skipping edge",
            expr,
        )
        return False


class SequentialWorkflow(CoordinationContract):
    """Deterministic DAG execution — agents run in topological order.

    No LLM decides routing.  The graph edges from the workflow spec
    determine the execution order.  Each agent receives the accumulated
    outputs from its predecessors as context.
    """

    plugin_id: str = "workflow:sequential@v1"
    implements = ["workflow"]

    def run(self, runtime: CoordinationRuntimeContext, task: Dict[str, Any]) -> Dict[str, Any]:
        """Execute agents in topological order."""
        config = runtime.config
        workflow_data = config.get("workflow", config.get("mas", {}).get("workflow_spec", {}))

        if isinstance(workflow_data, dict):
            spec = WorkflowSpec.from_dict(workflow_data)
        else:
            spec = workflow_data

        node_ids = [n.id for n in spec.nodes]
        order = _topological_sort(node_ids, spec.edges)

        # Build adjacency for condition lookup
        edge_map: Dict[str, List[WorkflowEdge]] = defaultdict(list)
        for edge in spec.edges:
            edge_map[edge.from_node].append(edge)

        # Track which nodes should execute (reachable from entry via true conditions)
        outputs: Dict[str, Any] = {}
        executed: set[str] = set()
        last_result: Dict[str, Any] = {"content": ""}

        for node_id in order:
            # Check if this node is reachable: either it's the entry or
            # at least one incoming edge with a true condition was traversed.
            if node_id != spec.entry and node_id not in executed:
                continue

            if node_id not in runtime.agents:
                logger.warning("[sequential-workflow] node %s has no agent — skipping", node_id)
                continue

            # Build prompt with predecessor outputs
            predecessor_context = ""
            for prev_id, output in outputs.items():
                content = output.get("content", str(output)) if isinstance(output, dict) else str(output)
                predecessor_context += f"\n## Output from {prev_id}\n{content}\n"

            prompt = task.get("prompt", "")
            if predecessor_context:
                prompt = f"{prompt}\n\n## Previous Results\n{predecessor_context}"

            logger.info("[sequential-workflow] executing node %s", node_id)
            result = runtime.bus.send(node_id, {**task, "prompt": prompt})
            outputs[node_id] = result
            last_result = result

            # Mark successor nodes as reachable if conditions pass
            for edge in edge_map.get(node_id, []):
                ctx = {"nodes": outputs, "task": task}
                if _evaluate_condition(edge.condition, ctx):
                    executed.add(edge.to_node)

        return last_result


CoordinationContract.register_impl("sequential", SequentialWorkflow)
