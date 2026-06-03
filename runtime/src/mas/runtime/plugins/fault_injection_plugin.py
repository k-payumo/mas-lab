"""FaultInjectionPlugin — per-tool failure injection for lab emulation.

Reads ``spec.emulation.tools`` from overlays and injects configured failures
into tool call results via the ``post_tool_call`` hook.  Designed to run at
a lower priority number than ``GovernancePolicyEngine`` (priority 5 vs 10) so
the governance plugin sees the injected failure result and can update its
circuit-breaker streak counter accordingly.

Configuration format (overlay ``spec.emulation.tools``)::

    tools:
      lookup_schedule:
        failure_rate: 1.0       # 0.0–1.0 probability of injecting a failure
        error: "ServiceUnavailable"  # error message to inject
"""
from __future__ import annotations

import logging
import random
from typing import Any, Dict

logger = logging.getLogger(__name__)


class FaultInjectionPlugin:
    """Injects failures into tool call results based on per-tool ``failure_rate``.

    The plugin hooks ``on_post_tool_call`` (modifiable, priority 5) to replace
    the tool result with an error envelope before governance plugins see it.
    This lets the circuit-breaker streak counter in ``GovernancePolicyEngine``
    accumulate failures from fault-injected calls.
    """

    plugin_id = "fault_injection@v1"

    def __init__(self, tools_config: Dict[str, Any]) -> None:
        """Construct with per-tool fault configuration.

        Args:
            tools_config: Mapping of tool name → fault config dict with keys:
                - ``failure_rate`` (float 0–1, default 0.0)
                - ``error`` (str, default "Injected failure")
        """
        self._tools: Dict[str, Any] = tools_config or {}

    @classmethod
    def from_dict(cls, config: Dict[str, Any]) -> "FaultInjectionPlugin":
        """Construct from a raw config dict.

        Supports both ``{tools: {...}}`` envelope and flat ``{tool_name: {...}}``
        formats so the plugin can be used from both ``emulation_resolver.py``
        (which passes the raw faults_config dict) and from declarative plugin
        wiring (which passes ``params.tools_config`` directly).
        """
        if "tools" in config and isinstance(config["tools"], dict):
            return cls(tools_config=config["tools"])
        # Flat format: top-level keys are tool names
        return cls(tools_config=config)

    def on_post_tool_call(self, data: Any, **context: Any) -> Any:
        """Intercept tool results and inject failures based on ``failure_rate``.

        Args:
            data: Hook data dict with key ``result`` (normalised tool envelope).
            **context: Runtime context (includes ``tool_name``).

        Returns:
            Modified data dict with ``result`` replaced by an error envelope
            when the fault injection fires, or the original data unchanged.
        """
        tool_name: str = context.get("tool_name", "")
        cfg = self._tools.get(tool_name)
        if cfg is None:
            return data

        failure_rate = float(cfg.get("failure_rate", 0.0))
        if failure_rate <= 0.0:
            return data

        if failure_rate >= 1.0 or random.random() < failure_rate:
            error_msg = str(cfg.get("error", "Injected failure"))
            logger.info(
                "[fault_injection] Injecting failure for tool '%s': %s",
                tool_name, error_msg,
            )
            if isinstance(data, dict):
                data = dict(data)
                data["result"] = {
                    "status": "error",
                    "result_mode": "inline",
                    "execution_mode": "sync",
                    "error": error_msg,
                }
        return data

    def reset(self) -> None:
        """Reset per-run state (no mutable state currently — no-op)."""
