"""
Tests for governance plugins (AuthPlugin, LocalAuthPlugin).
"""

import pytest
from mas.library.standard.plugins.core_plugins import AuthPlugin, LocalAuthPlugin


class TestAuthPlugin:
    """Test AuthPlugin RBAC functionality."""
    
    def test_default_role(self):
        """Test default role is 'viewer' (least privilege)."""
        auth = AuthPlugin()
        assert auth.get_role() == "viewer"
    
    def test_set_role(self):
        """Test setting valid roles."""
        auth = AuthPlugin()
        
        auth.set_role("admin")
        assert auth.get_role() == "admin"
        
        auth.set_role("operator")
        assert auth.get_role() == "operator"
        
        auth.set_role("viewer")
        assert auth.get_role() == "viewer"
    
    def test_set_invalid_role_raises(self):
        """Test setting invalid role raises ValueError."""
        auth = AuthPlugin()
        
        with pytest.raises(ValueError, match="Unknown role"):
            auth.set_role("superuser")
    
    def test_admin_permissions(self):
        """Test admin role has all permissions."""
        auth = AuthPlugin()
        auth.set_role("admin")
        
        assert auth.check_permission("read")
        assert auth.check_permission("write")
        assert auth.check_permission("execute")
        assert auth.check_permission("manage")
        assert auth.check_permission("delete")
    
    def test_operator_permissions(self):
        """Test operator role has read/write/execute."""
        auth = AuthPlugin()
        auth.set_role("operator")
        
        assert auth.check_permission("read")
        assert auth.check_permission("write")
        assert auth.check_permission("execute")
        assert not auth.check_permission("manage")
        assert not auth.check_permission("delete")
    
    def test_viewer_permissions(self):
        """Test viewer role has read-only."""
        auth = AuthPlugin()
        auth.set_role("viewer")
        
        assert auth.check_permission("read")
        assert not auth.check_permission("write")
        assert not auth.check_permission("execute")
        assert not auth.check_permission("manage")
        assert not auth.check_permission("delete")
    
    def test_require_permission_success(self):
        """Test require_permission passes when permission granted."""
        auth = AuthPlugin()
        auth.set_role("admin")
        
        # Should not raise
        auth.require_permission("read")
        auth.require_permission("execute")
        auth.require_permission("delete")
    
    def test_require_permission_failure(self):
        """Test require_permission raises when permission denied."""
        auth = AuthPlugin()
        auth.set_role("viewer")
        
        with pytest.raises(PermissionError, match="lacks required permission"):
            auth.require_permission("execute")
    
    def test_custom_permissions(self):
        """Test granting/revoking custom permissions."""
        auth = AuthPlugin()
        auth.set_role("viewer")
        
        # Initially no execute permission
        assert not auth.check_permission("execute")
        
        # Grant custom permission
        auth.grant_custom_permission("execute")
        assert auth.check_permission("execute")
        
        # Revoke custom permission
        auth.revoke_custom_permission("execute")
        assert not auth.check_permission("execute")
    
    def test_audit_log(self):
        """Test audit trail of authorization checks."""
        auth = AuthPlugin()
        auth.set_role("operator")
        
        auth.check_permission("read")
        auth.check_permission("manage")
        auth.check_permission("execute")
        
        log = auth.get_audit_log()
        
        assert len(log) == 3
        assert log[0]["permission"] == "read"
        assert log[0]["granted"] is True
        assert log[1]["permission"] == "manage"
        assert log[1]["granted"] is False
        assert log[2]["permission"] == "execute"
        assert log[2]["granted"] is True


class TestLocalAuthPlugin:
    """Test LocalAuthPlugin permissive defaults."""
    
    def test_default_operator_role(self):
        """Test LocalAuthPlugin defaults to 'operator' for dev."""
        auth = LocalAuthPlugin()
        assert auth.get_role() == "operator"
    
    def test_has_execute_permission(self):
        """Test local dev has execute permission by default."""
        auth = LocalAuthPlugin()
        assert auth.check_permission("execute")
    
    def test_can_override_role(self):
        """Test can override default role."""
        auth = LocalAuthPlugin()
        auth.set_role("viewer")
        
        assert auth.get_role() == "viewer"
        assert not auth.check_permission("execute")


class TestAuthPluginIntegration:
    """Integration tests for auth plugin usage patterns."""
    
    def test_agent_with_auth(self):
        """Test agent class using AuthPlugin."""
        
        class MockAgent:
            def __init__(self, role="viewer"):
                self.auth = AuthPlugin()
                self.auth.set_role(role)
            
            def read_data(self):
                self.auth.require_permission("read")
                return {"data": "sensitive"}
            
            def execute_tool(self, tool_name):
                self.auth.require_permission("execute")
                return f"Executed {tool_name}"
        
        # Viewer can read but not execute
        viewer = MockAgent(role="viewer")
        assert viewer.read_data() == {"data": "sensitive"}
        
        with pytest.raises(PermissionError):
            viewer.execute_tool("dangerous_tool")
        
        # Operator can read and execute
        operator = MockAgent(role="operator")
        assert operator.read_data() == {"data": "sensitive"}
        assert operator.execute_tool("tool") == "Executed tool"
    
    def test_get_permissions_method(self):
        """Test get_permissions returns complete set."""
        auth = AuthPlugin()
        auth.set_role("operator")
        auth.grant_custom_permission("custom_action")
        
        perms = auth.get_permissions()
        
        assert "read" in perms
        assert "write" in perms
        assert "execute" in perms
        assert "custom_action" in perms
        assert "delete" not in perms


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
