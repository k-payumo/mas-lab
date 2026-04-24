---
id: "test_executor"
name: "Test Executor"
flavour: "local"
description: "Executes network tests and validates results"
prompts:
  system: "../prompts/test_executor.yaml"

config:
  log_level: "INFO"

components:
  - module: "mas.runtime.llamaindex_tools_plugin"
    class_name: "LlamaIndexToolPlugin"
    params:
      tool_factory: "aether_mas.skills.test_executor_tools.get_test_executor_tools"
