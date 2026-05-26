"""L2 Executor — interface between DPContract and the runtime.

When a DPContract.run() wants full control of the LLM loop, it receives
a RuntimeExecutor instance that provides safe access to the runtime's
capabilities (LLM calls, tool dispatch) without exposing internals.

This is the Level 2 Inversion of Control boundary:
    DPContract (design pattern)  →  RuntimeExecutor  →  AgentRuntime
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Dict, List

from mas.runtime.contracts.dp_contract import AgentExecutor

if TYPE_CHECKING:
    from mas.runtime.contracts.model_contract import LLMResponse


class RuntimeExecutor(AgentExecutor):
    """Private Level 2 executor wrapping an ``AgentRuntime`` instance.

    Handed to ``DPContract.run()`` so a DP can call the LLM and
    tools without going through the runtime's default Mealy-machine loop.
    The ``tool_results`` list accumulates every tool call made via this
    executor so the runtime can surface them in its return value.
    """

    def __init__(
        self,
        agent: Any,  # AgentRuntime (avoid circular import)
        messages: List[Dict[str, Any]],
        model: str,
        temperature: float | None,
        max_tokens: int | None,
    ) -> None:
        self._agent = agent
        self._messages = messages
        self._model = model
        self._temperature = temperature
        self._max_tokens = max_tokens
        self.tool_results: List[Dict[str, Any]] = []

    # --- AgentExecutor interface ---

    @property
    def available_tools(self) -> List[Dict[str, Any]]:
        return self._agent.tool_provider.list_tools()

    @property
    def messages(self) -> List[Dict[str, Any]]:
        return self._messages

    def call_llm(
        self,
        messages: List[Dict[str, Any]] | None = None,
        **kwargs: Any,
    ) -> "LLMResponse":
        return self._agent.llm_call(
            messages if messages is not None else self._messages,
            model=kwargs.get("model", self._model),
            temperature=kwargs.get("temperature", self._temperature),
            max_tokens=kwargs.get("max_tokens", self._max_tokens),
            tools=kwargs.get("tools"),
        )

    def call_tool(self, tool_name: str, arguments: Dict[str, Any]) -> Any:
        result = self._agent.tool_call(tool_name, arguments)
        self.tool_results.append({"tool": tool_name, "result": result})
        return result
