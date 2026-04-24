"""Society of Thought (SoT) Design Pattern Plugin.

Inspired by the empirical finding in [kim2026] (cf. Evans et al., arXiv:2603.20639)
that frontier reasoning models improve accuracy by spontaneously generating
internal multi-party debates — what Evans et al. term a "society of thought".

This pattern explicitly elicits that structure: the LLM is asked to instantiate
N distinct *cognitive voices* that argue, question, verify, and reconcile before
producing a final answer.

Each voice has a named epistemic role (e.g. Proposer, Critic, Devil's Advocate,
Synthesiser). The number and names are configurable.

Reference
---------
Evans, Bratton, Agüera y Arcas (2026). "Agentic AI and the next intelligence
explosion." arXiv:2603.20639. https://doi.org/10.48550/arXiv.2603.20639
"""

from __future__ import annotations

from typing import Any, Dict, List

from mas.runtime.contracts.dp_contract import (
    DesignPatternContract,
    DPAction,
    DPPhase,
    DPState,
)
from ..core_plugins import TypeDPlugin

_DEFAULT_VOICES: List[str] = [
    "Proposer",
    "Critic",
    "Devil's Advocate",
    "Synthesiser",
]


class SocietyOfThoughtDP(TypeDPlugin, DesignPatternContract):
    """Society of Thought (SoT) Design Pattern.

    The model is instructed to internally simulate a structured debate among
    N cognitive voices before committing to a final answer.

    Parameters
    ----------
    voices:
        Ordered list of named epistemic roles. Defaults to
        [Proposer, Critic, Devil's Advocate, Synthesiser].
    max_rounds:
        Maximum debate rounds before forcing synthesis.
    """

    plugin_id: str = "dp:society_of_thought@v1"

    def __init__(
        self,
        voices: List[str] | None = None,
        max_rounds: int = 1,
    ) -> None:
        self.voices: List[str] = voices if voices is not None else list(_DEFAULT_VOICES)
        self.max_rounds = max_rounds

    @property
    def dp_id(self) -> str:
        return "dp:society_of_thought@v1"

    def get_system_prompt_additions(self) -> str:
        return ""

    def _get_dp_instructions(self, available_tools: List[Dict[str, Any]]) -> str:
        voices_list = "\n".join(f"  - **{v}**" for v in self.voices)
        tool_note = (
            "Any voice may invoke a tool mid-debate using the standard tool-call format.\n\n"
            if available_tools
            else ""
        )
        return (
            "\n=== SOCIETY OF THOUGHT PROTOCOL ===\n\n"
            "Before answering, run an internal multi-voice debate.\n\n"
            f"**Voices in this debate** ({len(self.voices)}):\n{voices_list}\n\n"
            "**Debate format** — produce a single JSON block:\n"
            "```json\n"
            "{\n"
            '  "debate": [\n'
            '    {"voice": "<name>", "turn": 1, "statement": "..."},\n'
            '    {"voice": "<name>", "turn": 2, "statement": "..."},\n'
            "    ...\n"
            "  ],\n"
            '  "consensus": "<brief statement of what voices agreed on>",\n'
            '  "dissent": "<any unresolved disagreement or caveat>",\n'
            '  "final_answer": "<the answer, informed by the debate>"\n'
            "}\n"
            "```\n\n"
            + tool_note
            + "Rules:\n"
            "- Each voice must take at least one turn.\n"
            "- The Synthesiser (or last voice) produces the consensus.\n"
            "- `final_answer` must be self-contained and directly address the user.\n"
            f"- Maximum {self.max_rounds} debate round(s) before synthesising.\n"
        )

    def start(self, context: Dict[str, Any]) -> DPState:
        return DPState(
            dp_id=self.dp_id,
            current_phase=DPPhase.REASON,
            step_id=0,
            memory={
                "problem": context.get("user_message", ""),
                "rounds": 0,
                "last_response": "",
            },
            metadata={
                "trace_id": context.get("trace_id"),
                "task_id": context.get("task_id"),
            },
        )

    def next_action(self, state: DPState, llm_response: str) -> DPAction:
        import json

        state.memory["rounds"] = state.memory.get("rounds", 0) + 1
        state.memory["last_response"] = llm_response

        # Try to extract final_answer from the debate JSON
        try:
            start = llm_response.find("{")
            end = llm_response.rfind("}") + 1
            if start >= 0 and end > start:
                data = json.loads(llm_response[start:end])
                final = data.get("final_answer", "")
                if final:
                    state.current_phase = DPPhase.FINALIZE
                    return DPAction(
                        action_type="final",
                        phase=DPPhase.FINALIZE,
                        content=final,
                        metadata={"sot_debate": data.get("debate", [])},
                    )
        except (json.JSONDecodeError, ValueError):
            pass

        # Fallback: treat the whole response as the answer
        state.current_phase = DPPhase.FINALIZE
        return DPAction(
            action_type="final",
            phase=DPPhase.FINALIZE,
            content=llm_response,
            metadata={},
        )

    def on_action_result(
        self, state: DPState, action: DPAction, result: Any
    ) -> DPState:
        state.step_id += 1
        return state

    def should_continue(self, state: DPState) -> bool:
        return state.current_phase != DPPhase.FINALIZE

    def finalize(self, state: DPState) -> Dict[str, Any]:
        return {
            "problem": state.memory.get("problem", ""),
            "rounds": state.memory.get("rounds", 0),
            "result": state.memory.get("last_response", ""),
        }
