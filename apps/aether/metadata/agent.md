---
id: "aether-assistant-v1"
name: "Aether Assistant"
flavour: "local"
description: "Standard Aether Agent using Semantic Runtime and Markdown Skills"
skills_dir: "./skills"
config:
  log_level: "INFO"
  
# Optional: Add extra plugins not included in 'local' flavour
components: []
---

# Aether Agent Manifest

This declarative configuration defines the agent composition.
It uses the `local` flavour which provides:
- Auth (Mock)
- Reasoning (Mock)
- Planning (Mock)
- Tools (Local)

And extends it with:
- **SkillPlugin**: Auto-loaded from `skills_dir: "./skills"` to provide RAG knowledge.

Run this agent using:
```bash
python -m aether_mas.runner --manifest AGENT.md
```
