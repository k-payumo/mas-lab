---
id: "assistant"
name: "User Assistant"
flavour: "local"
description: "General purpose assistant for interacting with users"
prompts: 
  system: "../prompts/assistant.yaml"

config:
  log_level: "INFO"

components:
  - module: "mas.runtime.llamaindex_tools_plugin"
    class_name: "LlamaIndexToolPlugin"
    params:
      tool_factory: "aether_mas.skills.assistant_tools.get_assistant_tools"
