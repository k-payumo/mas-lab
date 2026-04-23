"""
State Machine Core Components.

Provides fundamental state management primitives for agents.
These are NOT plugins - they are core functionality that plugins can use.

Classes:
- StateEnum: Base enum for defining agent states
- Transition: State transition with guards and actions
- StateTransitionEvent: Event emitted on state changes
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, Optional


class StateEnum(Enum):
    """Base class for state enums. Subclass to define your states."""

    pass


@dataclass
class Transition:
    """A state transition with optional guard and action."""

    from_state: StateEnum
    to_state: StateEnum
    guard: Optional[Callable[[Any], bool]] = None
    action: Optional[Callable[[Any], None]] = None

    def can_fire(self, context: Any) -> bool:
        """Check if transition can execute (guard evaluation)."""
        if self.guard is None:
            return True
        return self.guard(context)

    def execute(self, context: Any) -> None:
        """Execute transition action if present."""
        if self.action:
            self.action(context)


@dataclass
class StateTransitionEvent:
    """Event emitted when state changes."""

    agent_id: str
    from_state: StateEnum
    to_state: StateEnum
    timestamp: float
    metadata: Dict[str, Any] = field(default_factory=dict)
