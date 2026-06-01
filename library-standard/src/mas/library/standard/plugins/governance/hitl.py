"""HITLPlugin — Human-In-The-Loop approval gate.

Implements a governed pause/approve/reject flow built on top of
``ControlContract`` (pause/resume/abort) and optionally routed through
a ``SensorContract`` channel (so the approval request reaches a human
over Telegram, Slack, WebChat, etc.).

Design
------
When the agent reaches a decision point requiring human approval
(a high-value financial operation, a destructive file operation,
a governance policy threshold), the ``HITLPlugin`` intercepts via
``pre_tool_call`` and:

1. **Pauses** the agent (``control.pause()``).
2. **Emits** an approval request — either by logging to stdout (default)
   or by pushing a structured message through the registered
   ``SensorContract`` (the reply channel back to the approver).
3. **Waits** for a ``resume()`` call with an approval / rejection token.
4. **Injects** the approval decision into ``AgentState.variables``
   so the next step can branch accordingly.

The wait is implemented as polling ``_is_approved()`` or as an asyncio
``Event`` (set externally by an API endpoint, a webhook, or an operator
dashboard).

Petri Net analogy (paper Section 3 C7)
----------------------------------------
This plugin implements the inhibitor-arc pattern:

    HUMAN_APPROVAL_PENDING place  →  inhibitor arc on execute_large_refund

until ``approve()`` fires (producing the required token) the tool call
is disabled.  In practice:

    ``pre_tool_call`` → ``HITLPlugin.check()`` → pause if threshold exceeded
    Operator calls    ``HITLPlugin.approve(run_id)``
    ``post_pause``    → resume → tool fires

Usage
-----
Declarative — add to the agent's plugin list with a policy definition::

    hitl = HITLPlugin(
        policy=[
            # Require approval for financial operations > $1000
            {"tool": "issue_refund", "condition": lambda args: float(args.get("amount", 0)) > 1000},
            # Always require approval for delete operations
            {"tool": "delete_record"},
        ],
        notify_channel=telegram_sensor,   # optional: push request to channel
        timeout=300,                       # seconds to wait (default 5 min)
    )

Then in a workflow::

    result = await hitl.wait_for_approval(run_id="run-abc123")
    if result == "reject":
        return {"status": "rejected", "reason": "Human operator rejected"}

"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional

from ..core_plugins import BasePlugin

if TYPE_CHECKING:
    from mas.runtime.contracts.sensor_contract import SensorContract

logger = logging.getLogger(__name__)

_PRIORITY_LABEL = {0: "🔴 CRITICAL", 1: "🟠 HIGH", 2: "🟡 NORMAL", 3: "🟢 LOW"}


@dataclass
class ApprovalRequest:
    """A pending human-in-the-loop request.

    HITL is not restricted to approve/reject.  ``question_type`` drives
    how the operator interface renders the request and what ``response``
    is expected:

    - ``\"confirm\"``         — binary approve / reject
    - ``\"free_form\"``       — operator types any text answer
    - ``\"multiple_choice\"`` — operator picks exactly one of ``choices``
    - ``\"multi_select\"``    — operator picks one or more of ``choices``
    - ``\"form\"``            — operator fills a structured dict (``form_fields``)

    The operator's answer is captured in a ``HITLResponse`` and injected
    into ``AgentState.variables`` so the LLM sees it on the next turn.

    Fields
    ------
    request_id:     Unique identifier for this request.
    run_id:         The agent run that triggered it.
    tool_name:      Name of the tool or context awaiting input.
    arguments:      Tool arguments / trigger data (for display).
    reason:         Human-readable explanation of why input is needed.
    question_type:  confirm | free_form | multiple_choice | multi_select | form
    question:       The question shown to the operator.
    choices:        Options for multiple_choice / multi_select.
    form_fields:    Field definitions for form type.
    context_data:   Extra context data shown to the operator.
    created_at:     Unix timestamp.
    expires_at:     Unix timestamp after which the request auto-expires.
    status:         ``\"pending\"``, ``\"answered\"``, ``\"expired\"``.
    approver_id:    Who answered (set on completion).
    session_id:     Session to route the notification back to (optional).
    """

    request_id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    run_id: str = ""
    tool_name: str = ""
    arguments: Dict[str, Any] = field(default_factory=dict)
    reason: str = ""
    question_type: str = "confirm"          # confirm | free_form | multiple_choice | multi_select | form
    question: str = ""
    choices: List[str] = field(default_factory=list)
    form_fields: Dict[str, Any] = field(default_factory=dict)
    context_data: Dict[str, Any] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)
    expires_at: float = 0.0
    status: str = "pending"                 # pending | answered | expired
    approver_id: Optional[str] = None
    session_id: Optional[str] = None


@dataclass
class HITLResponse:
    """The operator's response to a HITLRequest.

    Injected into ``AgentState.variables[\"hitl_<request_id>\"]`` so the LLM
    can branch on the human answer on the next turn.

    Fields
    ------
    request_id:   Matches the ApprovalRequest that triggered this response.
    policy_name:  Policy that triggered the request.
    answer:       The actual answer — type depends on question_type:
                    confirm          → bool (True = approved, False = rejected)
                    free_form        → str
                    multiple_choice  → str (one of choices)
                    multi_select     → List[str]
                    form             → dict
    answer_type:  Mirrors question_type for easy downstream switching.
    approved:     Shortcut bool for confirm type; None for other types.
    metadata:     Operator-provided notes or audit info.
    """

    request_id: str
    policy_name: str
    answer: Any
    answer_type: str = "confirm"
    approved: Optional[bool] = None
    metadata: Dict[str, Any] = field(default_factory=dict)


class HITLPlugin(BasePlugin):
    """Human-In-The-Loop approval gate plugin.

    Intercepts tool calls matching a configurable policy, pauses the agent,
    and waits for explicit human approval before allowing the call to proceed.

    Parameters
    ----------
    policy:
        List of rules that trigger HITL. Each rule is a dict with:
        - ``"tool"`` (str): tool name pattern (exact match or ``"*"`` for all).
        - ``"condition"`` (callable, optional): ``lambda args: bool``
          — additional condition on the tool arguments.
        - ``"reason"`` (str, optional): human-readable explanation.
        If ``policy`` is empty, HITL is disabled.
    notify_channel:
        Optional ``SensorContract`` instance used to push the approval
        request to a human channel (Telegram, Slack, WebChat, etc.).
        When ``None``, the request is logged to stdout only.
    timeout:
        Seconds to wait for approval (default 300 = 5 min).
        After timeout the request is auto-rejected.
    auto_approve_in_tests:
        When ``True``, ``wait_for_approval()`` returns ``"approved"``
        immediately. Useful in unit tests.
    """

    def __init__(
        self,
        policy: Optional[List[Dict[str, Any]]] = None,
        notify_channel: Optional["SensorContract"] = None,
        timeout: float = 300.0,
        auto_approve_in_tests: bool = False,
    ) -> None:
        super().__init__()
        self.policy: List[Dict[str, Any]] = policy or []
        self.notify_channel = notify_channel
        self.timeout = timeout
        self.auto_approve_in_tests = auto_approve_in_tests
        # request_id -> ApprovalRequest
        self._pending: Dict[str, ApprovalRequest] = {}
        # request_id -> asyncio.Event (set when approved/rejected)
        self._events: Dict[str, asyncio.Event] = {}

    # ------------------------------------------------------------------
    # Hook: intercept tool calls
    # ------------------------------------------------------------------

    def on_pre_tool_call(self, tool_name: str, arguments: Dict[str, Any], **kwargs: Any) -> Optional[Dict[str, Any]]:
        """Hook: check HITL policy before any tool executes.

        If the policy matches, the tool call is blocked and an
        ``ApprovalRequest`` is queued.  The agent must call
        ``await wait_for_response(request_id)`` to receive the operator's answer.

        Returns a ``{"hitl_blocked": True, "request_id": ...}`` dict
        when blocked, or ``None`` to allow the call through.
        """
        rule = self._match_policy(tool_name, arguments)
        if rule is None:
            return None  # not in policy — allow

        run_id = kwargs.get("run_id") or str(uuid.uuid4())[:8]
        session_id = kwargs.get("session_id")
        reason = rule.get("reason") or f"HITL policy requires input for '{tool_name}'"

        req = ApprovalRequest(
            run_id=run_id,
            tool_name=tool_name,
            arguments=arguments,
            reason=reason,
            question_type=rule.get("question_type", "confirm"),
            question=rule.get("question", reason),
            choices=rule.get("choices", []),
            form_fields=rule.get("form_fields", {}),
            context_data=rule.get("context_data", {}),
            expires_at=time.time() + self.timeout,
            session_id=session_id,
        )
        self._pending[req.request_id] = req
        self._events[req.request_id] = asyncio.Event()

        logger.warning(
            f"[HITLPlugin] ⏸ Tool '{tool_name}' blocked — "
            f"approval required (request_id={req.request_id})"
        )

        if self.notify_channel:
            asyncio.create_task(self._notify(req))
        else:
            self._log_request(req)

        return {"hitl_blocked": True, "request_id": req.request_id, "reason": reason}

    # ------------------------------------------------------------------
    # Response API (called by operator / dashboard / webhook)
    # ------------------------------------------------------------------

    def respond(
        self,
        request_id: str,
        answer: Any,
        approver_id: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Optional["HITLResponse"]:
        """Submit the operator's answer to a pending HITL request.

        This is the generalized replacement for approve()/reject().
        For ``question_type == "confirm"``, pass ``answer=True`` to approve
        and ``answer=False`` to reject.  For other types, pass the appropriate
        answer value (str, List[str], dict).

        Returns the ``HITLResponse`` on success, ``None`` if request not found.
        """
        req = self._pending.get(request_id)
        if req is None:
            return None

        req.status = "answered"
        req.approver_id = approver_id

        approved: Optional[bool] = None
        if req.question_type == "confirm":
            if isinstance(answer, bool):
                approved = answer
            elif isinstance(answer, str):
                approved = answer.lower() in ("yes", "approve", "approved", "true", "1", "ok")
            else:
                approved = bool(answer)

        response = HITLResponse(
            request_id=request_id,
            policy_name=req.tool_name,  # tool_name carries context; policy wired at policy_engine level
            answer=answer,
            answer_type=req.question_type,
            approved=approved,
            metadata=metadata or {},
        )

        event = self._events.get(request_id)
        if event:
            event.set()

        logger.info(
            "[HITLPlugin] Request %s answered by %s: %s",
            request_id, approver_id, answer,
        )
        return response

    def approve(self, request_id: str, approver_id: Optional[str] = None) -> bool:
        """Convenience shortcut: approve a confirm-type request."""
        result = self.respond(request_id, True, approver_id)
        return result is not None

    def reject(self, request_id: str, approver_id: Optional[str] = None, reason: str = "") -> bool:
        """Convenience shortcut: reject a confirm-type request."""
        result = self.respond(request_id, False, approver_id, metadata={"reason": reason} if reason else {})
        return result is not None

    def list_pending(self) -> List[ApprovalRequest]:
        """Return all pending (unresolved) approval requests."""
        now = time.time()
        result = []
        for req in list(self._pending.values()):
            if req.status == "pending":
                if req.expires_at and now > req.expires_at:
                    self._resolve(req.request_id, "expired", None)
                else:
                    result.append(req)
        return result

    # ------------------------------------------------------------------
    # Async wait (called inside the agent loop)
    # ------------------------------------------------------------------

    async def wait_for_response(
        self,
        request_id: str,
        poll_interval: float = 1.0,
    ) -> "HITLResponse":
        """Wait asynchronously for a pending request to be answered.

        Returns a ``HITLResponse``.  For confirm-type requests, check
        ``response.approved``.  For other types, read ``response.answer``.

        On timeout, returns a response with ``answer=None`` and ``approved=False``.
        """
        if self.auto_approve_in_tests:
            logger.debug("[HITLPlugin] auto_approve_in_tests=True — auto-approving")
            req = self._pending.get(request_id)
            return HITLResponse(
                request_id=request_id,
                policy_name=req.tool_name if req else "",
                answer=True,
                answer_type="confirm",
                approved=True,
            )

        event = self._events.get(request_id)
        if event is None:
            return HITLResponse(request_id=request_id, policy_name="", answer=None, approved=False)

        req = self._pending[request_id]
        deadline = req.expires_at
        while True:
            try:
                remaining = max(0.0, deadline - time.time())
                await asyncio.wait_for(asyncio.shield(event.wait()), timeout=min(poll_interval, remaining))
                break
            except asyncio.TimeoutError:
                if time.time() >= deadline:
                    req.status = "expired"
                    break

        if req.status == "expired":
            return HITLResponse(
                request_id=request_id,
                policy_name=req.tool_name,
                answer=None,
                answer_type=req.question_type,
                approved=False,
                metadata={"expired": True},
            )

        # Normal answered path
        return HITLResponse(
            request_id=request_id,
            policy_name=req.tool_name,
            answer=True if req.status == "answered" else False,
            answer_type=req.question_type,
            approved=(req.status == "answered"),
        )

    async def wait_for_approval(self, request_id: str, poll_interval: float = 1.0) -> str:
        """Legacy compat: wraps wait_for_response for confirm-type requests.

        Returns ``\"approved\"``, ``\"rejected\"``, or ``\"expired\"``.
        """
        response = await self.wait_for_response(request_id, poll_interval)
        if response.answer is None:
            return "expired"
        return "approved" if response.approved else "rejected"

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _match_policy(
        self, tool_name: str, arguments: Dict[str, Any]
    ) -> Optional[Dict[str, Any]]:
        for rule in self.policy:
            pattern = rule.get("tool", "*")
            if pattern != "*" and pattern != tool_name:
                continue
            condition: Optional[Callable] = rule.get("condition")
            if condition is not None and not condition(arguments):
                continue
            return rule
        return None

    def _resolve(self, request_id: str, status: str, approver_id: Optional[str]) -> bool:
        req = self._pending.get(request_id)
        if req is None:
            return False
        req.status = status
        req.approver_id = approver_id
        event = self._events.get(request_id)
        if event:
            event.set()
        logger.info("[HITLPlugin] Request %s → %s (by %s)", request_id, status, approver_id)
        return True

    async def _notify(self, req: ApprovalRequest) -> None:
        if self.notify_channel is None:
            return
        question_block = self._format_question(req)
        msg = (
            f"⏸ **HITL Input Required** ({req.question_type})\n"
            f"Tool: `{req.tool_name}`\n"
            f"Reason: {req.reason}\n"
            f"Request ID: `{req.request_id}`\n"
            f"{question_block}"
            f"Expires: {int(req.expires_at - time.time())}s\n"
        )
        await self.notify_channel.push_reply(req.session_id or "default", msg)

    def _log_request(self, req: ApprovalRequest) -> None:
        question_block = self._format_question(req)
        logger.warning(
            "[HITLPlugin] Pending HITL request (%s):\n"
            "  request_id : %s\n"
            "  tool       : %s\n"
            "  reason     : %s\n"
            "%s"
            "  expires in : %ds\n"
            "  → call hitl.respond('%s', <answer>) to continue",
            req.question_type, req.request_id, req.tool_name,
            req.reason, question_block, int(req.expires_at - time.time()),
            req.request_id,
        )

    def _format_question(self, req: ApprovalRequest) -> str:
        """Render the question block for display in logs / notifications."""
        lines = []
        if req.question:
            lines.append(f"  question   : {req.question}")
        if req.question_type in ("multiple_choice", "multi_select") and req.choices:
            lines.append(f"  choices    : {', '.join(req.choices)}")
        if req.question_type == "form" and req.form_fields:
            for k, v in req.form_fields.items():
                lines.append(f"  field      : {k} — {v.get('description', '')}")
        if req.context_data:
            lines.append(f"  context    : {req.context_data}")
        if req.question_type == "confirm":
            lines.append(f"  → respond with True/False or 'approve'/'reject'")
        return "\n".join(lines) + "\n" if lines else ""
