"""MCE DataProvider backed by a kg.json knowledge graph.

Drop-in replacement for :class:`MASTraceProvider` that extracts evaluation
context from the ontology-validated KG rather than re-scanning events.jsonl.

The KG already contains merged call nodes (start+end paired), synthesized
State nodes with content hashes, and a validated containment hierarchy —
so extraction is a deterministic graph traversal with no heuristic pairing.

Usage::

    from mas.lab.eval.mce.kg_context_extractor import KGContextExtractor

    extractor = KGContextExtractor()
    context   = extractor.fetch("path/to/kg.json", requirements=None)
    # context keys are identical to MASTraceProvider output
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


class KGContextExtractor:
    """Extract MCE evaluation context from a kg.json knowledge graph.

    Implements the same ``fetch(resource_id, requirements) → dict`` protocol
    as :class:`~mas.lab.eval.mce.trace_provider.MASTraceProvider`.

    Parameters
    ----------
    ground_truth:
        Optional reference answer injected verbatim into the context.
    response_agent_id:
        agent_id whose root AgentCall output is used as ``final_response``.
        When ``None`` (default), the outermost AgentCall is auto-detected
        from the graph (earliest ``startTime``, no incoming ``contains``
        edge from another call).
    """

    def __init__(
        self,
        ground_truth: Optional[str] = None,
        response_agent_id: Optional[str] = None,
    ) -> None:
        self._ground_truth = ground_truth
        self._response_agent_id = response_agent_id

    # ------------------------------------------------------------------
    # DataProvider protocol
    # ------------------------------------------------------------------

    def fetch(self, resource_id: str, requirements: Any) -> Dict[str, Any]:
        """Read *resource_id* (path to ``kg.json``) and build context.

        Returns the same dict shape as :meth:`MASTraceProvider.fetch`:
        ``input_query``, ``final_response``, ``conversation_text``,
        ``tool_spans``, ``session``, etc.
        """
        kg_path = Path(resource_id)
        if not kg_path.exists():
            raise FileNotFoundError(f"KG file not found: {kg_path}")

        with kg_path.open(encoding="utf-8") as fh:
            kg = json.load(fh)

        nodes: list[dict] = kg.get("nodes", [])
        edges: list[dict] = kg.get("edges", [])

        idx = _KGIndex(nodes, edges)

        # Session → root AgentCall → input/output
        root_call = idx.find_root_agent_call(self._response_agent_id)
        input_query = root_call.get("inputContent", "") if root_call else ""
        final_response = root_call.get("outputContent", "") if root_call else ""

        # Conversation transcript from all call nodes (ordered by startTime)
        conversation_text = self._build_conversation(idx)

        # Tool spans for ToolUtilizationAccuracy
        tool_spans = self._extract_tool_spans(idx)

        # Session timing for Duration metric
        session_node = self._build_session_node(idx)

        ctx: Dict[str, Any] = {
            "input_query": input_query,
            "final_response": final_response,
            "conversation_text": conversation_text,
            # Aliases expected by MCE utilities
            "input_text": input_query,
            "output_text": final_response,
            # Groundedness variants
            "conversation_data": conversation_text,
            "transcript": conversation_text,
            # Tool spans for ToolUtilizationAccuracy
            "tool_spans": tool_spans,
            # Session node for Duration metric
            "session": session_node,
            # Source metadata
            "kg_path": str(kg_path),
        }
        if self._ground_truth is not None:
            ctx["ground_truth"] = self._ground_truth

        return ctx

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _build_conversation(idx: _KGIndex) -> str:
        """Build flat transcript from call nodes, ordered by startTime."""
        lines: list[str] = []
        for node in idx.calls_by_time:
            agent = node.get("agentId", "?")
            ntype = node.get("node_type", "")
            if ntype == "ToolCall":
                tool = node.get("toolName", "?")
                args = node.get("toolArguments", "")
                result = node.get("toolOutput", "")
                lines.append(f"[{agent}] TOOL_CALL {tool}({args})")
                if result:
                    lines.append(f"[{agent}] TOOL_RESULT {str(result)[:300]}")
            elif ntype == "AgentCall":
                output = node.get("outputContent", "")
                if output:
                    lines.append(f"[{agent}] RESPONSE {str(output)[:500]}")
        return "\n".join(lines)

    @staticmethod
    def _extract_tool_spans(idx: _KGIndex) -> list[dict]:
        """Build tool span dicts with MCE-expected field names."""
        spans: list[dict] = []
        for node in idx.tool_calls:
            spans.append({
                "executionId": node.get("callId", ""),
                "toolName": node.get("toolName", ""),
                "toolArguments": node.get("toolArguments", ""),
                "toolOutput": node.get("toolOutput", ""),
            })
        return spans

    @staticmethod
    def _build_session_node(idx: _KGIndex) -> dict:
        """Build session timing dict for MCE Duration metric."""
        session = idx.session
        if not session:
            return {}
        start = session.get("startTime")
        end = session.get("endTime")
        if start is not None and end is not None:
            start_ms = float(start) * 1000.0
            end_ms = float(end) * 1000.0
            return {
                "startTime": start_ms,
                "endTime": end_ms,
                "durationMs": round(end_ms - start_ms, 3),
            }
        return {}


# ======================================================================
# KG index — lightweight in-memory graph index
# ======================================================================


class _KGIndex:
    """Lightweight in-memory index over a kg.json ``{nodes, edges}`` dict.

    Pre-indexes nodes by type and id, and edges by source/target for
    O(1) lookups.  No external dependencies (no networkx, no rdflib).
    """

    def __init__(self, nodes: list[dict], edges: list[dict]) -> None:
        self._nodes_by_id: dict[str, dict] = {}
        self._nodes_by_type: dict[str, list[dict]] = {}
        # edges indexed by source → [(edge_type, target_id)]
        self._out_edges: dict[str, list[tuple[str, str]]] = {}
        # edges indexed by target → [(edge_type, source_id)]
        self._in_edges: dict[str, list[tuple[str, str]]] = {}

        for n in nodes:
            nid = n.get("id", "")
            self._nodes_by_id[nid] = n
            ntype = n.get("node_type", "")
            self._nodes_by_type.setdefault(ntype, []).append(n)

        for e in edges:
            src = e.get("source", "")
            tgt = e.get("target", "")
            etype = e.get("edge_type", "") or e.get("type", "")
            self._out_edges.setdefault(src, []).append((etype, tgt))
            self._in_edges.setdefault(tgt, []).append((etype, src))

    # -- Typed accessors ------------------------------------------------

    @property
    def session(self) -> Optional[dict]:
        sessions = self._nodes_by_type.get("Session", [])
        return sessions[0] if sessions else None

    @property
    def agent_calls(self) -> list[dict]:
        return self._nodes_by_type.get("AgentCall", [])

    @property
    def llm_calls(self) -> list[dict]:
        return self._nodes_by_type.get("LLMCall", [])

    @property
    def tool_calls(self) -> list[dict]:
        return self._nodes_by_type.get("ToolCall", [])

    @property
    def calls_by_time(self) -> list[dict]:
        """All call nodes (Agent + LLM + Tool + Processing) sorted by startTime."""
        call_types = ("AgentCall", "LLMCall", "ToolCall", "ProcessingCall")
        calls = [
            n for ntype in call_types
            for n in self._nodes_by_type.get(ntype, [])
        ]
        calls.sort(key=lambda n: n.get("startTime", 0.0))
        return calls

    # -- Root agent detection -------------------------------------------

    def find_root_agent_call(self, agent_id: Optional[str] = None) -> Optional[dict]:
        """Find the outermost AgentCall.

        When *agent_id* is provided, return the earliest AgentCall for that
        agent. Otherwise, return the AgentCall with no parent AgentCall
        via ``contains`` edges (i.e. the root of the delegation tree).
        """
        agent_calls = self.agent_calls
        if not agent_calls:
            return None

        if agent_id:
            matches = [
                n for n in agent_calls if n.get("agentId") == agent_id
            ]
            if matches:
                matches.sort(key=lambda n: n.get("startTime", 0.0))
                return matches[0]
            logger.warning("agent_id %r not found in KG; falling back to auto-detect", agent_id)

        # Auto-detect: AgentCall whose parentCallId is None or absent
        for n in sorted(agent_calls, key=lambda n: n.get("startTime", 0.0)):
            parent = n.get("parentCallId")
            if not parent:
                return n

        # Fallback: earliest AgentCall by startTime
        agent_calls_sorted = sorted(agent_calls, key=lambda n: n.get("startTime", 0.0))
        return agent_calls_sorted[0] if agent_calls_sorted else None
