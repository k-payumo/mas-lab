"""Tests demonstrating mock contract usage for runtime orchestration."""

import pytest
from mocks import (
    MockModelContract,
    MockLLMContract,
    MockToolContract,
    MockToolProvider,
    MockDPContract,
    MockContextManagerContract,
)


class TestMockLLMContract:
    """Test MockLLMContract."""
    
    def test_model_returns_predefined_responses(self):
        """Test model returns responses in sequence."""
        model = MockModelContract(responses=["First", "Second", "Third"])
        
        messages = [{"role": "user", "content": "Hello"}]
        
        assert model.generate(messages) == "First"
        assert model.generate(messages) == "Second"
        assert model.generate(messages) == "Third"
        assert model.generate(messages) == "First"  # Cycles
    
    def test_model_records_call_history(self):
        """Test model records all calls."""
        model = MockModelContract()
        
        model.generate([{"role": "user", "content": "Test"}], temperature=0.5)
        model.generate([{"role": "user", "content": "Test2"}], max_tokens=1000)
        
        assert len(model.call_history) == 2
        assert model.call_history[0]["temperature"] == 0.5
        assert model.call_history[1]["max_tokens"] == 1000
    
    def test_llm_contract_wrapper(self):
        """Test LLM contract wrapper."""
        model = MockModelContract(responses=["Response"])
        llm = MockLLMContract(model=model)
        
        result = llm.chat([{"role": "user", "content": "Hi"}])
        assert result == "Response"
        assert model.call_count == 1


class TestMockToolContract:
    """Test MockToolContract."""
    
    def test_tool_returns_predefined_results(self):
        """Test tool returns results in sequence."""
        tool = MockToolContract(
            name="calculator",
            results=[42, 100, 256]
        )
        
        assert tool.execute(operation="add") == 42
        assert tool.execute(operation="multiply") == 100
        assert tool.execute(operation="power") == 256
        assert tool.execute() == 42  # Cycles
    
    def test_tool_records_calls(self):
        """Test tool records call parameters."""
        tool = MockToolContract(name="search")
        
        tool.execute(query="python", limit=10)
        tool.execute(query="rust")
        
        assert len(tool.call_history) == 2
        assert tool.call_history[0]["query"] == "python"
        assert tool.call_history[0]["limit"] == 10
        assert tool.call_history[1]["query"] == "rust"
    
    def test_tool_can_fail(self):
        """Test tool can simulate failures."""
        tool = MockToolContract(name="faulty", should_fail=True)
        
        with pytest.raises(RuntimeError, match="Mock tool faulty failed"):
            tool.execute()
    
    def test_tool_provider(self):
        """Test tool provider manages multiple tools."""
        tool1 = MockToolContract(name="calc")
        tool2 = MockToolContract(name="search")
        
        provider = MockToolProvider(tools=[tool1, tool2])
        
        assert provider.list_tools() == ["calc", "search"]
        assert provider.get_tool("calc") is tool1
        assert len(provider.get_schemas()) == 2


class TestMockDPContract:
    """Test MockDPContract."""
    
    def test_dp_executes_steps(self):
        """Test DP executes multiple steps."""
        dp = MockDPContract(
            name="test_dp",
            num_steps=3,
            responses=["Think", "Act", "Done"]
        )
        
        state = {"messages": [{"role": "user", "content": "Task"}], "metadata": {}}
        
        # Step 1
        state = dp.execute(state)
        assert len(state["messages"]) == 2
        assert state["messages"][1]["content"] == "Think"
        assert not dp.is_complete(state)
        
        # Step 2
        state = dp.execute(state)
        assert state["messages"][-1]["content"] == "Act"
        
        # Step 3
        state = dp.execute(state)
        assert state["messages"][-1]["content"] == "Done"
        assert dp.is_complete(state)
    
    def test_dp_records_execution_history(self):
        """Test DP records execution history."""
        dp = MockDPContract(num_steps=2)
        state = {"messages": [], "metadata": {}}
        
        dp.execute(state, param="value1")
        dp.execute(state, param="value2")
        
        assert len(dp.execution_history) == 2
        assert dp.execution_history[0]["step"] == 0
        assert dp.execution_history[1]["kwargs"]["param"] == "value2"
    
    def test_dp_can_fail_at_step(self):
        """Test DP can simulate failure at specific step."""
        dp = MockDPContract(num_steps=5, should_fail_at=2)
        state = {"messages": [], "metadata": {}}
        
        dp.execute(state)  # Step 0: OK
        dp.execute(state)  # Step 1: OK
        
        with pytest.raises(RuntimeError, match="failed at step 2"):
            dp.execute(state)  # Step 2: FAIL


class TestMockContextManagerContract:
    """Test MockContextManagerContract."""
    
    def test_cm_trims_messages_fifo(self):
        """Test CM trims old messages (FIFO)."""
        cm = MockContextManagerContract(max_messages=3, trim_strategy="fifo")
        
        messages = [
            {"role": "system", "content": "System"},
            {"role": "user", "content": "1"},
            {"role": "assistant", "content": "2"},
            {"role": "user", "content": "3"},
            {"role": "assistant", "content": "4"},
        ]
        
        trimmed = cm.assemble(messages)
        
        # Should keep system + 2 most recent
        assert len(trimmed) == 3
        assert trimmed[0]["content"] == "System"
        assert trimmed[1]["content"] == "3"
        assert trimmed[2]["content"] == "4"
    
    def test_cm_trims_messages_lifo(self):
        """Test CM keeps most recent messages (LIFO)."""
        cm = MockContextManagerContract(max_messages=3, trim_strategy="lifo")
        
        messages = [
            {"role": "system", "content": "System"},
            {"role": "user", "content": "1"},
            {"role": "assistant", "content": "2"},
            {"role": "user", "content": "3"},
            {"role": "assistant", "content": "4"},
        ]
        
        trimmed = cm.assemble(messages)
        
        # Should keep 3 most recent
        assert len(trimmed) == 3
        assert trimmed[0]["content"] == "2"
        assert trimmed[-1]["content"] == "4"
    
    def test_cm_no_trim_when_under_limit(self):
        """Test CM doesn't trim when under limit."""
        cm = MockContextManagerContract(max_messages=10)
        
        messages = [
            {"role": "user", "content": "1"},
            {"role": "assistant", "content": "2"},
        ]
        
        trimmed = cm.assemble(messages)
        assert len(trimmed) == 2
        assert cm.trim_count == 0
    
    def test_cm_tracks_statistics(self):
        """Test CM tracks usage statistics."""
        cm = MockContextManagerContract(max_messages=2)
        
        messages = [{"role": "user", "content": str(i)} for i in range(5)]
        
        cm.assemble(messages)
        cm.assemble(messages)
        
        stats = cm.get_stats()
        assert stats["assemble_count"] == 2
        assert stats["trim_count"] == 2
        assert stats["max_messages"] == 2


class TestIntegratedMocking:
    """Test using multiple mocks together."""
    
    def test_dp_with_mocked_llm_and_tools(self):
        """Test DP execution with mocked dependencies."""
        # Setup mocks
        model = MockModelContract(responses=[
            "I need to use the calculator",
            "The answer is 42"
        ])
        llm = MockLLMContract(model=model)
        
        tool = MockToolContract(name="calculator", results=[42])
        provider = MockToolProvider(tools=[tool])
        
        dp = MockDPContract(num_steps=2, responses=[
            "Thinking...",
            "Final answer"
        ])
        
        # Execute
        state = {"messages": [{"role": "user", "content": "What is 6*7?"}], "metadata": {}}
        
        # Step 1: DP thinks
        state = dp.execute(state)
        assert "Thinking" in state["messages"][-1]["content"]
        
        # Simulate LLM call
        llm_response = llm.chat(state["messages"])
        assert "calculator" in llm_response
        
        # Simulate tool call
        result = tool.execute(operation="multiply", a=6, b=7)
        assert result == 42
        
        # Step 2: DP concludes
        state = dp.execute(state)
        assert "Final answer" in state["messages"][-1]["content"]
        
        # Verify all mocks were used
        assert model.call_count == 1
        assert tool.call_count == 1
        assert dp.current_step == 2
