"""Regression: native API tool_calls must not be swallowed by text-based ReAct DP."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock

import pytest

from mas.runtime.contracts.model_contract import LLMResponse
from mas.runtime.runtime import AgentRuntime


@dataclass
class _FakeSession:
    session_id: str = "test-session"
    paused: bool = False
    interrupt_reason: Optional[str] = None
    dp_state: Any = None
    mealy_state: str = "idle"
    token_usage: Dict[str, int] = field(default_factory=dict)


@dataclass
class _FakePattern:
    """Minimal DP that would finalize on empty text (the old bug)."""

    def start(self, context: Dict[str, Any]) -> Any:
        from mas.runtime.contracts.dp_contract import DPPhase, DPState

        return DPState(dp_id="test", current_phase=DPPhase.DECIDE, step_id=0, memory={})

    def next_action(self, state: Any, llm_response: str) -> Any:
        from mas.runtime.contracts.dp_contract import DPAction, DPPhase

        return DPAction(action_type="final", phase=DPPhase.FINALIZE, content=llm_response)

    def on_action_result(self, state: Any, action: Any, result: Any) -> Any:
        return state

    def should_continue(self, state: Any) -> bool:
        from mas.runtime.contracts.dp_contract import DPPhase

        return state.current_phase != DPPhase.FINALIZE


def test_native_tool_calls_execute_before_dp_finalizes_empty_text():
    """Empty content + tool_calls should run tools, not finalize via DP."""
    agent = AgentRuntime.__new__(AgentRuntime)
    agent.agent_id = "test-agent"
    agent.config = {
        "llm_model": "mock",
        "llm_temperature": 0.0,
        "llm_max_tokens": 100,
        "max_steps": 3,
    }
    agent._models = {}
    agent.pattern = _FakePattern()
    agent.control = MagicMock()
    agent.control.check_signals = MagicMock()
    agent.stats = MagicMock()
    agent.stats.record_llm_call = MagicMock()
    agent.stats._enabled = False
    agent.recorder = MagicMock()
    agent.recorder.emit = MagicMock()
    agent._run_output_dir = None
    agent.is_entry_agent = True
    agent._mealy_product = MagicMock()
    agent._mealy_product.execute_contract_call = MagicMock(
        side_effect=lambda _ctx, fn: fn()
    )

    calls: List[tuple[str, Dict[str, Any]]] = []

    def _tool_call(name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        calls.append((name, args))
        return {"result": "ok"}

    agent.tool_call = _tool_call  # type: ignore[method-assign]

    llm_responses = [
        LLMResponse(
            content="",
            tool_calls=[{"id": "c1", "name": "web_search", "arguments": {"query": "POTUS"}}],
            finish_reason="tool_calls",
        ),
        LLMResponse(content="The President is Example Person.", finish_reason="stop"),
    ]

    def _complete(*_a, **_kw) -> LLMResponse:
        return llm_responses.pop(0)

    agent.llm_call = MagicMock(side_effect=lambda *a, **kw: _complete())  # type: ignore[method-assign]

    agent.plugins = MagicMock()
    agent.plugins.collect_results = MagicMock(
        return_value=[{"name": "web_search", "description": "search", "parameters": {}}]
    )

    from mas.runtime.contracts.agent_state import AgentState

    state = AgentState(agent_id="test-agent", run_id="run-1")
    session = _FakeSession()
    session.dp_state = agent.pattern.start({})

    content, *_rest, err = agent._execute_llm_loop(
        state=state,
        messages=[{"role": "user", "content": "who is POTUS?"}],
        model="mock",
        temperature=0.0,
        max_tokens=100,
        user_prompt="who is POTUS?",
        steps=3,
        loop_start=0,
        allow_user_output=True,
        session=session,
    )

    assert err is None
    assert calls == [("web_search", {"query": "POTUS"})]
    assert "President" in content
