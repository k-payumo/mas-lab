"""Click commands for ``mas-lab services`` — start/stop/status of declared services.

Two modes:

**Workspace services** (``config/services/<name>.yaml``):
    Profile ``local``  → Docker Compose via :class:`CatalogueRegistry`
    Profile ``prod``   → ``kubectl port-forward`` via :class:`KubeForwardRegistry`

    Examples::

        mas-lab services start neo4j                       # local (docker-compose)
        mas-lab services start neo4j --profile prod        # prod (kubectl port-forward)
        mas-lab services start --all                       # all config/services/, local
        mas-lab services start --all --profile prod        # all config/services/, prod
        mas-lab services stop neo4j --profile prod
        mas-lab services status                            # all workspace services

**Experiment services** (``<experiment>/infra/services.yaml``):
    Legacy path — used for OTel collector and similar experiment-scoped services.

    Examples::

        mas-lab services start --experiment mas-ctl/examples/trip-planner/mas-experiment.yaml
        mas-lab services status --experiment ...yaml
        mas-lab services stop --experiment ...yaml
"""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import click

if TYPE_CHECKING:
    from mas.lab.services.registry import CatalogueRegistry, KubeForwardRegistry


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _load_manager(experiment: Path | None, output_dir: Path | None = None) -> "ServiceManager":
    """Return a ServiceManager for experiment-level services.yaml."""
    from mas.lab.benchmark.service_manager import ServiceManager

    _out = output_dir or Path("output/benchmark")
    template_vars = {"output_dir": str(_out.resolve())}

    if experiment:
        services_yaml = Path(experiment).parent / "infra" / "services.yaml"
    else:
        services_yaml = Path("infra/services.yaml")

    return ServiceManager(services_yaml=services_yaml, template_vars=template_vars)


def _get_registry(profile: str) -> "CatalogueRegistry | KubeForwardRegistry":
    """Return the registry appropriate for the given profile."""
    if profile == "prod":
        from mas.lab.services import KubeForwardRegistry
        return KubeForwardRegistry()
    from mas.lab.services import CatalogueRegistry
    return CatalogueRegistry()


# ---------------------------------------------------------------------------
# CLI group
# ---------------------------------------------------------------------------

@click.group("services")
def services_cmd() -> None:
    """Manage services — workspace (local/prod profiles) or experiment-scoped."""


# ---------------------------------------------------------------------------
# start
# ---------------------------------------------------------------------------

@services_cmd.command("start")
@click.option(
    "--experiment", "-e", type=Path, default=None,
    help="Path to the experiment YAML (locates infra/services.yaml next to it).",
)
@click.option(
    "--service", "-s", "service_name", default=None,
    help="Name of a single workspace service to start.",
)
@click.option(
    "--all", "start_all", is_flag=True, default=False,
    help="Start all workspace services declared in config/services/.",
)
@click.option(
    "--profile", "-p", default="local", show_default=True,
    type=click.Choice(["local", "prod"], case_sensitive=False),
    help="'local' uses Docker Compose; 'prod' uses kubectl port-forward.",
)
@click.option(
    "--output-dir", type=Path, default=None,
    help="Output dir used for {output_dir} template (experiment mode).",
)
def start_cmd(
    experiment: Path | None,
    service_name: str | None,
    start_all: bool,
    profile: str,
    output_dir: Path | None,
) -> None:
    """Start services.

    Without --experiment: start workspace service(s) from config/services/.
    With --experiment: start experiment-scoped services from infra/services.yaml.
    """
    if experiment:
        # --- experiment mode (legacy) ---
        mgr = _load_manager(experiment, output_dir)
        if not mgr.service_names:
            click.echo("No services found.")
            return
        targets = [service_name] if service_name else mgr.service_names
        for name in targets:
            ok = mgr.start(name)
            _print_result("start", name, ok)
        return

    # --- workspace registry mode ---
    reg = _get_registry(profile)
    if start_all:
        from mas.lab.services import list_workspace_services
        names = list_workspace_services()
        if not names:
            click.echo("No workspace services found in config/services/.")
            return
    elif service_name:
        names = [service_name]
    else:
        click.echo("Specify a service name or --all.")
        raise SystemExit(1)

    for name in names:
        if profile == "local":
            ok = reg.start_workspace(name)  # type: ignore[attr-defined]
            _print_result("start", name, ok)
        else:
            try:
                reg.start(name)
                _print_result("start", name, True)
            except RuntimeError as exc:
                click.echo(f"  ✗ {name}: {exc}", err=True)
                raise SystemExit(1) from None


# ---------------------------------------------------------------------------
# stop
# ---------------------------------------------------------------------------

@services_cmd.command("stop")
@click.option(
    "--experiment", "-e", type=Path, default=None,
    help="Path to the experiment YAML.",
)
@click.option(
    "--service", "-s", "service_name", default=None,
    help="Name of a single workspace service to stop.",
)
@click.option(
    "--all", "stop_all", is_flag=True, default=False,
    help="Stop all workspace services.",
)
@click.option(
    "--profile", "-p", default="local", show_default=True,
    type=click.Choice(["local", "prod"], case_sensitive=False),
    help="'local' uses Docker Compose; 'prod' uses kubectl port-forward.",
)
def stop_cmd(
    experiment: Path | None,
    service_name: str | None,
    stop_all: bool,
    profile: str,
) -> None:
    """Stop services."""
    if experiment:
        mgr = _load_manager(experiment)
        if not mgr.service_names:
            click.echo("No services found.")
            return
        targets = [service_name] if service_name else mgr.service_names
        for name in targets:
            ok = mgr.stop(name)
            _print_result("stop", name, ok)
        return

    reg = _get_registry(profile)
    if stop_all:
        from mas.lab.services import list_workspace_services
        names = list_workspace_services()
    elif service_name:
        names = [service_name]
    else:
        click.echo("Specify a service name or --all.")
        raise SystemExit(1)

    for name in names:
        if profile == "local":
            ok = reg.stop_workspace(name)  # type: ignore[attr-defined]
        else:
            ok = reg.stop(name)
        _print_result("stop", name, ok)


# ---------------------------------------------------------------------------
# status
# ---------------------------------------------------------------------------

@services_cmd.command("status")
@click.option(
    "--experiment", "-e", type=Path, default=None,
    help="Path to the experiment YAML.",
)
@click.option(
    "--service", "-s", "service_name", default=None,
    help="Check a single service (default: all).",
)
@click.option(
    "--profile", "-p", default=None,
    type=click.Choice(["local", "prod"], case_sensitive=False),
    help="Show only one profile. Omit to show both.",
)
def status_cmd(
    experiment: Path | None,
    service_name: str | None,
    profile: str | None,
) -> None:
    """Show running status and health of services."""
    if experiment:
        mgr = _load_manager(experiment)
        if not mgr.service_names:
            click.echo("No services found.")
            return
        statuses = mgr.status(service_name)
        _print_statuses(statuses)
        return

    # Workspace mode — show local and/or prod
    from mas.lab.services import list_workspace_services, CatalogueRegistry, KubeForwardRegistry
    names = [service_name] if service_name else list_workspace_services()

    profiles_to_show = [profile] if profile else ["local", "prod"]

    for p in profiles_to_show:
        reg = _get_registry(p)
        click.echo(f"\n[{p}]")
        for name in names:
            if p == "local":
                info = reg.status_workspace(name)  # type: ignore[attr-defined]
            else:
                info = reg.status(name)
            running = info.get("running", False)
            healthy = info.get("healthy")
            icon = "✅" if running else "🔴"
            health_str = ""
            if healthy is True:
                health_str = " (healthy)"
            elif healthy is False:
                health_str = " (unhealthy)"
            click.echo(f"  {icon} {name:<24} {'running' if running else 'stopped'}{health_str}")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _print_result(action: str, name: str, ok: bool) -> None:
    icon = "✅" if ok else "❌"
    click.echo(f"  {icon} {action} {name}")


def _print_statuses(statuses: dict) -> None:
    for name, info in statuses.items():
        running = info.get("running", False)
        healthy = info.get("healthy")
        icon = "✅" if running else "🔴"
        health_str = ""
        if healthy is True:
            health_str = " (healthy)"
        elif healthy is False:
            health_str = " (unhealthy)"
        click.echo(f"  {icon} {name:<24} {'running' if running else 'stopped'}{health_str}")
