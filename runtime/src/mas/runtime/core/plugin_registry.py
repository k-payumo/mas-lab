# LAYER: L2 — Hook Bus + Phase Scheduler  (OS analogue: Syscall Dispatch + VFS)
# The plugin registry is L2's dispatch engine: it holds the ordered plugin
# chain and routes hook invocations to the right set of plugins in role order.
"""
Plugin Registry System.

Replaces inheritance-based MRO hooks with dynamic plugin registration.
Dispatch order is determined by ContractBinding.role declarations on each
plugin, falling back to priority integers for un-migrated plugins.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import time
from dataclasses import dataclass
from importlib.metadata import entry_points
from typing import Any, Callable, Dict, List, Optional, Tuple, TypeVar

logger = logging.getLogger(__name__)

from .hooks import STANDARD_HOOKS, HookPoint

T = TypeVar('T')

# Role ordering within a single hook dispatch (ascending = earlier execution)
_ROLE_ORDER = {
    "witness":    0,   # point 1: pre-call, pre-governance
    "transform":  1,   # point ~1.5: modifies data before governance sees it
    "governance": 2,   # point 2: blocking policy evaluation
    # witness runs AGAIN after governance (point 3) — handled in execute_hooks
    "":           3,   # legacy fallback: runs after all role-bound plugins
}


def _binding_matches_hook(binding: Any, hook_point: HookPoint) -> bool:
    """Return True if *binding* covers the contract and event of *hook_point*."""
    # Contract match: "*" matches everything
    if binding.contract != "*" and binding.contract != hook_point.contract:
        return False
    # Event match
    if binding.event == "both":
        return True
    return binding.event == hook_point.event


def _role_for_plugin(instance: Any, hook_point: HookPoint) -> str:
    """Return the role a plugin plays at *hook_point*, or '' for legacy plugins.

    Checks ``contract_bindings`` on the plugin instance.  The first matching
    binding wins.  Returns empty string for plugins with no bindings (legacy
    priority-based dispatch).
    """
    bindings = getattr(instance, "contract_bindings", None) or []
    for b in bindings:
        if _binding_matches_hook(b, hook_point):
            return b.role
    return ""


@dataclass
class PluginEntry:
    """Registered plugin instance and metadata."""
    name: str
    instance: Any
    priority: int = 100  # Used for ordering within the same role (lower = earlier)
    enabled: bool = True


class PluginRegistry:
    """
    Manages lifecycle and execution of agent plugins.
    
    Features:
    - Dynamic registration/deregistration
    - ContractBinding-based role-grouped dispatch (witness → transform → governance → witness)
    - Legacy priority-sorted fallback for un-migrated plugins
    - Access to agent state via inversion of control
    """
    
    def __init__(self, agent_instance: Any | None = None):
        self.agent = agent_instance
        self._plugins: List[PluginEntry] = []
        # Primary dispatch caches
        self._hook_cache: Dict[str, List[Callable]] = {}
        # role-grouped cache: hook_name → {role → [(callable, plugin_name)]}
        # "witness"    — fires at points 1 & 3 (pre- and post-governance)
        # "transform"  — fires at point ~1.5
        # "governance" — fires at point 2 (blocking)
        # ""           — legacy (priority-sorted, fires after all role-bound plugins)
        self._role_cache: Dict[str, Dict[str, List[Tuple[Callable, str]]]] = {}
        self._cache_dirty = True
        
    def register_plugin(self, instance: Any, name: str = "", priority: int = 100):
        """Register a plugin instance.

        Idempotent by name: if a plugin with *name* is already registered it is
        replaced in-place rather than appended.  This prevents duplicate hook
        invocations when the same logical plugin is registered more than once
        (e.g. a supervisor filter registered across multiple ``run()`` calls).

        Raises
        ------
        CardinalityViolation
            If adding this plugin would exceed the cardinality declared by its
            contract class.
        """
        if not name:
            name = instance.__class__.__name__

        # --- Cardinality enforcement ---
        self._check_cardinality(instance, name)

        # Remove any existing entry with the same name before appending.
        self._plugins = [p for p in self._plugins if p.name != name]

        entry = PluginEntry(name=name, instance=instance, priority=priority)
        self._plugins.append(entry)

        # Inject agent reference if plugin expects it
        if self.agent is not None and hasattr(instance, "attach_agent"):
            instance.attach_agent(self.agent)

        self._cache_dirty = True

    def _check_cardinality(self, instance: Any, name: str) -> None:
        """Raise CardinalityViolation if registering *instance* would exceed bounds.

        Only checks contracts that declare a cardinality other than ZERO_OR_MORE.
        Idempotent registrations (same name replacing itself) are exempt.
        """
        from mas.runtime.contracts.base import Cardinality, CardinalityViolation, ContractBase

        # Walk MRO to find the contract class this plugin implements
        for cls in type(instance).__mro__:
            card = cls.__dict__.get("cardinality")
            cid = cls.__dict__.get("contract_id")
            if card is None or cid is None:
                continue
            if card == Cardinality.ZERO_OR_MORE:
                continue  # No upper bound to check

            _, hi = card.bounds
            if hi is None:
                continue  # ONE_OR_MORE has no upper bound to violate at registration

            # Count existing plugins of the same contract (exclude self by name)
            count = sum(
                1 for p in self._plugins
                if p.name != name and isinstance(p.instance, cls)
            )
            if count >= hi:
                raise CardinalityViolation(cid, card, count + 1)

    def unregister_plugin(self, name: str) -> bool:
        """Remove a plugin by name.

        Returns
        -------
        bool
            ``True`` if a plugin was found and removed, ``False`` if no plugin
            with *name* was registered.
        """
        before = len(self._plugins)
        self._plugins = [p for p in self._plugins if p.name != name]
        removed = len(self._plugins) < before
        if removed:
            self._cache_dirty = True
        return removed
        
    def discover_plugins(self, group: str = "mas.runtime.plugins") -> None:
        """Auto-discover and register plugins via Python entry points.

        Plugins declare themselves in ``pyproject.toml`` like::

            [project.entry-points."mas.runtime.plugins"]
            my_plugin = "my_package:MyPluginClass"
        """
        for ep in entry_points(group=group):
            try:
                plugin_cls = ep.load()
                priority = getattr(plugin_cls, "priority", 100)
                instance = plugin_cls()
                logger.info("Discovered plugin: %s (%s)", ep.name, plugin_cls.__name__)
                self.register_plugin(instance, name=ep.name, priority=priority)
            except Exception as e:
                logger.warning("Failed to load plugin %s: %s", ep.name, e)

    def _rebuild_cache(self) -> None:
        """Rebuild hook dispatch tables.

        Produces two caches:

        ``_hook_cache``
            Flat list of callables in full dispatch order (witness → transform
            → governance → legacy) for backward-compatible callers that don't
            need role information.

        ``_role_cache``
            ``{hook_name: {"witness": [(fn, name), ...], "transform": [...],
            "governance": [...], "": [...]}}``
            Used by the 7-point interception dispatch in ``execute_hooks``.
        """
        ordered = sorted(self._plugins, key=lambda p: p.priority)
        new_hook_cache: Dict[str, List[Callable]] = {}
        new_role_cache: Dict[str, Dict[str, List[Tuple[Callable, str]]]] = {}
        roles_order = ["witness", "transform", "governance", ""]
        for hook_name, hook_point in STANDARD_HOOKS.items():
            method_name = hook_point.method_name or f"on_{hook_name}"
            by_role: Dict[str, List[Tuple[Callable, str]]] = {r: [] for r in roles_order}
            for plugin in ordered:
                if not plugin.enabled:
                    continue
                method = getattr(plugin.instance, method_name, None)
                if not callable(method):
                    continue
                role = _role_for_plugin(plugin.instance, hook_point)
                by_role.setdefault(role, []).append((method, plugin.name))
            flat: List[Callable] = []
            for r in roles_order:
                flat.extend(fn for fn, _ in by_role.get(r, []))
            new_hook_cache[hook_name] = flat
            new_role_cache[hook_name] = by_role
        self._hook_cache = new_hook_cache
        self._role_cache = new_role_cache
        self._cache_dirty = False
        
    def get_plugins(self) -> List[PluginEntry]:
        """List all plugins."""
        return self._plugins

    # ---------------------------------------------------------------------- #
    # Internal helpers                                                         #
    # ---------------------------------------------------------------------- #

    def _emit_hook_error(self, hook_name: str, hook: Callable, exc: Exception) -> None:
        """Emit a ``hook_error`` event to the agent recorder if one is wired.

        Centralises the error-reporting pattern so each dispatch method does
        not repeat the recorder-presence guards and dict construction.
        """
        plugin_name = getattr(getattr(hook, "__self__", None), "__class__", type(hook)).__name__
        exc_type = type(exc).__name__
        logger.debug(
            "[hook:%s] plugin %s raised %s: %s",
            hook_name, plugin_name, exc_type, exc,
        )
        if self.agent is not None and getattr(self.agent, "recorder", None) is not None:
            # Distinguish governance denials from technical errors.
            # PolicyViolation comes from L3 (contracts.base) — detected by name
            # to avoid an upward L2 → L3 import.
            is_denial = exc_type == "PolicyViolation" or any(
                c.__name__ == "PolicyViolation" for c in type(exc).__mro__
            )
            if is_denial:
                self.agent.recorder.emit({
                    "kind": "governance_denied",
                    "hook": hook_name,
                    "plugin": plugin_name,
                    "contract_id": getattr(exc, "contract_id", ""),
                    "reason": getattr(exc, "reason", str(exc)),
                    "details": getattr(exc, "details", {}),
                })
            else:
                self.agent.recorder.emit({
                    "kind": "hook_error",
                    "hook": hook_name,
                    "plugin": plugin_name,
                    "error": str(exc),
                })

    def _emit_governance_checked(self, hook_name: str, num_checks: int) -> None:
        """Emit a lightweight governance_checked event (L6 silent allows).

        Called after all blocking hooks on a hook point complete without
        raising.  This makes governance approvals visible in the audit trail
        — silence no longer means "no data"; it means "explicitly permitted".

        Also fires the ``governance_event`` hook so OTel/observability plugins
        can emit governance spans without coupling to the recorder.
        """
        gov_data = {
            "kind": "governance_checked",
            "hook": hook_name,
            "checks_passed": num_checks,
            "outcome": "allowed",
        }
        if self.agent is not None and getattr(self.agent, "recorder", None) is not None:
            self.agent.recorder.emit(gov_data)
        # Fire governance_event hook for OTel observability parity.
        # governance_event is non-blocking so this cannot recurse.
        gov_hooks = self._hook_cache.get("governance_event", [])
        for hook in gov_hooks:
            try:
                hook(gov_data)
            except Exception:
                pass  # non-blocking — never crash the agent

    async def _execute_hook_async(self, hook: Callable, *args, **kwargs) -> Any:
        """Await ``hook`` if it is a coroutine function, otherwise call it."""
        if inspect.iscoroutinefunction(hook):
            return await hook(*args, **kwargs)
        return hook(*args, **kwargs)

    # ---------------------------------------------------------------------- #
    # Dispatch methods                                                         #
    # ---------------------------------------------------------------------- #

    async def execute_hooks_async(
        self, hook_name: str, data: Optional[Any] = None, **context
    ) -> Any:
        """Async 7-point interception dispatch.

        Roles are run in order: witness → transform → governance → legacy.
        Witnesses fire before governance so they can observe the raw call;
        governance_event is fired afterwards so witnesses see the outcome.
        """
        if self._cache_dirty:
            self._rebuild_cache()
        hook_point = STANDARD_HOOKS.get(hook_name)
        if not hook_point:
            return data
        by_role = self._role_cache.get(hook_name, {})
        all_entries = [
            (fn, name, role)
            for role in ("witness", "transform", "governance", "")
            for fn, name in by_role.get(role, [])
        ]
        if not all_entries:
            return data

        current_data = data
        _recorder = getattr(getattr(self, "agent", None), "recorder", None)
        _stats = getattr(getattr(self, "agent", None), "stats", None)
        governance_checks = 0

        async def _invoke(hook: Callable, plugin_name: str, role: str) -> None:
            nonlocal current_data
            ts = time.time()
            if _recorder is not None:
                _recorder.emit({
                    "kind": "plugin_call_start",
                    "hook": hook_name,
                    "plugin": plugin_name,
                    "role": role,
                    "timestamp": ts,
                })
            _outcome = "passed"
            try:
                if hook_point.allows_modification:
                    res = await self._execute_hook_async(hook, current_data, **context)
                    if res is not None:
                        current_data = res
                else:
                    await self._execute_hook_async(hook, current_data, **context)
            except Exception as e:
                exc_name = type(e).__name__
                _outcome = (
                    "denied"
                    if any(c.__name__ == "PolicyViolation" for c in type(e).__mro__)
                    else "skipped"
                    if any(c.__name__ == "PolicySkip" for c in type(e).__mro__)
                    else "error"
                )
                _dur_ms = (time.time() - ts) * 1000
                if _recorder is not None:
                    _recorder.emit({
                        "kind": "plugin_call_end",
                        "hook": hook_name,
                        "plugin": plugin_name,
                        "role": role,
                        "duration_ms": _dur_ms,
                        "outcome": _outcome,
                        "error": exc_name,
                        "timestamp": time.time(),
                    })
                if _stats is not None:
                    _stats.record_plugin_call(
                        plugin_name, hook_name, _dur_ms, _outcome,
                        contract=hook_point.contract, role=role,
                    )
                self._emit_hook_error(hook_name, hook, e)
                if hook_point.is_blocking:
                    raise
                return
            _dur_ms = (time.time() - ts) * 1000
            if _recorder is not None:
                _recorder.emit({
                    "kind": "plugin_call_end",
                    "hook": hook_name,
                    "plugin": plugin_name,
                    "role": role,
                    "duration_ms": _dur_ms,
                    "outcome": _outcome,
                    "timestamp": time.time(),
                })
            if _stats is not None:
                _stats.record_plugin_call(
                    plugin_name, hook_name, _dur_ms, _outcome,
                    contract=hook_point.contract, role=role,
                )

        for fn, name, role in all_entries:
            if role == "governance":
                governance_checks += 1
            await _invoke(fn, name, role)

        if hook_point.is_blocking:
            self._emit_governance_checked(hook_name, governance_checks)
        return current_data

    async def collect_results_async(self, hook_name: str, **context) -> List[Any]:
        """Async version of collect_results.

        Aggregates non-None results from all hook implementations.
        Non-blocking hooks: exceptions are logged and iteration continues.
        """
        if self._cache_dirty:
            self._rebuild_cache()
        hooks = self._hook_cache.get(hook_name, [])
        results = []
        for hook in hooks:
            try:
                res = await self._execute_hook_async(hook, **context)
                if res is not None:
                    if isinstance(res, list):
                        results.extend(res)
                    else:
                        results.append(res)
            except Exception as e:
                self._emit_hook_error(hook_name, hook, e)
        return results

    def execute_hooks(self, hook_name: str, data: Optional[Any] = None, **context) -> Any:
        """Sync 7-point interception dispatch.

        Roles are run in order: witness → transform → governance → legacy.
        Witnesses fire before governance so they can observe the raw call;
        governance_event is fired afterwards so witnesses see the outcome.
        """
        if self._cache_dirty:
            self._rebuild_cache()
        hook_point = STANDARD_HOOKS.get(hook_name)
        if not hook_point:
            return data
        by_role = self._role_cache.get(hook_name, {})
        all_entries = [
            (fn, name, role)
            for role in ("witness", "transform", "governance", "")
            for fn, name in by_role.get(role, [])
        ]
        if not all_entries:
            return data

        current_data = data
        _recorder = getattr(getattr(self, "agent", None), "recorder", None)
        _stats = getattr(getattr(self, "agent", None), "stats", None)
        governance_checks = 0

        for hook, plugin_name, role in all_entries:
            governance_checks += 1  # every plugin on a blocking hook acts as a governance check
            ts = time.time()
            if _recorder is not None:
                _recorder.emit({
                    "kind": "plugin_call_start",
                    "hook": hook_name,
                    "plugin": plugin_name,
                    "role": role,
                    "timestamp": ts,
                })
            _outcome = "passed"
            try:
                if hook_point.allows_modification:
                    res = hook(current_data, **context)
                    if res is not None:
                        current_data = res
                else:
                    hook(current_data, **context)
            except Exception as e:
                exc_name = type(e).__name__
                _outcome = (
                    "denied"
                    if any(c.__name__ == "PolicyViolation" for c in type(e).__mro__)
                    else "skipped"
                    if any(c.__name__ == "PolicySkip" for c in type(e).__mro__)
                    else "error"
                )
                _dur_ms = (time.time() - ts) * 1000
                if _recorder is not None:
                    _recorder.emit({
                        "kind": "plugin_call_end",
                        "hook": hook_name,
                        "plugin": plugin_name,
                        "role": role,
                        "duration_ms": _dur_ms,
                        "outcome": _outcome,
                        "error": exc_name,
                        "timestamp": time.time(),
                    })
                if _stats is not None:
                    _stats.record_plugin_call(
                        plugin_name, hook_name, _dur_ms, _outcome,
                        contract=hook_point.contract, role=role,
                    )
                self._emit_hook_error(hook_name, hook, e)
                if hook_point.is_blocking:
                    raise
                continue
            _dur_ms = (time.time() - ts) * 1000
            if _recorder is not None:
                _recorder.emit({
                    "kind": "plugin_call_end",
                    "hook": hook_name,
                    "plugin": plugin_name,
                    "role": role,
                    "duration_ms": _dur_ms,
                    "outcome": _outcome,
                    "timestamp": time.time(),
                })
            if _stats is not None:
                _stats.record_plugin_call(
                    plugin_name, hook_name, _dur_ms, _outcome,
                    contract=hook_point.contract, role=role,
                )

        if hook_point.is_blocking:
            self._emit_governance_checked(hook_name, governance_checks)
        return current_data

    async def execute_first_result_async(self, hook_name: str, **context) -> Any:
        """Async first-result chain — stop at the first non-None return.

        Exceptions are propagated immediately.  A plugin that raises has
        *attempted and failed* — silently continuing to the next provider
        would be a correctness hazard (e.g. double tool execution side effects).
        """
        if self._cache_dirty:
            self._rebuild_cache()
        hooks = self._hook_cache.get(hook_name, [])
        if not hooks:
            return None
        for hook in hooks:
            res = await self._execute_hook_async(hook, **context)
            if res is not None:
                return res
        return None

    def collect_results(self, hook_name: str, **context) -> List[Any]:
        """Aggregate all non-None results from every hook implementation.

        Exceptions are logged and the offending plugin is skipped; aggregation
        continues.  This is intentional: a failed provider (e.g. one broken
        tool plugin) should not prevent other providers from contributing.
        """
        if self._cache_dirty:
            self._rebuild_cache()
        hooks = self._hook_cache.get(hook_name, [])
        results: List[Any] = []
        for hook in hooks:
            try:
                res = hook(**context)
                if res is not None:
                    if isinstance(res, list):
                        results.extend(res)
                    else:
                        results.append(res)
            except Exception as e:
                self._emit_hook_error(hook_name, hook, e)
        return results

    def execute_first_result(self, hook_name: str, **context) -> Any:
        """Sync first-result chain — stop at the first non-None return.

        Exceptions propagate immediately.  A plugin that raises has *attempted
        and failed*; silently continuing to the next provider would risk double
        side effects (e.g. a tool partially executed by one provider and then
        re-attempted by a fallback).
        """
        if self._cache_dirty:
            self._rebuild_cache()
        hooks = self._hook_cache.get(hook_name, [])
        if not hooks:
            return None
        for hook in hooks:
            res = hook(**context)
            if res is not None:
                return res
        return None


        
    def get_plugin_by_type(self, plugin_type: type[T]) -> Optional[T]:
        """Find the first plugin matching the given type."""
        for entry in self._plugins:
            if isinstance(entry.instance, plugin_type):
                return entry.instance
        return None
        
    def get_plugins_by_type(self, plugin_type: type[T]) -> List[T]:
        """Find all plugins matching the given type."""
        return [
            entry.instance for entry in self._plugins
            if isinstance(entry.instance, plugin_type)
        ]

    def step_product(
        self,
        input_symbol,
        context: Optional[Any] = None,
    ) -> Optional[Dict[str, Tuple[Any, Any]]]:
        """Execute Mealy machine product composition.

        For each registered governance/transformation/observability machine,
        step it forward on the given input_symbol and return joint outputs.

        This method enables runtime integration of ProductMealyComposer by:
        1. Finding machines registered as plugins (governance, transformation, obs)
        2. Stepping each machine on the input_symbol
        3. Returning Dict[machine_id → (new_state, output)]

        Args:
            input_symbol: Input to step all machines (e.g., Input.LLM_RESPONSE)
            context: Optional TransitionContext with metadata

        Returns:
            Dict mapping machine_id → (new_state, output), or None if no product
            is available (fallback to classic hooks).

        Example:
            # In runtime main loop:
            if use_mealy_product:
                outputs = self.plugins.step_product(Input.LLM_RESPONSE, ctx)
                if outputs:
                    # Process outputs from each machine
                    for machine_id, (state, output) in outputs.items():
                        logger.debug(f"{machine_id}: {state} → {output}")
        """
        from mas.runtime.core.mealy_product_integration import MealyProductIntegration

        # Try to find existing product integration on agent
        product = None
        if self.agent is not None:
            product = getattr(self.agent, "_mealy_product", None)

        if product is None:
            logger.debug(
                "step_product: no MealyProductIntegration found on agent. "
                "Fallback to classic hooks."
            )
            return None

        if not isinstance(product, MealyProductIntegration):
            logger.warning(
                "step_product: agent._mealy_product is not a MealyProductIntegration. "
                "Type: %s", type(product).__name__
            )
            return None

        try:
            result = product.step(input_symbol, context)
            logger.debug(
                "step_product: stepped product on %s → %s",
                input_symbol, result,
            )
            return result
        except Exception as e:
            logger.error(
                "step_product: product step failed on %s: %s",
                input_symbol, e, exc_info=True
            )
            # Fail-open: return None to fall back to hooks
            return None
