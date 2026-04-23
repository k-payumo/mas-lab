"""Tests for TBAC Contract and A2A message tracking.

Tests:
1. TBAC authorization (task types, tools, agent communication)
2. A2A message events (sender/receiver/group tracking)
3. Integration: TBAC + A2A (enforce communication rules)
"""

import pytest
from mas.runtime.interfaces.tbac_contract import (
    TBACContract,
    TBACViolation,
    LocalTBACPlugin,
    TaskContext,
    TaskType
)
from mas.library.standard.plugins.obs_ontology import (
    A2AMessageEvent,
    EventKind,
    AgentGroup,
    TBACPolicy
)


class TestLocalTBACPlugin:
    """Test LocalTBACPlugin implementation."""
    
    def test_authorize_task_with_no_policy(self):
        """Test permissive default (no policy = allowed)."""
        tbac = LocalTBACPlugin(policies={})
        context = TaskContext(
            task_id="task-123",
            task_type=TaskType.READ_ONLY,
            agent_id="agent-L1",
            initiator="user-alice"
        )
        assert tbac.authorize_task(context) is True
    
    def test_authorize_task_with_explicit_policy(self):
        """Test explicit task type allowlist."""
        policies = {
            "agent-L1": {
                "allowed_task_types": [TaskType.READ_ONLY, TaskType.ANALYSIS]
            }
        }
        tbac = LocalTBACPlugin(policies=policies)
        
        # Allowed task type
        context = TaskContext(
            task_id="task-123",
            task_type=TaskType.READ_ONLY,
            agent_id="agent-L1",
            initiator="user-alice"
        )
        assert tbac.authorize_task(context) is True
        
        # Disallowed task type
        context.task_type = TaskType.ADMIN
        assert tbac.authorize_task(context) is False
    
    def test_check_tool_in_task_scope(self):
        """Test tool authorization in task scope."""
        policies = {
            "agent-L1": {
                "allowed_tools": {"read_db", "search"}
            }
        }
        tbac = LocalTBACPlugin(policies=policies)
        
        context = TaskContext(
            task_id="task-123",
            task_type=TaskType.READ_ONLY,
            agent_id="agent-L1",
            initiator="user-alice",
            allowed_tools={"read_db"}  # Task-specific allowlist
        )
        
        # Allowed by both agent policy AND task scope
        assert tbac.check_tool_in_task("read_db", context) is True
        
        # Allowed by agent policy but NOT task scope
        assert tbac.check_tool_in_task("search", context) is False
        
        # Not allowed by agent policy
        assert tbac.check_tool_in_task("delete_db", context) is False
    
    def test_check_agent_communication(self):
        """Test inter-agent communication authorization."""
        policies = {
            "agent-L1": {
                "allowed_agents": {"agent-L2", "agent-L3"}
            }
        }
        tbac = LocalTBACPlugin(policies=policies)
        
        context = TaskContext(
            task_id="task-123",
            task_type=TaskType.INCIDENT_RESPONSE,
            agent_id="agent-L1",
            initiator="user-alice",
            allowed_agents={"agent-L2"}  # Task-specific allowlist
        )
        
        # Allowed by both agent policy AND task scope
        assert tbac.check_agent_communication("agent-L1", "agent-L2", context) is True
        
        # Allowed by agent policy but NOT task scope
        assert tbac.check_agent_communication("agent-L1", "agent-L3", context) is False
        
        # Not allowed by agent policy
        assert tbac.check_agent_communication("agent-L1", "agent-external", context) is False
    
    def test_wildcard_permissions(self):
        """Test wildcard (*) permissions."""
        policies = {
            "agent-admin": {
                "allowed_tools": {"*"},
                "allowed_agents": {"*"}
            }
        }
        tbac = LocalTBACPlugin(policies=policies)
        
        context = TaskContext(
            task_id="task-456",
            task_type=TaskType.ADMIN,
            agent_id="agent-admin",
            initiator="user-charlie"
        )
        
        # Wildcard allows all tools
        assert tbac.check_tool_in_task("any_tool", context) is True
        
        # Wildcard allows all agents
        assert tbac.check_agent_communication("agent-admin", "any_agent", context) is True
    
    def test_register_and_retrieve_task(self):
        """Test task context registration and retrieval."""
        tbac = LocalTBACPlugin(policies={})
        
        context = TaskContext(
            task_id="task-789",
            task_type=TaskType.ANALYSIS,
            agent_id="agent-L2",
            initiator="user-bob"
        )
        
        # Register task
        tbac.register_task(context)
        
        # Retrieve task
        retrieved = tbac.get_task_context("task-789")
        assert retrieved is not None
        assert retrieved.task_id == "task-789"
        assert retrieved.agent_id == "agent-L2"
        
        # Unregister task
        tbac.unregister_task("task-789")
        assert tbac.get_task_context("task-789") is None


class TestA2AMessageEvent:
    """Test A2AMessageEvent ontology."""
    
    def test_message_send_event(self):
        """Test message send event creation."""
        event = A2AMessageEvent(
            message_id="msg-123",
            kind=EventKind.MESSAGE_SEND,
            sender="agent-L1",
            receiver="agent-L2",
            msg_type="REQUEST",
            group="sre-team",
            task_id="task-456"
        )
        
        event_dict = event.to_dict()
        assert event_dict["kind"] == "message_send"
        assert event_dict["sender"] == "agent-L1"
        assert event_dict["receiver"] == "agent-L2"
        assert event_dict["group"] == "sre-team"
        assert event_dict["task_id"] == "task-456"
    
    def test_message_receive_event(self):
        """Test message receive event (tracks ACTUAL reception)."""
        event = A2AMessageEvent(
            message_id="msg-123",
            kind=EventKind.MESSAGE_RECEIVE,
            sender="agent-L1",
            receiver="agent-L2-instance-001",  # Actual receiver (not logical address)
            msg_type="REQUEST",
            group="sre-team"
        )
        
        event_dict = event.to_dict()
        assert event_dict["kind"] == "message_receive"
        assert event_dict["receiver"] == "agent-L2-instance-001"  # Concrete instance
    
    def test_broadcast_message_event(self):
        """Test broadcast message event."""
        event = A2AMessageEvent(
            message_id="msg-456",
            kind=EventKind.MESSAGE_SEND,
            sender="agent-L1",
            receiver="*",  # Broadcast
            msg_type="INFORM"
        )
        
        event_dict = event.to_dict()
        assert event_dict["receiver"] == "*"


class TestAgentGroup:
    """Test AgentGroup ontology."""
    
    def test_group_creation(self):
        """Test group creation and membership."""
        group = AgentGroup(
            group_id="sre-team",
            strategy="broadcast"
        )
        
        # Add members
        group.add_member("agent-L1")
        group.add_member("agent-L2")
        
        assert len(group.members) == 2
        assert "agent-L1" in group.members
        
        # Remove member
        group.remove_member("agent-L1")
        assert len(group.members) == 1
        assert "agent-L1" not in group.members
    
    def test_group_serialization(self):
        """Test group serialization."""
        group = AgentGroup(
            group_id="data-analysts",
            strategy="round-robin"
        )
        group.add_member("agent-D1")
        group.add_member("agent-D2")
        
        group_dict = group.to_dict()
        assert group_dict["group_id"] == "data-analysts"
        assert group_dict["strategy"] == "round-robin"
        assert len(group_dict["members"]) == 2


class TestTBACPolicy:
    """Test TBACPolicy ontology."""
    
    def test_policy_creation(self):
        """Test TBAC policy creation."""
        policy = TBACPolicy(
            policy_id="incident-response-policy",
            allowed_task_types=["INCIDENT_RESPONSE"],
            allowed_tools={"read_logs", "restart_service"},
            allowed_agents={"agent-L1", "agent-L2"},
            required_role="sre"
        )
        
        policy_dict = policy.to_dict()
        assert policy_dict["policy_id"] == "incident-response-policy"
        assert "INCIDENT_RESPONSE" in policy_dict["allowed_task_types"]
        assert "read_logs" in policy_dict["allowed_tools"]
        assert policy_dict["required_role"] == "sre"


class TestTBACIntegration:
    """Test TBAC + A2A integration."""
    
    def test_tbac_blocks_unauthorized_communication(self):
        """Test TBAC blocks unauthorized inter-agent communication."""
        policies = {
            "agent-L1": {
                "allowed_agents": {"agent-L2"}  # Can only message agent-L2
            }
        }
        tbac = LocalTBACPlugin(policies=policies)
        
        context = TaskContext(
            task_id="task-123",
            task_type=TaskType.INCIDENT_RESPONSE,
            agent_id="agent-L1",
            initiator="user-alice"
        )
        
        # Allowed communication
        assert tbac.check_agent_communication("agent-L1", "agent-L2", context) is True
        
        # Blocked communication (not in allowlist)
        assert tbac.check_agent_communication("agent-L1", "agent-external", context) is False
    
    def test_tbac_pre_task_hook_raises_on_violation(self):
        """Test pre_task_start hook raises TBACViolation."""
        policies = {
            "agent-L1": {
                "allowed_task_types": [TaskType.READ_ONLY]
            }
        }
        tbac = LocalTBACPlugin(policies=policies)
        
        # Valid task
        context = TaskContext(
            task_id="task-123",
            task_type=TaskType.READ_ONLY,
            agent_id="agent-L1",
            initiator="user-alice"
        )
        tbac.pre_task_start(context)  # Should not raise
        
        # Invalid task
        context.task_type = TaskType.ADMIN
        with pytest.raises(TBACViolation, match="not authorized"):
            tbac.pre_task_start(context)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
