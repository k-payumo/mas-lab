"""LocalGateway — in-process gateway for local and demo use.

Implements ``GatewayContract`` with in-memory state.  This is the gateway
used by ``mas-lab demo`` and local development.

Architecture
------------
Generalizes the existing ``chat_server.py`` + ``InMemoryChatServer`` into
a formal gateway with:
- Agent lifecycle management (register/start/stop)
- Session binding (channel identity → agent session)
- Arrival policy (queue by default)
- Message routing (incoming message → agent dispatch)

Does NOT implement distributed features (Redis, Postgres, multi-process).
For production, a ``DistributedGateway`` would extend or replace this.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional

from mas.runtime.contracts.gateway_contract import (
    AgentInfo,
    ArrivalPolicy,
    ChannelBinding,
    ChannelMessage,
    GatewayContract,
)

logger = logging.getLogger(__name__)


class LocalGateway(GatewayContract):
    """In-process gateway for local and demo use.

    Parameters
    ----------
    agent_handler:
        Callable ``(agent_id, task, session_id) -> response_str``
        that dispatches a task to an agent and returns the response.
        Injected at construction time by the MAS builder.
    default_arrival_policy:
        Default arrival policy for agents.  Default: ``QUEUE``.
    """

    contract_id = "gateway"

    def __init__(
        self,
        agent_handler: Optional[Callable[..., str]] = None,
        default_arrival_policy: ArrivalPolicy = ArrivalPolicy.QUEUE,
    ) -> None:
        super().__init__()
        self._handler = agent_handler
        self._default_policy = default_arrival_policy
        self._lock = threading.Lock()
        self._agents: Dict[str, AgentInfo] = {}
        self._bindings: Dict[str, ChannelBinding] = {}  # key = binding_key
        self._policies: Dict[str, ArrivalPolicy] = {}  # agent_id → policy
        self._scheduled: Dict[str, Dict[str, Any]] = {}  # task_id → task info
        self._channel_adapters: Dict[str, Any] = {}
        # CP5: dispatch decision log
        self._dispatch_log: List[Dict[str, Any]] = []
        # CP7: session key index
        self._session_key_index: Dict[str, ChannelBinding] = {}

    # -- Binding key --

    @staticmethod
    def _binding_key(
        channel_type: str,
        channel_id: str,
        sender_id: str,
        thread_id: str = "",
    ) -> str:
        parts = [channel_type, channel_id, sender_id]
        if thread_id:
            parts.append(thread_id)
        return "|".join(parts)

    # -- Agent lifecycle --

    def register_agent(
        self, agent_id: str, config: Dict[str, Any]
    ) -> AgentInfo:
        with self._lock:
            if agent_id in self._agents:
                return self._agents[agent_id]
            info = AgentInfo(
                agent_id=agent_id,
                status="stopped",
                config=config,
            )
            self._agents[agent_id] = info
            self._policies[agent_id] = self._default_policy
            logger.info("Gateway: registered agent %s", agent_id)
            return info

    def start_agent(self, agent_id: str) -> AgentInfo:
        with self._lock:
            info = self._agents.get(agent_id)
            if info is None:
                raise KeyError(f"Agent {agent_id} not registered")
            info.status = "running"
            logger.info("Gateway: started agent %s", agent_id)
            return info

    def stop_agent(self, agent_id: str) -> AgentInfo:
        with self._lock:
            info = self._agents.get(agent_id)
            if info is None:
                raise KeyError(f"Agent {agent_id} not registered")
            info.status = "stopped"
            logger.info("Gateway: stopped agent %s", agent_id)
            return info

    def list_agents(self) -> List[AgentInfo]:
        with self._lock:
            return list(self._agents.values())

    def get_agent(self, agent_id: str) -> Optional[AgentInfo]:
        with self._lock:
            return self._agents.get(agent_id)

    # -- Message routing --

    def route_message(self, message: ChannelMessage) -> Dict[str, Any]:
        # 1. Resolve binding
        binding = self.resolve_binding(
            message.channel_type,
            message.channel_id,
            message.sender_id,
            message.thread_id,
        )

        if binding is None:
            # No binding — try to find a default agent
            with self._lock:
                running = [
                    a
                    for a in self._agents.values()
                    if a.status == "running"
                ]
            if not running:
                return {
                    "response": "No agents available",
                    "agent_id": "",
                    "error": "no_running_agents",
                }
            # Bind to first running agent
            binding = self.bind_session(
                message.channel_type,
                message.channel_id,
                message.sender_id,
                running[0].agent_id,
                message.thread_id,
            )

        # 2. Check agent status
        agent = self.get_agent(binding.agent_id)
        if agent is None or agent.status != "running":
            return {
                "response": f"Agent {binding.agent_id} is not running",
                "agent_id": binding.agent_id,
                "error": "agent_not_running",
            }

        # 3. Dispatch to agent handler
        if self._handler is None:
            return {
                "response": "No agent handler configured",
                "agent_id": binding.agent_id,
                "error": "no_handler",
            }

        try:
            response = self._handler(
                binding.agent_id, message.content, binding.session_id
            )
            return {
                "response": response,
                "agent_id": binding.agent_id,
                "session_id": binding.session_id,
            }
        except Exception as exc:
            logger.error(
                "Gateway: agent %s handler failed: %s",
                binding.agent_id,
                exc,
            )
            return {
                "response": f"Agent error: {exc}",
                "agent_id": binding.agent_id,
                "error": "handler_error",
            }

    # -- Session binding --

    def bind_session(
        self,
        channel_type: str,
        channel_id: str,
        sender_id: str,
        agent_id: str,
        thread_id: str = "",
    ) -> ChannelBinding:
        key = self._binding_key(channel_type, channel_id, sender_id, thread_id)
        with self._lock:
            if key in self._bindings:
                return self._bindings[key]
            binding = ChannelBinding(
                channel_type=channel_type,
                channel_id=channel_id,
                sender_id=sender_id,
                agent_id=agent_id,
                session_id=str(uuid.uuid4()),
                thread_id=thread_id,
                session_key=self._make_session_key(
                    channel_type, channel_id, sender_id, agent_id, thread_id
                ),
            )
            self._bindings[key] = binding
            self._session_key_index[binding.session_key] = binding
            # Update agent session count
            info = self._agents.get(agent_id)
            if info:
                info.session_count += 1
            logger.debug(
                "Gateway: bound %s/%s/%s → %s/%s",
                channel_type,
                channel_id,
                sender_id,
                agent_id,
                binding.session_id,
            )
            return binding

    def resolve_binding(
        self,
        channel_type: str,
        channel_id: str,
        sender_id: str,
        thread_id: str = "",
    ) -> Optional[ChannelBinding]:
        key = self._binding_key(channel_type, channel_id, sender_id, thread_id)
        with self._lock:
            return self._bindings.get(key)

    # -- Arrival policy --

    def set_arrival_policy(
        self, agent_id: str, policy: ArrivalPolicy
    ) -> None:
        with self._lock:
            self._policies[agent_id] = policy

    def get_arrival_policy(self, agent_id: str) -> ArrivalPolicy:
        with self._lock:
            return self._policies.get(agent_id, self._default_policy)

    # -- Cron --

    def schedule_task(
        self,
        agent_id: str,
        cron_expr: str,
        task: str,
        task_id: Optional[str] = None,
    ) -> str:
        tid = task_id or str(uuid.uuid4())
        with self._lock:
            self._scheduled[tid] = {
                "task_id": tid,
                "agent_id": agent_id,
                "cron_expr": cron_expr,
                "task": task,
                "created_at": time.time(),
                "active": True,
            }
        logger.info(
            "Gateway: scheduled task %s for agent %s (cron=%s)",
            tid,
            agent_id,
            cron_expr,
        )
        return tid

    def cancel_task(self, task_id: str) -> bool:
        with self._lock:
            if task_id in self._scheduled:
                self._scheduled[task_id]["active"] = False
                return True
            return False

    def list_scheduled_tasks(
        self, agent_id: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        with self._lock:
            tasks = list(self._scheduled.values())
        if agent_id:
            tasks = [t for t in tasks if t["agent_id"] == agent_id]
        return tasks

    # -- Channel adapters --

    def register_channel_adapter(
        self, channel_type: str, adapter: Any
    ) -> None:
        with self._lock:
            self._channel_adapters[channel_type] = adapter
        logger.info("Gateway: registered channel adapter %s", channel_type)

    # -- CP5: Typed dispatch decisions --

    def evaluate_dispatch(
        self,
        agent_id: str,
        sender_id: str,
        session_id: str,
    ) -> Dict[str, Any]:
        """Evaluate dispatch decision under current arrival policy (CP5).

        Returns a structured decision dict with:
        - ``outcome``: accepted | rejected | queued | interrupted | merged
        - ``policy``: the arrival policy in effect
        - ``agent_id``, ``sender_id``, ``session_id``
        """
        policy = self.get_arrival_policy(agent_id)
        info = self.get_agent(agent_id)

        if policy == ArrivalPolicy.REJECT and info and info.session_count > 0:
            outcome = "rejected"
        elif policy == ArrivalPolicy.INTERRUPT:
            outcome = "interrupted"
        elif policy == ArrivalPolicy.MERGE:
            outcome = "merged"
        else:
            outcome = "accepted"

        decision = {
            "outcome": outcome,
            "policy": policy.value,
            "agent_id": agent_id,
            "sender_id": sender_id,
            "session_id": session_id,
            "timestamp": time.time(),
        }
        with self._lock:
            self._dispatch_log.append(decision)
        return decision

    @property
    def dispatch_log(self) -> List[Dict[str, Any]]:
        """All dispatch decisions (CP5)."""
        with self._lock:
            return list(self._dispatch_log)

    # -- CP7: Session identity linking --

    @staticmethod
    def _make_session_key(
        channel_type: str,
        channel_id: str,
        sender_id: str,
        agent_id: str,
        thread_id: str = "",
    ) -> str:
        """Build a stable session key for policy evaluation (CP7)."""
        parts = [channel_type, channel_id, sender_id, agent_id]
        if thread_id:
            parts.append(thread_id)
        return "|".join(parts)

    def resolve_by_session_key(
        self, session_key: str
    ) -> Optional[ChannelBinding]:
        """Look up a binding by its stable session key (CP7)."""
        with self._lock:
            return self._session_key_index.get(session_key)
