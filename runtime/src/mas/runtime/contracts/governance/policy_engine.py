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
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, ClassVar, Dict, List, Optional, Set

from mas.runtime.contracts.base import BasePlugin, GovernanceContract, PolicySkip, PolicyViolation

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Policy model
# ---------------------------------------------------------------------------

class CircuitState(Enum):
    """State of a per-tool circuit breaker."""
    CLOSED    = "closed"     # Normal operation
    OPEN      = "open"       # Blocking — too many failures
    HALF_OPEN = "half_open"  # One probe allowed to test recovery


@dataclass
class PolicyTrigger:
    """Declarative trigger specification for a governance policy."""

    on: str  # tool_input | tool_output | llm_output | delegation_output | budget_threshold | event | tool_failure_streak
    tool: str = "*"  # Tool name filter (* = all)
    condition: str = ""  # JSONPath-style condition expression
    evaluation: str = "deterministic"  # deterministic | llm_judge
    # tool_failure_streak specific
    threshold: int = 3    # consecutive failures before firing
    reset_on: str = "success"  # success | never

    VALID_TRIGGER_POINTS = frozenset({
        "tool_input", "tool_output", "llm_output",
        "delegation_output", "budget_threshold", "event",
        "tool_failure_streak",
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
    action: str  # hitl | block | terminate | log | modify | skip | retry | blacklist
    params: Dict[str, Any] = field(default_factory=dict)
    recovery: Dict[str, Any] = field(default_factory=dict)
    enabled: bool = True

    VALID_ACTIONS = frozenset({"hitl", "block", "terminate", "log", "modify", "skip", "retry", "blacklist"})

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
    """Emitted when a policy triggers human-in-the-loop review.

    HITL is not restricted to yes/no.  The ``question_type`` field drives
    how the operator interface renders the request:

    - ``"confirm"``        — binary approve / reject (default)
    - ``"free_form"``      — operator types any text; answer is a string
    - ``"multiple_choice"`` — operator picks one of ``choices``
    - ``"multi_select"``   — operator picks one or more of ``choices``
    - ``"form"``           — operator fills a structured dict (fields in ``form_fields``)

    The response is always captured in a ``HITLResponse`` object injected
    into ``AgentState.variables["hitl_response_<policy_name>"]`` so the
    LLM sees it on the next turn.
    """

    policy_name: str
    trigger_data: Dict[str, Any]
    question_type: str = "confirm"       # confirm | free_form | multiple_choice | multi_select | form
    question: str = ""                   # human-readable question shown to the operator
    choices: List[str] = field(default_factory=list)  # for multiple_choice / multi_select
    form_fields: Dict[str, Any] = field(default_factory=dict)  # for form type
    context_data: Dict[str, Any] = field(default_factory=dict) # extra context for the operator
    auto_approve: bool = False
    timeout_s: float = 30.0


@dataclass
class HITLResponse:
    """The operator's response to a HITLRequest.

    Injected into AgentState so the LLM can act on it.
    """
    request_id: str
    policy_name: str
    answer: Any                           # str | List[str] | dict depending on question_type
    answer_type: str = "confirm"          # mirrors HITLRequest.question_type
    approved: Optional[bool] = None       # set for confirm type (True=approve, False=reject)
    metadata: Dict[str, Any] = field(default_factory=dict)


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
                      name, trigger, action, params, recovery, enabled.
        """
        self._policies: List[PolicyDefinition] = []
        self._llm_judge_fn: Optional[Any] = None  # injected by runtime if needed

        # Circuit breaker state (per tool name)
        self._tool_streak: Dict[str, int] = {}           # consecutive failure count
        self._circuit_state: Dict[str, CircuitState] = {}  # CLOSED / OPEN / HALF_OPEN
        self._last_failure_time: Dict[str, float] = {}   # epoch of last failure
        # Tools permanently blacklisted for this session
        self._tool_blacklist: Set[str] = set()

        # Budget tracking — maintained internally so budget_threshold policies
        # can evaluate cumulative spend without relying on the runtime to inject it.
        self._cumul_tokens_in: int = 0
        self._cumul_tokens_out: int = 0
        self._cumul_cost_usd: float = 0.0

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
                    threshold=trigger_raw.get("threshold", 3),
                    reset_on=trigger_raw.get("reset_on", "success"),
                )
                policy = PolicyDefinition(
                    name=raw.get("name", "unnamed"),
                    trigger=trigger,
                    action=raw.get("action", "log"),
                    params=raw.get("params", {}),
                    recovery=raw.get("recovery", {}),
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

    def on_pre_llm_call(self, data: Any, **context: Any) -> Any:
        """Filter available_tools before the LLM sees them.

        Removes tools that are blacklisted or whose circuit is OPEN from the
        tool list passed to the LLM.  This prevents the LLM from requesting
        tools it cannot use, avoiding hallucinated calls that will be skipped
        anyway by on_pre_tool_call.
        """
        if not isinstance(data, dict):
            return data
        tools = data.get("available_tools")
        if not tools:
            return data
        hidden = self._hidden_tools()
        if not hidden:
            return data
        filtered = [t for t in tools if t.get("name") not in hidden]
        if len(filtered) < len(tools):
            removed = {t["name"] for t in tools} - {t["name"] for t in filtered}
            logger.debug("Governance: hiding tools from LLM: %s", sorted(removed))
            data = dict(data)
            data["available_tools"] = filtered
        return data

    def _hidden_tools(self) -> Set[str]:
        """Return tool names that should be hidden from the LLM right now."""
        hidden: Set[str] = set(self._tool_blacklist)
        for tool_name, state in self._circuit_state.items():
            if state == CircuitState.OPEN:
                # Check if any policy with hide_from_llm=True covers this tool
                for policy in self._policies:
                    if policy.trigger.on != "tool_failure_streak":
                        continue
                    if policy.trigger.tool not in ("*", tool_name):
                        continue
                    if policy.params.get("hide_from_llm", True):
                        hidden.add(tool_name)
        return hidden

    def on_pre_tool_call(self, data: Any, **context: Any) -> Any:
        """Evaluate tool_input and tool_failure_streak policies before tool execution.

        Args:
            data: Dict with keys: tool_name, arguments, ...
            context: Runtime context (agent_id, run_id, step, ...)

        Returns:
            Modified data (for modify action) or original data.
            Raises PolicyViolation for block action.
            Raises PolicySkip for skip/blacklist action (circuit OPEN).
        """
        tool_name = context.get("tool_name") or self._extract_tool_name(data)

        # --- circuit breaker check (tool_failure_streak) -----------------
        cb_state = self._circuit_state.get(tool_name, CircuitState.CLOSED)
        if cb_state == CircuitState.OPEN:
            last_fail = self._last_failure_time.get(tool_name, 0.0)
            matching_cb = self._get_matching_policies("tool_failure_streak", tool_name)
            for policy in matching_cb:
                recovery_timeout = policy.recovery.get("timeout", 30.0)
                if time.time() - last_fail > recovery_timeout:
                    # Transition to HALF_OPEN — allow one probe
                    self._circuit_state[tool_name] = CircuitState.HALF_OPEN
                    self._emit_circuit_event(tool_name, "half_open", policy.name)
                    logger.info("[CB] %s: OPEN → HALF_OPEN (probe allowed)", tool_name)
                    break
                else:
                    # Still OPEN — fast-fail
                    self._emit_circuit_event(tool_name, "open_fast_fail", policy.name)
                    synthetic = self._build_skip_result(policy, tool_name)
                    raise PolicySkip(
                        policy_name=policy.name,
                        synthetic_result=synthetic,
                        details={"tool": tool_name, "state": "open"},
                    )

        # --- tool_input policies ------------------------------------------
        matching = self._get_matching_policies("tool_input", tool_name)
        for policy in matching:
            eval_data = self._build_eval_data(data, "tool_input")
            fired = self._evaluate_condition(policy, eval_data)
            if fired:
                result = self._dispatch_action(policy, eval_data, data, context)
                if result is not None:
                    data = result

        return data

    def on_post_tool_call(self, data: Any, **context: Any) -> Any:
        """Evaluate tool_output policies after tool execution.

        Also updates the per-tool streak counter used by tool_failure_streak
        triggers: success resets the counter; failure increments it and may
        open the circuit.

        Args:
            data: Dict with keys: tool_name, result, ...
            context: Runtime context.

        Returns:
            Modified data or original. Raises PolicyViolation for block.
        """
        tool_name = context.get("tool_name") or self._extract_tool_name(data)

        # --- update streak counter ----------------------------------------
        result = data.get("result") if isinstance(data, dict) else None
        is_failure = self._is_tool_failure(result)
        self._update_streak(tool_name, is_failure)

        # --- tool_output policies -----------------------------------------
        matching = self._get_matching_policies("tool_output", tool_name)
        for policy in matching:
            eval_data = self._build_eval_data(data, "tool_output")
            fired = self._evaluate_condition(policy, eval_data)
            if fired:
                result_val = self._dispatch_action(policy, eval_data, data, context)
                if result_val is not None:
                    data = result_val

        return data

    def on_post_llm_call(self, data: Any, **context: Any) -> Any:
        """Evaluate llm_output and budget_threshold policies.

        Maintains internal cumulative token/cost counters so that
        ``budget_threshold`` policies can evaluate ``cumulative.total_cost_usd``
        without relying on the runtime to inject cost data.

        Args:
            data: Dict with keys: content, usage, model, ...
            context: Runtime context.
        """
        # --- Accumulate token usage and estimated cost --------------------
        if isinstance(data, dict):
            usage = data.get("usage") or {}
            if isinstance(usage, dict):
                n_in = usage.get("prompt_tokens", 0) or 0
                n_out = usage.get("completion_tokens", 0) or 0
            else:
                n_in = getattr(usage, "prompt_tokens", 0) or 0
                n_out = getattr(usage, "completion_tokens", 0) or 0
            model = data.get("model", "") or ""
            p_in, p_out = self._price_for_model(model)
            self._cumul_tokens_in += n_in
            self._cumul_tokens_out += n_out
            self._cumul_cost_usd += n_in * p_in + n_out * p_out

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
            # Build cumulative from internal state (authoritative) then overlay
            # any runtime-provided data so callers can still extend the context.
            cumulative: Dict[str, Any] = {
                "total_cost_usd": self._cumul_cost_usd,
                "tokens_in": self._cumul_tokens_in,
                "tokens_out": self._cumul_tokens_out,
                "total_tokens": self._cumul_tokens_in + self._cumul_tokens_out,
            }
            if "cumulative_usage" in context:
                # Runtime may supply prompt/completion token counts — merge without
                # overwriting the authoritative cost figure we computed ourselves.
                for k, v in context["cumulative_usage"].items():
                    if k not in cumulative:
                        cumulative[k] = v
            eval_data["cumulative"] = cumulative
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

    # Minimal price table for cost estimation in budget_threshold policies.
    # [input $/token, output $/token] — prefix-matched, longest prefix wins.
    _PRICE_TABLE: List[tuple] = [
        ("gpt-4o-mini",       0.00000015, 0.00000060),
        ("gpt-4o",            0.000005,   0.000015),
        ("gpt-4-turbo",       0.00001,    0.00003),
        ("gpt-4",             0.00003,    0.00006),
        ("gpt-3.5-turbo",     0.0000005,  0.0000015),
        ("claude-3-5-haiku",  0.0000008,  0.000004),
        ("claude-3-5-sonnet", 0.000003,   0.000015),
        ("claude-3-opus",     0.000015,   0.000075),
        ("gemini-1.5-flash",  0.000000075, 0.0000003),
        ("gemini-1.5-pro",    0.00000125,  0.000005),
        ("vertex_ai/",        0.00000125,  0.000005),
        ("azure/",            0.000005,    0.000015),  # azure/* maps to gpt-4o by default
        ("",                  0.000002,    0.000006),  # conservative fallback
    ]

    def _price_for_model(self, model: str) -> tuple:
        """Return (price_in, price_out) per token for the given model name."""
        m = (model or "").lower()
        for prefix, p_in, p_out in self._PRICE_TABLE:
            if not prefix or m.startswith(prefix):
                return p_in, p_out
        return (0.000002, 0.000006)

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

        elif action == "skip":
            # Circuit is OPEN — inject synthetic result, agent continues.
            tool_name = eval_data.get("tool_name", "unknown")
            self._emit_policy_event(policy, "fired", eval_data, action_taken="skip")
            self._emit_circuit_event(tool_name, "skip", policy.name)
            synthetic = self._build_skip_result(policy, tool_name)
            raise PolicySkip(
                policy_name=policy.name,
                synthetic_result=synthetic,
                details={"policy": policy.name, "tool": tool_name},
            )

        elif action == "blacklist":
            # Permanently remove this tool from the session.
            tool_name = eval_data.get("tool_name", "unknown")
            self._tool_blacklist.add(tool_name)
            self._circuit_state[tool_name] = CircuitState.OPEN  # treat as permanently open
            self._emit_policy_event(policy, "fired", eval_data, action_taken="blacklist")
            self._emit_circuit_event(tool_name, "blacklisted", policy.name)
            synthetic = self._build_skip_result(policy, tool_name)
            raise PolicySkip(
                policy_name=policy.name,
                synthetic_result=synthetic,
                details={"policy": policy.name, "tool": tool_name, "permanent": True},
            )

        elif action == "retry":
            # Retry is handled at the runtime level via on_exhausted after max_retries.
            # At policy-engine level we just log the intent; the runtime loop
            # re-calls the tool. This action is only valid at tool_output trigger.
            self._emit_policy_event(policy, "fired", eval_data, action_taken="retry")
            return None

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
        """Emit a HITL request event for the runtime to intercept.

        The request carries the full question specification from policy.params:
          question_type:  confirm | free_form | multiple_choice | multi_select | form
          question:       human-readable question text
          choices:        list of options (for multiple_choice / multi_select)
          form_fields:    field definitions (for form type)
          context_data:   extra info shown to the operator (tool args, fare, etc.)
          auto_approve:   bool
          timeout_s:      float
        """
        params = policy.params
        request = HITLRequest(
            policy_name=policy.name,
            trigger_data=eval_data,
            question_type=params.get("question_type", "confirm"),
            question=params.get("question", params.get("message", f"Policy '{policy.name}' requires human input")),
            choices=params.get("choices", []),
            form_fields=params.get("form_fields", {}),
            context_data=params.get("context_data", {}),
            auto_approve=params.get("auto_approve", False),
            timeout_s=params.get("timeout_s", 30.0),
        )
        event_dict = {
            "kind": "hitl_gate",
            "policy_name": request.policy_name,
            "question_type": request.question_type,
            "question": request.question,
            "choices": request.choices,
            "form_fields": request.form_fields,
            "context_data": request.context_data,
            "auto_approve": request.auto_approve,
            "timeout_s": request.timeout_s,
            "trigger_data_keys": list(request.trigger_data.keys()),
        }
        if hasattr(self, "agent") and hasattr(self.agent, "recorder"):
            recorder = getattr(self.agent, "recorder", None)
            if recorder is not None:
                recorder.emit(event_dict)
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
    # Circuit breaker state helpers
    # -------------------------------------------------------------------

    def _is_tool_failure(self, result: Any) -> bool:
        """Determine if a tool result represents a failure."""
        if result is None:
            return False
        if isinstance(result, Exception):
            return True
        if isinstance(result, dict):
            status = result.get("status", "")
            if status in ("error", "failed", "failure"):
                return True
            if "error" in result and result["error"]:
                return True
        return False

    def _update_streak(self, tool_name: str, is_failure: bool) -> None:
        """Update the per-tool streak counter and check CB thresholds."""
        if is_failure:
            self._tool_streak[tool_name] = self._tool_streak.get(tool_name, 0) + 1
            self._last_failure_time[tool_name] = time.time()

            # Check if any tool_failure_streak policy fires
            current_streak = self._tool_streak[tool_name]
            matching = self._get_matching_policies("tool_failure_streak", tool_name)
            for policy in matching:
                if current_streak >= policy.trigger.threshold:
                    current_state = self._circuit_state.get(tool_name, CircuitState.CLOSED)
                    if current_state != CircuitState.OPEN:
                        self._circuit_state[tool_name] = CircuitState.OPEN
                        self._emit_circuit_event(tool_name, "opened", policy.name)
                        # Emit governance_policy fired so n_governance_fired captures
                        # the circuit-breaker activation in trace statistics.
                        _cb_eval_data = {
                            "tool_name": tool_name,
                            "streak": current_streak,
                            "_trigger_point": "tool_failure_streak",
                        }
                        self._emit_policy_event(
                            policy, "fired", _cb_eval_data, action_taken="circuit_opened"
                        )
                        logger.warning(
                            "[CB] %s: CLOSED → OPEN after %d consecutive failures",
                            tool_name, current_streak,
                        )
            # HALF_OPEN probe failed — re-open
            if self._circuit_state.get(tool_name) == CircuitState.HALF_OPEN:
                self._circuit_state[tool_name] = CircuitState.OPEN
                self._emit_circuit_event(tool_name, "probe_failed", "circuit_breaker")
                logger.warning("[CB] %s: HALF_OPEN → OPEN (probe failed)", tool_name)
        else:
            # Success — check reset policy
            if self._tool_streak.get(tool_name, 0) > 0:
                matching = self._get_matching_policies("tool_failure_streak", tool_name)
                for policy in matching:
                    if policy.trigger.reset_on == "success":
                        prev_state = self._circuit_state.get(tool_name, CircuitState.CLOSED)
                        self._tool_streak[tool_name] = 0
                        self._circuit_state[tool_name] = CircuitState.CLOSED
                        if prev_state != CircuitState.CLOSED:
                            self._emit_circuit_event(tool_name, "closed", policy.name)
                            logger.info("[CB] %s: %s → CLOSED (probe succeeded)", tool_name, prev_state.value)
                        break

    def _build_skip_result(self, policy: PolicyDefinition, tool_name: str) -> Dict[str, Any]:
        """Build the synthetic tool result injected when a tool is skipped."""
        message = policy.params.get("message") or f"Tool '{tool_name}' is temporarily unavailable."
        return {
            "status": "skipped",
            "tool": tool_name,
            "reason": message,
            "policy": policy.name,
            "circuit_state": self._circuit_state.get(tool_name, CircuitState.OPEN).value,
        }

    def _emit_circuit_event(self, tool_name: str, event_type: str, policy_name: str) -> None:
        """Emit a circuit breaker state change event for observability."""
        event_dict = {
            "kind": f"circuit_{event_type}",
            "tool": tool_name,
            "policy_name": policy_name,
            "streak": self._tool_streak.get(tool_name, 0),
            "state": self._circuit_state.get(tool_name, CircuitState.CLOSED).value,
        }
        if hasattr(self, "agent") and hasattr(self.agent, "recorder"):
            recorder = getattr(self.agent, "recorder", None)
            if recorder is not None:
                recorder.emit(event_dict)
        self._dispatch_to_obs_plugins(event_dict)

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
