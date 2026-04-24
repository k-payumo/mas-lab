---
id: "ndm_query"
name: "NDM Query Agent"
flavour: "local"
description: "Validates and executes AQL queries against NDM schema"
prompts:
  system: "../prompts/ndm_query.yaml"

config:
  log_level: "INFO"

components:
  - module: "mas.runtime.llamaindex_tools_plugin"
    class_name: "LlamaIndexToolPlugin"
    params:
      tool_factory: "aether_mas.skills.ndm_query_validation.get_ndm_validation_tools"
