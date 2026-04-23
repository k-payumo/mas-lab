"""contracts group — inspect machine-readable runtime contracts."""
from __future__ import annotations

import io
import json
import logging
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any

import click
import yaml


@click.group()
def group() -> None:
    """Inspect machine-readable MAS contracts."""


def _resolve_manifest(ctx: click.Context, manifest: str | None) -> Path:
    ws = ctx.obj.get("workspace")
    if manifest is None and ws and ws.found:
        resolved = ws.resolve_path("mas_ctl", "manifest")
        manifest = str(resolved) if resolved else None
    if manifest is None:
        manifest = "mas.yaml"
    return Path(manifest).resolve()


def _emit(data: dict[str, Any], output_format: str) -> None:
    if output_format == "yaml":
        click.echo(yaml.safe_dump(data, sort_keys=False))
    else:
        click.echo(json.dumps(data, indent=2))


def _serialize_workflow(workflow: Any) -> dict[str, Any]:
    return {
        "type": getattr(getattr(workflow, "flow_type", None), "value", getattr(workflow, "flow_type", None)),
        "entry": getattr(workflow, "entry", ""),
        "nodes": [
            {
                "id": node.id,
                "agent_id": node.agent_id,
                "role": getattr(node.role, "value", node.role),
                "delegates_to": list(node.delegates_to),
                "config": dict(node.config or {}),
            }
            for node in getattr(workflow, "nodes", [])
        ],
        "edges": [
            {
                "from": edge.from_node,
                "to": edge.to_node,
                "condition": edge.condition,
                "label": edge.label,
            }
            for edge in getattr(workflow, "edges", [])
        ],
        "context_schema": dict(getattr(workflow, "context_schema", {}) or {}),
    }


def _build_effective_view(manifest_path: Path, flavour_arg: str | None) -> dict[str, Any]:
    from mas.runtime.manifest.loaders.yaml_mas import YAMLMASLoader
    from mas.ctl._runner import (
        load_flavour_manifest,
        _merge_infra_refs_into_flavour,
    )
    from mas.runtime.workspace_config import WorkspaceConfig

    mas_manifest = YAMLMASLoader().load_mas(manifest_path)
    workflow = mas_manifest.ensure_workflow()
    flavour_obj = load_flavour_manifest(flavour_arg, manifest_path)

    # Resolve workspace-default infra_refs (same as execute_run_mas)
    ws = WorkspaceConfig.load(start=manifest_path.parent)
    ws_infra_refs = list(ws._data.get("infra_refs") or []) if ws else []
    if ws_infra_refs:
        flavour_obj = _merge_infra_refs_into_flavour(flavour_obj, ws_infra_refs, manifest_path)

    node_by_agent = {node.agent_id: node for node in workflow.nodes}
    agents = []
    for agent in mas_manifest.agents:
        node = node_by_agent.get(agent.agent_id)
        agents.append(
            {
                "id": agent.agent_id,
                "name": getattr(agent, "name", "") or agent.agent_id,
                "description": getattr(agent, "description", "") or "",
                "role": getattr(getattr(node, "role", None), "value", None),
                "delegates_to": list(getattr(node, "delegates_to", []) or []),
            }
        )

    effective: dict[str, Any] = {
        "manifest": {
            "path": str(manifest_path),
            "mas_id": mas_manifest.mas_id,
            "entry_agent": mas_manifest.entry_agent,
            "description": mas_manifest.description,
        },
        "agency": {
            "agents": agents,
        },
        "workflow": _serialize_workflow(workflow),
        "orchestration": {
            "main_loop": mas_manifest._raw.get("mas", {}).get("main_loop", "simple"),
            "main_loop_config": mas_manifest._raw.get("mas", {}).get("main_loop_config") or {},
        },
        "policy": {
            "declared": mas_manifest._raw.get("mas", {}).get("policy")
            or mas_manifest._raw.get("mas", {}).get("policies")
            or {},
            "enforcement_source": ["workflow", "policy"],
        },
    }

    if flavour_obj is not None:
        infra = getattr(flavour_obj, "infra", None)
        effective["flavour"] = {
            "name": flavour_obj.name,
            "description": flavour_obj.description,
            "llm": {
                "provider": flavour_obj.llm.provider,
                "model": flavour_obj.llm.model,
                "api_base": flavour_obj.llm.api_base,
                "api_key_env": flavour_obj.llm.api_key_env,
                "temperature": flavour_obj.llm.temperature,
                "max_tokens": flavour_obj.llm.max_tokens,
            },
            "skills": {
                "backend": flavour_obj.skills.backend,
                "embed_model": flavour_obj.skills.embed_model,
                "embed_api_base": flavour_obj.skills.embed_api_base,
                "embed_api_key_env": flavour_obj.skills.embed_api_key_env,
            },
            "agent_comm": {
                "protocol": flavour_obj.agent_comm.protocol,
                "mode": flavour_obj.agent_comm.mode,
                "emulation": flavour_obj.agent_comm.emulation,
                "agents": dict(flavour_obj.agent_comm.agents or {}),
            },
            "tools": {
                "mcp_enabled": flavour_obj.tools.mcp_enabled,
                "allowed": list(flavour_obj.tools.allowed),
            },
            "mocking": {"enabled": flavour_obj.mocking.enabled},
            "telemetry": {
                "backend": flavour_obj.telemetry.backend,
                "path": flavour_obj.telemetry.path,
            },
            "infra_refs": list(flavour_obj._raw.get("spec", {}).get("infra_refs", []) or []),
        }
        effective["infra"] = {
            "resolved": {
                "name": getattr(infra, "name", None),
                "kind": getattr(infra, "kind", None),
                "proxy": {
                    "api_base": getattr(getattr(infra, "proxy", None), "api_base", None),
                    "api_key_env": getattr(getattr(infra, "proxy", None), "api_key_env", None),
                },
                "models": {
                    "allowed": list(getattr(getattr(infra, "models", None), "allowed", []) or []),
                    "defaults": {
                        "llm": getattr(getattr(getattr(infra, "models", None), "defaults", None), "llm", None),
                        "embed": getattr(getattr(getattr(infra, "models", None), "defaults", None), "embed", None),
                    },
                },
                "mcp_servers": [
                    {
                        "id": server.id,
                        "url": server.url,
                        "transport": server.transport,
                        "name": server.name,
                    }
                    for server in getattr(infra, "mcp_servers", [])
                ],
                "tool_refs": {
                    tool_id: {"path": tool.path, "description": tool.description}
                    for tool_id, tool in getattr(infra, "tool_refs", {}).items()
                },
                "endpoints": {
                    endpoint_id: {
                        "url": endpoint.url,
                        "api_key_env": endpoint.api_key_env,
                        "mcp_server_id": endpoint.mcp_server_id,
                    }
                    for endpoint_id, endpoint in getattr(infra, "endpoints", {}).items()
                },
                "stores": {
                    store_id: {
                        "uri": store.uri,
                        "user": store.user,
                        "password_env": store.password_env,
                        "database": store.database,
                    }
                    for store_id, store in getattr(infra, "stores", {}).items()
                },
            }
        }

    try:
        from mas.ctl.contracts import load_contract_catalog

        previous_disable = logging.root.manager.disable
        try:
            logging.disable(logging.CRITICAL)
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                effective["contracts"] = load_contract_catalog(str(manifest_path))
        finally:
            logging.disable(previous_disable)
    except Exception as exc:
        effective["contracts"] = {"error": str(exc)}

    return effective


@group.command("show")
@click.argument("manifest", required=False, default=None, metavar="MANIFEST")
@click.option("--format", "output_format", type=click.Choice(["json", "yaml"]), default="json")
@click.pass_context
def show_cmd(ctx: click.Context, manifest: str | None, output_format: str) -> None:
    """Print the generic tool/model contract catalog for a MAS manifest."""
    manifest_path = _resolve_manifest(ctx, manifest)

    from mas.ctl.contracts import load_contract_catalog

    # This command is explicitly machine-readable. Suppress incidental loader
    # diagnostics so stdout remains valid JSON/YAML for downstream tooling.
    previous_disable = logging.root.manager.disable
    try:
        logging.disable(logging.CRITICAL)
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            catalog = load_contract_catalog(str(manifest_path))
    finally:
        logging.disable(previous_disable)
    _emit(catalog, output_format)
    sys.exit(0)


@group.command("effective")
@click.argument("manifest", required=False, default=None, metavar="MANIFEST")
@click.option("--flavour", "flavour_arg", default=None, metavar="NAME_OR_PATH")
@click.option("--format", "output_format", type=click.Choice(["json", "yaml"]), default="json")
@click.pass_context
def effective_cmd(
    ctx: click.Context,
    manifest: str | None,
    flavour_arg: str | None,
    output_format: str,
) -> None:
    """Print the effective MAS view derived from workflow, flavour, and infra."""
    manifest_path = _resolve_manifest(ctx, manifest)
    previous_disable = logging.root.manager.disable
    try:
        logging.disable(logging.CRITICAL)
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            effective = _build_effective_view(manifest_path, flavour_arg)
    finally:
        logging.disable(previous_disable)
    _emit(effective, output_format)
    sys.exit(0)