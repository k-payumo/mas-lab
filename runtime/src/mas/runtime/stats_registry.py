# LAYER: L2 — System Statistics Registry
# -------------------------------------------------------------------
# StatsRegistry is the single performance telemetry sink for a single
# agent run.  It is intentionally *not* OTel — it produces lightweight
# in-process summaries consumable by:
#   • extract_trace_stats (pipeline step) — populates the benchmark CSV
#   • Plugin developers (attach via StatsContract) — per-plugin overhead
#   • Lab 2 paper figure overhead/checks plots — system cost of governance
#
# Design principles
# -----------------
# 1. Zero-cost when disabled — every record path is guarded by a
#    ``_enabled`` flag so production agents can opt-out with no measurable
#    overhead.
# 2. Thread-safe — a single ``threading.Lock`` protects the two mutable
#    dicts.  The lock is held for microseconds (list appends / int increments
#    only), never for I/O.
# 3. No upward imports — this module only imports stdlib so it can be
#    imported by contracts, plugins, and the runtime without creating cycles.
# 4. Snapshot semantics — ``snapshot()`` returns a plain dict of primitives
#    suitable for JSON serialisation and trace-event emission.
# -------------------------------------------------------------------
"""Lightweight system-statistics registry for a single agent run.

Tracks:
  • Per-plugin hook-dispatch latency (count, total_ms, max_ms)
  • Per-hook aggregate latency (count, total_ms)
  • LLM call latency and token usage (segmented by model and originator)
  • State-machine step latency (per step name)
  • Tool call latency (per tool name)

Usage
-----
The registry is created once per agent session (in ``AgentRuntime.__init__``)
and attached to the agent as ``agent.stats``.  Plugins access it via the
``StatsContract``::

    from mas.runtime.stats_registry import StatsContract

    class MyPlugin(StatsContract):
        def on_post_llm_call(self, data, **context):
            # Custom timing already recorded by the runtime; just query:
            snap = self.stats.snapshot()
            calls = snap["llm"]["total_calls"]
            ...

The registry is also emitted as a ``sys_stats`` trace event at session end
by ``AgentRuntime.run()``.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


# ---------------------------------------------------------------------------
# Data classes (frozen views returned from snapshot)
# ---------------------------------------------------------------------------

@dataclass
class PluginStats:
    """Aggregate stats for one plugin × hook combination.

    ``role`` reflects the ContractBinding role the plugin plays in the
    7-point interception chain:
    - ``"witness"``    — read-only observer, fires before and after governance
    - ``"transform"``  — data modifier, fires before governance
    - ``"governance"`` — blocking policy evaluator
    - ``""``           — legacy (un-migrated, priority-sorted fallback)

    This field is populated by ``PluginRegistry.execute_hooks`` when the hook
    bus dispatches to this plugin.  It allows StatsRegistry consumers to
    distinguish governance overhead from transformation or observability cost
    within the same hook point.
    """
    plugin:      str
    hook:        str
    contract:    str  = ""   # "ModelContract" | "ToolContract" | …
    role:        str  = ""   # "witness" | "transform" | "governance" | ""
    calls:       int  = 0
    total_ms:    float = 0.0
    max_ms:      float = 0.0
    errors:      int  = 0
    denials:     int  = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "plugin":      self.plugin,
            "hook":        self.hook,
            "contract":    self.contract,
            "role":        self.role,
            "calls":       self.calls,
            "total_ms":    round(self.total_ms, 3),
            "avg_ms":      round(self.total_ms / self.calls, 3) if self.calls else 0.0,
            "max_ms":      round(self.max_ms, 3),
            "errors":      self.errors,
            "denials":     self.denials,
        }


@dataclass
class LLMCallStats:
    """Aggregate LLM stats segmented by (model, originator)."""
    model:      str
    originator: str    # "agent" | plugin class name
    calls:      int    = 0
    total_ms:   float  = 0.0
    prompt_tokens:     int = 0
    completion_tokens: int = 0
    errors:     int    = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "model":              self.model,
            "originator":         self.originator,
            "calls":              self.calls,
            "total_ms":           round(self.total_ms, 3),
            "avg_ms":             round(self.total_ms / self.calls, 3) if self.calls else 0.0,
            "prompt_tokens":      self.prompt_tokens,
            "completion_tokens":  self.completion_tokens,
            "total_tokens":       self.prompt_tokens + self.completion_tokens,
            "errors":             self.errors,
        }


@dataclass
class StepStats:
    """Latency for a single state-machine step (by name)."""
    step:      str
    calls:     int   = 0
    total_ms:  float = 0.0
    max_ms:    float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "step":     self.step,
            "calls":    self.calls,
            "total_ms": round(self.total_ms, 3),
            "avg_ms":   round(self.total_ms / self.calls, 3) if self.calls else 0.0,
            "max_ms":   round(self.max_ms, 3),
        }


@dataclass
class ToolStats:
    """Latency for a single tool (by name)."""
    tool:      str
    calls:     int   = 0
    total_ms:  float = 0.0
    max_ms:    float = 0.0
    errors:    int   = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "tool":     self.tool,
            "calls":    self.calls,
            "total_ms": round(self.total_ms, 3),
            "avg_ms":   round(self.total_ms / self.calls, 3) if self.calls else 0.0,
            "max_ms":   round(self.max_ms, 3),
            "errors":   self.errors,
        }


# ---------------------------------------------------------------------------
# Context manager for timed sections
# ---------------------------------------------------------------------------

class _Timer:
    """Context manager that measures wall-clock elapsed time (ms)."""

    __slots__ = ("_start", "elapsed_ms")

    def __enter__(self) -> "_Timer":
        self._start = time.perf_counter()
        return self

    def __exit__(self, *_: Any) -> None:
        self.elapsed_ms = (time.perf_counter() - self._start) * 1_000


# ---------------------------------------------------------------------------
# StatsRegistry
# ---------------------------------------------------------------------------

class StatsRegistry:
    """Per-agent-run statistics registry.

    All record_* methods are no-ops when ``enabled=False``.

    Keys
    ----
    _plugin_stats : ``{(plugin, hook) → PluginStats}``
    _llm_stats    : ``{(model, originator) → LLMCallStats}``
    _step_stats   : ``{step_name → StepStats}``
    _tool_stats   : ``{tool_name → ToolStats}``
    """

    def __init__(self, enabled: bool = True) -> None:
        self._enabled = enabled
        self._lock = threading.Lock()
        self._plugin_stats: Dict[tuple, PluginStats]  = {}
        self._llm_stats:    Dict[tuple, LLMCallStats] = {}
        self._step_stats:   Dict[str, StepStats]      = {}
        self._tool_stats:   Dict[str, ToolStats]      = {}
        self._run_start: float = time.perf_counter()

    # -- Plugin dispatch -------------------------------------------------------

    def record_plugin_call(
        self,
        plugin:      str,
        hook:        str,
        elapsed_ms:  float,
        outcome:     str = "passed",  # "passed" | "denied" | "skipped" | "error"
        contract: str = "",  # "ModelContract" | "ToolContract" | …
        role: str = "",      # "witness" | "transform" | "governance" | ""
    ) -> None:
        """Record one plugin invocation.

        Called by ``PluginRegistry.execute_hooks`` (sync and async variants)
        after every hook invocation.  ``contract`` is the contract the hook
        belongs to (from ``HookPoint.contract``); ``role`` is the
        ContractBinding role the plugin plays at this hook point.  Both are
        set by the hook bus — not computed here to keep this module
        import-free.
        """
        if not self._enabled:
            return
        key = (plugin, hook)
        with self._lock:
            if key not in self._plugin_stats:
                self._plugin_stats[key] = PluginStats(
                    plugin=plugin, hook=hook, contract=contract, role=role
                )
            s = self._plugin_stats[key]
            s.calls     += 1
            s.total_ms  += elapsed_ms
            s.max_ms     = max(s.max_ms, elapsed_ms)
            if outcome == "error":
                s.errors  += 1
            elif outcome == "denied":
                s.denials += 1

    # -- LLM calls -------------------------------------------------------------

    def record_llm_call(
        self,
        model:             str,
        elapsed_ms:        float,
        prompt_tokens:     int = 0,
        completion_tokens: int = 0,
        originator:        str = "agent",
        error:             bool = False,
    ) -> None:
        """Record one LLM completion call.

        ``originator`` should be the plugin class name when a plugin issues
        the call, or ``"agent"`` for calls from the main reasoning loop.
        """
        if not self._enabled:
            return
        key = (model, originator)
        with self._lock:
            if key not in self._llm_stats:
                self._llm_stats[key] = LLMCallStats(model=model, originator=originator)
            s = self._llm_stats[key]
            s.calls             += 1
            s.total_ms          += elapsed_ms
            s.prompt_tokens     += prompt_tokens
            s.completion_tokens += completion_tokens
            if error:
                s.errors += 1

    # -- State-machine steps ---------------------------------------------------

    def record_step(self, step: str, elapsed_ms: float) -> None:
        """Record one state-machine transition or named processing step."""
        if not self._enabled:
            return
        with self._lock:
            if step not in self._step_stats:
                self._step_stats[step] = StepStats(step=step)
            s = self._step_stats[step]
            s.calls    += 1
            s.total_ms += elapsed_ms
            s.max_ms    = max(s.max_ms, elapsed_ms)

    # -- Tool calls ------------------------------------------------------------

    def record_tool_call(
        self,
        tool:       str,
        elapsed_ms: float,
        error:      bool = False,
    ) -> None:
        """Record one tool invocation (wall-clock, including hook overhead)."""
        if not self._enabled:
            return
        with self._lock:
            if tool not in self._tool_stats:
                self._tool_stats[tool] = ToolStats(tool=tool)
            s = self._tool_stats[tool]
            s.calls    += 1
            s.total_ms += elapsed_ms
            s.max_ms    = max(s.max_ms, elapsed_ms)
            if error:
                s.errors += 1

    # -- Context managers (syntactic sugar) ------------------------------------

    def time_plugin(self, plugin: str, hook: str):
        """Context manager that records a plugin call on exit.

        Usage::

            with registry.time_plugin("MyPlugin", "on_pre_llm_call"):
                my_plugin.on_pre_llm_call(data)
        """
        return _PluginTimer(self, plugin, hook)

    def time_llm(self, model: str, originator: str = "agent"):
        """Context manager that records an LLM call on exit.

        Usage::

            with registry.time_llm(model, originator="MyEvalPlugin") as t:
                response = openai_client.complete(...)
            # tokens still need to be recorded via record_llm_call separately
        """
        return _LLMTimer(self, model, originator)

    def time_step(self, step: str):
        """Context manager for a named processing step."""
        return _StepTimer(self, step)

    def time_tool(self, tool: str):
        """Context manager for a tool call."""
        return _ToolTimer(self, tool)

    # -- Aggregated views ------------------------------------------------------

    @property
    def total_plugin_overhead_ms(self) -> float:
        """Total wall-clock time spent inside plugin dispatch (all hooks)."""
        with self._lock:
            return sum(s.total_ms for s in self._plugin_stats.values())

    @property
    def total_llm_ms(self) -> float:
        """Total wall-clock time waiting for LLM responses."""
        with self._lock:
            return sum(s.total_ms for s in self._llm_stats.values())

    @property
    def total_tool_ms(self) -> float:
        """Total wall-clock time executing tools."""
        with self._lock:
            return sum(s.total_ms for s in self._tool_stats.values())

    @property
    def total_llm_calls(self) -> int:
        with self._lock:
            return sum(s.calls for s in self._llm_stats.values())

    @property
    def total_plugin_calls(self) -> int:
        with self._lock:
            return sum(s.calls for s in self._plugin_stats.values())

    @property
    def total_tool_calls(self) -> int:
        with self._lock:
            return sum(s.calls for s in self._tool_stats.values())

    def plugin_summary(self, plugin: Optional[str] = None) -> List[Dict[str, Any]]:
        """Return per-plugin (or all plugins) aggregated stats dicts.

        When *plugin* is given, returns only entries for that plugin class.
        Useful for governance plugin developers::

            stats.plugin_summary("GovernancePolicyEngine")
        """
        with self._lock:
            entries = list(self._plugin_stats.values())
        if plugin is not None:
            entries = [e for e in entries if e.plugin == plugin]
        # Aggregate across hooks for the same plugin
        by_plugin: Dict[str, Dict[str, Any]] = {}
        for e in entries:
            if e.plugin not in by_plugin:
                by_plugin[e.plugin] = {
                    "plugin": e.plugin,
                    "calls": 0,
                    "total_ms": 0.0,
                    "max_ms": 0.0,
                    "errors": 0,
                    "denials": 0,
                    "hooks": {},
                }
            agg = by_plugin[e.plugin]
            agg["calls"]    += e.calls
            agg["total_ms"] += e.total_ms
            agg["max_ms"]    = max(agg["max_ms"], e.max_ms)
            agg["errors"]   += e.errors
            agg["denials"]  += e.denials
            agg["hooks"][e.hook] = e.to_dict()
        return list(by_plugin.values())

    # -- Snapshot (serialisable) -----------------------------------------------

    def snapshot(self) -> Dict[str, Any]:
        """Return a JSON-serialisable summary of all collected stats.

        Emitted as a ``sys_stats`` trace event at session end so that
        ``extract_trace_stats`` can surface plugin overhead in the benchmark
        CSV (columns ``plugin_overhead_ms``, ``llm_ms``, ``tool_ms``).
        """
        run_elapsed_ms = (time.perf_counter() - self._run_start) * 1_000
        with self._lock:
            plugins = [s.to_dict() for s in self._plugin_stats.values()]
            llm     = [s.to_dict() for s in self._llm_stats.values()]
            steps   = [s.to_dict() for s in self._step_stats.values()]
            tools   = [s.to_dict() for s in self._tool_stats.values()]
        # Per-role totals (witness / transform / governance / legacy).
        _role_totals: Dict[str, float] = {}
        for p in plugins:
            rg = p.get("role") or "unknown"
            _role_totals[rg] = round(_role_totals.get(rg, 0.0) + p["total_ms"], 3)

        # Per-contract breakdown.
        # For each contract, aggregate: total_ms, calls, max_ms, errors,
        # denials, and the set of plugins that touched it.
        # avg_ms = total_ms / calls (computed below).
        _contract_acc: Dict[str, Dict[str, Any]] = {}
        for p in plugins:
            ct = p.get("contract") or "unknown"
            if ct not in _contract_acc:
                _contract_acc[ct] = {
                    "contract": ct,
                    "total_ms": 0.0,
                    "calls":    0,
                    "max_ms":   0.0,
                    "errors":   0,
                    "denials":  0,
                    "_plugins": set(),
                }
            a = _contract_acc[ct]
            a["total_ms"] = round(a["total_ms"] + p["total_ms"], 3)
            a["calls"]    += p["calls"]
            a["max_ms"]    = round(max(a["max_ms"], p["max_ms"]), 3)
            a["errors"]   += p["errors"]
            a["denials"]  += p["denials"]
            a["_plugins"].add(p["plugin"])
        _contracts: List[Dict[str, Any]] = []
        for a in sorted(_contract_acc.values(), key=lambda x: -x["total_ms"]):
            _contracts.append({
                "contract": a["contract"],
                "total_ms": a["total_ms"],
                "calls":    a["calls"],
                "avg_ms":   round(a["total_ms"] / a["calls"], 3) if a["calls"] else 0.0,
                "max_ms":   a["max_ms"],
                "errors":   a["errors"],
                "denials":  a["denials"],
                "plugins":  sorted(a["_plugins"]),
            })
        # Per-contract total_ms summary (dict, like role_overhead_ms)
        _contract_overhead_ms: Dict[str, float] = {
            a["contract"]: a["total_ms"] for a in _contracts
        }

        return {
            "run_elapsed_ms":         round(run_elapsed_ms, 3),
            "plugin_overhead_ms":     round(self.total_plugin_overhead_ms, 3),
            "llm_ms":                 round(self.total_llm_ms, 3),
            "tool_ms":                round(self.total_tool_ms, 3),
            "total_llm_calls":        self.total_llm_calls,
            "total_plugin_calls":     self.total_plugin_calls,
            "total_tool_calls":       self.total_tool_calls,
            "role_overhead_ms":       _role_totals,
            "contract_overhead_ms":   _contract_overhead_ms,
            "contracts":              _contracts,
            "plugins":                plugins,
            "llm":                    llm,
            "steps":                  steps,
            "tools":                  tools,
        }

    def reset(self) -> None:
        """Clear all collected stats (useful for test isolation)."""
        with self._lock:
            self._plugin_stats.clear()
            self._llm_stats.clear()
            self._step_stats.clear()
            self._tool_stats.clear()
        self._run_start = time.perf_counter()


# ---------------------------------------------------------------------------
# Context-manager helpers (private)
# ---------------------------------------------------------------------------

class _PluginTimer:
    __slots__ = ("_registry", "_plugin", "_hook", "_start", "_outcome")

    def __init__(self, registry: StatsRegistry, plugin: str, hook: str) -> None:
        self._registry = registry
        self._plugin   = plugin
        self._hook     = hook
        self._outcome  = "passed"

    def set_outcome(self, outcome: str) -> None:
        """Call before __exit__ to override the default 'passed' outcome."""
        self._outcome = outcome

    def __enter__(self) -> "_PluginTimer":
        self._start = time.perf_counter()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        elapsed = (time.perf_counter() - self._start) * 1_000
        if exc_type is not None and self._outcome == "passed":
            name = getattr(exc_type, "__name__", "")
            if "PolicyViolation" in name:
                self._outcome = "denied"
            elif "PolicySkip" in name:
                self._outcome = "skipped"
            else:
                self._outcome = "error"
        self._registry.record_plugin_call(
            self._plugin, self._hook, elapsed, self._outcome
        )


class _LLMTimer:
    """Context manager for LLM calls.

    Tokens must be recorded separately via ``registry.record_llm_call()``
    after the response is available.  This timer only measures wall-clock.
    """
    __slots__ = ("_registry", "_model", "_originator", "_start", "elapsed_ms")

    def __init__(self, registry: StatsRegistry, model: str, originator: str) -> None:
        self._registry   = registry
        self._model      = model
        self._originator = originator
        self.elapsed_ms  = 0.0

    def __enter__(self) -> "_LLMTimer":
        self._start = time.perf_counter()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.elapsed_ms = (time.perf_counter() - self._start) * 1_000
        error = exc_type is not None
        self._registry.record_llm_call(
            self._model, self.elapsed_ms, originator=self._originator, error=error
        )


class _StepTimer:
    __slots__ = ("_registry", "_step", "_start")

    def __init__(self, registry: StatsRegistry, step: str) -> None:
        self._registry = registry
        self._step     = step

    def __enter__(self) -> "_StepTimer":
        self._start = time.perf_counter()
        return self

    def __exit__(self, *_: Any) -> None:
        elapsed = (time.perf_counter() - self._start) * 1_000
        self._registry.record_step(self._step, elapsed)


class _ToolTimer:
    __slots__ = ("_registry", "_tool", "_start")

    def __init__(self, registry: StatsRegistry, tool: str) -> None:
        self._registry = registry
        self._tool     = tool

    def __enter__(self) -> "_ToolTimer":
        self._start = time.perf_counter()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        elapsed = (time.perf_counter() - self._start) * 1_000
        self._registry.record_tool_call(self._tool, elapsed, error=exc_type is not None)


# ---------------------------------------------------------------------------
# StatsContract — typed contract for plugins that want access to the registry
# ---------------------------------------------------------------------------

class StatsContract:
    """Mixin that gives a plugin read-only access to the session StatsRegistry.

    Plugins inherit from this (alongside their hook interface) to receive
    the registry via :meth:`attach_stats`::

        class MyEvalPlugin(StatsContract, DesignPatternContract):
            def run(self, executor, messages, session_data):
                snap = self.stats.snapshot()
                gov_overhead = sum(
                    p["total_ms"] for p in snap["plugins"]
                    if p["plugin"] == "GovernancePolicyEngine"
                )
                ...

    The runtime calls ``attach_stats`` automatically when the plugin is
    registered (if ``agent.stats`` is available).
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._stats: Optional[StatsRegistry] = None

    def attach_stats(self, registry: StatsRegistry) -> None:
        """Inject the session registry.  Called by the plugin registry."""
        self._stats = registry

    @property
    def stats(self) -> Optional[StatsRegistry]:
        """The session StatsRegistry, or None if not yet attached."""
        return self._stats


# ---------------------------------------------------------------------------
# LLMAccessContract — plugin LLM API with automatic stats tracking
# ---------------------------------------------------------------------------

class LLMAccessContract:
    """Mixin giving plugins a safe, tracked LLM API.

    Plugins that need to call an LLM (evaluation, guardrails, MITM)
    inherit from this instead of accessing the model provider directly.
    All calls are attributed to the plugin in the StatsRegistry so
    ``extract_trace_stats`` can segment LLM usage by originator::

        class MCEEvalPlugin(LLMAccessContract, DesignPatternContract):
            def run(self, executor, messages, session_data):
                # Attribute this call to "MCEEvalPlugin" in stats
                response = self.call_llm(
                    [{"role": "user", "content": "evaluate..."}],
                    model="eval-model",
                )
                ...

    Calls appear in ``snapshot()["llm"]`` with ``originator: "MCEEvalPlugin"``.
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._llm_agent: Optional[Any] = None

    def attach_agent(self, agent: Any) -> None:
        """Called by PluginRegistry.register_plugin when agent is wired."""
        super_attach = getattr(super(), "attach_agent", None)
        if super_attach is not None:
            super_attach(agent)
        self._llm_agent = agent

    def call_llm(
        self,
        messages: List[Dict[str, Any]],
        *,
        model:       Optional[str]   = None,
        temperature: Optional[float] = None,
        max_tokens:  Optional[int]   = None,
        tools:       Optional[List]  = None,
    ) -> Any:
        """Issue an LLM call attributed to this plugin in the StatsRegistry.

        Uses the agent's ``llm_call`` so all hook machinery (budget, guardrail
        hooks) still applies.  The ``originator`` in the stats snapshot will
        be the concrete plugin class name, not ``"agent"``.
        """
        if self._llm_agent is None:
            raise RuntimeError(
                f"{self.__class__.__name__}.call_llm() called before attach_agent(); "
                "ensure the plugin is registered with an agent."
            )
        originator = self.__class__.__name__
        stats: Optional[StatsRegistry] = getattr(self._llm_agent, "stats", None)

        start = time.perf_counter()
        error = False
        try:
            response = self._llm_agent.llm_call(
                messages,
                model=model,
                temperature=temperature,
                max_tokens=max_tokens,
                tools=tools,
            )
            return response
        except Exception:
            error = True
            raise
        finally:
            if stats is not None and stats._enabled:
                elapsed = (time.perf_counter() - start) * 1_000
                resolved_model = model or getattr(self._llm_agent, "_default_model", "unknown")
                usage = {}
                if not error:
                    try:
                        usage = getattr(response, "usage", {}) or {}
                    except Exception:
                        pass
                stats.record_llm_call(
                    resolved_model,
                    elapsed,
                    prompt_tokens=usage.get("prompt_tokens", 0) if isinstance(usage, dict) else getattr(usage, "prompt_tokens", 0),
                    completion_tokens=usage.get("completion_tokens", 0) if isinstance(usage, dict) else getattr(usage, "completion_tokens", 0),
                    originator=originator,
                    error=error,
                )
