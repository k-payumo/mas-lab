"""Tests for MealyProductIntegration.execute_contract_call() — 7-symbol wrapping.

The 7 input symbols emitted per contract call (formal design §3):

  Symbol 1:  {contract}_{op}_start          → Obs opens span
  Symbol 2:  governance_authorize            → Gov checks; Obs records decision
  Symbol 3:  observability_pre_execute       → Obs records pre-execution snapshot
  [execute_fn() — outside product]
  Symbol 4b: {contract}_{op}_execute         → All machines notified with result
  Symbol 5:  observability_post_execute      → Obs records post-execution snapshot
  Symbol 6:  governance_validate             → Gov validates; Obs records decision
  Symbol 7:  {contract}_{op}_end             → Obs closes span

Governance fires on symbols 2 and 6 only.
Observability fires on all 7 symbols.
"""

from __future__ import annotations

import pytest
from unittest.mock import Mock

from mas.runtime.core.mealy_product_integration import MealyProductIntegration
from mas.runtime.core.mealy_machine import AgentState, Output, TransitionContext
from mas.runtime.errors import GovernanceError


def make_context(**metadata) -> TransitionContext:
    return TransitionContext(
        agent_id="test_agent",
        current_input="test",
        metadata=metadata,
    )


def patched_product() -> tuple[MealyProductIntegration, list]:
    """Return a product whose step() is replaced by a recorder."""
    product = MealyProductIntegration()
    calls: list[str] = []

    def _step(symbol, context):
        calls.append(symbol)
        return {}

    product.step = _step
    return product, calls


class TestSevenSymbolOrder:
    """The 7 symbols must be emitted in the exact specified order."""

    def test_happy_path_symbol_sequence(self):
        product, calls = patched_product()
        execute_fn = Mock(return_value={"answer": 42})

        result = product.execute_contract_call(
            contract_type="model",
            operation="generate",
            execute_fn=execute_fn,
            context=make_context(),
        )

        assert result == {"answer": 42}
        assert execute_fn.call_count == 1

        assert calls == [
            "model_generate_start",          # 1 — Obs opens span
            "governance_authorize",          # 2 — Gov checks
            "observability_pre_execute",     # 3 — Obs pre-snapshot
            # execute_fn() fires here (outside product)
            "model_generate_execute",        # 4b — product notified
            "observability_post_execute",    # 5 — Obs post-snapshot
            "governance_validate",           # 6 — Gov validates
            "model_generate_end",            # 7 — Obs closes span
        ]

    def test_tool_call_symbol_sequence(self):
        product, calls = patched_product()

        product.execute_contract_call(
            contract_type="tool",
            operation="execute",
            execute_fn=Mock(return_value=None),
        )

        assert calls[0] == "tool_execute_start"
        assert calls[-1] == "tool_execute_end"
        assert "governance_authorize" in calls
        assert "governance_validate" in calls
        assert "observability_pre_execute" in calls
        assert "observability_post_execute" in calls

    def test_execute_fn_fires_between_symbols_3_and_4b(self):
        """execute_fn must fire after symbol 3 and before symbol 4b."""
        product = MealyProductIntegration()
        order: list[str] = []

        def _step(symbol, context):
            order.append(f"step:{symbol}")
            return {}

        product.step = _step

        def _execute():
            order.append("execute_fn")
            return "result"

        product.execute_contract_call(
            contract_type="memory",
            operation="read",
            execute_fn=_execute,
        )

        pre_idx = order.index("step:observability_pre_execute")
        exec_idx = order.index("execute_fn")
        exec_notify_idx = order.index("step:memory_read_execute")

        assert pre_idx < exec_idx < exec_notify_idx


class TestGovernanceDenial:
    """Governance DENY on symbol 2 must prevent execution; on symbol 6 must reject result."""

    def test_authorization_denial_prevents_execution(self):
        product = MealyProductIntegration()
        execute_fn = Mock(return_value="secret")

        def _step(symbol, context):
            if symbol == "governance_authorize":
                deny_output = Mock()
                deny_output.decision = "DENY"
                return {"governance_budget": (AgentState.INTERRUPTED, deny_output)}
            return {}

        product.step = _step

        with pytest.raises(GovernanceError, match="authorization"):
            product.execute_contract_call(
                contract_type="tool",
                operation="execute",
                execute_fn=execute_fn,
            )

        execute_fn.assert_not_called()

    def test_authorization_denial_via_abort_output(self):
        """ABORT_EXECUTION output is also a denial signal."""
        product = MealyProductIntegration()
        execute_fn = Mock(return_value="result")

        def _step(symbol, context):
            if symbol == "governance_authorize":
                return {"governance_tbac": (AgentState.INTERRUPTED, Output.ABORT_EXECUTION)}
            return {}

        product.step = _step

        with pytest.raises(GovernanceError):
            product.execute_contract_call(
                contract_type="model",
                operation="generate",
                execute_fn=execute_fn,
            )

        execute_fn.assert_not_called()

    def test_validation_denial_after_execution(self):
        """Governance DENY on symbol 6 — execute_fn was called but result is rejected."""
        product = MealyProductIntegration()
        execute_fn = Mock(return_value={"data": "sensitive"})

        def _step(symbol, context):
            if symbol == "governance_validate":
                deny_output = Mock()
                deny_output.decision = "DENY"
                return {"governance_budget": (AgentState.INTERRUPTED, deny_output)}
            return {}

        product.step = _step

        with pytest.raises(GovernanceError, match="validation"):
            product.execute_contract_call(
                contract_type="model",
                operation="generate",
                execute_fn=execute_fn,
            )

        # execute_fn was called (execution happened), but result is rejected
        execute_fn.assert_called_once()

    def test_multiple_governance_machines_all_must_allow(self):
        """If one of N governance machines denies, the call is blocked."""
        product = MealyProductIntegration()
        execute_fn = Mock(return_value="result")

        def _step(symbol, context):
            if symbol == "governance_authorize":
                allow = Mock()
                allow.decision = "ALLOW"
                deny = Mock()
                deny.decision = "DENY"
                return {
                    "governance_budget": (AgentState.IDLE, allow),
                    "governance_tbac": (AgentState.INTERRUPTED, deny),
                }
            return {}

        product.step = _step

        with pytest.raises(GovernanceError):
            product.execute_contract_call(
                contract_type="tool",
                operation="execute",
                execute_fn=execute_fn,
            )

        execute_fn.assert_not_called()


class TestErrorPath:
    """execute_fn exceptions must trigger the error symbol and re-raise."""

    def test_error_symbol_emitted_on_exception(self):
        product, calls = patched_product()
        boom = ValueError("network timeout")

        with pytest.raises(ValueError, match="network timeout"):
            product.execute_contract_call(
                contract_type="tool",
                operation="execute",
                execute_fn=Mock(side_effect=boom),
            )

        assert "tool_execute_error" in calls
        # Symbols after the error must NOT be emitted
        assert "observability_post_execute" not in calls
        assert "governance_validate" not in calls
        assert "tool_execute_end" not in calls

    def test_error_metadata_set_before_error_symbol(self):
        product = MealyProductIntegration()
        seen_error: list[str] = []

        def _step(symbol, context):
            if symbol == "tool_execute_error":
                seen_error.append(context.metadata.get("error", ""))
            return {}

        product.step = _step

        with pytest.raises(RuntimeError):
            product.execute_contract_call(
                contract_type="tool",
                operation="execute",
                execute_fn=Mock(side_effect=RuntimeError("disk full")),
            )

        assert seen_error == ["disk full"]


class TestContextEnrichment:
    """context.metadata must be enriched before the first step."""

    def test_contract_type_and_operation_in_metadata(self):
        product = MealyProductIntegration()
        seen: list[dict] = []

        def _step(symbol, context):
            seen.append(dict(context.metadata))
            return {}

        product.step = _step

        product.execute_contract_call(
            contract_type="memory",
            operation="write",
            execute_fn=Mock(return_value=None),
            context=make_context(agent_id="agent_42"),
        )

        for meta in seen:
            assert meta["contract_type"] == "memory"
            assert meta["operation"] == "write"
            assert meta["agent_id"] == "agent_42"

    def test_result_in_metadata_for_post_execution_symbols(self):
        product = MealyProductIntegration()
        post_exec_meta: list[dict] = []

        def _step(symbol, context):
            if symbol in (
                "model_generate_execute",
                "observability_post_execute",
                "governance_validate",
                "model_generate_end",
            ):
                post_exec_meta.append(dict(context.metadata))
            return {}

        product.step = _step

        product.execute_contract_call(
            contract_type="model",
            operation="generate",
            execute_fn=Mock(return_value={"text": "hello"}),
        )

        for meta in post_exec_meta:
            assert meta["result"] == {"text": "hello"}


class TestDefaultContext:
    """execute_contract_call must work without an explicit context."""

    def test_no_context_uses_defaults(self):
        product, calls = patched_product()

        result = product.execute_contract_call(
            contract_type="model",
            operation="generate",
            execute_fn=Mock(return_value="ok"),
        )

        assert result == "ok"
        assert len(calls) == 7
