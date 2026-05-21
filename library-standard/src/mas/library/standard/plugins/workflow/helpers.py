"""Shared helpers for workflow implementations.

Routing-decision parsing and supervisor prompt assembly, used by both
``SupervisedWorkflow`` and ``GraphWorkflow``.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, Iterable, List, Optional

_VALID_TYPES = frozenset({"route", "done"})


def extract_routing_decision(text: str) -> Optional[Dict[str, Any]]:
    """Extract the first routing JSON block from LLM output.

    Tries in order:

    1. JSON fence block — fast path for well-behaved LLM output::

           ```json
           {"type": "route", ...}
           ```

    2. Depth-agnostic scan — finds any JSON object containing a ``"type"``
       key, including objects with arbitrarily nested dicts.  Uses
       ``json.JSONDecoder.raw_decode`` which correctly handles nested braces.

    Returns ``None`` only when no valid routing block is present.  Callers
    MUST treat ``None`` as a parse failure, not as an implicit DONE.
    """
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fence_match:
        try:
            obj = json.loads(fence_match.group(1))
            if isinstance(obj, dict) and obj.get("type") in _VALID_TYPES:
                return obj
        except json.JSONDecodeError:
            pass

    decoder = json.JSONDecoder()
    start = 0
    while True:
        brace = text.find("{", start)
        if brace == -1:
            break
        try:
            obj, end_pos = decoder.raw_decode(text, brace)
            if isinstance(obj, dict) and obj.get("type") in _VALID_TYPES:
                return obj
            start = end_pos
        except json.JSONDecodeError:
            start = brace + 1

    return None


def build_supervisor_prompt(
    original: str,
    history: List[Dict[str, Any]],
    agent_ids: Iterable[str],
) -> str:
    """Assemble the prompt sent to the orchestrator on each supervisor turn.

    Args:
        original: The original user request.
        history: List of ``{"agent": ..., "result": ...}`` dicts from prior turns.
        agent_ids: Iterable of agent ID strings (dict keys, frozenset, list, etc.).
    """
    agent_lines = "\n".join(f"  - {aid}" for aid in sorted(agent_ids))
    agent_section = f"Available sub-agents:\n{agent_lines}" if agent_lines else "No sub-agents registered."

    instructions = (
        "\n\n## Supervisor Turn\n\n"
        f"{agent_section}\n\n"
        "Output exactly ONE JSON block (no tool calls):\n"
        '  Route: {"type": "route", "next_agent": "<id>", "task": "<self-contained task>"}\n'
        '  Done:  {"type": "done",  "content": "<final answer>"}\n'
    )

    if not history:
        return original + instructions

    lines = [f"## Original Task\n\n{original}\n\n## Sub-agent Results\n"]
    for i, item in enumerate(history, 1):
        lines.append(f"[Turn {i}] **{item['agent']}**:\n{item['result']}\n")
    lines.append("\nBased on the above, decide the next step or provide the final answer.")
    return "\n".join(lines) + instructions
