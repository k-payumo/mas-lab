"""Core abstractions for agent runtime.

Layer mapping (OS analogy):
    L1 — Mealy Machine Core   : base_agent.py, mealy_machine.py,
                                 mealy_composition.py, main_loop.py
    L2 — Hook Bus / Scheduler : hook_plane.py, hooks.py, plugin_registry.py
    (L3 Contract Layer lives in mas.runtime/contracts/)
    (L4 Plugin Layer lives in mas.runtime/plugins/)

This package contains the foundational building blocks:
- BaseAgent: Minimal agent skeleton (L1)
- MealyMachine: Formal state machine model (L1)
- MealyComposer / ParallelMealyComposer / ProductMealyComposer / GuardedProductComposer: composition (L1)
- ComposerMode / ComposerFactory: composition strategy selection (L1)
- AgentMainLoop: Minimal event dispatcher — no pattern logic (L1)
- PluginRegistry: Plugin chain and hook dispatch (L2)
- HookPlane: Hook bus with phase ordering (L2)
- Hooks: Standard hook point definitions (L2)
- StateMachine: State management primitives (L2 support)
"""

from .base_agent import BaseAgent
from .hook_plane import HookDecision, HookPlane, PolicyViolationError
from .hooks import STANDARD_HOOKS, HookPoint
from .main_loop import AgentMainLoop, Event
from .mealy_composition import (
    ComposerFactory,
    ComposerMode,
    GuardedProductComposer,
    MealyComposer,
    ParallelMealyComposer,
    ProductMealyComposer,
    ProductState,
)
from .mealy_machine import (
    AgentState,
    Input,
    MealyMachine,
    Output,
    Transition,
    TransitionContext,
    create_standard_agent_machine,
)
from .plugin_registry import PluginEntry, PluginRegistry
from .state_machine import StateEnum, StateTransitionEvent
from .state_machine import Transition as StateTransition

__all__ = [
    # L2 — Hook Bus / Phase Scheduler
    "HookDecision",
    "PolicyViolationError",
    # L1 — Mealy Machine Core
    "BaseAgent",
    "MealyMachine",
    "AgentState",
    "Input",
    "Output",
    "Transition",
    "TransitionContext",
    "create_standard_agent_machine",
    "MealyComposer",
    "ParallelMealyComposer",
    "ProductMealyComposer",
    "GuardedProductComposer",
    "ProductState",
    "ComposerMode",
    "ComposerFactory",
    "AgentMainLoop",
    "Event",
    # L2 — Hook Bus + Phase Scheduler
    "PluginRegistry",
    "PluginEntry",
    "HookPlane",
    "HookPoint",
    "STANDARD_HOOKS",
    "StateEnum",
    "StateTransition",
    "StateTransitionEvent",
]
