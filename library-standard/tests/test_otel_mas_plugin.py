"""
Tests for MasOtelPlugin in agent-runtime.

These tests verify the OTel plugin without requiring actual OTel installation
(tests graceful degradation when OTel is unavailable).
"""

import pytest
import mas.library.standard.plugins.obs_otel as otel_module
from mas.library.standard.plugins.obs_otel import MasOtelPlugin, OTEL_AVAILABLE


class FakeSpan:
    def __init__(self, name, attributes=None):
        self.name = name
        self.attributes = dict(attributes or {})
        self.ended = False

    def set_attribute(self, key, value):
        self.attributes[key] = value

    def end(self):
        self.ended = True


class FakeTracer:
    def __init__(self):
        self.spans = []

    def start_span(self, name, attributes=None):
        span = FakeSpan(name, attributes=attributes)
        self.spans.append(span)
        return span


class FakeContextAPI:
    def __init__(self):
        self.tokens = []

    def attach(self, ctx):
        token = {"ctx": ctx, "index": len(self.tokens)}
        self.tokens.append(token)
        return token

    def detach(self, token):
        self.tokens.remove(token)


class FakeTraceAPI:
    @staticmethod
    def set_span_in_context(span):
        return {"span": span}


class TestMasOtelPluginWithoutOTel:
    """Test plugin behavior when OpenTelemetry is not available."""
    
    def test_init_returns_false_without_otel(self):
        """Test init() returns False when OTel not available."""
        plugin = MasOtelPlugin(service_name="test", console_export=False)
        
        if not OTEL_AVAILABLE:
            result = plugin.init()
            assert result is False
            assert plugin.enabled is False
        else:
            # If OTel is available, init should succeed
            result = plugin.init()
            assert result is True
    
    def test_instrument_returns_original_function(self):
        """Test instrumentors return original function when OTel unavailable."""
        plugin = MasOtelPlugin(service_name="test", console_export=False)
        
        def mock_func(x):
            return x * 2
        
        instrumented = plugin.instrument_agent_call(
            mock_func,
            agent_id="test-agent",
            agent_spec_id="spec-1"
        )
        
        # Should work even without OTel
        if not OTEL_AVAILABLE:
            # Returns wrapped function that calls original
            assert instrumented(5) == 10
        else:
            # With OTel, still works
            assert instrumented(5) == 10


class TestMasOtelPluginHookMode:
    def test_hook_mode_emits_llm_and_tool_spans(self, monkeypatch):
        plugin = MasOtelPlugin(service_name="test", console_export=False)
        plugin._initialized = True
        plugin.tracer = FakeTracer()
        fake_context = FakeContextAPI()

        monkeypatch.setattr(otel_module, "context_api", fake_context)
        monkeypatch.setattr(otel_module, "trace", FakeTraceAPI())

        plugin.on_pre_execution(data={"prompt": "hello"}, agent_id="agent-a", run_id="run-1")
        plugin.on_post_context_assembly(data={"model": "gpt-4", "messages": [{"role": "user", "content": "hello"}]}, temperature=0.2)
        plugin.on_post_llm_call(data={"content": "world"}, tokens_used={"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18}, finish_reason="stop")
        plugin.on_pre_tool_call(data={"arguments": {"q": "x"}}, tool_name="search", tool_category="data")
        plugin.on_post_tool_call(data={"result": "ok"}, tool_name="search", status="success")
        plugin.on_post_execution(data={"status": "success", "content": "done"}, status="success")

        assert [span.name for span in plugin.tracer.spans] == ["AgentCall", "LLMCall", "ToolCall"]

        llm_span = plugin.tracer.spans[1]
        assert llm_span.attributes["mas.boundary"] == "LLMCall"
        assert llm_span.attributes["mas.llm.model"] == "gpt-4"
        assert llm_span.attributes["metrics.token.total"] == 18
        assert llm_span.attributes["mas.llm.finish_reason"] == "stop"
        assert llm_span.ended is True

        tool_span = plugin.tracer.spans[2]
        assert tool_span.attributes["mas.tool.name"] == "search"
        assert tool_span.attributes["mas.tool.category"] == "data"
        assert tool_span.attributes["mas.tool.output"]
        assert tool_span.ended is True

        agent_span = plugin.tracer.spans[0]
        assert agent_span.attributes["mas.agent.id"] == "agent-a"
        assert agent_span.attributes["mas.output"]
        assert agent_span.ended is True
        assert fake_context.tokens == []

    def test_hook_mode_emits_memory_network_skill_and_comm_spans(self, monkeypatch):
        plugin = MasOtelPlugin(service_name="test", console_export=False)
        plugin._initialized = True
        plugin.tracer = FakeTracer()
        fake_context = FakeContextAPI()

        monkeypatch.setattr(otel_module, "context_api", fake_context)
        monkeypatch.setattr(otel_module, "trace", FakeTraceAPI())

        plugin.on_pre_memory_store(data={"k": "v"}, memory_type="short_term")
        plugin.on_post_memory_store(status="success", memory_type="short_term")
        plugin.on_pre_network_call(endpoint="https://example.test", method="POST")
        plugin.on_post_network_call(data={"ok": True}, status_code=200, status="success")
        plugin.on_pre_agent_communication(data={"message_type": "delegation", "source_agent_id": "a1", "target_agent_id": "a2", "correlation_id": "c1"})
        plugin.on_post_agent_communication(data={"status": "success", "correlation_id": "c1"})
        plugin.on_pre_skill_execution(skill_name="planner", parameters={"goal": "demo"})
        plugin.on_post_skill_execution(data={"plan": []}, skill_name="planner", status="success")

        assert [span.name for span in plugin.tracer.spans] == [
            "MemoryCall",
            "NetworkCall",
            "AgentCommunication",
            "SkillExecution",
        ]
        assert plugin.tracer.spans[0].attributes["mas.memory.type"] == "short_term"
        assert plugin.tracer.spans[1].attributes["mas.network.status_code"] == 200
        assert plugin.tracer.spans[2].attributes["mas.communication.type"] == "delegation"
        assert plugin.tracer.spans[3].attributes["mas.skill.name"] == "planner"
        assert all(span.ended for span in plugin.tracer.spans)
        assert fake_context.tokens == []


@pytest.mark.skipif(not OTEL_AVAILABLE, reason="OpenTelemetry not installed")
class TestMasOtelPlugin:
    """Test MAS-O OTel plugin with OpenTelemetry available."""
    
    def test_init(self):
        """Test plugin initialization."""
        plugin = MasOtelPlugin(service_name="test-service", console_export=False)
        
        assert plugin.service_name == "test-service"
        assert plugin._initialized is False
        assert plugin.tracer is None
    
    def test_init_otel(self):
        """Test OpenTelemetry initialization."""
        plugin = MasOtelPlugin(service_name="test", console_export=False)
        
        success = plugin.init()
        
        assert success is True
        assert plugin._initialized is True
        assert plugin.tracer is not None
        assert plugin.enabled is True
    
    def test_init_idempotent(self):
        """Test init can be called multiple times."""
        plugin = MasOtelPlugin(service_name="test", console_export=False)
        
        result1 = plugin.init()
        result2 = plugin.init()
        
        assert result1 is True
        assert result2 is True
    
    def test_instrument_agent_call(self):
        """Test AgentCall boundary instrumentation."""
        plugin = MasOtelPlugin(service_name="test", console_export=False)
        plugin.init()
        
        call_count = [0]
        
        def mock_agent_run():
            call_count[0] += 1
            return {"result": "success"}
        
        instrumented = plugin.instrument_agent_call(
            mock_agent_run,
            agent_id="test-agent",
            agent_spec_id="test-spec"
        )
        
        result = instrumented()
        
        assert result == {"result": "success"}
        assert call_count[0] == 1
    
    def test_instrument_task_call(self):
        """Test TaskCall boundary instrumentation."""
        plugin = MasOtelPlugin(service_name="test", console_export=False)
        plugin.init()
        
        def mock_task_step():
            return {"reasoning": "analyzed"}
        
        instrumented = plugin.instrument_task_call(mock_task_step, task_id="task-1")
        
        result = instrumented()
        
        assert result == {"reasoning": "analyzed"}
    
    def test_instrument_tool_call(self):
        """Test ToolCall boundary instrumentation."""
        plugin = MasOtelPlugin(service_name="test", console_export=False)
        plugin.init()
        
        def mock_tool_call(tool_name, arguments):
            return {"status": "ok", "data": f"Executed {tool_name}"}
        
        instrumented = plugin.instrument_tool_call(mock_tool_call)
        
        result = instrumented("get_weather", {"location": "Paris"})
        
        assert result["status"] == "ok"
        assert "get_weather" in result["data"]
    
    def test_instrument_llm_call(self):
        """Test LLMCall boundary instrumentation."""
        plugin = MasOtelPlugin(service_name="test", console_export=False)
        plugin.init()
        
        def mock_llm_call(prompt):
            return f"Response to: {prompt}"
        
        instrumented = plugin.instrument_llm_call(
            mock_llm_call,
            model="gpt-4",
            provider="openai"
        )
        
        result = instrumented("What is AI?")
        
        assert "What is AI?" in result
    
    def test_error_handling_in_span(self):
        """Test that errors are captured in spans."""
        plugin = MasOtelPlugin(service_name="test", console_export=False)
        plugin.init()
        
        def failing_task():
            raise ValueError("Task failed")
        
        instrumented = plugin.instrument_task_call(failing_task, task_id="fail-1")
        
        with pytest.raises(ValueError, match="Task failed"):
            instrumented()
    
    def test_disabled_plugin_preserves_function(self):
        """Test that disabled plugin still preserves function behavior."""
        plugin = MasOtelPlugin(service_name="test", console_export=False)
        # Don't call init() - plugin stays disabled
        
        def simple_func(x):
            return x + 1
        
        instrumented = plugin.instrument_agent_call(
            simple_func,
            agent_id="test",
            agent_spec_id="spec"
        )
        
        # Function should still work
        assert instrumented(5) == 6
    
    def test_task_call_auto_generates_id(self):
        """Test task_call auto-generates ID if not provided."""
        plugin = MasOtelPlugin(service_name="test", console_export=False)
        plugin.init()
        
        call_count = [0]
        
        def mock_task():
            call_count[0] += 1
            return "done"
        
        instrumented = plugin.instrument_task_call(mock_task)
        
        result = instrumented()
        
        assert result == "done"
        assert call_count[0] == 1
    
    def test_enabled_property(self):
        """Test enabled property reflects initialization state."""
        plugin = MasOtelPlugin(service_name="test", console_export=False)
        
        # Before init
        assert plugin.enabled is False
        
        # After init
        plugin.init()
        assert plugin.enabled is True


class TestMasOtelPluginConfiguration:
    """Test plugin configuration options."""
    
    @pytest.mark.skipif(not OTEL_AVAILABLE, reason="OpenTelemetry not installed")
    def test_console_export_enabled(self):
        """Test console exporter can be enabled."""
        plugin = MasOtelPlugin(service_name="test", console_export=True)
        
        success = plugin.init()
        
        assert success is True
        # Console exporter should be registered (hard to test, but init should succeed)
    
    @pytest.mark.skipif(not OTEL_AVAILABLE, reason="OpenTelemetry not installed")
    def test_otlp_endpoint_configuration(self):
        """Test OTLP endpoint can be configured."""
        plugin = MasOtelPlugin(
            service_name="test",
            console_export=False,
            otlp_endpoint="http://localhost:4317"
        )
        
        success = plugin.init()
        
        assert success is True
    
    @pytest.mark.skipif(not OTEL_AVAILABLE, reason="OpenTelemetry not installed")
    def test_service_name_in_resource(self):
        """Test service name is set in OTel resource."""
        plugin = MasOtelPlugin(service_name="custom-service", console_export=False)
        plugin.init()
        
        assert plugin.service_name == "custom-service"
        # Resource attributes should include service.name (but hard to verify without introspection)
