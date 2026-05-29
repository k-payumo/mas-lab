"""CLI entry points for mas-lab tutorial."""

from __future__ import annotations

from pathlib import Path

import click


@click.group("tutorial")
def tutorial_cli():
    """Interactive tutorial runner — CLI, TUI, or web."""
    pass


@tutorial_cli.command("run")
@click.argument("scenario", type=click.Path(exists=True))
@click.option("--mode", type=click.Choice(["cli", "web", "tui"]), default="cli", help="Renderer mode")
@click.option("--port", type=int, default=8090, help="Web server port (web mode only)")
@click.option("--no-exec", is_flag=True, help="Disable live command execution (use cache only)")
@click.option("--auto", is_flag=True, help="Auto-advance through steps (cli mode)")
def run_tutorial(scenario: str, mode: str, port: int, no_exec: bool, auto: bool):
    """Run an interactive tutorial from a YAML scenario file."""
    from mas.lab.tutorial.engine import TutorialEngine
    from mas.lab.tutorial.schema import Scenario

    sc = Scenario.from_yaml(Path(scenario))
    with TutorialEngine(sc, live_exec=not no_exec, scenario_dir=Path(scenario).resolve().parent) as engine:
        if mode == "cli":
            from mas.lab.tutorial.cli_renderer import CLIRenderer
            renderer = CLIRenderer(engine, auto_advance=auto)
            renderer.run()

        elif mode == "web":
            from mas.lab.tutorial.web_server import serve
            serve(scenario, host="127.0.0.1", port=port, live_exec=not no_exec)

        elif mode == "tui":
            from mas.lab.tutorial.tui_renderer import run_tui
            run_tui(engine)


@tutorial_cli.command("export")
@click.argument("scenario", type=click.Path(exists=True))
@click.option("--out", "-o", type=click.Path(), default=None,
              help="Output HTML file path (default: <scenario_stem>.html next to the YAML)")
@click.option("--mode", type=click.Choice(["interactive", "article"]),
              default="interactive", show_default=True,
              help="interactive = full SPA with sidebar; article = scrollable read-only page")
def export_tutorial(scenario: str, out: str | None, mode: str) -> None:
    """Export a tutorial scenario as a self-contained offline HTML file.

    The generated file embeds all content (no server required) and works
    directly from a local filesystem or a static hosting service such as
    GitHub Pages.  In interactive mode the Run buttons require a live server;
    all other navigation is purely client-side.
    """
    from mas.lab.tutorial.engine import TutorialEngine
    from mas.lab.tutorial.schema import Scenario

    sc = Scenario.from_yaml(Path(scenario))
    with TutorialEngine(sc, live_exec=False) as engine:
        engine.exec_mode = "offline"

        if mode == "interactive":
            from mas.lab.tutorial.web_renderer import generate_index_html
            html = generate_index_html(engine)
        else:
            from mas.lab.tutorial.article_renderer import generate_article_html
            html = generate_article_html(engine)

    out_path = Path(out) if out else Path(scenario).with_suffix(".html")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html, encoding="utf-8")
    click.echo(
        click.style("✓ Exported", fg="green")
        + f" {out_path}  ({len(html):,} bytes, mode={mode})"
    )


@tutorial_cli.command("batch-export")
@click.argument("scenarios_dir", type=click.Path(exists=True, file_okay=False))
@click.option("--out-dir", "-o", type=click.Path(), default=None,
              help="Output directory (default: same as scenarios_dir)")
@click.option("--mode", type=click.Choice(["interactive", "article"]),
              default="interactive", show_default=True)
def batch_export(scenarios_dir: str, out_dir: str | None, mode: str) -> None:
    """Export all *.yaml scenario files in a directory as HTML."""
    from pathlib import Path as _Path
    src = _Path(scenarios_dir)
    dst = _Path(out_dir) if out_dir else src
    dst.mkdir(parents=True, exist_ok=True)
    yamls = sorted(src.glob("*.yaml"))
    if not yamls:
        click.echo(click.style("⚠ No .yaml files found", fg="yellow") + f" in {src}")
        return
    for yaml_path in yamls:
        out_path = dst / yaml_path.with_suffix(".html").name
        from click.testing import CliRunner
        runner = CliRunner()
        result = runner.invoke(export_tutorial, [str(yaml_path), "--out", str(out_path), "--mode", mode])
        click.echo(result.output.rstrip())


@tutorial_cli.command("outline")
@click.argument("scenario", type=click.Path(exists=True))
def show_outline(scenario: str):
    """Display the scenario outline."""
    from mas.lab.tutorial.engine import TutorialEngine
    from mas.lab.tutorial.schema import Scenario

    sc = Scenario.from_yaml(Path(scenario))
    engine = TutorialEngine(sc, live_exec=False)

    click.echo(f"\n  {click.style(sc.title, bold=True)}")
    click.echo(f"  {sc.description or ''}\n")

    for sec in engine.outline():
        click.echo(f"  § {sec['id']}: {sec['title']} ({sec['step_count']} steps)")
        for step in sec["steps"]:
            click.echo(f"      [{step['type']}] {step['title']}")
    click.echo()


@tutorial_cli.command("validate")
@click.argument("scenario", type=click.Path(exists=True))
def validate_scenario(scenario: str):
    """Validate a scenario YAML file."""
    from mas.lab.tutorial.schema import Scenario

    try:
        sc = Scenario.from_yaml(Path(scenario))
        total_steps = sum(len(s.steps) for s in sc.sections)
        click.echo(click.style("✓ Valid", fg="green") + f" — {sc.title} ({len(sc.sections)} sections, {total_steps} steps)")
    except Exception as e:
        click.echo(click.style("✗ Invalid", fg="red") + f" — {e}")
        raise SystemExit(1)
