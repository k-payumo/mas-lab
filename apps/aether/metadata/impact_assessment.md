---
id: "impact_assessment"
name: "Impact Assessor"
flavour: "local"
description: "Evaluates impact of network changes on services and users"
prompts:
  system: "../prompts/impact_assessment.yaml"

config:
  log_level: "INFO"

components:
  - module: "mas.runtime.llamaindex_tools_plugin"
    class_name: "LlamaIndexToolPlugin"
    params:
      tool_factory: "aether_mas.skills.impact_assessment_tools.get_impact_tools"
