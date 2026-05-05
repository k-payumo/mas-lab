"""Orchestration and workflow controller for MAS Framework.

``mas-ctl`` is the orchestration layer on top of ``agent-runtime``.  It owns:

- **MasRuntime** — wires multiple AgentRuntime instances together into a MAS
  (bus, middleware, main-loop, telemetry).
- **execute_run_mas** — high-level entry point that handles env, flavour,
  patches, run sessions, and tee-logging before dispatching to MasRuntime.
- **mas-ctl CLI** — ``run-mas``, ``flavour``, ``infra``, ``secrets``,
  ``benchmark``, ``bench`` subcommands.

Programmatic entry points::

    # High-level (recommended): handles .env, flavour, patches, run sessions.
    from mas.ctl._runner import execute_run_mas

    exit_code = execute_run_mas(
        manifest="cognitive-mas/examples/sre-triage/mas.yaml",
        prompt="Payment service P95 latency spiked to 4.2 s",
        flavour="local",
    )

    # Low-level: direct runtime construction.
    from mas.runtime.runtime import MasRuntime

    runtime = MasRuntime(config, "path/to/mas.yaml", flavour=flavour_obj)
    result  = runtime.run(prompt="Your question")

CLI entry point: ``mas-ctl run-mas``
"""

__version__ = "0.1.0"

__all__ = ["__version__"]
