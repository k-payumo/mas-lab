# LAYER: L2 — Hook Bus + Phase Scheduler  (OS analogue: Syscall Dispatch + VFS)
# The plugin registry is L2's dispatch engine: it holds the ordered plugin
# chain and routes hook invocations to the right set of plugins in phase order.
"""
Plugin Registry System.

Replaces inheritance-based MRO hooks with dynamic plugin registration.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from dataclasses import dataclass
from importlib.metadata import entry_points
from typing import Any, Callable, Dict, List, Optional, TypeVar

logger = logging.getLogger(__name__)

from .hooks import STANDARD_HOOKS, HookPoint

T = TypeVar('T')


@dataclass
class PluginEntry:
    """Registered plugin instance and metadata."""
    name: str
    instance: Any
    priority: int = 100  # Lower number = earlier execution (like z-index)
    enabled: bool = True


class PluginRegistry:
    """
    Manages lifecycle and execution of agent plugins.
    
    Features:
    - Dynamic registration/deregistration
    - Priority-based execution order
    - Access to agent state via inversion of control
    """
    
    def __init__(self, agent_instance: Any | None = None):
        self.agent = agent_instance
        self._plugins: List[PluginEntry] = []
        self._hook_cache: Dict[str, List[Callable]] = {}
        self._cache_dirty = True
        
    def register_plugin(self, instance: Any, name: str = "", priority: int = 100):
        """Register a plugin instance.

        Idempotent by name: if a plugin with *name* is already registered it is
        replaced in-place rather than appended.  This prevents duplicate hook
        invocations when the same logical plugin is registered more than once
        (e.g. a supervisor filter registered across multiple ``run()`` calls).
        """
        if not name:
            name = instance.__class__.__name__

        # Remove any existing entry with the same name before appending.
        self._plugins = [p for p in self._plugins if p.name != name]

        entry = PluginEntry(name=name, instance=instance, priority=priority)
        self._plugins.append(entry)

        # Inject agent reference if plugin expects it
        if self.agent is not None and hasattr(instance, "attach_agent"):
            instance.attach_agent(self.agent)

        self._cache_dirty = True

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
        """Rebuild hook dispatch table sorted by plugin priority.

        The sort operates on a **copy** of ``_plugins`` so that the original
        insertion order is preserved across cache invalidation cycles (stable
        priority tie-breaking: first-registered wins).
        """
        ordered = sorted(self._plugins, key=lambda p: p.priority)
        new_cache: Dict[str, List[Callable]] = {}
        for hook_name in STANDARD_HOOKS:
            hook_point_def = STANDARD_HOOKS[hook_name]
            method_name = hook_point_def.method_name or f"on_{hook_name}"
            hooks: List[Callable] = []
            for plugin in ordered:
                if not plugin.enabled:
                    continue
                method = getattr(plugin.instance, method_name, None)
                if callable(method):
                    hooks.append(method)
            new_cache[hook_name] = hooks
        self._hook_cache = new_cache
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
        """Async transform chain — each hook may modify *data* in sequence.

        Mirrors ``execute_hooks`` for async contexts.  For hooks that
        ``allows_modification``, each handler receives the result of the
        previous one (pipeline semantics).  Blocking hooks propagate exceptions;
        non-blocking hooks log and continue.
        """
        if self._cache_dirty:
            self._rebuild_cache()
        hooks = self._hook_cache.get(hook_name, [])
        if not hooks:
            return data
        hook_point = STANDARD_HOOKS.get(hook_name)
        if not hook_point:
            return data
        current_data = data
        for hook in hooks:
            try:
                if hook_point.allows_modification:
                    res = await self._execute_hook_async(hook, current_data, **context)
                    if res is not None:
                        current_data = res
                else:
                    await self._execute_hook_async(hook, current_data, **context)
            except Exception as e:
                self._emit_hook_error(hook_name, hook, e)
                if hook_point.is_blocking:
                    raise
        # L6: emit governance_checked when blocking hooks pass without denial
        if hook_point.is_blocking:
            self._emit_governance_checked(hook_name, len(hooks))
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
        """Sync transform chain — each hook may modify *data* in sequence.

        For hooks that ``allows_modification``, each handler receives the output
        of the previous one (pipeline semantics).  Blocking hooks propagate
        exceptions; non-blocking hooks log and continue.
        """
        if self._cache_dirty:
            self._rebuild_cache()
        hooks = self._hook_cache.get(hook_name, [])
        if not hooks:
            return data
        hook_point = STANDARD_HOOKS.get(hook_name)
        if not hook_point:
            return data
        current_data = data
        for hook in hooks:
            try:
                if hook_point.allows_modification:
                    res = hook(current_data, **context)
                    if res is not None:
                        current_data = res
                else:
                    hook(current_data, **context)
            except Exception as e:
                self._emit_hook_error(hook_name, hook, e)
                if hook_point.is_blocking:
                    raise
        # L6: emit governance_checked when blocking hooks pass without denial
        if hook_point.is_blocking:
            self._emit_governance_checked(hook_name, len(hooks))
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
