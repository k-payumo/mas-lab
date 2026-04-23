# core

This directory is the execution kernel of agent-runtime.

What it does:

- models the agent loop and state transitions
- dispatches hooks in a deterministic order
- provides the plugin registry and the formal mealy-machine primitives

How to read it:

1. `base_agent.py` — minimal runtime shell used by `AgentRuntime`
2. `main_loop.py` — event-driven execution loop
3. `mealy_machine.py` — formal transition model
4. `mealy_composition.py` — composition of machines
5. `hooks.py` — named hook points
6. `hook_plane.py` — ordered hook execution and policy decisions
7. `plugin_registry.py` — registration and priority dispatch

Use this directory when you need to understand:

- how an agent run progresses
- where plugins are called
- how hook ordering and policy interception work
- where the layered design starts before contracts and plugins

Do not put application logic here.
This layer should stay framework-level and reusable.