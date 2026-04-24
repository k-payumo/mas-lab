---
id: "test_planner"
name: "Aether Test Planner"
flavour: "local"
description: "Generates test plans for network changes using A2A queries"
skills_dir: "../skills"
prompts: 
  system: "../prompts/test_planner.yaml"

config:
  log_level: "INFO"
  tenant_id: "default_tenant"

components:
  - module: "mas.runtime.skill_plugin"
    class_name: "SkillPlugin"
    params:
      skills_dir: "../skills"



  # Custom tool bridging via a generic Python function loader could be added here
  # For now, we rely on the runtime's ability to load tools from a module if supported,
  # or we might need to genericize 'get_test_planner_tools' into a declarative 'ToolPlugin' configuration.
  
  - module: "mas.runtime.llamaindex_tools_plugin"
    class_name: "LlamaIndexToolPlugin"
    params:
      tool_factory: "aether_mas.skills.test_planner_tools.get_test_planner_tools"
      tool_factory_kwargs:
        tenant_id: "default_tenant"

    params: {}

# Tools are ideally defined declaratively too. For this migration, 
# we acknowledge that 'ask_network_query_agent' and 'final_answer' need to be provided.
# A future 'PythonModuleToolPlugin' could load them from 'aether_mas.skills.test_planner_tools'.
