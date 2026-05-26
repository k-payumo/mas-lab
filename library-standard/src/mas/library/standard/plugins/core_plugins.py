# LAYER: L4 — Plugin Layer  (OS analogue: Kernel Modules + eBPF)
# -------------------------------------------------------------------
# Five plugin types (TypeA–TypeE) are defined below, each mapping to a
# distinct role in the governance architecture (§16.1 of formal_governance):
#
#   TypeA — Infra drivers   (storage, LLM adapters, transport backends)
#   TypeB — Sub-Mealy       (plugins that carry a companion Mealy machine)
#   TypeC — Policy          (governance enforcement — SECURITY phase)
#   TypeD — Transformation  (data transformation — TRANSFORMATION phase)
#   TypeE — Observability   (audit, metrics — OBSERVABILITY phase; fail-open)
#
# All five types extend _RegistryMixin(BasePlugin) where:
#   • BasePlugin (L3, contracts/base.py) — metadata ClassVars + attach_agent()
#   • _RegistryMixin (L4, here) — adds PluginRegistry auto-registration
#
# Dependency chain: L4 → L3 → L2 → L1  (strict; no layer skipping)
#   • StateEnum / Transition / StateTransitionEvent imported via L3 contracts
#   • BasePlugin imported from contracts.base (L3) — NOT redefined here
# -------------------------------------------------------------------
"""Core plugins for agent-runtime.

These replace legacy inheritance composition with plugin-based composition.
All plugins either implement hook methods (pre_*/post_*) or inherit abstract
capability interfaces (auth/tools/planning/reasoning) to keep swapping safe.

Plugin metadata system
──────────────────────
Every plugin declares its contract relationships via class variables:

    class MyPlugin(BasePlugin):
        plugin_id   = "my_plugin@v1"
        implements  = ["tool"]           # contract IDs this plugin fulfills
        requires    = ["recorder"]       # contract IDs this plugin needs injected
        governed_by = ["budget", "sandbox"]  # governance contracts applied

The runtime uses these to:
  1. Validate all required contracts are wired before execution
  2. Auto-attach governance plugins to the correct hooks
  3. Generate dependency graphs for ops dashboards
  4. Emit ``plugin.registered`` OTel events at startup

Plugin registry
───────────────
Plugins auto-register into ``PluginRegistry`` via ``__init_subclass__``
when ``plugin_id`` is declared.  Query at runtime:

    PluginRegistry.get("budget_plugin@v1")   → BudgetPlugin class
    PluginRegistry.all_implementing("tool")  → [MCPPlugin, …]
    PluginRegistry.all_governed_by("budget") → [BudgetPlugin, …]
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, ClassVar, Dict, List, Optional, Set, Type

from mas.runtime.contracts import StateEnum, StateTransitionEvent, Transition  # L4→L3 ✓
from mas.runtime.contracts.base import BasePlugin  # L4→L3 ✓

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Plugin registry
# ---------------------------------------------------------------------------

class PluginRegistry:
    """Central registry of all plugin classes with metadata.

    Plugins auto-register when ``plugin_id`` is declared as a class variable.
    Do not instantiate — all methods are class-level.
    """

    _registry: ClassVar[Dict[str, Type["BasePlugin"]]] = {}

    @classmethod
    def register(cls, plugin_id: str, plugin_cls: Type["BasePlugin"]) -> None:
        cls._registry[plugin_id] = plugin_cls

    @classmethod
    def get(cls, plugin_id: str) -> Optional[Type["BasePlugin"]]:
        return cls._registry.get(plugin_id)

    @classmethod
    def all_implementing(cls, contract_id: str) -> List[Type["BasePlugin"]]:
        """Return plugins that declare ``contract_id`` in their ``implements``."""
        return [
            p for p in cls._registry.values()
            if contract_id in getattr(p, "implements", [])
        ]

    @classmethod
    def all_governed_by(cls, contract_id: str) -> List[Type["BasePlugin"]]:
        """Return plugins that declare ``contract_id`` in their ``governed_by``."""
        return [
            p for p in cls._registry.values()
            if contract_id in getattr(p, "governed_by", [])
        ]

    @classmethod
    def summary(cls) -> Dict[str, Dict]:
        """Return diagnostic summary of all registered plugins."""
        return {
            pid: {
                "class": pcls.__name__,
                "implements": getattr(pcls, "implements", []),
                "requires": getattr(pcls, "requires", []),
                "governed_by": getattr(pcls, "governed_by", []),
            }
            for pid, pcls in sorted(cls._registry.items())
        }


# ---------------------------------------------------------------------------
# L4 registry mixin  (adds PluginRegistry auto-registration to L3 BasePlugin)
# ---------------------------------------------------------------------------
# BasePlugin is defined at L3 (contracts/base.py) and provides only the
# plugin metadata ClassVars + attach_agent(). Here at L4 we extend it with
# __init_subclass__ auto-registration so that concrete TypeA–TypeE plugins
# get registered in PluginRegistry when plugin_id is declared.
# ---------------------------------------------------------------------------

class _RegistryMixin(BasePlugin):
    """L4 mixin: adds PluginRegistry auto-registration to BasePlugin (L3).

    Any class in the TypeA–TypeE hierarchy will auto-register into
    ``PluginRegistry`` when it declares a non-None ``plugin_id``.

    This class must NOT be used directly in L3 contracts — they should
    inherit from ``BasePlugin`` (L3) without this registration side-effect.
    """

    def __init_subclass__(cls, **kwargs: object) -> None:
        super().__init_subclass__(**kwargs)
        # Use cls.__dict__ to avoid re-registering subclasses that inherit
        # plugin_id from a parent without declaring their own.
        pid = cls.__dict__.get("plugin_id")
        if pid and not pid.startswith("_"):
            PluginRegistry.register(pid, cls)


# ---------------------------------------------------------------------------
# L4 Plugin type taxonomy  (§16.1 — Layer 4 role and properties)
# ---------------------------------------------------------------------------

class TypeAPlugin(_RegistryMixin):
    """TypeA — Infrastructure driver.

    Provides concrete backends for Contract interfaces (L3):
    storage, LLM adapters, transport, secret backends, etc.

    Key property: *abstraction fidelity* — the semantics exposed through the
    Contract interface must be identical across backends (Liskov Substitution).
    The same governance policy written against ``ToolContract`` must work with
    any TypeA tool backend.

    No additional interface beyond :class:`BasePlugin`.  TypeA plugins differ
    from TypeC–TypeE only in *intent*: they implement infra plumbing, not
    governance or observability.
    """


class TypeBPlugin(_RegistryMixin):
    """TypeB — Sub-Mealy plugin.

    A plugin that carries its own companion :class:`~mas.runtime.core.mealy_machine.MealyMachine`.
    The machine runs *in parallel* with the base agent machine inside
    :class:`~mas.runtime.core.mealy_composition.ParallelMealyComposer`.

    Typical use-cases:
    - A governance machine that independently tracks authorization state
    - A planning machine that tracks multi-step goal progress
    - A protocol machine that enforces message-ordering constraints

    Subclasses must set :attr:`machine` before or during ``attach_agent``.
    The loop integration is handled here: if the agent has a ``_main_loop``
    attribute, the machine is registered automatically.

    Key property: *product soundness* — adding this machine to the parallel
    composition must not violate any safety invariant of the base machine.
    Verified offline by building a :class:`~mas.runtime.core.mealy_composition.ProductMealyComposer`
    from the pair and running the trace validator.
    """

    machine_id: ClassVar[str] = ""  # Subclasses should set a unique id

    def __init__(self) -> None:
        super().__init__()
        self.machine: Optional[Any] = None  # MealyMachine set by subclass

    def attach_agent(self, agent: Any) -> None:
        super().attach_agent(agent)
        if self.machine is not None and self.machine_id:
            loop = getattr(agent, "_main_loop", None)
            if loop is not None and hasattr(loop, "register_machine"):
                loop.register_machine(
                    self.machine_id or self.__class__.__name__,
                    self.machine,
                )


class TypeCPlugin(_RegistryMixin):
    """TypeC — Policy / governance plugin.

    Runs in the **SECURITY** phase of the hook bus (lowest phase number,
    executes first).  Decisions from TypeC plugins are final: if any TypeC
    plugin returns BLOCK, the hook chain short-circuits before Transformation
    or Observability plugins run.

    Typical use-cases: HITL approval gates, content policy checkers,
    RBAC/TBAC authorization, rate limiters.

    Key property: *non-bypass* — TypeC plugins are guaranteed to run before
    any TypeD or TypeE plugin for the same hook point because the Phase
    Scheduler (L2) enforces numeric phase ordering.
    """

    phase: ClassVar[int] = 10   # SECURITY phase — lowest number, runs first

    def pre_action(self, payload: Any, **kwargs: Any) -> Any:
        """Override to enforce a policy check before an action is dispatched.

        Return ``{"blocked": True, "reason": "..."}`` to abort the action.
        Return ``{}`` or ``None`` to allow it.
        """
        return None


class TypeDPlugin(_RegistryMixin):
    """TypeD — Transformation plugin.

    Runs in the **TRANSFORMATION** phase (after TypeC / SECURITY).  Modifies
    inputs, outputs, or state payloads passing through a hook point.

    Typical use-cases: PII scrubbing, prompt augmentation, schema coercion,
    response summarisation.

    Key property: *safety preservation* — the transformed output must still
    satisfy the constraints enforced by the TypeC plugins that ran before it.
    Audited in TypeE (which runs after TypeD) so the audit log always reflects
    the post-transformation data, not the raw data.
    """

    phase: ClassVar[int] = 50   # TRANSFORMATION phase

    def transform(self, payload: Any, hook_stage: str, **kwargs: Any) -> Any:
        """Override to transform a payload at any hook stage.

        Return the (possibly modified) payload.
        """
        return payload


class TypeEPlugin(_RegistryMixin):
    """TypeE — Observability plugin.

    Runs in the **OBSERVABILITY** phase (last).  Read-only: should not modify
    payloads.  Wrapped in exception isolation ('fail-open'): a crash in a
    TypeE plugin does not propagate to the calling hook invocation.

    Typical use-cases: OTel trace emission, benchmark logging, audit records,
    metrics export, structured JSONL event writing.

    Key property: *non-interference* — TypeE plugins are fail-open; a crash
    must not affect execution correctness.  Callers should wrap TypeE hook
    invocations in try/except with a fallback no-op.
    """

    phase: ClassVar[int] = 90   # OBSERVABILITY phase — runs last

    def observe(self, payload: Any, hook_stage: str, **kwargs: Any) -> None:
        """Override to emit an observation (trace event, metric, log line).

        Must not raise.  Wrap all I/O in try/except internally.
        """


# ---------------------------------------------------------------------------
# Existing concrete plugin bases (unchanged)
# ---------------------------------------------------------------------------

class AuthPlugin(_RegistryMixin):
    """
    Role-based access control (RBAC) plugin.

    Provides three standard roles:
    - admin: Full access (read, write, execute, manage, delete)
    - operator: Operational access (read, write, execute)
    - viewer: Read-only access
    """

    ROLES: Dict[str, Set[str]] = {
        "admin": {"read", "write", "execute", "manage", "delete"},
        "operator": {"read", "write", "execute"},
        "viewer": {"read"},
    }

    def __init__(self) -> None:
        self._role: str = "viewer"
        self._custom_permissions: Set[str] = set()
        self._audit_log: List[Dict[str, Any]] = []

    def set_role(self, role: str) -> None:
        if role not in self.ROLES:
            raise ValueError(f"Unknown role: {role}. Must be one of {list(self.ROLES.keys())}")
        self._role = role

    def get_role(self) -> str:
        return self._role

    def get_permissions(self) -> Set[str]:
        return self.ROLES.get(self._role, set()) | self._custom_permissions

    def check_permission(self, permission: str) -> bool:
        has_permission = permission in self.get_permissions()
        self._audit_log.append({
            "timestamp": time.time(),
            "role": self._role,
            "permission": permission,
            "granted": has_permission,
        })
        return has_permission

    def require_permission(self, permission: str) -> None:
        if not self.check_permission(permission):
            raise PermissionError(
                f"Role '{self._role}' lacks required permission: '{permission}'"
            )

    def grant_custom_permission(self, permission: str) -> None:
        self._custom_permissions.add(permission)

    def revoke_custom_permission(self, permission: str) -> None:
        self._custom_permissions.discard(permission)

    def get_audit_log(self) -> List[Dict[str, Any]]:
        return self._audit_log


class LocalAuthPlugin(AuthPlugin):
    """Local authorization plugin with permissive defaults for development."""

    def __init__(self) -> None:
        super().__init__()
        self.set_role("operator")


class ToolsPlugin(_RegistryMixin):
    """Tools capability plugin (placeholder)."""

    def execute_tool(self, tool_name: str, args: Dict[str, Any]) -> Any:
        raise NotImplementedError("execute_tool must be implemented by a tools plugin")


class LocalToolsPlugin(ToolsPlugin):
    """Local tools plugin placeholder."""

    def execute_tool(self, tool_name: str, args: Dict[str, Any]) -> Any:
        raise NotImplementedError("LocalToolsPlugin is a stub; register tool handlers")


class PlanningPlugin(_RegistryMixin):
    """Planning plugin (placeholder)."""

    def create_plan(self, goal: str) -> Any:
        raise NotImplementedError("create_plan must be implemented by a planning plugin")


class LocalPlanningPlugin(PlanningPlugin):
    """Local planning plugin placeholder."""

    def create_plan(self, goal: str) -> Any:
        raise NotImplementedError("LocalPlanningPlugin is a stub; implement planning logic")


class ReasoningPlugin(_RegistryMixin):
    """Reasoning plugin (placeholder)."""

    def check_reasoning(self, state: Dict[str, Any]) -> None:
        return None

    def on_reasoning_step(self) -> None:
        return None


class LocalReasoningPlugin(ReasoningPlugin):
    """Local reasoning plugin placeholder."""

    def check_reasoning(self, state: Dict[str, Any]) -> None:
        return None


class StateMachinePlugin(_RegistryMixin):
    """
    State machine plugin for stateful agents.

    Provides state management, transitions, handlers, and observability hooks.
    """

    def __init__(
        self,
        agent_id: str,
        initial_state: StateEnum,
        hook_plane: Optional[Any] = None,
        recorder: Optional[Any] = None,
    ) -> None:
        self.agent_id = agent_id
        self.current_state = initial_state
        self.state_history: List[StateEnum] = []
        self.hook_plane = hook_plane
        self.recorder = recorder
        self.registry: Optional[Any] = None  # set via attach_agent if agent has a registry
        self._state_handlers: Dict[StateEnum, Callable[[], None]] = {}
        self._transitions: Dict[tuple, Transition] = {}
        self._transition_hooks: Dict[tuple, List[Callable]] = {}

    def attach_agent(self, agent: Any) -> None:
        super().attach_agent(agent)
        if not self.recorder:
            self.recorder = getattr(agent, "recorder", None)
        self.agent_id = getattr(agent, "agent_id", self.agent_id)
        if not self.registry:
            self.registry = getattr(agent, "registry", None)

    def register_state_handler(self, state: StateEnum, handler: Callable[[], None]) -> None:
        self._state_handlers[state] = handler

    def add_transition(
        self,
        from_state: StateEnum,
        to_state: StateEnum,
        guard: Optional[Callable[[Any], bool]] = None,
        action: Optional[Callable[[Any], None]] = None,
    ) -> None:
        transition = Transition(from_state=from_state, to_state=to_state, guard=guard, action=action)
        self._transitions[(from_state, to_state)] = transition

    def register_transition_hook(
        self,
        from_state: StateEnum,
        to_state: StateEnum,
        hook: Callable[[StateTransitionEvent], None],
    ) -> None:
        key = (from_state, to_state)
        if key not in self._transition_hooks:
            self._transition_hooks[key] = []
        self._transition_hooks[key].append(hook)

    def transition_to(self, new_state: StateEnum, metadata: Optional[Dict[str, Any]] = None) -> bool:
        if self.current_state == new_state:
            return True

        key = (self.current_state, new_state)
        transition = self._transitions.get(key)
        if transition is None:
            transition = Transition(self.current_state, new_state)

        # Pass agent as context to guard (not the plugin itself)
        context = self.agent if hasattr(self, 'agent') else self
        if not transition.can_fire(context):
            return False

        # Semantic State Update Hook (L9/L8 Intra-Agent)
        if self.registry:
            hook_context = {
                "operation": "transition",
                "target": "state_machine",
                "from": self.current_state.value if hasattr(self.current_state, 'value') else str(self.current_state),
                "to": new_state.value if hasattr(new_state, 'value') else str(new_state),
                "metadata": metadata,
                "agent_id": self.agent_id,
            }
            hook_context = self.registry.execute_hooks("pre_agent_state_update", hook_context)
            
            if hook_context.get("blocked"):
                logger.warning("Transition blocked by policy: %s", hook_context.get("reason"))
                return False

        if self.hook_plane:
            try:
                self.hook_plane.pre_input(
                    {"from": self.current_state, "to": new_state},
                    state_transition=True,
                )
            except Exception as exc:
                logger.warning("Transition blocked by hook: %s", exc)
                return False

        for hook in self._transition_hooks.get(key, []):
            event = StateTransitionEvent(
                agent_id=self.agent_id,
                from_state=self.current_state,
                to_state=new_state,
                timestamp=time.time(),
                metadata=metadata or {},
            )
            hook(event)

        # Pass agent as context to action (not the plugin itself)
        transition.execute(context)

        old_state = self.current_state
        self.state_history.append(old_state)
        self.current_state = new_state

        if self.recorder:
            self.recorder.record({
                "kind": "state_transition",
                "agent_id": self.agent_id,
                "from_state": old_state.value,
                "to_state": new_state.value,
                "timestamp": time.time(),
                "metadata": metadata or {},
            })
            
        # Semantic State Update Post-Hook
        if self.registry:
            self.registry.execute_hooks("post_agent_state_update", {
                "operation": "transition",
                "target": "state_machine",
                "from": old_state.value if hasattr(old_state, 'value') else str(old_state),
                "to": new_state.value if hasattr(new_state, 'value') else str(new_state),
                "status": "success",
            })

        if self.hook_plane:
            self.hook_plane.post_result(
                {"from": old_state, "to": new_state},
                state_transition=True,
            )

        return True

    def execute_current_state(self) -> None:
        handler = self._state_handlers.get(self.current_state)
        if handler:
            handler()
        else:
            logger.debug("No handler for state: %s", self.current_state)

    def get_state_history(self) -> List[StateEnum]:
        return self.state_history.copy()

    def get_current_state(self) -> StateEnum:
        return self.current_state
