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
from typing import Any, Callable, Dict, List, Optional, TYPE_CHECKING

from ..core_plugins import BasePlugin

if TYPE_CHECKING:
    from mas.runtime.contracts.sensor_contract import SensorContract

logger = logging.getLogger(__name__)

_PRIORITY_LABEL = {0: "🔴 CRITICAL", 1: "🟠 HIGH", 2: "🟡 NORMAL", 3: "🟢 LOW"}


@dataclass
class ApprovalRequest:
    """A pending human-in-the-loop approval request.

    Fields
    ------
    request_id:     Unique identifier for this approval request.
    run_id:         The agent run that triggered it.
    tool_name:      Name of the tool awaiting approval.
    arguments:      Tool arguments (for display to the approver).
    reason:         Human-readable explanation of why approval is needed.
    created_at:     Unix timestamp.
    expires_at:     Unix timestamp after which the request auto-expires.
    status:         ``"pending"``, ``"approved"``, ``"rejected"``, ``"expired"``.
    approver_id:    Who approved/rejected (set on completion).
    session_id:     Session to route the notification back to (optional).
    """

    request_id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    run_id: str = ""
    tool_name: str = ""
    arguments: Dict[str, Any] = field(default_factory=dict)
    reason: str = ""
    created_at: float = field(default_factory=time.time)
    expires_at: float = 0.0
    status: str = "pending"
    approver_id: Optional[str] = None
    session_id: Optional[str] = None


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
        ``await wait_for_approval(run_id)`` to receive the decision.

        Returns a ``{"hitl_blocked": True, "request_id": ...}`` dict
        when blocked, or ``None`` to allow the call through.
        """
        rule = self._match_policy(tool_name, arguments)
        if rule is None:
            return None  # not in policy — allow

        run_id = kwargs.get("run_id") or str(uuid.uuid4())[:8]
        session_id = kwargs.get("session_id")
        reason = rule.get("reason") or f"HITL policy requires approval for '{tool_name}'"

        req = ApprovalRequest(
            run_id=run_id,
            tool_name=tool_name,
            arguments=arguments,
            reason=reason,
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
    # Approval API (called by operator / dashboard / webhook)
    # ------------------------------------------------------------------

    def approve(self, request_id: str, approver_id: Optional[str] = None) -> bool:
        """Approve a pending HITL request.

        Args:
            request_id: As returned by ``on_pre_tool_call``.
            approver_id: Identity of the human approver (for audit trail).

        Returns:
            ``True`` if the request was found and approved; ``False`` otherwise.
        """
        return self._resolve(request_id, "approved", approver_id)

    def reject(self, request_id: str, approver_id: Optional[str] = None, reason: str = "") -> bool:
        """Reject a pending HITL request.

        Args:
            request_id: As returned by ``on_pre_tool_call``.
            approver_id: Identity of the human who rejected.
            reason: Optional rejection reason injected into AgentState.

        Returns:
            ``True`` if the request was found and rejected; ``False`` otherwise.
        """
        req = self._pending.get(request_id)
        if req:
            req.metadata = getattr(req, "metadata", {})
            req.status = "rejected"
            req.approver_id = approver_id
            if reason:
                req.arguments["_rejection_reason"] = reason
        return self._resolve(request_id, "rejected", approver_id)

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

    async def wait_for_approval(
        self,
        request_id: str,
        poll_interval: float = 1.0,
    ) -> str:
        """Wait asynchronously for a pending request to be resolved.

        Returns:
            ``"approved"``, ``"rejected"``, or ``"expired"``.
        """
        if self.auto_approve_in_tests:
            logger.debug("[HITLPlugin] auto_approve_in_tests=True — auto-approving")
            return "approved"

        event = self._events.get(request_id)
        if event is None:
            return "expired"

        deadline = self._pending[request_id].expires_at
        while True:
            try:
                remaining = max(0.0, deadline - time.time())
                await asyncio.wait_for(asyncio.shield(event.wait()), timeout=min(poll_interval, remaining))
                break
            except asyncio.TimeoutError:
                if time.time() >= deadline:
                    self._resolve(request_id, "expired", None)
                    break

        req = self._pending.get(request_id)
        return req.status if req else "expired"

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
        msg = (
            f"⏸ **HITL Approval Required**\n"
            f"Tool: `{req.tool_name}`\n"
            f"Reason: {req.reason}\n"
            f"Request ID: `{req.request_id}`\n"
            f"Arguments: {req.arguments}\n"
            f"Expires: {int(req.expires_at - time.time())}s\n\n"
            f"Reply `approve {req.request_id}` or `reject {req.request_id}`"
        )
        await self.notify_channel.push_reply(req.session_id or "default", msg)

    def _log_request(self, req: ApprovalRequest) -> None:
        logger.warning(
            f"[HITLPlugin] Pending approval:\n"
            f"  request_id : {req.request_id}\n"
            f"  tool       : {req.tool_name}\n"
            f"  arguments  : {req.arguments}\n"
            f"  reason     : {req.reason}\n"
            f"  expires in : {int(req.expires_at - time.time())}s\n"
            f"  → call hitl.approve('{req.request_id}') to continue"
        )
