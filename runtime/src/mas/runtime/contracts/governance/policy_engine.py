"""Governance Policy Engine — unified declarative policy evaluation plugin.

This plugin generalises all governance concerns (guardrails, HITL, budget
triggers, circuit-breakers) into a single orthogonal model:

    trigger  ×  evaluation  ×  action

Configuration lives in the agent/overlay YAML under ``governance.policies``:

    governance:
      policies:
        - name: high-cost-approval
          trigger:
            on: tool_output
            tool: fare_estimation
            condition: "result.total_cost_usd > 500"
            evaluation: deterministic
          action: hitl
          params:
            auto_approve: true
            timeout_s: 10

Trigger points (``on:``)
────────────────────────
  tool_input        → fires in on_pre_tool_call
  tool_output       → fires in on_post_tool_call
  llm_output        → fires in on_post_llm_call
  delegation_output → fires in on_post_agent_communication
  budget_threshold  → fires in on_post_llm_call (checks cumulative usage)
  event             → fires on any governance_event (meta-policy)

Evaluation modes
────────────────
  deterministic     — JSONPath condition on typed schema; zero cost, guaranteed
  llm_judge         — secondary LLM call with system prompt; 1 call, probabilistic

Actions
───────
  hitl              — pause execution, emit HITLRequest event
  block             — raise PolicyViolation (DENY gate)
  terminate         — raise TerminationRequest (abort agent run)
  log               — emit governance_event without blocking
  modify            — rewrite payload (TRANSFORMATION phase, not SECURITY)

Reference: §16.1 (Layer 3), §28 (governance orthogonality) in
formal_governance_and_ops.md.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any, ClassVar, Dict, List, Optional

from mas.runtime.contracts.base import BasePlugin, GovernanceContract, PolicyViolation

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Policy model
# ---------------------------------------------------------------------------

@dataclass
class PolicyTrigger:
    """Declarative trigger specification for a governance policy."""

    on: str  # tool_input | tool_output | llm_output | delegation_output | budget_threshold | event
    tool: str = "*"  # Tool name filter (* = all)
    condition: str = ""  # JSONPath-style condition expression
    evaluation: str = "deterministic"  # deterministic | llm_judge

    VALID_TRIGGER_POINTS = frozenset({
        "tool_input", "tool_output", "llm_output",
        "delegation_output", "budget_threshold", "event",
    })

    def __post_init__(self) -> None:
        if self.on not in self.VALID_TRIGGER_POINTS:
            raise ValueError(
                f"Invalid trigger point: {self.on!r}. "
                f"Valid: {sorted(self.VALID_TRIGGER_POINTS)}"
            )


@dataclass
class PolicyDefinition:
    """A single declarative governance policy."""

    name: str
    trigger: PolicyTrigger
    action: str  # hitl | block | terminate | log | modify
    params: Dict[str, Any] = field(default_factory=dict)
    enabled: bool = True

    VALID_ACTIONS = frozenset({"hitl", "block", "terminate", "log", "modify"})

    def __post_init__(self) -> None:
        if self.action not in self.VALID_ACTIONS:
            raise ValueError(
                f"Invalid action: {self.action!r}. "
                f"Valid: {sorted(self.VALID_ACTIONS)}"
            )


# ---------------------------------------------------------------------------
# Events emitted by the policy engine
# ---------------------------------------------------------------------------

@dataclass
class HITLRequest:
    """Emitted when a policy triggers human-in-the-loop review."""

    policy_name: str
    trigger_data: Dict[str, Any]
    auto_approve: bool = False
    timeout_s: float = 30.0


@dataclass
class GovernancePolicyEvent:
    """Structured event emitted for every policy evaluation."""

    policy_name: str
    trigger_point: str
    evaluation_mode: str
    outcome: str  # "fired" | "passed" | "error"
    action_taken: str = ""
    details: Dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Condition evaluator
# ---------------------------------------------------------------------------

class ConditionEvaluator:
    """Evaluates policy conditions against typed data.

    Supports a safe subset of Python expressions operating on dotted paths
    into the data dict. No exec/eval — uses regex-based parsing and explicit
    attribute traversal.

    Supported operators: >, <, >=, <=, ==, !=, in, not in, contains
    Supported literals: numbers, quoted strings, True, False, None
    """

    # Pattern: "path.to.field operator value"
    _COMPARISON_RE = re.compile(
        r"^([\w.]+)\s*(>|<|>=|<=|==|!=|in|not\s+in|contains)\s*(.+)$"
    )

    @classmethod
    def evaluate(cls, condition: str, data: Dict[str, Any]) -> bool:
        """Evaluate a condition string against data. Returns True if condition is met."""
        if not condition or not condition.strip():
            return True  # empty condition always fires

        match = cls._COMPARISON_RE.match(condition.strip())
        if not match:
            logger.warning("Could not parse condition: %r", condition)
            return False

        path, operator, raw_value = match.group(1), match.group(2), match.group(3).strip()

        # Resolve the left-hand side from data
        lhs = cls._resolve_path(path, data)
        if lhs is _MISSING:
            return False

        # Parse the right-hand side literal
        rhs = cls._parse_literal(raw_value)

        # Evaluate
        return cls._compare(lhs, operator, rhs)

    @classmethod
    def _resolve_path(cls, path: str, data: Dict[str, Any]) -> Any:
        """Walk dotted path into nested dict/object."""
        current = data
        for segment in path.split("."):
            if isinstance(current, dict):
                if segment in current:
                    current = current[segment]
                else:
                    return _MISSING
            elif hasattr(current, segment):
                current = getattr(current, segment)
            else:
                return _MISSING
        return current

    @classmethod
    def _parse_literal(cls, raw: str) -> Any:
        """Parse a literal value from condition RHS."""
        # Quoted string
        if (raw.startswith('"') and raw.endswith('"')) or \
           (raw.startswith("'") and raw.endswith("'")):
            return raw[1:-1]
        # Boolean
        if raw == "True":
            return True
        if raw == "False":
            return False
        if raw == "None":
            return None
        # Numeric
        try:
            if "." in raw:
                return float(raw)
            return int(raw)
        except ValueError:
            # Treat as unquoted string (e.g. enum value)
            return raw

    @classmethod
    def _compare(cls, lhs: Any, operator: str, rhs: Any) -> bool:
        """Apply comparison operator."""
        try:
            if operator == ">":
                return lhs > rhs
            elif operator == "<":
                return lhs < rhs
            elif operator == ">=":
                return lhs >= rhs
            elif operator == "<=":
                return lhs <= rhs
            elif operator == "==":
                return lhs == rhs
            elif operator == "!=":
                return lhs != rhs
            elif operator == "in":
                return lhs in rhs
            elif operator.replace(" ", "") == "notin":
                return lhs not in rhs
            elif operator == "contains":
                return rhs in lhs
        except (TypeError, ValueError):
            return False
        return False


class _MissingSentinel:
    """Sentinel for missing path resolution."""
    pass


_MISSING = _MissingSentinel()


# ---------------------------------------------------------------------------
# GovernancePolicyEngine plugin
# ---------------------------------------------------------------------------

class GovernancePolicyEngine(GovernanceContract, BasePlugin):
    """Unified declarative governance policy engine.

    Implements the trigger × evaluation × action model. Registers at
    PHASE_SECURITY priority (10) for blocking actions (block, terminate, hitl)
    and at PHASE_OBSERVABILITY (90) for non-blocking actions (log).

    Lifecycle:
      1. Loaded from ``governance.policies`` in agent/overlay YAML
      2. Registered into PluginRegistry at priority 10 (SECURITY phase)
      3. Hooks fire at runtime boundaries → evaluate matching policies
      4. Matching policies dispatch their configured action

    Thread safety: stateless evaluation — all state is in the policy config
    and the hook data payload. Safe for concurrent use.
    """

    contract_id: ClassVar[Optional[str]] = "governance_policy"
    plugin_id: ClassVar[str] = "governance_policy_engine@v1"
    implements: ClassVar[List[str]] = ["governance_policy"]
    requires: ClassVar[List[str]] = []
    governed_by: ClassVar[List[str]] = []

    # Default priority: PHASE_SECURITY
    priority: ClassVar[int] = 10

    def __init__(self, policies: Optional[List[Dict[str, Any]]] = None) -> None:
        """Initialize with raw policy dicts (from YAML config).

        Args:
            policies: List of policy definitions from ``governance.policies``
                      in the agent or overlay YAML. Each dict has keys:
                      name, trigger, action, params, enabled.
        """
        self._policies: List[PolicyDefinition] = []
        self._llm_judge_fn: Optional[Any] = None  # injected by runtime if needed
        if policies:
            self._load_policies(policies)

    def _load_policies(self, raw_policies: List[Dict[str, Any]]) -> None:
        """Parse raw YAML policy dicts into PolicyDefinition objects."""
        for raw in raw_policies:
            try:
                trigger_raw = raw.get("trigger", {})
                trigger = PolicyTrigger(
                    on=trigger_raw.get("on", ""),
                    tool=trigger_raw.get("tool", "*"),
                    condition=trigger_raw.get("condition", ""),
                    evaluation=trigger_raw.get("evaluation", "deterministic"),
                )
                policy = PolicyDefinition(
                    name=raw.get("name", "unnamed"),
                    trigger=trigger,
                    action=raw.get("action", "log"),
                    params=raw.get("params", {}),
                    enabled=raw.get("enabled", True),
                )
                self._policies.append(policy)
                logger.info(
                    "Loaded governance policy: %s (trigger=%s, action=%s)",
                    policy.name, trigger.on, policy.action,
                )
            except (ValueError, KeyError) as e:
                logger.error("Failed to load policy %r: %s", raw.get("name"), e)

    @property
    def policies(self) -> List[PolicyDefinition]:
        """Return loaded policies (read-only access)."""
        return list(self._policies)

    def set_llm_judge(self, judge_fn: Any) -> None:
        """Inject an LLM judge function for llm_judge evaluation mode.

        The function signature must be:
            judge_fn(policy_name: str, condition: str, data: dict) -> bool
        """
        self._llm_judge_fn = judge_fn

    # -------------------------------------------------------------------
    # GovernanceContract interface
    # -------------------------------------------------------------------

    def check(self, **context: Any) -> None:
        """Generic governance check — dispatches to trigger-specific methods.

        This is the GovernanceContract interface method. In practice, the
        policy engine hooks into specific runtime boundaries (pre_tool_call,
        post_tool_call, etc.) rather than being called via check() directly.
        """
        pass  # Policy evaluation happens in hook methods

    # -------------------------------------------------------------------
    # Hook methods — registered by PluginRegistry
    # -------------------------------------------------------------------

    def on_pre_tool_call(self, data: Any, **context: Any) -> Any:
        """Evaluate tool_input policies before tool execution.

        Args:
            data: Dict with keys: tool_name, arguments, ...
            context: Runtime context (agent_id, run_id, step, ...)

        Returns:
            Modified data (for modify action) or original data.
            Raises PolicyViolation for block action.
        """
        tool_name = self._extract_tool_name(data)
        matching = self._get_matching_policies("tool_input", tool_name)

        for policy in matching:
            # Build evaluation context from tool input
            eval_data = self._build_eval_data(data, "tool_input")
            fired = self._evaluate_condition(policy, eval_data)

            if fired:
                result = self._dispatch_action(policy, eval_data, data, context)
                if result is not None:
                    data = result

        return data

    def on_post_tool_call(self, data: Any, **context: Any) -> Any:
        """Evaluate tool_output policies after tool execution.

        Args:
            data: Dict with keys: tool_name, result, ...
            context: Runtime context.

        Returns:
            Modified data or original. Raises PolicyViolation for block.
        """
        tool_name = self._extract_tool_name(data)
        matching = self._get_matching_policies("tool_output", tool_name)

        for policy in matching:
            eval_data = self._build_eval_data(data, "tool_output")
            fired = self._evaluate_condition(policy, eval_data)

            if fired:
                result = self._dispatch_action(policy, eval_data, data, context)
                if result is not None:
                    data = result

        return data

    def on_post_llm_call(self, data: Any, **context: Any) -> Any:
        """Evaluate llm_output and budget_threshold policies.

        Args:
            data: Dict with keys: content, usage, model, ...
            context: Runtime context.
        """
        # llm_output policies
        matching = self._get_matching_policies("llm_output", "*")
        for policy in matching:
            eval_data = self._build_eval_data(data, "llm_output")
            fired = self._evaluate_condition(policy, eval_data)
            if fired:
                result = self._dispatch_action(policy, eval_data, data, context)
                if result is not None:
                    data = result

        # budget_threshold policies
        matching = self._get_matching_policies("budget_threshold", "*")
        for policy in matching:
            eval_data = self._build_eval_data(data, "budget_threshold")
            # Inject cumulative usage if available
            if "cumulative_usage" in context:
                eval_data["cumulative"] = context["cumulative_usage"]
            fired = self._evaluate_condition(policy, eval_data)
            if fired:
                result = self._dispatch_action(policy, eval_data, data, context)
                if result is not None:
                    data = result

        return data

    def on_post_agent_communication(self, data: Any, **context: Any) -> Any:
        """Evaluate delegation_output policies after inter-agent communication.

        Args:
            data: AgentCommunicationEvent dict (source_agent_id, target_agent_id,
                  result, status, ...).
            context: Runtime context.
        """
        matching = self._get_matching_policies("delegation_output", "*")
        for policy in matching:
            eval_data = self._build_eval_data(data, "delegation_output")
            fired = self._evaluate_condition(policy, eval_data)
            if fired:
                result = self._dispatch_action(policy, eval_data, data, context)
                if result is not None:
                    data = result

        return data

    def on_governance_event(self, data: Any, **context: Any) -> None:
        """Evaluate event (meta-policy) triggers on governance events.

        Non-blocking — used for policy chaining (a policy can trigger
        another policy via governance events).
        """
        matching = self._get_matching_policies("event", "*")
        for policy in matching:
            eval_data = self._build_eval_data(data, "event")
            fired = self._evaluate_condition(policy, eval_data)
            if fired:
                # Event policies can only log — they cannot block/terminate
                # in a non-blocking hook.
                self._emit_policy_event(policy, "fired", eval_data)

    # -------------------------------------------------------------------
    # Internal: policy matching
    # -------------------------------------------------------------------

    def _get_matching_policies(
        self, trigger_point: str, tool_name: str
    ) -> List[PolicyDefinition]:
        """Return policies matching the trigger point and tool filter."""
        result = []
        for policy in self._policies:
            if not policy.enabled:
                continue
            if policy.trigger.on != trigger_point:
                continue
            # Tool filter: "*" matches everything, exact match otherwise
            if policy.trigger.tool != "*" and policy.trigger.tool != tool_name:
                continue
            result.append(policy)
        return result

    def _extract_tool_name(self, data: Any) -> str:
        """Extract tool name from hook data payload."""
        if isinstance(data, dict):
            return data.get("tool_name", data.get("name", "*"))
        return "*"

    # -------------------------------------------------------------------
    # Internal: condition evaluation
    # -------------------------------------------------------------------

    def _evaluate_condition(self, policy: PolicyDefinition, data: Dict[str, Any]) -> bool:
        """Evaluate a policy's condition against data.

        Returns True if the condition is met (policy should fire).
        """
        if policy.trigger.evaluation == "deterministic":
            return ConditionEvaluator.evaluate(policy.trigger.condition, data)
        elif policy.trigger.evaluation == "llm_judge":
            return self._evaluate_llm_judge(policy, data)
        else:
            logger.warning(
                "Unknown evaluation mode %r for policy %s",
                policy.trigger.evaluation, policy.name,
            )
            return False

    def _evaluate_llm_judge(self, policy: PolicyDefinition, data: Dict[str, Any]) -> bool:
        """Evaluate condition using an LLM judge (secondary call).

        Requires an injected judge function. Returns False if no judge
        is configured (fail-safe: don't fire without evaluation).
        """
        if self._llm_judge_fn is None:
            logger.warning(
                "Policy %s requires llm_judge but no judge function is configured",
                policy.name,
            )
            return False

        try:
            return bool(self._llm_judge_fn(
                policy.name, policy.trigger.condition, data
            ))
        except Exception as e:
            logger.error(
                "LLM judge evaluation failed for policy %s: %s",
                policy.name, e,
            )
            return False  # fail-safe: don't fire on judge error

    # -------------------------------------------------------------------
    # Internal: build evaluation data
    # -------------------------------------------------------------------

    def _build_eval_data(self, data: Any, trigger_point: str) -> Dict[str, Any]:
        """Normalize hook data into a flat dict for condition evaluation."""
        if isinstance(data, dict):
            eval_data = dict(data)
        else:
            eval_data = {"_raw": data}

        eval_data["_trigger_point"] = trigger_point

        # For tool_output, nest result under "result" key if not already
        if trigger_point == "tool_output" and "result" not in eval_data:
            # The tool result is typically the full data dict itself
            eval_data["result"] = eval_data

        return eval_data

    # -------------------------------------------------------------------
    # Internal: action dispatch
    # -------------------------------------------------------------------

    def _dispatch_action(
        self,
        policy: PolicyDefinition,
        eval_data: Dict[str, Any],
        hook_data: Any,
        context: Dict[str, Any],
    ) -> Any:
        """Dispatch the configured action for a fired policy.

        Returns:
            Modified hook_data for 'modify' action, None otherwise.
            Raises PolicyViolation for 'block'.
            Raises TerminationRequest for 'terminate'.
        """
        action = policy.action

        if action == "block":
            self._emit_policy_event(policy, "fired", eval_data, action_taken="block")
            raise PolicyViolation(
                contract_id="governance_policy",
                reason=f"Policy '{policy.name}' blocked: {policy.trigger.condition}",
                details={
                    "policy_name": policy.name,
                    "trigger_point": policy.trigger.on,
                    "condition": policy.trigger.condition,
                    "eval_data_keys": list(eval_data.keys()),
                },
            )

        elif action == "terminate":
            self._emit_policy_event(policy, "fired", eval_data, action_taken="terminate")
            raise PolicyViolation(
                contract_id="governance_policy",
                reason=f"Policy '{policy.name}' terminated agent: {policy.trigger.condition}",
                details={
                    "policy_name": policy.name,
                    "trigger_point": policy.trigger.on,
                    "terminal": True,
                },
            )

        elif action == "hitl":
            self._emit_policy_event(policy, "fired", eval_data, action_taken="hitl")
            self._emit_hitl_request(policy, eval_data, context)
            # HITL does not block synchronously in the hook — it emits an event.
            # The runtime's HITL handler (if configured) intercepts and pauses.
            return None

        elif action == "log":
            self._emit_policy_event(policy, "fired", eval_data, action_taken="log")
            return None

        elif action == "modify":
            self._emit_policy_event(policy, "fired", eval_data, action_taken="modify")
            return self._apply_modification(policy, hook_data)

        else:
            logger.warning("Unknown action %r for policy %s", action, policy.name)
            return None

    def _apply_modification(
        self, policy: PolicyDefinition, hook_data: Any
    ) -> Any:
        """Apply payload modification per policy params.

        Params may contain:
          - set: {path: value} — set fields in the data
          - remove: [path, ...] — remove fields from the data
          - append: {path: value} — append to list fields
        """
        if not isinstance(hook_data, dict):
            return hook_data

        modified = dict(hook_data)
        params = policy.params

        # set: overwrite fields
        for path, value in params.get("set", {}).items():
            self._set_path(modified, path, value)

        # remove: delete fields
        for path in params.get("remove", []):
            self._remove_path(modified, path)

        # append: append to list fields
        for path, value in params.get("append", {}).items():
            current = ConditionEvaluator._resolve_path(path, modified)
            if isinstance(current, list):
                current.append(value)

        return modified

    @staticmethod
    def _set_path(data: Dict[str, Any], path: str, value: Any) -> None:
        """Set a dotted path in nested dict."""
        segments = path.split(".")
        current = data
        for seg in segments[:-1]:
            if seg not in current or not isinstance(current[seg], dict):
                current[seg] = {}
            current = current[seg]
        current[segments[-1]] = value

    @staticmethod
    def _remove_path(data: Dict[str, Any], path: str) -> None:
        """Remove a dotted path from nested dict."""
        segments = path.split(".")
        current = data
        for seg in segments[:-1]:
            if isinstance(current, dict) and seg in current:
                current = current[seg]
            else:
                return
        if isinstance(current, dict):
            current.pop(segments[-1], None)

    # -------------------------------------------------------------------
    # Internal: event emission
    # -------------------------------------------------------------------

    def _emit_policy_event(
        self,
        policy: PolicyDefinition,
        outcome: str,
        eval_data: Dict[str, Any],
        action_taken: str = "",
    ) -> None:
        """Emit a structured governance policy event for observability."""
        event = GovernancePolicyEvent(
            policy_name=policy.name,
            trigger_point=policy.trigger.on,
            evaluation_mode=policy.trigger.evaluation,
            outcome=outcome,
            action_taken=action_taken,
            details={
                "condition": policy.trigger.condition,
                "tool_filter": policy.trigger.tool,
            },
        )
        event_dict = {
            "kind": "governance_policy",
            "policy_name": event.policy_name,
            "trigger_point": event.trigger_point,
            "evaluation_mode": event.evaluation_mode,
            "outcome": event.outcome,
            "action_taken": event.action_taken,
            "details": event.details,
        }
        # Emit via agent recorder (native events.jsonl)
        if hasattr(self, "agent") and hasattr(self.agent, "recorder"):
            recorder = getattr(self.agent, "recorder", None)
            if recorder is not None:
                recorder.emit(event_dict)

        # Dispatch to observability plugins via governance_event hook
        # so OTel/ObserveSDK plugins generate spans in real-time.
        self._dispatch_to_obs_plugins(event_dict)

        logger.debug(
            "Policy %s: outcome=%s action=%s",
            policy.name, outcome, action_taken,
        )

    def _emit_hitl_request(
        self,
        policy: PolicyDefinition,
        eval_data: Dict[str, Any],
        context: Dict[str, Any],
    ) -> None:
        """Emit a HITL request event for the runtime to intercept."""
        request = HITLRequest(
            policy_name=policy.name,
            trigger_data=eval_data,
            auto_approve=policy.params.get("auto_approve", False),
            timeout_s=policy.params.get("timeout_s", 30.0),
        )
        event_dict = {
            "kind": "hitl_request",
            "policy_name": request.policy_name,
            "auto_approve": request.auto_approve,
            "timeout_s": request.timeout_s,
            "trigger_data_keys": list(request.trigger_data.keys()),
        }
        # Emit via recorder (native events.jsonl)
        if hasattr(self, "agent") and hasattr(self.agent, "recorder"):
            recorder = getattr(self.agent, "recorder", None)
            if recorder is not None:
                recorder.emit(event_dict)

        # Dispatch to observability plugins (OTel spans in real-time)
        self._dispatch_to_obs_plugins(event_dict)

    def _dispatch_to_obs_plugins(self, event_dict: Dict[str, Any]) -> None:
        """Dispatch governance event to all observability plugins via hook bus.

        Fires the governance_event hook so OTel/ObserveSDK plugins can
        generate spans in real-time (not only during offline replay).
        Also calls emit_governance_event on plugins that support it.
        """
        if not hasattr(self, "agent"):
            return
        registry = getattr(self.agent, "plugins", None)
        if registry is None:
            return
        # Fire the governance_event hook (dispatches to on_governance_event)
        hook_cache = getattr(registry, "_hook_cache", {})
        gov_hooks = hook_cache.get("governance_event", [])
        for hook in gov_hooks:
            try:
                hook(event_dict)
            except Exception:
                pass  # non-blocking — never crash the agent
        # Also call emit_governance_event on plugins that have it
        action = event_dict.get("action_taken", "")
        if action:
            for entry in getattr(registry, "_plugins", []):
                emit_fn = getattr(entry.instance, "emit_governance_event", None)
                if callable(emit_fn):
                    try:
                        emit_fn(
                            action,
                            policy_id=event_dict.get("policy_name", ""),
                            reason=event_dict.get("details", {}).get("condition", "")
                            if isinstance(event_dict.get("details"), dict) else "",
                        )
                    except Exception:
                        pass

    # -------------------------------------------------------------------
    # Class factory: from YAML config
    # -------------------------------------------------------------------

    @classmethod
    def from_config(cls, config: Dict[str, Any]) -> "GovernancePolicyEngine":
        """Create engine from a governance config dict.

        Expected format:
            {
                "policies": [
                    {"name": "...", "trigger": {...}, "action": "...", "params": {...}},
                    ...
                ]
            }
        """
        policies = config.get("policies", [])
        return cls(policies=policies)
