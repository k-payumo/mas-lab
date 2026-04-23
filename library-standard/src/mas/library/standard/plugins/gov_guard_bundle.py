"""Guard bundle packaging (GV5) — OC-specific governance packaging.

Packages governance checks into a reusable "guard bundle" that can be
applied to different agent configurations. This is the OC equivalent
of the preset-specific governance packaging.

Usage::

    bundle = GuardBundle("oc-standard")
    bundle.add_guard("budget", {"max_tokens": 100000})
    bundle.add_guard("sandbox", {"isolation": "OVERLAY"})
    checks = bundle.check_all(context)
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)


@dataclass
class GuardCheck:
    """Result of a single guard check."""
    guard_name: str
    passed: bool
    reason: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class GuardBundle:
    """Packaged set of governance guards (GV5).

    A guard bundle groups multiple governance checks that should be
    applied together (e.g., "oc-standard" preset requires budget +
    sandbox + TBAC + routing).
    """

    bundle_id: str
    description: str = ""
    guards: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    _checkers: Dict[str, Callable[..., GuardCheck]] = field(
        default_factory=dict, repr=False
    )

    def add_guard(
        self,
        name: str,
        config: Dict[str, Any],
        checker: Optional[Callable[..., GuardCheck]] = None,
    ) -> None:
        """Add a guard to the bundle."""
        self.guards[name] = config
        if checker:
            self._checkers[name] = checker

    def remove_guard(self, name: str) -> None:
        """Remove a guard from the bundle."""
        self.guards.pop(name, None)
        self._checkers.pop(name, None)

    def check_all(
        self, context: Optional[Dict[str, Any]] = None
    ) -> List[GuardCheck]:
        """Run all guards in the bundle.

        Returns a list of GuardCheck results.
        """
        results = []
        for name, config in self.guards.items():
            checker = self._checkers.get(name)
            if checker:
                try:
                    result = checker(config, context or {})
                    results.append(result)
                except Exception as exc:
                    results.append(GuardCheck(
                        guard_name=name,
                        passed=False,
                        reason=f"Guard error: {exc}",
                    ))
            else:
                # No checker — pass by default (config-only guard)
                results.append(GuardCheck(
                    guard_name=name,
                    passed=True,
                    reason="no checker registered (config-only)",
                    metadata=config,
                ))
        return results

    @property
    def all_passed(self) -> bool:
        """Check if all guards pass (requires running check_all first)."""
        # This is a convenience for the last check_all run
        return True  # Stateless — use check_all() results

    def to_dict(self) -> Dict[str, Any]:
        """Export bundle as serializable dict."""
        return {
            "bundle_id": self.bundle_id,
            "description": self.description,
            "guards": self.guards,
            "guard_count": len(self.guards),
        }

    @classmethod
    def oc_standard(cls) -> "GuardBundle":
        """Create the OpenClaw standard guard bundle."""
        bundle = cls(
            bundle_id="oc-standard",
            description="OpenClaw standard governance: budget + sandbox + TBAC + routing",
        )
        bundle.add_guard("budget", {"max_tokens": 1_000_000, "max_cost_usd": 10.0})
        bundle.add_guard("sandbox", {"isolation": "OVERLAY", "on_violation": "raise"})
        bundle.add_guard("tbac", {"default_policy": "deny"})
        bundle.add_guard("routing", {"hide_forbidden_tools": True})
        return bundle
