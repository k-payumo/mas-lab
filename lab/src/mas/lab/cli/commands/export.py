"""Click wrapper for ``mas-lab export``."""
from __future__ import annotations

import json
from pathlib import Path

import click

try:
    import yaml as _yaml
except ImportError:
    _yaml = None  # type: ignore


@click.command("export")
@click.argument("app", type=Path, required=False, default=None, metavar="APP")
@click.option("--schema", default=None,
              help="Target external schema: oasf | agentcard | agentspec. "
                   "Omit to list available schemas.")
@click.option("--format", "fmt",
              type=click.Choice(["json", "yaml"]), default="json", show_default=True,
              help="Output file format.")
@click.option("-o", "--output", type=Path, default=None,
              help="Write output to file (default: stdout).")
@click.option("--url", default="",
              help="Deployed agent endpoint URL (required for agentcard, used by oasf).")
@click.option("--workflow", type=Path, default=None,
              help="Path to a kind: Workflow YAML for skill enrichment.")
@click.option("--list", "list_schemas", is_flag=True, default=False,
              help="List all registered schemas and exit.")
def export_cmd(app: Path | None, schema: str | None, fmt: str,
               output: Path | None, url: str, workflow: Path | None,
               list_schemas: bool) -> None:
    """Convert mas-framework manifests to an external schema (oasf, agentcard, agentspec)."""
    from mas.runtime.converters import ConverterRegistry

    if list_schemas:
        summary = ConverterRegistry.summary()
        if not summary:
            click.echo("No converters registered.")
            raise SystemExit(0)
        click.echo("Available schemas:\n")
        for sid, info in summary.items():
            imp = " (import supported)" if info["supports_import"] else ""
            click.echo(f"  {sid:<14} v{info['schema_version']}  {info['description']}{imp}")
        raise SystemExit(0)

    if not schema:
        click.echo("❌  --schema is required. Use --list to see available schemas.")
        raise SystemExit(1)

    converter_cls = ConverterRegistry.get(schema)
    if converter_cls is None:
        known = ", ".join(ConverterRegistry.list_schemas()) or "none registered"
        click.echo(f"❌  Unknown schema {schema!r}. Known: {known}")
        raise SystemExit(1)

    if not app or not app.exists():
        click.echo(f"❌  App manifest not found: {app}")
        raise SystemExit(1)

    if _yaml is None:
        click.echo("❌  PyYAML is required: uv add pyyaml")
        raise SystemExit(1)

    manifest: dict = _yaml.safe_load(app.read_text())

    workflows: list[dict] = []
    if workflow and workflow.exists():
        workflows.append(_yaml.safe_load(workflow.read_text()))
    elif manifest.get("kind") == "App":
        base_wf = manifest.get("spec", {}).get("baseline_workflow")
        if base_wf:
            wf_path = app.parent / base_wf
            if wf_path.exists():
                workflows.append(_yaml.safe_load(wf_path.read_text()))
    elif manifest.get("kind") == "Workflow":
        workflows.append(manifest)

    converter = converter_cls()
    result: dict = converter.export(manifest, url=url, workflows=workflows)

    if fmt == "json":
        serialised = json.dumps(result, indent=2, ensure_ascii=False)
    else:
        serialised = _yaml.dump(result, allow_unicode=True, sort_keys=False)

    if output:
        output.write_text(serialised)
        click.echo(f"✓ Exported {schema} to {output}")
    else:
        click.echo(serialised)

    raise SystemExit(0)
