"""
Circuit Breaker Plugin.

Implements the Circuit Breaker pattern to prevent cascading failures.
Stops tool execution after N consecutive failures, allowing strict recovery.

Paper Reference: Section 5.3 (Reliability Patterns)
"""

import time
from enum import Enum
from typing import Any, Dict, Optional

from ..core_plugins import BasePlugin


class CircuitState(Enum):
    CLOSED = "closed"       # Normal operation
    OPEN = "open"           # Failing, block requests
    HALF_OPEN = "half_open" # Testing recovery


class CircuitBreakerPlugin(BasePlugin):
    """
    Circuit Breaker for tool execution.
    
    Prevents executing tools that are failing repeatedly.
    
    Configuration:
    - failure_threshold: Number of failures before opening circuit
    - recovery_timeout: Seconds to wait before testing recovery (Half-Open)
    - recorder: Optional RecorderContract for emitting circuit events.
    """

    def __init__(
        self,
        failure_threshold: int = 3,
        recovery_timeout: float = 30.0,
        recorder: Optional[Any] = None,
    ):
        super().__init__()
        self.failure_threshold = failure_threshold
        self.recovery_timeout = recovery_timeout
        # Recorder injected at construction, NOT pulled from agent via attach_agent.
        # Accepts any object with .emit(dict) — typically a RecorderContract impl.
        self._recorder = recorder
        
        # State tracking per tool
        self._failures: Dict[str, int] = {}
        self._state: Dict[str, CircuitState] = {}
        self._last_failure_time: Dict[str, float] = {}
    
    def _get_state(self, tool_name: str) -> CircuitState:
        return self._state.get(tool_name, CircuitState.CLOSED)

    def on_pre_tool_call(self, data: Dict[str, Any], *, tool_name: str, context: Any, **kwargs) -> Dict[str, Any]:
        """Check circuit state before execution."""
        arguments = data.get("arguments", {})
        state = self._get_state(tool_name)
        
        if state == CircuitState.OPEN:
            last_fail = self._last_failure_time.get(tool_name, 0)
            if time.time() - last_fail > self.recovery_timeout:
                # Timed out, try recovery
                self._state[tool_name] = CircuitState.HALF_OPEN
                # Allow this request to pass as the "probe"
                return data
            else:
                # Fast fail
                raise RuntimeError(
                    f"Circuit Breaker OPEN for tool '{tool_name}'. "
                    f"Failures: {self._failures.get(tool_name, 0)}. "
                    f"create_time: {last_fail}, recovery in {self.recovery_timeout - (time.time() - last_fail):.1f}s"
                )
        
        elif state == CircuitState.HALF_OPEN:
            # We already have a probe in flight (simplified logic: ideally we track inflight)
            # For simplicity, if HALF_OPEN, we allow ONE call. If concurrent, multiple might slip through.
            # Strict implementation would reject others. Here we allow.
            pass
            
        return data

    def on_post_tool_call(self, data: Dict[str, Any], *, tool_name: str, context: Any, **kwargs) -> Dict[str, Any]:
        """Record success/failure."""
        result = data.get("result")
        # Heuristic: If result is an Exception or dict with "error" key, count as failure
        is_failure = False
        
        if isinstance(result, Exception):
            is_failure = True
        elif isinstance(result, dict) and "error" in result and result.get("status") == "error":
            is_failure = True
            
        if is_failure:
            self._handle_failure(tool_name)
        else:
            self._handle_success(tool_name)
            
        return data
        
    def _handle_failure(self, tool_name: str):
        state = self._get_state(tool_name)
        
        if state == CircuitState.CLOSED:
            self._failures[tool_name] = self._failures.get(tool_name, 0) + 1
            if self._failures[tool_name] >= self.failure_threshold:
                self._open_circuit(tool_name)
        
        elif state == CircuitState.HALF_OPEN:
            # Probe failed, reopen circuit
            self._open_circuit(tool_name)
            
        self._last_failure_time[tool_name] = time.time()

    def _handle_success(self, tool_name: str):
        state = self._get_state(tool_name)
        
        if state == CircuitState.HALF_OPEN:
            # Probe succeeded, close circuit
            self._close_circuit(tool_name)
        
        elif state == CircuitState.CLOSED:
            # Reset failure count on success? 
            # Usually sliding window or reset. Simple reset here.
            self._failures[tool_name] = 0

    def _open_circuit(self, tool_name: str):
        self._state[tool_name] = CircuitState.OPEN
        self._last_failure_time[tool_name] = time.time()
        if self._recorder:
            self._recorder.emit({
                "type": "circuit_breaker_open",
                "tool": tool_name,
                "reason": "failure_threshold_exceeded"
            })

    def _close_circuit(self, tool_name: str):
        self._state[tool_name] = CircuitState.CLOSED
        self._failures[tool_name] = 0
        if self._recorder:
            self._recorder.emit({
                "type": "circuit_breaker_closed",
                "tool": tool_name,
                "reason": "probe_success"
            })
