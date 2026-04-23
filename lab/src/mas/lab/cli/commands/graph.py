"""``mas-lab graph`` CLI — normalize trace → KG → validate → push to Neo4j.

These are the same *library functions* that the pipeline steps wrap.
Use the CLI for one-shot interactive work; use the pipeline steps for
reproducible benchmark pipelines.

Commands
--------
normalize   events.jsonl → kg.json
validate    kg.json → structural invariant report
push        kg.json → Neo4j (requires neo4j driver + credentials)

Examples::

    # Full flow on a raw trace
    mas-lab graph normalize runs/baseline/events.jsonl -o /tmp/kg.json

    # Run sanity checks
    mas-lab graph validate /tmp/kg.json

    # Push to Neo4j (reads NEO4J_URI / NEO4J_USER / NEO4J_PASSWORD from env)
    mas-lab graph push /tmp/kg.json

    # Combined: normalize + validate in one shot
    mas-lab graph normalize runs/baseline/events.jsonl --validate
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Optional

import click

from mas.lab.connections import resolve_neo4j_conn, resolve_clickhouse_conn


# ---------------------------------------------------------------------------
# Neo4j round-trip helpers
# ---------------------------------------------------------------------------

_JSON_PREFIX = "__json__:"  # must match neo4j_push._JSON_PREFIX


def _neo4j_deserialize(props: dict) -> dict:
    """Restore dict/list values that were serialized by the push step.

    The push step stores non-scalar values as ``'__json__:' + json.dumps(v)``
    so they survive Neo4j's property-value constraints.  This function strips
    the prefix and parses the JSON back to the original Python type.
    """
    out = {}
    for k, v in props.items():
        if isinstance(v, str) and v.startswith(_JSON_PREFIX):
            try:
                out[k] = json.loads(v[len(_JSON_PREFIX):])
            except (ValueError, TypeError):
                out[k] = v  # keep as-is if parsing fails
        else:
            out[k] = v
    return out


# ---------------------------------------------------------------------------
# session_id helpers
# ---------------------------------------------------------------------------

def _build_session_id(app_name: str, run_id: str, old_sid: str) -> str:
    """Return *old_sid* unchanged — canonical session_ids are always derived
    from the lab manifest via :func:`_session_id_from_lab`.

    ``app_name`` and ``run_id`` are kept as parameters for call-site
    compatibility; the old ``{app_name}-{run_id}`` format is no longer
    generated.  Callers must pass ``--session-id`` explicitly if the
    lab-manifest inference is unavailable.
    """
    return old_sid


def _patch_session_id(
    nodes: list, edges: list, old_sid: str, new_sid: str
) -> tuple:
    """Replace *old_sid* with *new_sid* in all sessionId/id fields.

    Updates:
    - every node/edge ``sessionId`` attribute (camelCase — post-denormalize)
    - the Session node ``id`` field (since Session.id == sessionId)
    """
    if old_sid == new_sid:
        return nodes, edges
    for n in nodes:
        if n.get("sessionId") == old_sid:
            n["sessionId"] = new_sid
        if n.get("node_type") == "Session" and n.get("id") == old_sid:
            n["id"] = new_sid
    for e in edges:
        if e.get("sessionId") == old_sid:
            e["sessionId"] = new_sid
    return nodes, edges


def _session_id_from_lab(trace_path: Path) -> Optional[str]:
    """Derive a hierarchical session_id from the nearest ``lab-config.yaml``.

    Walks up the directory tree from *trace_path* to find a ``lab-config.yaml``
    and reads ``lab.name``.  Then computes the structured session_id::

        {lab_name}/{path_relative_to_lab_root/output/}

    Convention: traces live at
    ``<lab_root>/output/<exp>/<scenario>/<item>/<run>/traces/``.

    Example::

        trace = .../trip-planner.lab/output/01-semantic-grouping/baseline/item1/r1/traces/events.jsonl
        →  trip-planner/01-semantic-grouping/baseline/item1/r1

    Returns ``None`` if no ``lab-config.yaml`` is found or the file is outside
    the expected ``<lab_root>/output/`` structure.
    """
    try:
        import yaml as _yaml  # type: ignore
    except ImportError:
        return None

    # Use absolute() without following symlinks — trace files may be symlinked
    # to a trace cache outside the lab directory (e.g. mas-data/trace-cache/).
    p = Path(trace_path)
    if not p.is_absolute():
        p = Path.cwd() / p

    # Walk up the directory tree looking for lab-config.yaml
    lab_root: Optional[Path] = None
    for parent in p.parents:
        if (parent / "lab-config.yaml").exists():
            lab_root = parent
            break
    if lab_root is None:
        return None

    # Read lab.name from the manifest
    try:
        with (lab_root / "lab-config.yaml").open(encoding="utf-8") as _f:
            _cfg = _yaml.safe_load(_f)
        lab_name = (_cfg or {}).get("lab", {}).get("name") or ""
    except Exception:
        lab_name = ""
    if not lab_name:
        lab_name = lab_root.name
        if lab_name.endswith(".lab"):
            lab_name = lab_name[:-4]

    # The run dir is the trace parent, skipping a ``traces/`` sub-directory
    run_dir = p.parent
    if run_dir.name == "traces":
        run_dir = run_dir.parent

    output_root = lab_root / "output"
    try:
        rel = run_dir.relative_to(output_root)
    except ValueError:
        return None

    return f"{lab_name}/{rel.as_posix()}"


def _check_ontology_vocab(nodes: list, edges: list) -> list:
    """Run all pre-ingest validation checks on post-denormalize nodes/edges.

    Called inline in push_cmd / ingest_cmd AFTER ``denormalize()`` has stamped
    ``block`` and ``layer`` on every node.  Returns a (possibly empty) list of
    violation strings.  The caller decides whether to abort or just warn.

    Raises RuntimeError if the MAS ontology TTL was not loaded successfully —
    running without the ontology index would silently skip type/casing checks
    and could let schema-drifted data reach Neo4j.
    """
    try:
        from mas.lab.graph.steps.validate_kg import (
            _ONT,
            check_block_vocabulary,
            check_layer_vocabulary,
            check_unknown_node_types,
            check_unknown_edge_types,
            check_session_connectivity,
        )
    except ImportError:
        return ["[ONTOLOGY_INDEX] mas-lab-graph not installed — cannot validate before ingest."]

    if not _ONT.loaded:
        return [
            "[ONTOLOGY_INDEX] mas-ontology.ttl could not be loaded from mas_ontology. "
            "Install mas-ontology in this environment before ingesting: "
            "uv pip install mas-ontology"
        ]

    violations: list = []
    for check_fn in (
        check_session_connectivity,
        check_unknown_node_types,
        check_unknown_edge_types,
        check_block_vocabulary,
        check_layer_vocabulary,
    ):
        _, vv = check_fn(nodes, edges)
        violations.extend(vv)
    return violations


@click.group("graph")
def graph_group() -> None:
    """Knowledge-Graph utilities: normalize traces, validate, push to Neo4j."""


# ---------------------------------------------------------------------------
# mas-lab graph normalize
# ---------------------------------------------------------------------------

@graph_group.command("normalize")
@click.argument("trace_file", type=click.Path(exists=True, dir_okay=False))
@click.option(
    "--output", "-o",
    default=None,
    help="Output kg.json path. Default: next to TRACE_FILE.",
)
@click.option(
    "--ontology-path", "ontology_path",
    default=None,
    help="Path to mas-ontology.ttl. Default: auto-resolved.",
)
@click.option(
    "--run-id",
    default=None,
    help="Override run identifier. Default: derived from file path.",
)
@click.option(
    "--session-id", "session_id",
    default=None,
    help="Override session identifier (default: derived from lab manifest). "
         "Use to give the session a meaningful name, e.g. "
         "'trip-planner/01-semantic-grouping/baseline/item1/r1'. Single-run traces only.",
)
@click.option(
    "--dry-run", is_flag=True,
    help="Dump nodes/edges to stdout; do not write files.",
)
@click.option(
    "--validate", "run_validate", is_flag=True,
    help="Run structural invariant checks after normalization.",
)
@click.option(
    "--json-output", "json_out", is_flag=True,
    help="Print summary as JSON.",
)
def normalize_cmd(
    trace_file: str,
    output: Optional[str],
    ontology_path: Optional[str],
    run_id: Optional[str],
    session_id: Optional[str],
    dry_run: bool,
    run_validate: bool,
    json_out: bool,
) -> None:
    """Normalize TRACE_FILE (events.jsonl) → kg.json.

    TRACE_FILE must be an events.jsonl produced by the MAS agent-runtime
    manifold (kind/timestamp/agent_id schema).

    The command runs:
      1. _assign_call_ids — FIFO pairing of *_start/*_end events.
      2. normalize_events  — ontology class annotation + call_id assignment.
      3. extract_graph     — node/edge extraction with State/Transition synthesis.
    """
    try:
        from mas.lab.graph.steps.normalize_manifold import (
            normalize_events,
            extract_graph,
            _OntologyIndex,
            _resolve_ontology_path,
            _dry_run_dump,
        )
    except ImportError as e:
        click.echo(f"Error: mas-lab-graph not installed. {e}", err=True)
        sys.exit(1)

    src = Path(trace_file)

    # Derive run_id
    if not run_id:
        try:
            run_id = src.parts[-3]
        except IndexError:
            run_id = src.stem

    # Auto-derive session_id from lab manifest when not explicitly set.
    # Result: {lab_name}/{experiment}/{scenario}/{item}/{run}
    # e.g.   trip-planner/01-semantic-grouping/baseline/item1/r1
    if not session_id:
        session_id = _session_id_from_lab(src)

    # Resolve output path
    kg_out = Path(output) if output else src.parent / "kg.json"

    # Load raw events
    events = []
    with src.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                events.append(json.loads(line))

    if not events:
        click.echo("No events found in trace file.", err=True)
        sys.exit(1)

    # Load ontology
    ttl_path = _resolve_ontology_path(ontology_path)

    ontology = _OntologyIndex.load(ttl_path)

    # Normalize (includes FIFO pairing)
    normalized = normalize_events(events, ontology, run_id)

    # Extract graph
    nodes, edges = extract_graph(normalized, session_id_override=session_id)

    if dry_run:
        _dry_run_dump(nodes, edges)
        return

    kg_out.parent.mkdir(parents=True, exist_ok=True)

    # Write kg.json
    kg_doc = {
        "run_id": run_id,
        "meta": {
            "events": len(normalized),
            "nodes": len(nodes),
            "edges": len(edges),
            "ontology_path": str(ttl_path),
            "source": str(src),
        },
        "nodes": nodes,
        "edges": edges,
    }
    with kg_out.open("w", encoding="utf-8") as f:
        json.dump(kg_doc, f, indent=2, ensure_ascii=False)

    from collections import Counter
    ntypes = dict(Counter(n["node_type"] for n in nodes))
    etypes = dict(Counter(e["edge_type"] for e in edges))

    if json_out:
        click.echo(json.dumps({
            "run_id": run_id,
            "nodes": len(nodes),
            "edges": len(edges),
            "node_types": ntypes,
            "edge_types": etypes,
            "kg_path": str(kg_out),
        }, indent=2))
    else:
        click.echo(f"run_id   : {run_id}")
        click.echo(f"session  : {session_id or '(auto)'}")
        click.echo(f"events   : {len(normalized)}")
        click.echo(f"nodes    : {len(nodes)}  {ntypes}")
        click.echo(f"edges    : {len(edges)}  {etypes}")
        click.echo(f"kg       → {kg_out}")

    if run_validate:
        click.echo()
        _run_validate(nodes, edges, run_id, json_out, ontology_path=ontology_path)


# ---------------------------------------------------------------------------
# mas-lab graph validate
# ---------------------------------------------------------------------------

@graph_group.command("validate")
@click.argument("kg_file", type=click.Path(exists=True, dir_okay=False))
@click.option(
    "--ontology-path", "ontology_path",
    default=None,
    help="Path to mas-ontology.ttl — enables SHACL and attribute conformance check.",
)
@click.option(
    "--strict", is_flag=True,
    help="Treat recommended-attribute gaps as failures (in addition to mandatory).",
)
@click.option(
    "--fail/--no-fail", "fail_on_error",
    default=False,
    help="Exit with code 1 if any invariant fails. Default: --no-fail.",
)
@click.option(
    "--json-output", "json_out", is_flag=True,
    help="Print full report as JSON.",
)
def validate_cmd(
    kg_file: str,
    ontology_path: Optional[str],
    strict: bool,
    fail_on_error: bool,
    json_out: bool,
) -> None:
    """Validate KG_FILE against structural invariants and attribute requirements.

    \b
    Structural checks (always run):
      1. containment_chain    — no orphan call nodes
      2. state_nesting        — initial+final State on every content-bearing call
      3. processing_call_gate — ProcessingCall precedes every LLMCall in AgentCall
      4. temporal_enclosure   — parent timestamps enclose child timestamps

    \b
    Attribute conformance (reads mas:requirement from ontology):
      5. attribute_conformance — mandatory attrs always enforced;
                                  recommended attrs enforced only with --strict.
    """
    with Path(kg_file).open(encoding="utf-8") as f:
        kg = json.load(f)
    nodes  = kg.get("nodes", [])
    edges  = kg.get("edges", [])
    run_id = kg.get("run_id", "")

    passed = _run_validate(
        nodes, edges, run_id, json_out,
        ontology_path=ontology_path,
        strict=strict,
    )

    if not passed and fail_on_error:
        sys.exit(1)


def _run_validate(
    nodes,
    edges,
    run_id: str,
    json_out: bool,
    *,
    ontology_path: Optional[str] = None,
    strict: bool = False,
) -> bool:
    """Shared validation runner — returns True if all checks pass.

    Runs structural invariants (4 checks) plus optional attribute conformance
    when ``ontology_path`` is provided (or when the fallback index is good
    enough).
    """
    try:
        from mas.lab.graph.steps.validate_kg import (
            _CHECKS,
            _RequirementIndex,
            check_attribute_conformance,
        )
    except ImportError as e:
        click.echo(f"Error: mas-lab-graph not installed. {e}", err=True)
        return False

    # -- Structural invariants (4 checks) ----------------------------------
    summary = {}
    all_passed = True

    for check_name, check_fn in _CHECKS:
        passed, violations = check_fn(nodes, edges)
        summary[check_name] = {
            "passed": passed,
            "violation_count": len(violations),
        }
        if violations:
            summary[check_name]["violations"] = violations[:20]
        if not passed:
            all_passed = False

    # -- Attribute conformance (5th check) ---------------------------------
    try:
        from mas.lab.graph.steps.normalize_manifold import _resolve_ontology_path
        ttl_path = _resolve_ontology_path(ontology_path) if ontology_path else None
    except Exception:
        ttl_path = None

    req_index = _RequirementIndex(ttl_path)
    attr_passed, attr_violations, attr_warnings = check_attribute_conformance(
        nodes, edges, req_index, strict=strict
    )
    summary["attribute_conformance"] = {
        "passed":          attr_passed,
        "strict":          strict,
        "index_source":    req_index.source,
        "violation_count": len(attr_violations),
        "warning_count":   len(attr_warnings),
    }
    if attr_violations:
        summary["attribute_conformance"]["violations"] = attr_violations[:20]
        all_passed = False
    if attr_warnings:
        summary["attribute_conformance"]["warnings"] = attr_warnings[:20]

    # -- SHACL validation (optional — requires pyshacl) --------------------
    if ttl_path is not None:
        try:
            from mas.lab.graph.steps.validate_kg import run_shacl_validation
            shacl_result = run_shacl_validation(nodes, edges, ttl_path, run_id)
            summary["shacl"] = {
                "passed":      shacl_result.get("passed", True),
                "skipped":     shacl_result.get("skipped", False),
                "reason":      shacl_result.get("reason", ""),
                "shapes_file": shacl_result.get("shapes_file", ""),
                "violation_count": 0 if shacl_result.get("passed", True) else 1,
            }
            if not shacl_result.get("skipped") and not shacl_result.get("passed"):
                all_passed = False
                summary["shacl"]["report"] = shacl_result.get("report", "")[:2000]
        except Exception as exc:
            summary["shacl"] = {"passed": True, "skipped": True, "reason": str(exc)}

    if json_out:
        click.echo(json.dumps({
            "run_id": run_id,
            "passed": all_passed,
            "strict": strict,
            "summary": summary,
        }, indent=2))
    else:
        def _render_v(v) -> str:
            """Convert a structured violation dict to a compact aligned string."""
            if isinstance(v, str):
                return v[:110]
            sub    = v.get("sub", "")
            cur    = v.get("cur", "")
            exp    = v.get("exp", "")
            status = v.get("status", "")
            attr   = v.get("attr", "")
            ntype  = v.get("node_type", v.get("from_type", "?"))
            etype  = v.get("edge_type", "")

            if sub == "node_attr":
                N = ntype.ljust(18)
                A = attr.ljust(16)
                if status == "missing":
                    return f"node  {N}  .{A}  missing  ({exp})"
                elif status == "spurious":
                    return f"node  {N}  .{A}  '{cur}' spurious"
                elif cur and exp and cur != exp:
                    return f"node  {N}  .{A}  '{cur}' → '{exp}'"
                return f"node  {N}  .{A}  {status}"

            elif sub == "edge_attr":
                E = etype.ljust(18)
                A = attr.ljust(12)
                return f"edge  {E}  .{A}  '{cur}' → '{exp}'"

            elif sub == "edge":
                if etype:
                    # missing inbound/outbound edge on a node
                    N  = ntype.ljust(18)
                    ET = etype.ljust(18)
                    return f"node  {N}  edge:{ET}  {status}"
                elif attr == "edge_type":
                    if status == "spurious":
                        return f"edge_type  '{cur}'  not in ontology"
                    from_id = v.get("from_id", "?")
                    to_id   = v.get("to_id",   "?")
                    return f"edge  {from_id[:12]}→{to_id[:12]}  edge_type missing"
                return f"edge  {etype or cur}  {status}"

            elif sub == "node":
                N = ntype.ljust(18)
                if attr == "node_type":
                    if status == "spurious":
                        return f"node_type  '{cur}'  not in ontology"
                    return f"node  {v.get('node_id','?')[:18].ljust(18)}  node_type missing"
                elif status == "missing" and v.get("parent_type"):
                    pid = v.get("node_id", "?")[:12]
                    return f"node  {N}  missing in {v['parent_type']}({pid})"
                return f"node  {N}  {status}"

            elif sub == "check":
                pt   = v.get("parent_type", "")
                ct   = v.get("child_type",  "")
                A    = attr.ljust(12)
                return f"{pt} → {ct}  .{A}  {cur}  expected {exp}"

            return str(v)[:110]

        def _group_violations(items: list, limit: int = 5) -> "list[str]":
            """Group identical structured violations, annotate ×N."""
            def _key(v):
                if isinstance(v, str):
                    return ("str", v, "", "", "", "")
                return (
                    v.get("sub", ""),
                    v.get("node_type", v.get("from_type", "")),
                    v.get("attr", v.get("edge_type", "")),
                    v.get("cur", ""),
                    v.get("exp", ""),
                    v.get("status", ""),
                )

            counts: dict = {}
            first:  dict = {}
            for item in items:
                k = _key(item)
                counts[k] = counts.get(k, 0) + 1
                if k not in first:
                    first[k] = item

            lines = []
            for k, item in list(first.items())[:limit]:
                n      = counts[k]
                suffix = f"  ×{n}" if n > 1 else ""
                lines.append(f"    {_render_v(item)}{suffix}")

            hidden = max(0, len(first) - limit)
            if hidden:
                lines.append(f"    … and {hidden} more")
            return lines

        n_failed = sum(1 for r in summary.values() if not r["passed"])
        n_total  = len(summary)

        for name, r in summary.items():
            icon   = "✓" if r["passed"] else "✗"
            n_viol = r.get("violation_count", 0)
            n_warn = r.get("warning_count", 0)

            # Right-aligned count tag
            if n_viol:
                count_tag = f"  {n_viol} error{'s' if n_viol != 1 else ''}"
            elif n_warn:
                count_tag = f"  {n_warn} warning{'s' if n_warn != 1 else ''}"
            else:
                count_tag = ""

            # Source / shapes annotation (compact)
            ann = ""
            if "index_source" in r and r["index_source"] not in ("", "none"):
                ann = f"  [{r['index_source']}]"

            if name == "shacl":
                if r.get("skipped"):
                    click.echo(f"  - {name}  (skipped)")
                    continue
                sf = r.get("shapes_file", "")
                if sf:
                    ann = f"  [{Path(sf).name}]"

            click.echo(f"  {icon} {name}{count_tag}{ann}")

            if not r["passed"]:
                for line in _group_violations(r.get("violations", [])):
                    click.echo(line)
                shacl_report = r.get("report", "")
                if shacl_report:
                    for ln in shacl_report[:400].splitlines():
                        click.echo(f"    · {ln}")

            if n_warn and not strict:
                for line in _group_violations(r.get("warnings", []), limit=3):
                    click.echo(line)

        # ── Footer ────────────────────────────────────────────────────────
        click.echo()
        if all_passed:
            click.echo(click.style(f"  ALL CHECKS PASSED  ({n_total} checks)", fg="green"))
        else:
            click.echo(click.style(f"  FAILED  {n_failed}/{n_total} checks", fg="red"))

    return all_passed


# ---------------------------------------------------------------------------
# mas-lab graph push
# ---------------------------------------------------------------------------

@graph_group.command("push")
@click.argument("kg_file", type=click.Path(exists=True, dir_okay=False))
@click.option(
    "--uri",
    default=None,
    show_default="connections.yaml or NEO4J_URI env var",
    help="Neo4j bolt URI.",
)
@click.option(
    "--user",
    default=None,
    show_default="connections.yaml or NEO4J_USER env var",
)
@click.option(
    "--database",
    default=None,
    show_default="connections.yaml or NEO4J_DATABASE env var",
)
@click.option(
    "--app-name", "app_name",
    default="",
    metavar="NAME",
    help="Application identifier written to every node (e.g. trip-planner). "
         "Lab-manifest inference builds the canonical session_id automatically when --session-id is not set.",
)
@click.option(
    "--session-id", "session_id",
    default=None,
    help="Override session identifier entirely. Takes priority over --app-name.",
)
@click.option(
    "--dry-run", is_flag=True,
    help="Print MERGE statements; do not connect to Neo4j.",
)
@click.option(
    "--json-output", "json_out", is_flag=True,
    help="Print result as JSON.",
)
@click.option(
    "--service", "service_name", default=None, metavar="NAME",
    help=(
        "Ensure a service is running before pushing (e.g. neo4j). "
        "Uses the mas-lab REST API (MAS_LAB_URL env) when available, "
        "otherwise falls back to the direct registry."
    ),
)
@click.option(
    "--service-profile", "service_profile", default="prod", show_default=True,
    type=click.Choice(["local", "prod"], case_sensitive=False),
    help="Profile for --service: 'prod' = kubectl port-forward, 'local' = Docker Compose.",
)
def push_cmd(
    kg_file: str,
    uri: Optional[str],
    user: Optional[str],
    database: Optional[str],
    app_name: str,
    session_id: Optional[str],
    dry_run: bool,
    json_out: bool,
    service_name: Optional[str],
    service_profile: str,
) -> None:
    """Push KG_FILE to Neo4j.

    Before writing, applies denormalization: every node receives ``session_id``,
    ``app_name`` and ``source=mas-lab`` so any node can be deleted by session.

    Credentials default to NEO4J_URI / NEO4J_USER / NEO4J_PASSWORD env vars.
    Use --service neo4j to start Neo4j via the mas-lab REST API (prod profile
    = kubectl port-forward to production neo4j).
    """
    # Ensure the service is running before pushing.
    # When MAS_LAB_URL is set (or mas-lab serve is at localhost:8090), uses the
    # REST API so the UI Services tab and this CLI share the same lifecycle.
    # Falls back to direct registry when the server is unreachable.
    if service_name is not None:
        mas_lab_url = os.environ.get("MAS_LAB_URL", "http://localhost:8090")
        try:
            from mas.lab.connections import ensure_service_running
            click.echo(f"  → starting service: {service_name} (profile={service_profile})")
            ensure_service_running(service_name, profile=service_profile, mas_lab_url=mas_lab_url)
            click.echo(f"  ✓ {service_name} running")
        except RuntimeError as exc:
            # REST API unavailable — fall back to direct registry start
            click.echo(f"  ⚠ mas-lab API unreachable ({exc}), trying direct start…", err=True)
            try:
                if service_profile == "prod":
                    from mas.lab.services import KubeForwardRegistry
                    ok = KubeForwardRegistry().start(service_name)
                else:
                    from mas.lab.services import CatalogueRegistry
                    ok = CatalogueRegistry().start_workspace(service_name)
                if not ok:
                    click.echo(f"  ✗ failed to start service {service_name!r}", err=True)
                    sys.exit(1)
                click.echo(f"  ✓ {service_name} running (direct)")
            except ImportError:
                click.echo(
                    "Error: mas-lab-services not installed. "
                    "Run: uv pip install -e mas-lab/components/services",
                    err=True,
                )
                sys.exit(1)

    # Resolve credentials: connections.yaml > env vars > defaults.
    # (After optional service start so service-injected env vars are visible.)
    conn = resolve_neo4j_conn(uri=uri, user=user, database=database)
    uri, user, password, database = conn["uri"], conn["user"], conn["password"], conn["database"]

    try:
        from mas.lab.graph.steps.neo4j_push import (
            build_merge_statements,
            execute_merge,
        )
    except ImportError as e:
        click.echo(f"Error: mas-lab-graph not installed. {e}", err=True)
        sys.exit(1)

    with Path(kg_file).open(encoding="utf-8") as f:
        kg = json.load(f)
    nodes = kg.get("nodes", [])
    edges = kg.get("edges", [])
    run_id = kg.get("run_id", "")

    # Auto-derive session_id from lab manifest when no explicit override given.
    # Uses meta.source (original trace path) stored by normalize_cmd.
    # Runs even when --app-name is supplied — lab-manifest inference takes priority.
    if not session_id:
        _src_path = kg.get("meta", {}).get("source", "")
        if _src_path:
            _inferred = _session_id_from_lab(Path(_src_path))
            if _inferred:
                session_id = _inferred

    # ── Denormalize first ───────────────────────────────────────────────────
    try:
        from mas.lab.graph.steps.denormalize import denormalize, session_id_from_nodes
        nodes, edges = denormalize(nodes, edges, app_name=app_name, source="mas-lab")
        old_sid = session_id_from_nodes(nodes) or ""
    except ImportError:
        old_sid = ""

    # ── Post-denormalize ontology vocabulary checks ─────────────────────────
    _vocab_violations = _check_ontology_vocab(nodes, edges)
    if _vocab_violations:
        click.echo(
            f"ERROR: {len(_vocab_violations)} validation violation(s) — "
            "aborting push to avoid non-conformant data in Neo4j:",
            err=True,
        )
        for _v in _vocab_violations:
            click.echo(f"  {_v}", err=True)
        sys.exit(1)

    # Apply session_id: explicit --session-id > lab-manifest inference > keep original.
    new_sid = session_id or _build_session_id(app_name, run_id, old_sid)
    nodes, edges = _patch_session_id(nodes, edges, old_sid, new_sid)
    session_id = new_sid

    statements = build_merge_statements(nodes, edges)

    if dry_run:
        for stmt in statements:
            click.echo(stmt)
        summary = {
            "run_id":     run_id,
            "session_id": session_id,
            "app_name":   app_name,
            "statements": len(statements),
            "dry_run":    True,
        }
    else:
        result = execute_merge(nodes, edges, uri=uri, user=user,
                               password=password, database=database,
                               app_name=app_name)
        summary = {"run_id": run_id, "session_id": session_id,
                   "app_name": app_name, "statements": len(statements), **result}

    if json_out:
        click.echo(json.dumps(summary, indent=2))
    else:
        for k, v in summary.items():
            click.echo(f"  {k}: {v}")


# ---------------------------------------------------------------------------
# mas-lab graph drop
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# mas-lab graph sessions
# ---------------------------------------------------------------------------

@graph_group.command("sessions")
@click.option(
    "--uri",      default=None, show_default="connections.yaml or NEO4J_URI env var",
    help="Neo4j bolt URI.",
)
@click.option(
    "--user",     default=None, show_default="connections.yaml or NEO4J_USER env var",
)
@click.option(
    "--database", default=None, show_default="connections.yaml or NEO4J_DATABASE env var",
)
@click.option(
    "--pattern", default=None, metavar="PATTERN",
    help=(
        "Filter sessions by regex pattern matched against sessionId.  "
        "Glob-style '*' is auto-converted to '.*'.  "
        "Example: 'trip-planner/*'  or  '.*baseline.*'."
    ),
)
@click.option(
    "--cypher", "show_cypher", is_flag=True,
    help="Print the Cypher query that would be executed, then exit without connecting.",
)
@click.option(
    "--json-output", "json_out", is_flag=True,
    help="Print result as JSON.",
)
def sessions_cmd(
    uri: Optional[str],
    user: Optional[str],
    database: Optional[str],
    pattern: Optional[str],
    show_cypher: bool,
    json_out: bool,
) -> None:
    """List all session IDs (Session nodes) stored in Neo4j.

    Each row shows the sessionId, node count for that session, and start
    timestamp.  Use --pattern to narrow the result set.

    Filtering uses Neo4j regex (``=~``).  Patterns are automatically anchored
    with ``.*`` when the glob ``*`` shorthand is used.

    Examples:

    \b
      mas-lab graph sessions
      mas-lab graph sessions --pattern "trip-planner/*"
      mas-lab graph sessions --pattern ".*baseline.*"
      mas-lab graph sessions --cypher
      mas-lab graph sessions --pattern "trip-planner/*" --cypher
    """
    import re as _re

    def _to_neo4j_regex(pat: str) -> str:
        """Convert a user pattern to a Neo4j-compatible regex string.

        If the pattern looks like a plain glob (contains ``*`` but no ``.*``),
        every bare ``*`` is replaced with ``.*`` so users can write
        ``trip-planner/*`` and have it do the right thing.
        """
        if "*" in pat and ".*" not in pat:
            pat = pat.replace("*", ".*")
        return pat

    neo4j_pattern = _to_neo4j_regex(pattern) if pattern else None

    # ── Build Cypher ────────────────────────────────────────────────────────
    if neo4j_pattern:
        where_clause = "WHERE s.sessionId =~ $pattern\n"
    else:
        where_clause = ""

    cypher = (
        "MATCH (s:Session)\n"
        + where_clause
        + "OPTIONAL MATCH (n:KGNode {sessionId: s.sessionId})\n"
        + "WITH s, count(n) AS nodeCount\n"
        + "RETURN s.sessionId AS sessionId,\n"
        + "       s.startTime AS startTime,\n"
        + "       s.endTime   AS endTime,\n"
        + "       nodeCount\n"
        + "ORDER BY s.sessionId"
    )

    if show_cypher:
        click.echo(cypher)
        if neo4j_pattern:
            click.echo(f"// params: {{pattern: {neo4j_pattern!r}}}")
        return

    # ── Connect + run ────────────────────────────────────────────────────────
    conn = resolve_neo4j_conn(uri=uri, user=user, database=database)
    neo4j_uri, neo4j_user, password, neo4j_db = (
        conn["uri"], conn["user"], conn["password"], conn["database"]
    )
    try:
        from neo4j import GraphDatabase  # type: ignore
    except ImportError:
        click.echo('Error: neo4j driver not installed. Run: uv pip install -e "mas-lab[graph]" (from workspace root)', err=True)
        sys.exit(1)

    driver = GraphDatabase.driver(neo4j_uri, auth=(neo4j_user, password))
    try:
        with driver.session(database=neo4j_db) as neo4j_sess:
            run_params = {"pattern": neo4j_pattern} if neo4j_pattern else {}
            rows = neo4j_sess.run(cypher, **run_params).data()
    finally:
        driver.close()

    if json_out:
        click.echo(json.dumps(rows, indent=2, default=str))
        return

    if not rows:
        click.echo("  (no sessions found)")
        return

    click.echo(f"  {'SESSION_ID':<60}  {'NODES':>6}  START")
    click.echo("  " + "-" * 82)
    for r in rows:
        sid   = r.get("sessionId") or "?"
        ts    = str(r.get("startTime") or "")
        cnt   = r.get("nodeCount") or 0
        click.echo(f"  {sid:<60}  {cnt:>6}  {ts}")
    click.echo(f"\n  {len(rows)} session(s)")


# ---------------------------------------------------------------------------
# mas-lab graph ingest
# ---------------------------------------------------------------------------

@graph_group.command("ingest")
@click.argument("trace_file", type=click.Path(exists=True, dir_okay=False))
@click.option(
    "--session-id", "session_id",
    default=None,
    help="Override session identifier. Default: auto-derived from lab manifest.",
)
@click.option(
    "--ontology-path", "ontology_path",
    default=None,
    help="Path to mas-ontology.ttl. Default: auto-resolved.",
)
@click.option(
    "--uri",      default=None, show_default="connections.yaml or NEO4J_URI env var",
    help="Neo4j bolt URI.",
)
@click.option(
    "--user",     default=None, show_default="connections.yaml or NEO4J_USER env var",
)
@click.option(
    "--database", default=None, show_default="connections.yaml or NEO4J_DATABASE env var",
)
@click.option(
    "--yes", "-y", is_flag=True,
    help="Skip push confirmation prompt.",
)
@click.option(
    "--dry-run", is_flag=True,
    help="Show what would be pushed without writing to Neo4j.",
)
def ingest_cmd(
    trace_file: str,
    session_id: Optional[str],
    ontology_path: Optional[str],
    uri: Optional[str],
    user: Optional[str],
    database: Optional[str],
    yes: bool,
    dry_run: bool,
) -> None:
    """Normalize TRACE_FILE and push to Neo4j if the session is not already there.

    The session identifier is auto-derived from the lab manifest hierarchy::

        {lab_name}/{experiment}/{scenario}/{item}/{run}
        e.g.  trip-planner/01-semantic-grouping/baseline/item1/r1

    Steps:

    \b
      1. Derive session_id (from --session-id or lab manifest).
      2. List existing sessions in Neo4j (filtered by same lab prefix).
      3. If session already present → print stats and exit (idempotent).
      4. If absent → normalize + push (asks confirmation unless --yes).

    Examples:

    \b
      mas-lab graph ingest output/01-semantic-grouping/baseline/item1/r1/traces/events.jsonl
      mas-lab graph ingest events.jsonl --session-id my-lab/exp/baseline/item1/r1 --yes
    """
    src = Path(trace_file)

    # 1 — Derive effective session_id
    effective_sid = session_id or _session_id_from_lab(src)
    if not effective_sid:
        try:
            effective_sid = f"session-{src.parts[-3]}"
        except IndexError:
            effective_sid = f"session-{src.stem}"

    # 2 — Connect to Neo4j
    conn = resolve_neo4j_conn(uri=uri, user=user, database=database)
    neo4j_uri, neo4j_user, password, neo4j_db = (
        conn["uri"], conn["user"], conn["password"], conn["database"]
    )
    try:
        from neo4j import GraphDatabase  # type: ignore
    except ImportError:
        click.echo('Error: neo4j driver not installed. Run: uv pip install -e "mas-lab[graph]" (from workspace root)', err=True)
        sys.exit(1)

    # Filter prefix: everything before the first '/'
    prefix = effective_sid.split("/")[0] if "/" in effective_sid else None

    driver = GraphDatabase.driver(neo4j_uri, auth=(neo4j_user, password))
    try:
        with driver.session(database=neo4j_db) as neo4j_sess:
            if prefix:
                existing_rows = neo4j_sess.run(
                    "MATCH (s:Session) WHERE s.sessionId STARTS WITH $p "
                    "RETURN s.sessionId AS sid ORDER BY s.sessionId",
                    p=prefix,
                ).data()
            else:
                existing_rows = neo4j_sess.run(
                    "MATCH (s:Session) RETURN s.sessionId AS sid ORDER BY s.sessionId"
                ).data()
            existing_sids = {r["sid"] for r in existing_rows}
            already_there = effective_sid in existing_sids
            target_cnt_rec = neo4j_sess.run(
                "MATCH (n {sessionId: $sid}) RETURN count(n) AS c",
                sid=effective_sid,
            ).single(strict=False)
            target_cnt = int((target_cnt_rec or {}).get("c", 0))
    finally:
        driver.close()

    # 3 — Show existing sessions
    click.echo(f"\nSessions in Neo4j (prefix: {prefix or 'all'}):")
    if existing_rows:
        for r in existing_rows:
            marker = "→" if r["sid"] == effective_sid else " "
            click.echo(f"  {marker} {r['sid']}")
    else:
        click.echo("    (none)")
    click.echo()

    if already_there:
        click.echo(click.style(
            f"  ✓ already present: {effective_sid!r}  ({target_cnt} nodes)",
            fg="green",
        ))
        return

    click.echo(click.style(f"  ✗ not found: {effective_sid!r}", fg="yellow"))
    click.echo(f"  source: {src}")
    click.echo()

    if dry_run:
        click.echo(f"  [dry-run] would normalize + push → {effective_sid!r}")
        return

    if not yes:
        click.confirm(f"Push session {effective_sid!r} to Neo4j?", abort=True)

    # 4 — Normalize + push
    try:
        from mas.lab.graph.steps.normalize_manifold import (
            normalize_events,
            extract_graph,
            _OntologyIndex,
            _resolve_ontology_path,
        )
        from mas.lab.graph.steps.neo4j_push import execute_merge
    except ImportError as e:
        click.echo(f"Error: mas-lab-graph not installed. {e}", err=True)
        sys.exit(1)

    try:
        run_id = src.parts[-3]
    except IndexError:
        run_id = src.stem

    events: list = []
    with src.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                events.append(json.loads(line))

    if not events:
        click.echo("No events found in trace file.", err=True)
        sys.exit(1)

    ttl_path = _resolve_ontology_path(ontology_path)
    ontology = _OntologyIndex.load(ttl_path)
    normalized = normalize_events(events, ontology, run_id)
    nodes, edges = extract_graph(normalized, session_id_override=effective_sid)

    # Parse session segments: {appId}/{experiment}/{scenario}/{testItem}/{runLabel}
    # e.g.  trip-planner/01-semantic-grouping/baseline/item1/r1
    sid_parts = effective_sid.split("/")
    ingest_app_name   = sid_parts[0] if len(sid_parts) > 0 else ""
    ingest_experiment = sid_parts[1] if len(sid_parts) > 1 else ""
    ingest_scenario   = sid_parts[2] if len(sid_parts) > 2 else ""
    ingest_test_item  = sid_parts[3] if len(sid_parts) > 3 else ""
    ingest_run_label  = sid_parts[4] if len(sid_parts) > 4 else (sid_parts[-1] if sid_parts else "")
    ingest_annotations: dict = {"orchestrator": "mas-ctl"}
    if ingest_experiment:
        ingest_annotations["experiment"] = ingest_experiment
    if ingest_scenario:
        ingest_annotations["scenario"] = ingest_scenario
    if ingest_test_item:
        ingest_annotations["testItem"] = ingest_test_item
    if ingest_run_label:
        ingest_annotations["runLabel"] = ingest_run_label

    click.echo(f"  normalizing … {len(nodes)} nodes, {len(edges)} edges")
    result = execute_merge(
        nodes, edges,
        uri=neo4j_uri, user=neo4j_user,
        password=password, database=neo4j_db,
        app_name=ingest_app_name,
        source="mas-lab",
        annotations=ingest_annotations,
    )
    click.echo(click.style(f"  ✓ pushed: {effective_sid!r}", fg="green"))
    for k, v in result.items():
        click.echo(f"    {k}: {v}")


# ---------------------------------------------------------------------------
# mas-lab graph drop
# ---------------------------------------------------------------------------

@graph_group.command("drop")
@click.argument("session_id")
@click.option("--uri",      default=None, show_default="connections.yaml or NEO4J_URI env var")
@click.option("--user",     default=None, show_default="connections.yaml or NEO4J_USER env var")
@click.option("--database", default=None, show_default="connections.yaml or NEO4J_DATABASE env var")
@click.option("--yes", "-y", is_flag=True,
              help="Skip confirmation prompt.")
@click.option("--force", "-F", is_flag=True,
              help="Allow dropping sessions whose source is not 'mas-lab' (external data).")
def drop_cmd(
    session_id: str,
    uri: Optional[str],
    user: Optional[str],
    database: Optional[str],
    yes: bool,
    force: bool,
) -> None:
    """Drop ALL nodes for SESSION_ID from Neo4j (DETACH DELETE).

    Deletes every node whose ``session_id`` property equals SESSION_ID,
    including all its relationships.  Works because denormalization stamps
    ``session_id`` on every node before push.

    Guardrail: refuses to delete sessions whose nodes carry ``source != 'mas-lab'``
    (i.e. data not ingested via ``mas-lab graph push``).  Override with --force.

    Use ``mas-lab graph dump <run_id>`` first to see what would be deleted.

    Examples:

    \b
      mas-lab graph drop session-baseline__item1__r1
      mas-lab graph drop session-baseline__item1__r1 --yes
      mas-lab graph drop some-external-session --force --yes
    """
    conn = resolve_neo4j_conn(uri=uri, user=user, database=database)
    uri, user, password, database = conn["uri"], conn["user"], conn["password"], conn["database"]

    if not yes:
        click.confirm(
            f"Delete ALL nodes with session_id={session_id!r} from {uri}/{database}?",
            abort=True,
        )

    try:
        from neo4j import GraphDatabase  # type: ignore
    except ImportError:
        click.echo('Error: neo4j driver not installed. Run: uv pip install -e "mas-lab[graph]" (from workspace root)', err=True)
        sys.exit(1)

    driver = GraphDatabase.driver(uri, auth=(user, password))
    try:
        with driver.session(database=database) as sess:
            # ── Source guardrail ─────────────────────────────────────────────────
            # Sample one node that has an explicit source value.  If that value
            # is not "mas-lab" the session was not ingested through this tool —
            # refuse to delete unless the caller passes --force.
            if not force:
                probe = sess.run(
                    "MATCH (n {sessionId: $sid}) "
                    "WHERE n.source IS NOT NULL "
                    "RETURN n.source AS src LIMIT 1",
                    sid=session_id,
                )
                probe_rec = probe.single(strict=False)
                if probe_rec is not None:
                    src_val = probe_rec["src"]
                    if src_val != "mas-lab":
                        click.echo(
                            f"Error: session {session_id!r} has source={src_val!r}. "
                            "Drop is only allowed for sessions ingested by mas-lab "
                            "(source='mas-lab'). Use --force to override.",
                            err=True,
                        )
                        driver.close()
                        sys.exit(1)

            result = sess.run(
                "MATCH (n {sessionId: $sid}) DETACH DELETE n RETURN count(n) AS cnt",
                sid=session_id,
            )
            rec = result.single(strict=False)
            deleted = int(rec["cnt"]) if rec else 0
    finally:
        driver.close()

    click.echo(f"  session_id : {session_id}")
    click.echo(f"  deleted    : {deleted} nodes (+ all their relationships)")


# ---------------------------------------------------------------------------
# mas-lab graph update
# ---------------------------------------------------------------------------

@graph_group.command("update")
@click.argument("kg_file", type=click.Path(exists=True, dir_okay=False))
@click.option("--uri",      default=None, show_default="connections.yaml or NEO4J_URI env var")
@click.option("--user",     default=None, show_default="connections.yaml or NEO4J_USER env var")
@click.option("--database", default=None, show_default="connections.yaml or NEO4J_DATABASE env var")
@click.option(
    "--app-name", "app_name",
    default="",
    metavar="NAME",
    help="Application identifier written to every node/edge. "
         "Lab-manifest inference builds the canonical session_id automatically when --session-id is not set.",
)
@click.option(
    "--session-id", "session_id",
    default=None,
    help="Override session identifier entirely. Takes priority over --app-name.",
)
@click.option(
    "--yes", "-y", is_flag=True,
    help="Skip drop confirmation prompt.",
)
@click.option(
    "--json-output", "json_out", is_flag=True,
    help="Print result as JSON.",
)
def update_cmd(
    kg_file: str,
    uri: Optional[str],
    user: Optional[str],
    database: Optional[str],
    app_name: str,
    session_id: Optional[str],
    yes: bool,
    json_out: bool,
) -> None:
    """Replace a session in Neo4j: drop existing data then push KG_FILE.

    Reads the session_id from KG_FILE, deletes all Neo4j nodes tagged with
    that session_id (DETACH DELETE), then pushes the new graph data.
    This is the safe way to re-run a scenario without accumulating stale nodes.

    Credentials default to NEO4J_URI / NEO4J_USER / NEO4J_PASSWORD env vars.

    Examples:

    \b
      mas-lab graph update /path/to/kg.json
      mas-lab graph update /path/to/kg.json --app-name sre-triage --yes
    """
    conn = resolve_neo4j_conn(uri=uri, user=user, database=database)
    uri, user, password, database = conn["uri"], conn["user"], conn["password"], conn["database"]

    # Load kg.json to extract session_id before connecting
    with Path(kg_file).open(encoding="utf-8") as f:
        kg = json.load(f)
    nodes = kg.get("nodes", [])
    edges = kg.get("edges", [])
    run_id = kg.get("run_id", "")

    try:
        from mas.lab.graph.steps.denormalize import denormalize, session_id_from_nodes
        nodes, edges = denormalize(nodes, edges, app_name=app_name, source="mas-lab")
        old_sid = session_id_from_nodes(nodes) or ""
    except ImportError as e:
        click.echo(f"Error: mas-lab-graph not installed. {e}", err=True)
        sys.exit(1)

    # ── Post-denormalize ontology vocabulary checks ─────────────────────────
    _vocab_violations = _check_ontology_vocab(nodes, edges)
    if _vocab_violations:
        click.echo(
            f"ERROR: {len(_vocab_violations)} ontology vocabulary violation(s) — "
            "aborting ingest to avoid pushing non-conformant data to Neo4j:",
            err=True,
        )
        for _v in _vocab_violations:
            click.echo(f"  {_v}", err=True)
        sys.exit(1)

    if not old_sid:
        click.echo("Error: could not determine session_id from kg.json.", err=True)
        sys.exit(1)

    # Derive canonical session_id: explicit --session-id > lab-manifest inference > keep original.
    if not session_id:
        _src_path = kg.get("meta", {}).get("source", "")
        if _src_path:
            _inferred = _session_id_from_lab(Path(_src_path))
            if _inferred:
                session_id = _inferred
    new_sid = session_id or _build_session_id(app_name, run_id, old_sid)
    nodes, edges = _patch_session_id(nodes, edges, old_sid, new_sid)
    session_id = new_sid

    try:
        from neo4j import GraphDatabase  # type: ignore
    except ImportError:
        click.echo('Error: neo4j driver not installed. Run: uv pip install -e "mas-lab[graph]" (from workspace root)', err=True)
        sys.exit(1)

    if not yes:
        click.confirm(
            f"Drop session_id={session_id!r} from {uri}/{database} then push {kg_file!r}?",
            abort=True,
        )

    # ── 1. Drop existing session ───────────────────────────────────────────
    driver = GraphDatabase.driver(uri, auth=(user, password))
    try:
        with driver.session(database=database) as sess:
            result = sess.run(
                "MATCH (n {sessionId: $sid}) DETACH DELETE n RETURN count(n) AS cnt",
                sid=session_id,
            )
            rec = result.single(strict=False)
            deleted = int(rec["cnt"]) if rec else 0
    finally:
        driver.close()

    click.echo(f"  dropped    : {deleted} nodes (session_id={session_id!r})")

    # ── 2. Push new data ───────────────────────────────────────────────────
    try:
        from mas.lab.graph.steps.neo4j_push import execute_merge
    except ImportError as e:
        click.echo(f"Error: mas-lab-graph not installed. {e}", err=True)
        sys.exit(1)

    result = execute_merge(
        nodes, edges,
        uri=uri, user=user, password=password, database=database,
        app_name=app_name,
    )
    summary = {
        "run_id":     run_id,
        "session_id": session_id,
        "app_name":   app_name,
        "dropped":    deleted,
        **result,
    }

    if json_out:
        click.echo(json.dumps(summary, indent=2))
    else:
        for k, v in summary.items():
            click.echo(f"  {k}: {v}")


# ---------------------------------------------------------------------------
# mas-lab graph dump
# ---------------------------------------------------------------------------
# dump output helpers
# ---------------------------------------------------------------------------

def _emit_dump_table(
    nodes: List[Dict],
    edges: List[Dict],
    *,
    to_stdout: bool,
    output: Optional[Path],
) -> None:
    """Pretty-print dump as a terminal table (node_type counts + edge_type counts)."""
    from collections import Counter

    node_counts: Counter = Counter(n.get("node_type", "?") for n in nodes)
    edge_counts: Counter = Counter(e.get("edge_type", "?") for e in edges)

    lines = [
        f"  Nodes ({len(nodes)}):",
    ]
    for ntype, cnt in sorted(node_counts.items(), key=lambda x: -x[1]):
        lines.append(f"    {ntype:<30} {cnt:>5}")
    lines.append(f"\n  Edges ({len(edges)}):")
    for etype, cnt in sorted(edge_counts.items(), key=lambda x: -x[1]):
        lines.append(f"    {etype:<30} {cnt:>5}")

    text = "\n".join(lines)
    if not to_stdout and output is not None:
        output.write_text(text, encoding="utf-8")
        click.echo(f"  written → {output}")
    else:
        click.echo(text)


def _emit_dump_csv(
    nodes: List[Dict],
    edges: List[Dict],
    *,
    output: Optional[Path],
    to_stdout: bool,
) -> None:
    """Write nodes and edges as CSV.  -o base → base.nodes.csv + base.edges.csv.
    Without -o (stdout mode), nodes CSV then edges CSV separated by a blank line.
    """
    import csv
    import io

    def _to_csv(rows: List[Dict]) -> str:
        if not rows:
            return ""
        # Collect all keys preserving order of first occurrence
        seen: dict = {}
        for r in rows:
            for k in r:
                seen.setdefault(k, None)
        fieldnames = list(seen)
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=fieldnames, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
        return buf.getvalue()

    nodes_csv = _to_csv(nodes)
    edges_csv = _to_csv(edges)

    if not to_stdout and output is not None:
        nodes_path = output.with_suffix("").parent / (output.stem + ".nodes.csv")
        edges_path = output.with_suffix("").parent / (output.stem + ".edges.csv")
        nodes_path.write_text(nodes_csv, encoding="utf-8")
        edges_path.write_text(edges_csv, encoding="utf-8")
        click.echo(f"  nodes → {nodes_path}  ({len(nodes)} rows)")
        click.echo(f"  edges → {edges_path}  ({len(edges)} rows)")
    else:
        click.echo("# nodes")
        click.echo(nodes_csv)
        click.echo("# edges")
        click.echo(edges_csv)


def _emit_dump_trajectory(
    nodes: List[Dict],
    edges: List[Dict],
    *,
    to_stdout: bool,
    output: Optional[Path],
) -> None:
    """Emit a multi-level trajectory as NDJSON (one span per line).

    Each line is a JSON object representing one KG node that has temporal
    extent (``startTime``/``endTime``), enriched with call-tree context:

    .. code-block:: json

        {
          "id": "abc123",
          "node_type": "AgentCall",
          "span_level": "agent",
          "depth": 1,
          "parent_id": "session-trip-planner-…",
          "label": "moderator",
          "session_id": "trip-planner/…",
          "start_time": 1772035854.25,
          "end_time": 1772035864.25,
          "duration": 10.0
        }

    Lines are sorted by ``start_time``.  Nodes without timing information
    (Agent, Catalog, State, Transition) are omitted — they carry no temporal
    extent.

    The NDJSON format is designed to pipe directly into ``mas-ctl bench plot``:

    .. code-block:: bash

        mas-lab graph dump SESSION_ID -f trajectory -o - | mas-ctl bench plot
    """
    import json as _json

    # Build parent index: child_id → parent_id using contains/hasCall edges
    parent_of: dict = {}  # node_id → parent_node_id
    for e in edges:
        if e.get("edge_type") in ("contains", "hasCall"):
            parent_of[e["to_id"]] = e["from_id"]

    # Build id → node map
    node_map: dict = {n.get("id"): n for n in nodes if n.get("id")}

    def _depth(node_id: str, _visited: Optional[set] = None) -> int:
        """Compute depth by walking parent_of chain."""
        if _visited is None:
            _visited = set()
        if node_id in _visited:
            return 0
        _visited.add(node_id)
        pid = parent_of.get(node_id)
        if pid is None or pid not in node_map:
            return 0
        return 1 + _depth(pid, _visited)

    # Node types to include (temporal extent bearing execution nodes)
    _TEMPORAL_TYPES = {
        "Session", "Run", "MASCall", "AgentCall", "LLMCall",
        "ToolCall", "ProcessingCall", "TaskCall",
    }

    spans = []
    for n in nodes:
        ntype = n.get("node_type", "")
        if ntype not in _TEMPORAL_TYPES:
            continue
        nid = n.get("id", "")
        if not nid:
            continue

        start_raw = n.get("startTime") or n.get("start_time")
        end_raw   = n.get("endTime")   or n.get("end_time")
        try:
            start_f = float(start_raw) if start_raw is not None else None
            end_f   = float(end_raw)   if end_raw   is not None else None
        except (TypeError, ValueError):
            start_f = end_f = None

        duration = (end_f - start_f) if (start_f is not None and end_f is not None) else None

        # Build human-readable label from most specific identifying attr
        label = (
            n.get("agentName") or n.get("masName") or n.get("llmName")
            or n.get("toolName") or n.get("processingName") or n.get("taskName")
            or ntype
        )

        span = {
            "v":          "1",
            "id":         nid,
            "node_type":  ntype,
            "span_level": n.get("spanLevel") or n.get("span_level") or "",
            "depth":      _depth(nid),
            "parent_id":  parent_of.get(nid),
            "label":      label,
            "session_id": n.get("sessionId") or n.get("session_id") or "",
            "start_time": start_f,
            "end_time":   end_f,
            "duration":   round(duration, 4) if duration is not None else None,
        }
        spans.append(span)

    # Sort by start_time (None last), then depth
    spans.sort(key=lambda s: (s["start_time"] is None, s["start_time"] or 0, s["depth"]))

    lines = [_json.dumps(s, ensure_ascii=False) for s in spans]
    text  = "\n".join(lines) + ("\n" if lines else "")

    if not to_stdout and output is not None:
        output.write_text(text, encoding="utf-8")
        click.echo(f"  {len(spans)} spans → {output}")
    else:
        click.echo(text, nl=False)


# ---------------------------------------------------------------------------

@graph_group.command("dump")
@click.argument("run_id", required=False, default=None)
@click.option("--session-id", "session_id", default=None,
              help="Dump by session_id instead of run_id (uses index — faster for multi-run sessions).")
@click.option("--uri",      default=None, show_default="connections.yaml or NEO4J_URI env var",
              help="Neo4j bolt URI.")
@click.option("--user",     default=None, show_default="connections.yaml or NEO4J_USER env var")
@click.option("--database", default=None, show_default="connections.yaml or NEO4J_DATABASE env var")
@click.option("--output", "-o", type=Path, default=None, metavar="FILE",
              help="Write JSON to FILE instead of stdout.")
@click.option("--json-output", "json_out", is_flag=True,
              help="Always print JSON to stdout (even if -o is given, also print).")
@click.option("--cypher", "show_cypher", is_flag=True,
              help="Print the Cypher query that would be executed, then exit without connecting.")
@click.option("--block", "block_filter",
              type=click.Choice(["all", "structural", "execution", "trajectory"], case_sensitive=False),
              default="all",
              help="Filter nodes by block type: structural (Agent/Catalog), execution (*Call/Session/Run), trajectory (State/Transition), or all.")
@click.option("--level", "level_filter", default=None, metavar="LEVELS",
              help="With --block trajectory: comma-separated spanLevel filter (session,mas,agent,call).")
@click.option("-f", "--format", "output_format",
              type=click.Choice(["artifact", "table", "csv", "trajectory"], case_sensitive=False),
              default="artifact",
              help="Output format. 'artifact' = kg.json (default); 'table' = terminal table; 'csv' = nodes.csv + edges.csv; 'trajectory' = multi-level trajectory.")
@click.option("--validate", "run_validate", is_flag=True,
              help="After fetching the artifact from Neo4j, run the full KG validator on it.")
@click.option("--strict", "validate_strict", is_flag=True,
              help="With --validate: treat recommended-attribute gaps as errors (implies --validate).")
@click.option("--check", "validate_only", is_flag=True,
              help="Validate only — fetch from Neo4j, run the KG validator, suppress JSON/table output. "
                   "Exits with code 1 if any check fails. Implies --validate.")
def dump_cmd(
    run_id: Optional[str],
    session_id: Optional[str],
    uri: Optional[str],
    user: Optional[str],
    database: Optional[str],
    output: Optional[Path],
    json_out: bool,
    show_cypher: bool,
    block_filter: str,
    level_filter: Optional[str],
    output_format: str,
    run_validate: bool,
    validate_strict: bool,
    validate_only: bool,
) -> None:
    """Dump what is stored in Neo4j for a given RUN_ID or --session-id.

    Reads all nodes whose ``runId`` (or ``sessionId``) property matches,
    plus all relationships between those nodes, plus structural catalog nodes
    for the same application.  Output format is controlled by ``-f``.

    ``--block`` restricts to one layer of the knowledge graph:
      structural  — Agent, CatalogTool, CatalogModel, CatalogSkill
      execution   — Session, Run, AgentCall, LLMCall, ToolCall, ProcessingCall
      trajectory  — State, Transition (add --level to filter)

    ``--cypher`` prints the Cypher query that would be executed, then exits
    without connecting to Neo4j.  The query is designed to be pasted directly
    into Neo4j Browser to visualise the full graph.

    Output can be piped: use ``-o -`` to force stdout regardless of format.

    Examples:

    \b
      mas-lab graph dump --session-id trip-planner/01-exp/baseline/item1/r1
      mas-lab graph dump --session-id trip-planner/01-exp/baseline/item1/r1 -f table
      mas-lab graph dump --session-id trip-planner/01-exp/baseline/item1/r1 --cypher --block trajectory
      mas-lab graph dump --session-id trip-planner/01-exp/baseline/item1/r1 -o - -f artifact
      mas-lab graph dump r1
    """
    if not run_id and not session_id:
        click.echo("Error: provide RUN_ID argument or --session-id option.", err=True)
        sys.exit(1)

    # Auto-detect structured session IDs passed as the positional run_id argument.
    # A session_id always contains '/' (e.g. trip-planner/01-exp/baseline/item1/r1).
    # A plain run_id never does (e.g. 'r1', 'abc123').
    if run_id and "/" in run_id and session_id is None:
        session_id = run_id
        run_id = None

    # ── Build Cypher strings for preview/execution ──────────────────────────
    if session_id:
        _q_nodes = (
            "MATCH (n {sessionId: $sid})\n"
            "RETURN labels(n) AS labels, properties(n) AS props"
        )
        _q_structural = (
            "// Structural (catalog) nodes shared by the same app:\n"
            "MATCH (n:KGNode {appId: $app, block: 'structural'})\n"
            "WHERE NOT n.sessionId = $sid\n"
            "RETURN labels(n) AS labels, properties(n) AS props"
        )
        _q_edges1 = (
            "MATCH (a {sessionId: $sid})-[r]->(b)\n"
            "RETURN labels(a)[0] AS from_label, properties(a) AS a_props,\n"
            "       type(r) AS rel_type, properties(r) AS r_props,\n"
            "       labels(b)[0] AS to_label, properties(b) AS b_props"
        )
        _q_edges2 = (
            "// Reverse direction (catalog → session edges):\n"
            "MATCH (a)-[r]->(b {sessionId: $sid})\n"
            "WHERE NOT a.sessionId = $sid\n"
            "RETURN labels(a)[0] AS from_label, properties(a) AS a_props,\n"
            "       type(r) AS rel_type, properties(r) AS r_props,\n"
            "       labels(b)[0] AS to_label, properties(b) AS b_props"
        )
        if show_cypher:
            sid = session_id

            # Build block-specific WHERE clause for the initial session MATCH
            if block_filter == "structural":
                # Structural-only: no session nodes, just catalog — skip appId step
                q = (
                    f"// ── sessionId={sid!r}  block='structural' ──\n"
                    f"MATCH (n:KGNode {{block: 'structural'}})\n"
                    f"WHERE EXISTS {{ MATCH (s {{sessionId: {sid!r}}}) WHERE s.appId = n.appId }}\n"
                    "OPTIONAL MATCH (n)-[r]->(m)\n"
                    "WHERE m:KGNode AND m.block = 'structural'\n"
                    "RETURN n, r, m"
                )
                click.echo(q)
                return

            if block_filter == "execution":
                where_block = f"AND n.block = 'execution'"
            elif block_filter == "trajectory":
                where_block = f"AND n.block = 'trajectory'"
                if level_filter:
                    lvls = [lv.strip() for lv in level_filter.split(",")]
                    lvls_cyph = "[" + ", ".join(f"{lv!r}" for lv in lvls) + "]"
                    where_block += f"\n  AND n.spanLevel IN {lvls_cyph}"
            else:  # all
                where_block = ""

            where_clause = f"WHERE n.sessionId = {sid!r}" + (f"\n  {where_block}" if where_block else "")

            # Single pasteable Neo4j Browser query:
            # 1. Collect session nodes (+ optional block filter)
            # 2. Extend the set with structural catalog nodes sharing the same appId
            # 3. Return all nodes + intra-set edges
            block_label = f"block={block_filter!r}" if block_filter != "all" else "all blocks"
            q = (
                f"// ── sessionId={sid!r}  {block_label} ──\n"
                f"// Orphan CallAnnotation nodes (no 'annotates' edge) are excluded.\n"
                f"// Re-normalize the trace to fix them: mas-lab graph normalize\n"
                f"MATCH (n) {where_clause}\n"
                f"WITH collect(DISTINCT n) AS sess,\n"
                f"     [x IN collect(n) WHERE x.appId IS NOT NULL | x.appId][0] AS aid\n"
                f"OPTIONAL MATCH (extra:KGNode {{block: 'structural'}})\n"
                f"  WHERE extra.appId = aid\n"
                f"    AND NOT extra.sessionId = {sid!r}\n"
                f"WITH sess, collect(DISTINCT extra) AS extras\n"
                f"WITH sess + extras AS all_nodes\n"
                f"UNWIND all_nodes AS n\n"
                f"WITH all_nodes, n\n"
                f"  WHERE NOT ('CallAnnotation' IN labels(n) AND NOT (n)-[:annotates]->())\n"
                f"OPTIONAL MATCH (n)-[r]->(m) WHERE m IN all_nodes\n"
                f"RETURN n, r, m"
            )
            click.echo(q)
            return
    else:
        _q_nodes = (
            "MATCH (n {runId: $rid})\n"
            "RETURN labels(n) AS labels, properties(n) AS props"
        )
        _q_edges1 = (
            "MATCH (a {runId: $rid})-[r]->(b)\n"
            "RETURN labels(a)[0] AS from_label, properties(a) AS a_props,\n"
            "       type(r) AS rel_type, properties(r) AS r_props,\n"
            "       labels(b)[0] AS to_label, properties(b) AS b_props"
        )
        _q_edges2 = (
            "// Edges where only one end has runId (e.g. Agent node):\n"
            "MATCH (a {runId: $rid})-[r]->(b)\n"
            "WHERE b.runId IS NULL\n"
            "RETURN labels(a)[0] AS from_label, properties(a) AS a_props,\n"
            "       type(r) AS rel_type, properties(r) AS r_props,\n"
            "       labels(b)[0] AS to_label, properties(b) AS b_props"
        )
        if show_cypher:
            rid = run_id

            if single_query:
                q = (
                    f"// ── ALL nodes + relationships for runId = {rid!r} (single query) ──\n"
                    f"MATCH (n {{runId: {rid!r}}})\n"
                    "OPTIONAL MATCH (n)-[r]->(m)\n"
                    "RETURN n, r, m"
                )
                click.echo(q)
                return

            # ── Query 1: all nodes ─────────────────────────────────────────
            q_nodes = (
                f"// ── NODES for runId = {rid!r}  (paste as-is) ──\n"
                f"MATCH (n {{runId: {rid!r}}})\n"
                "RETURN labels(n) AS labels, properties(n) AS props"
            )

            # ── Query 2: all relationships ─────────────────────────────────
            q_edges = (
                f"// ── RELATIONSHIPS for runId = {rid!r}  (paste as-is) ──\n"
                f"MATCH (a {{runId: {rid!r}}})-[r]->(b)\n"
                "RETURN labels(a)[0] AS from_label, properties(a) AS a_props,\n"
                "       type(r) AS rel_type, properties(r) AS r_props,\n"
                "       labels(b)[0] AS to_label, properties(b) AS b_props\n"
                "UNION ALL\n"
                f"MATCH (a {{runId: {rid!r}}})-[r]->(b)\n"
                f"WHERE b.runId IS NULL\n"
                "RETURN labels(a)[0] AS from_label, properties(a) AS a_props,\n"
                "       type(r) AS rel_type, properties(r) AS r_props,\n"
                "       labels(b)[0] AS to_label, properties(b) AS b_props"
            )

            click.echo(q_nodes)
            click.echo()
            click.echo(q_edges)
            return

    conn = resolve_neo4j_conn(uri=uri, user=user, database=database)
    uri, user, password, database = conn["uri"], conn["user"], conn["password"], conn["database"]

    try:
        from neo4j import GraphDatabase  # type: ignore
    except ImportError:
        click.echo('Error: neo4j driver not installed. Run: uv pip install -e "mas-lab[graph]" (from workspace root)', err=True)
        sys.exit(1)

    driver = GraphDatabase.driver(uri, auth=(user, password))
    try:
        with driver.session(database=database) as session:
            if session_id:
                # ── sessionId path: uses per-label indexes → index-backed full retrieval ──
                # Fetches ALL nodes for the session (multi-run sessions included)
                node_result = session.run(
                    "MATCH (n {sessionId: $sid}) "
                    "RETURN labels(n) AS labels, properties(n) AS props",
                    sid=session_id,
                )
                nodes = []
                for rec in node_result:
                    props = _neo4j_deserialize(dict(rec["props"]))
                    labels = rec["labels"]
                    props["node_type"] = labels[0] if labels else "Unknown"
                    nodes.append(props)
                # Also fetch structural nodes from the same app (shared catalog)
                app_id = ""
                for n in nodes:
                    if n.get("appId"):
                        app_id = n["appId"]
                        break
                if app_id:
                    structural_result = session.run(
                        "MATCH (n:KGNode {appId: $app, block: 'structural'}) "
                        "WHERE NOT n.sessionId = $sid "
                        "RETURN labels(n) AS labels, properties(n) AS props",
                        app=app_id, sid=session_id,
                    )
                    for rec in structural_result:
                        props = _neo4j_deserialize(dict(rec["props"]))
                        labels = rec["labels"]
                        props["node_type"] = labels[0] if labels else "Unknown"
                        nodes.append(props)
                # Edges: retrieve ALL edges where at least one endpoint is in the session.
                edge_result = session.run(
                    "MATCH (a {sessionId: $sid})-[r]->(b) "
                    "RETURN "
                    "  labels(a)[0] AS from_label, properties(a) AS a_props, "
                    "  type(r) AS rel_type, properties(r) AS r_props, "
                    "  labels(b)[0] AS to_label, properties(b) AS b_props",
                    sid=session_id,
                )
                # Also pick up reverse direction (e.g. Session←AgentCall edges if any)
                edge_result2 = session.run(
                    "MATCH (a)-[r]->(b {sessionId: $sid}) "
                    "WHERE NOT a.sessionId = $sid "
                    "RETURN "
                    "  labels(a)[0] AS from_label, properties(a) AS a_props, "
                    "  type(r) AS rel_type, properties(r) AS r_props, "
                    "  labels(b)[0] AS to_label, properties(b) AS b_props",
                    sid=session_id,
                )
                # Use session_id as the document key
                run_id = run_id or session_id
            else:
                # ── runId path (original behaviour) ──
                node_result = session.run(
                    "MATCH (n {runId: $rid}) "
                    "RETURN labels(n) AS labels, properties(n) AS props",
                    rid=run_id,
                )
                nodes = []
                for rec in node_result:
                    props = _neo4j_deserialize(dict(rec["props"]))
                    labels = rec["labels"]
                    props["node_type"] = labels[0] if labels else "Unknown"
                    nodes.append(props)

                # Fetch all edges between nodes of this runId
                edge_result = session.run(
                    "MATCH (a {runId: $rid})-[r]->(b) "
                    "RETURN "
                    "  labels(a)[0] AS from_label, properties(a) AS a_props, "
                    "  type(r) AS rel_type, properties(r) AS r_props, "
                    "  labels(b)[0] AS to_label, properties(b) AS b_props",
                    rid=run_id,
                )
                # Also fetch edges where only one end has runId (e.g. Agent node)
                edge_result2 = session.run(
                    "MATCH (a {runId: $rid})-[r]->(b) "
                    "WHERE b.runId IS NULL "
                    "RETURN "
                    "  labels(a)[0] AS from_label, properties(a) AS a_props, "
                    "  type(r) AS rel_type, properties(r) AS r_props, "
                    "  labels(b)[0] AS to_label, properties(b) AS b_props",
                    rid=run_id,
                )
            id_set: set = {n.get("id") for n in nodes}

            edges = []
            seen_edges: set = set()

            def _node_id(props: dict) -> str:
                """Return the universal id field set by the normalizer."""
                return props.get("id") or ""

            def _add_edges(result) -> None:
                for rec in result:
                    a_props   = _neo4j_deserialize(dict(rec["a_props"]))
                    b_props   = _neo4j_deserialize(dict(rec["b_props"]))
                    from_type = (rec["from_label"] or "").lower()
                    to_type   = (rec["to_label"]   or "").lower()
                    rel_type  = rec["rel_type"]
                    r_props   = _neo4j_deserialize(dict(rec["r_props"]))
                    # Determine IDs using merge-key convention (covers all node types)
                    from_id = _node_id(a_props)
                    to_id   = _node_id(b_props)
                    key = (from_id, rel_type, to_id)
                    if key in seen_edges:
                        continue
                    seen_edges.add(key)
                    edge = {
                        "edge_type": rel_type,
                        "from_id":   from_id,
                        "from_type": from_type,
                        "to_id":     to_id,
                        "to_type":   to_type,
                        **r_props,
                    }
                    edges.append(edge)

            _add_edges(edge_result)
            _add_edges(edge_result2)

    finally:
        driver.close()

    doc = {
        "run_id": run_id,
        "meta": {
            "source": f"neo4j:{uri}",
            "database": database,
            "query_by": "session_id" if session_id else "run_id",
            "nodes": len(nodes),
            "edges": len(edges),
        },
        "nodes": nodes,
        "edges": edges,
    }

    # ── Apply --block filter to the in-memory result ──────────────────────
    if block_filter != "all":
        nodes = [n for n in nodes if n.get("block") == block_filter]
        node_ids = {n.get("id") for n in nodes}
        edges = [e for e in edges if e.get("from_id") in node_ids or e.get("to_id") in node_ids]
        doc["nodes"]       = nodes
        doc["edges"]       = edges
        doc["meta"]["nodes"] = len(nodes)
        doc["meta"]["edges"] = len(edges)

    # ── stdout sentinel ────────────────────────────────────────────────────
    to_stdout = output is None or str(output) == "-"

    # ── Render output in requested format ─────────────────────────────────
    if not validate_only:
        if output_format == "table":
            _emit_dump_table(nodes, edges, to_stdout=to_stdout, output=output)

        elif output_format == "csv":
            _emit_dump_csv(nodes, edges, output=output, to_stdout=to_stdout)

        elif output_format == "trajectory":
            _emit_dump_trajectory(nodes, edges, to_stdout=to_stdout, output=output)

        else:  # artifact (default)
            json_str = json.dumps(doc, indent=2, ensure_ascii=False)
            if not to_stdout:
                assert output is not None
                output.write_text(json_str, encoding="utf-8")
                click.echo(f"  run_id  : {run_id}")
                click.echo(f"  nodes   : {len(nodes)}")
                click.echo(f"  edges   : {len(edges)}")
                click.echo(f"  written → {output}")
                if json_out:
                    click.echo(json_str)
            else:
                click.echo(json_str)

    # ── Optional in-place validation ─────────────────────────────────────────
    if run_validate or validate_strict or validate_only:
        if not validate_only:
            click.echo()
        passed = _run_validate(
            nodes, edges, run_id or session_id or "",
            json_out,
            strict=validate_strict,
        )
        if validate_only and not passed:
            sys.exit(1)


# ---------------------------------------------------------------------------
# mas-lab graph compare
# ---------------------------------------------------------------------------

@graph_group.command("compare")
@click.argument("kg_file", type=click.Path(exists=True, dir_okay=False))
@click.option("--uri",      default=None, show_default="connections.yaml or NEO4J_URI env var",
              help="Neo4j bolt URI.")
@click.option("--user",     default=None, show_default="connections.yaml or NEO4J_USER env var")
@click.option("--database", default=None, show_default="connections.yaml or NEO4J_DATABASE env var")
@click.option("--json-output", "json_out", is_flag=True,
              help="Print full diff report as JSON.")
def compare_cmd(
    kg_file: str,
    uri: Optional[str],
    user: Optional[str],
    database: Optional[str],
    json_out: bool,
) -> None:
    """Compare a local KG_FILE against what is stored in Neo4j.

    Dumps the matching run_id from Neo4j then performs a three-way diff:

    \b
      LOCAL_ONLY  — nodes/edges present in KG_FILE but absent in Neo4j
      NEO4J_ONLY  — nodes/edges in Neo4j but absent in KG_FILE
      PROP_DIFF   — nodes present in both but with differing scalar properties

    Safe to run before any push — it only reads from Neo4j.  Exit code 0
    means no differences; exit code 1 means differences were found.

    Examples:

    \b
      mas-lab graph compare /path/to/kg.json
      mas-lab graph compare /path/to/kg.json --json-output
      mas-lab graph compare /path/to/kg.json --uri bolt://neo4j.internal:7687
    """
    from collections import Counter

    conn = resolve_neo4j_conn(uri=uri, user=user, database=database)
    uri, user, password, database = conn["uri"], conn["user"], conn["password"], conn["database"]

    # Load local kg.json
    with Path(kg_file).open(encoding="utf-8") as f:
        local_kg = json.load(f)
    local_nodes: list = local_kg.get("nodes", [])
    local_edges: list = local_kg.get("edges", [])
    run_id: str = local_kg.get("run_id", "")
    # Prefer session_id for comparison — uses per-label indexes (faster, multi-run safe)
    # Look for both snake_case (raw kg.json) and camelCase (post-denormalize).
    local_session_id: str = next(
        (
            n.get("sessionId") or n.get("session_id") or ""
            for n in local_nodes if n.get("node_type") == "Session"
        ),
        "",
    )

    if not run_id and not local_session_id:
        click.echo("Error: kg.json has neither run_id nor a Session node — cannot query Neo4j.", err=True)
        sys.exit(1)

    # Denormalize local nodes/edges before comparison so that session_id/app_name/source
    # attributes match what Neo4j stores (push always denormalizes before writing).
    # This avoids false PROP_DIFF on denormalization-injected fields.
    try:
        from mas.lab.graph.steps.denormalize import denormalize as _denorm
        local_nodes, local_edges = _denorm(local_nodes, local_edges)
    except Exception:
        pass  # If denormalize unavailable, compare raw (old behaviour)

    # Dump matching data from Neo4j via the dump logic
    # Use session_id when available — backed by per-label indexes, faster than run_id scan
    from click.testing import CliRunner
    runner = CliRunner()
    if local_session_id:
        dump_args = ["--session-id", local_session_id]
    else:
        dump_args = [run_id]
    dump_args += ["--uri", uri, "--user", user, "--database", database]
    dump_result = runner.invoke(dump_cmd, dump_args)
    if dump_result.exit_code != 0:
        click.echo(f"Error dumping from Neo4j: {dump_result.output}", err=True)
        sys.exit(1)

    try:
        neo4j_kg = json.loads(dump_result.output)
    except json.JSONDecodeError:
        # No data in Neo4j — treat as empty
        neo4j_kg = {"nodes": [], "edges": []}

    neo4j_nodes: list = neo4j_kg.get("nodes", [])
    neo4j_edges: list = neo4j_kg.get("edges", [])

    # ----- node comparison -----
    # Key = (node_type, merge_key_value) — using camelCase ontology keys.
    # After denormalize(), local_nodes have camelCase keys matching Neo4j storage.
    _MERGE_KEYS = {
        "Run": "runId", "Agent": "agentId", "Session": "sessionId",
        "State": "stateNodeId", "Transition": "transitionId",
    }
    _DEFAULT_MK = "callId"

    def _node_key(n: dict) -> tuple:
        nt = n.get("node_type", "?")
        mk = _MERGE_KEYS.get(nt, _DEFAULT_MK)
        return (nt, str(n.get(mk, "")))

    local_node_map  = {_node_key(n): n for n in local_nodes}
    neo4j_node_map  = {_node_key(n): n for n in neo4j_nodes}

    local_only_nodes  = [
        {"key": list(k), "props": local_node_map[k]}
        for k in sorted(set(local_node_map) - set(neo4j_node_map))
    ]
    neo4j_only_nodes  = [
        {"key": list(k), "props": neo4j_node_map[k]}
        for k in sorted(set(neo4j_node_map) - set(local_node_map))
    ]
    # Property diffs for nodes present in both
    prop_diffs = []
    for key in sorted(set(local_node_map) & set(neo4j_node_map)):
        ln = local_node_map[key]
        nn = neo4j_node_map[key]
        all_keys = set(ln) | set(nn)
        diffs = {}
        for k in all_keys:
            lv = ln.get(k)
            nv = nn.get(k)
            if lv != nv:
                diffs[k] = {"local": lv, "neo4j": nv}
        if diffs:
            prop_diffs.append({"key": list(key), "diffs": diffs})

    # ----- edge comparison -----
    def _edge_key(e: dict) -> tuple:
        return (e.get("edge_type", ""), str(e.get("from_id", "")), str(e.get("to_id", "")))

    local_edge_set  = {_edge_key(e) for e in local_edges}
    neo4j_edge_set  = {_edge_key(e) for e in neo4j_edges}
    local_only_edges  = sorted(local_edge_set  - neo4j_edge_set)
    neo4j_only_edges  = sorted(neo4j_edge_set  - local_edge_set)

    # ----- summary -----
    has_diff = bool(local_only_nodes or neo4j_only_nodes or prop_diffs
                    or local_only_edges or neo4j_only_edges)

    report = {
        "run_id":            run_id,
        "kg_file":           str(kg_file),
        "local_node_count":  len(local_nodes),
        "neo4j_node_count":  len(neo4j_nodes),
        "local_edge_count":  len(local_edges),
        "neo4j_edge_count":  len(neo4j_edges),
        "local_only_nodes":  local_only_nodes,
        "neo4j_only_nodes":  neo4j_only_nodes,
        "prop_diffs":        prop_diffs,
        "local_only_edges":  [list(e) for e in local_only_edges],
        "neo4j_only_edges":  [list(e) for e in neo4j_only_edges],
        "identical":         not has_diff,
    }

    if json_out:
        click.echo(json.dumps(report, indent=2))
    else:
        click.echo(f"run_id : {run_id}")
        click.echo(f"local  : {len(local_nodes)} nodes, {len(local_edges)} edges")
        click.echo(f"neo4j  : {len(neo4j_nodes)} nodes, {len(neo4j_edges)} edges")
        click.echo()

        if not has_diff:
            click.echo(click.style("✓  IDENTICAL — local KG matches Neo4j exactly", fg="green"))
        else:
            if local_only_nodes:
                click.echo(click.style(
                    f"  LOCAL_ONLY nodes ({len(local_only_nodes)}) — not yet pushed:", fg="yellow"))
                for item in local_only_nodes[:20]:
                    click.echo(f"    {item['key']}")
                if len(local_only_nodes) > 20:
                    click.echo(f"    … and {len(local_only_nodes)-20} more")

            if neo4j_only_nodes:
                click.echo(click.style(
                    f"  NEO4J_ONLY nodes ({len(neo4j_only_nodes)}) — in Neo4j but not in local KG:",
                    fg="red"))
                for item in neo4j_only_nodes[:20]:
                    click.echo(f"    {item['key']}")

            if prop_diffs:
                click.echo(click.style(
                    f"  PROP_DIFF ({len(prop_diffs)} nodes with differing properties):", fg="cyan"))
                for d in prop_diffs[:10]:
                    click.echo(f"    {d['key']}")
                    for k, v in list(d["diffs"].items())[:5]:
                        click.echo(f"      {k}: local={v['local']!r}  neo4j={v['neo4j']!r}")

            if local_only_edges:
                click.echo(click.style(
                    f"  LOCAL_ONLY edges ({len(local_only_edges)}) — not yet pushed:", fg="yellow"))
                for e in local_only_edges[:20]:
                    click.echo(f"    {e}")

            if neo4j_only_edges:
                click.echo(click.style(
                    f"  NEO4J_ONLY edges ({len(neo4j_only_edges)}):", fg="red"))
                for e in neo4j_only_edges[:20]:
                    click.echo(f"    {e}")

    sys.exit(1 if has_diff else 0)


# ---------------------------------------------------------------------------
# mas-lab graph rename-session
# ---------------------------------------------------------------------------

@graph_group.command("rename-session")
@click.argument("old_session_id")
@click.argument("new_session_id")
@click.option("--uri",      default=None, show_default="connections.yaml or NEO4J_URI env var")
@click.option("--user",     default=None, show_default="connections.yaml or NEO4J_USER env var")
@click.option("--database", default=None, show_default="connections.yaml or NEO4J_DATABASE env var")
@click.option("--yes", "-y", is_flag=True, help="Skip confirmation prompt.")
def rename_session_cmd(
    old_session_id: str,
    new_session_id: str,
    uri: Optional[str],
    user: Optional[str],
    database: Optional[str],
    yes: bool,
) -> None:
    """Rename a session in Neo4j: replace OLD_SESSION_ID with NEW_SESSION_ID.

    Updates every node and edge whose ``session_id`` property equals
    OLD_SESSION_ID, and also updates the Session node's ``id`` field
    (since Session.id == session_id after the universal-id refactor).

    Useful to apply a structured name to a session pushed without --session-id.

    Examples:

    \b
      mas-lab graph rename-session session-r1 trip-planner/01-semantic-grouping/baseline/item1/r1
      mas-lab graph rename-session session-r1 trip-planner/01-semantic-grouping/baseline/item1/r1 --yes
    """
    conn = resolve_neo4j_conn(uri=uri, user=user, database=database)
    uri, user, password, database = conn["uri"], conn["user"], conn["password"], conn["database"]

    if not yes:
        click.confirm(
            f"Rename session_id {old_session_id!r} -> {new_session_id!r} in {uri}/{database}?",
            abort=True,
        )

    try:
        from neo4j import GraphDatabase  # type: ignore
    except ImportError:
        click.echo('Error: neo4j driver not installed. Run: uv pip install -e "mas-lab[graph]" (from workspace root)', err=True)
        sys.exit(1)

    driver = GraphDatabase.driver(uri, auth=(user, password))
    try:
        with driver.session(database=database) as sess:
            # Pre-check: source session must exist, target must not
            src_cnt = int(
                (sess.run("MATCH (n:KGNode {id: $id}) RETURN count(n) AS cnt", id=old_session_id)
                 .single(strict=False) or {}).get("cnt", 0)
            )
            dst_cnt = int(
                (sess.run("MATCH (n:KGNode {id: $id}) RETURN count(n) AS cnt", id=new_session_id)
                 .single(strict=False) or {}).get("cnt", 0)
            )
            if src_cnt == 0:
                click.echo(
                    f"Error: session {old_session_id!r} not found in Neo4j.",
                    err=True,
                )
                sys.exit(1)
            if dst_cnt > 0:
                click.echo(
                    f"Error: target session_id {new_session_id!r} already exists "
                    f"— drop it first with: mas-lab graph drop {new_session_id}",
                    err=True,
                )
                sys.exit(1)
            # 1. Rename Session node id (KGNode UNIQUE constraint — must go first)
            r1 = sess.run(
                "MATCH (n:Session:KGNode {id: $old}) SET n.id = $new "
                "RETURN count(n) AS cnt",
                old=old_session_id, new=new_session_id,
            )
            id_updated = int((r1.single(strict=False) or {}).get("cnt", 0))
            # 2. Rename sessionId on all nodes (includes the Session node itself)
            r2 = sess.run(
                "MATCH (n {sessionId: $old}) SET n.sessionId = $new "
                "RETURN count(n) AS cnt",
                old=old_session_id, new=new_session_id,
            )
            nodes_updated = int((r2.single(strict=False) or {}).get("cnt", 0))
            # 3. Rename sessionId on all relationships
            r3 = sess.run(
                "MATCH ()-[r {sessionId: $old}]->() SET r.sessionId = $new "
                "RETURN count(r) AS cnt",
                old=old_session_id, new=new_session_id,
            )
            rels_updated = int((r3.single(strict=False) or {}).get("cnt", 0))
    finally:
        driver.close()

    click.echo(f"  {old_session_id!r}  ->  {new_session_id!r}")
    click.echo(f"  nodes updated     : {nodes_updated}")
    click.echo(f"  node ids updated  : {id_updated}")
    click.echo(f"  edges updated     : {rels_updated}")


# ---------------------------------------------------------------------------
# Benchmark helpers (shared by push-benchmark / sessions-exported / dataset-create)
# ---------------------------------------------------------------------------

def _resolve_benchmark_run_dir(
    benchmark_id: str,
    output_dir: Optional[Path] = None,
) -> Path:
    """Resolve the output directory that holds trace files for a benchmark run.

    Priority:
    1. If *benchmark_id* is an existing directory path — use it directly.
    2. Otherwise resolve via :class:`BenchmarkRunManager` using the full or
       short (8-char) benchmark UUID.  ``metadata.run_dir`` is used (the
       experiment output dir, not the benchmark store dir).

    Raises :class:`click.ClickException` when no matching run is found.
    """
    # Fast path: direct path
    p = Path(benchmark_id)
    if p.exists() and p.is_dir():
        return p.resolve()

    try:
        from mas.lab.benchmark.run_manager import BenchmarkRunManager
    except ImportError as exc:
        raise click.ClickException(
            f"mas-lab-bench not installed — cannot resolve benchmark by ID. "
            f"Pass an output directory path directly.  ({exc})"
        )

    run_manager = BenchmarkRunManager(benchmarks_root=output_dir)
    result = run_manager.get_run(benchmark_id)
    if not result:
        raise click.ClickException(
            f"Benchmark {benchmark_id!r} not found. "
            "Use 'mas-lab benchmark list' to see available runs, "
            "or pass an output directory path directly."
        )
    metadata, _bm_dir = result
    # metadata.run_dir points to the actual experiment output (may be outside
    # the benchmark store — e.g. my-lab/output/01-*).
    run_dir = Path(metadata.run_dir) if metadata.run_dir else _bm_dir
    return run_dir.resolve()


def _enumerate_benchmark_traces(run_dir: Path) -> list:
    """Return trace-representative paths found under *run_dir*, sorted.

    Primary:  ``events.jsonl`` (full trace files, preferred when present).
    Fallback: ``run_info.json`` — used when the benchmark writes run_info records
              directly (e.g. trip-planner.lab which stores traces in the trace
              cache, not alongside the output files).

    Uses ``os.walk(..., followlinks=True)`` so symlinked ``traces/`` directories
    are traversed correctly.  ``Path.rglob()`` does NOT follow symlinks.
    """
    events_files: list = []
    runinfo_files: list = []
    for dirpath, _dirnames, filenames in os.walk(str(run_dir), followlinks=True):
        for fname in filenames:
            if fname == "events.jsonl":
                events_files.append(Path(dirpath) / fname)
            elif fname == "run_info.json":
                runinfo_files.append(Path(dirpath) / fname)
    if events_files:
        return sorted(events_files)
    return sorted(runinfo_files)


def _load_run_info(trace_path: Path) -> dict:
    """Load the ``run_info.json`` that sits next to the trace's parent dir.

    The canonical layout is::

        {run_dir}/{scenario}/{item}/{run}/run_info.json
        {run_dir}/{scenario}/{item}/{run}/traces/events.jsonl   ← trace_path

    Returns an empty dict if the file does not exist or cannot be parsed.
    """
    run_output_dir = trace_path.parent
    if run_output_dir.name == "traces":
        run_output_dir = run_output_dir.parent
    info_path = run_output_dir / "run_info.json"
    if info_path.exists():
        try:
            return json.loads(info_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


# ---------------------------------------------------------------------------
# mas-lab graph push-benchmark
# ---------------------------------------------------------------------------

@graph_group.command("push-benchmark")
@click.argument("benchmark_id", metavar="BENCHMARK_ID_OR_DIR")
@click.option(
    "--output-dir", "output_dir", type=Path, default=None,
    help="Override benchmark store root (default: from lab-config.yaml or ~/.mas-lab/benchmarks).",
)
@click.option(
    "--uri",      default=None, show_default="connections.yaml or NEO4J_URI env var",
    help="Neo4j bolt URI.",
)
@click.option(
    "--user",     default=None, show_default="connections.yaml or NEO4J_USER env var",
)
@click.option(
    "--database", default=None, show_default="connections.yaml or NEO4J_DATABASE env var",
)
@click.option(
    "--ontology-path", "ontology_path", default=None,
    help="Path to mas-ontology.ttl. Default: auto-resolved.",
)
@click.option(
    "--dry-run", is_flag=True,
    help="Show what would be pushed without writing to Neo4j.",
)
@click.option(
    "--workers", default=4, show_default=True,
    help="Number of parallel push workers (Neo4j driver is thread-safe). "
         "Use 1 to push serially.",
)
@click.option(
    "--json-output", "json_out", is_flag=True,
    help="Print final summary as JSON.",
)
def push_benchmark_cmd(
    benchmark_id: str,
    output_dir: Optional[Path],
    uri: Optional[str],
    user: Optional[str],
    database: Optional[str],
    ontology_path: Optional[str],
    dry_run: bool,
    workers: int,
    json_out: bool,
) -> None:
    """Push all trace sessions from a benchmark run to Neo4j.

    BENCHMARK_ID_OR_DIR can be:

    \b
      • A short or full benchmark UUID (e.g. ``a1b2c3d4``)
        as shown by ``mas-lab benchmark list``.
      • A direct path to the experiment output directory
        (e.g. ``my-lab/output/01-experiment``).

    Each ``events.jsonl`` found under the output directory is processed with
    the same idempotent logic as ``mas-lab graph ingest``:

    \b
      1. Derive the ``session_id`` from the lab directory hierarchy.
      2. Skip if the session is already present in Neo4j.
      3. Otherwise normalize + push.

    The command prints a live progress line for each session and a final
    summary (pushed / skipped / failed).

    Examples:

    \b
      # Export every session in the last benchmark
      mas-lab graph push-benchmark last

      # Export from a specific benchmark UUID
      mas-lab graph push-benchmark a1b2c3d4

      # Export directly from an output directory
      mas-lab graph push-benchmark my-lab/output/01-experiment

      # Dry-run: show which sessions would be pushed
      mas-lab graph push-benchmark a1b2c3d4 --dry-run
    """
    run_dir = _resolve_benchmark_run_dir(benchmark_id, output_dir)
    traces = _enumerate_benchmark_traces(run_dir)

    if not traces:
        click.echo(f"  No events.jsonl files found under {run_dir}", err=True)
        sys.exit(1)

    click.echo(f"  benchmark dir : {run_dir}")
    click.echo(f"  traces found  : {len(traces)}")
    click.echo()

    # ── Imports ──────────────────────────────────────────────────────────────
    try:
        from mas.lab.graph.steps.normalize_manifold import (
            normalize_events,
            extract_graph,
            _OntologyIndex,
            _resolve_ontology_path,
        )
        from mas.lab.graph.steps.neo4j_push import (
            _Neo4jWriter,
            _node_unwind_batches,
            _edge_unwind_batches,
        )
        from mas.lab.graph.steps.denormalize import denormalize as _denormalize
    except ImportError as e:
        click.echo(f"Error: mas-lab-graph not installed. {e}", err=True)
        sys.exit(1)

    # ── Credentials ──────────────────────────────────────────────────────────
    conn = resolve_neo4j_conn(uri=uri, user=user, database=database)
    neo4j_uri, neo4j_user, password, neo4j_db = (
        conn["uri"], conn["user"], conn["password"], conn["database"]
    )

    # ── Load ontology once (module-level cache → free after first call) ───────
    ttl_path = _resolve_ontology_path(ontology_path)
    ontology = _OntologyIndex.load(ttl_path)

    # ── Open ONE persistent Neo4j driver for all 250 sessions ────────────────
    neo4j_conn = {"uri": neo4j_uri, "username": neo4j_user, "password": password, "database": neo4j_db}
    if not dry_run:
        writer = _Neo4jWriter(neo4j_conn)

    # ── Pre-fetch all existing session IDs under the same lab prefix ─────────
    # Derive the lab prefix from the first trace we can resolve
    lab_prefix: Optional[str] = None
    for _t in traces:
        _sid = _session_id_from_lab(_t)
        if _sid and "/" in _sid:
            lab_prefix = _sid.split("/")[0]
            break

    existing_sids: set = set()
    if not dry_run:
        with writer._driver.session(database=neo4j_db) as _ns:
            if lab_prefix:
                _rows = _ns.run(
                    "MATCH (s:Session) WHERE s.sessionId STARTS WITH $p "
                    "RETURN s.sessionId AS sid",
                    p=lab_prefix,
                ).data()
            else:
                _rows = _ns.run(
                    "MATCH (s:Session) RETURN s.sessionId AS sid"
                ).data()
            existing_sids = {r["sid"] for r in _rows}

        # ── Ensure indexes once — not on every session ────────────────────────
        writer.ensure_indexes()

    # ── Iterate traces — parallel push ────────────────────────────────────────
    # Sort into: skip vs to_process lists (serial, output is immediate)
    to_process: list = []
    pushed = 0
    skipped = 0
    failed = 0
    results_detail: list = []

    for idx, trace in enumerate(traces, 1):
        effective_sid = _session_id_from_lab(trace)
        if not effective_sid:
            try:
                effective_sid = f"session-{trace.parts[-3]}"
            except IndexError:
                effective_sid = f"session-{trace.stem}"

        if effective_sid in existing_sids:
            click.echo(f"  [skip] {effective_sid}")
            skipped += 1
            results_detail.append({"session_id": effective_sid, "status": "skipped"})
            continue

        if dry_run:
            click.echo(f"  [dry ] {effective_sid}")
            pushed += 1
            results_detail.append({"session_id": effective_sid, "status": "would_push"})
            continue

        to_process.append((idx, trace, effective_sid))

    if not to_process:
        click.echo(f"\n  nothing to push — all {skipped} sessions already in Neo4j")
    else:
        click.echo(f"\n  pushing {len(to_process)} sessions ({workers} workers) …\n")

    # ── Worker function (runs in thread pool) ─────────────────────────────────
    import threading as _threading
    _print_lock = _threading.Lock()

    def _push_trace(job):
        idx, trace, effective_sid = job
        try:
            run_id = trace.parts[-3] if len(trace.parts) >= 3 else trace.stem
            evs: list = []
            with trace.open(encoding="utf-8") as _f:
                for _line in _f:
                    _line = _line.strip()
                    if _line:
                        evs.append(json.loads(_line))

            if not evs:
                return {"session_id": effective_sid, "status": "empty", "idx": idx}

            norm = normalize_events(evs, ontology, run_id)
            nds, eds = extract_graph(norm, session_id_override=effective_sid)

            sid_parts = effective_sid.split("/")
            _app = sid_parts[0] if sid_parts else ""
            _anns: dict = {"orchestrator": "mas-ctl"}
            if len(sid_parts) > 1: _anns["experiment"] = sid_parts[1]
            if len(sid_parts) > 2: _anns["scenario"]   = sid_parts[2]
            if len(sid_parts) > 3: _anns["testItem"]   = sid_parts[3]
            if len(sid_parts) > 4: _anns["runLabel"]   = sid_parts[4]

            from collections import defaultdict as _dd
            nds, eds = _denormalize(nds, eds, app_name=_app, source="mas-lab", annotations=_anns)
            nbt = {t: [] for t in set(n.get("node_type", "ExecutionElement") for n in nds)}
            for n in nds:
                nbt[n.get("node_type", "ExecutionElement")].append(n)
            node_b = _node_unwind_batches(nbt)
            edge_b = _edge_unwind_batches(eds, nbt)
            committed = writer.run_unwind_batches(node_b, edge_b)

            msg = click.style(
                f"  [{idx:>3}/{len(traces)}] ✓  {effective_sid}  "
                f"({len(nds)} nodes, {len(eds)} edges)",
                fg="green",
            )
            with _print_lock:
                click.echo(msg)
            return {"session_id": effective_sid, "status": "pushed",
                    "nodes": len(nds), "edges": len(eds), "rows": committed}

        except Exception as exc:
            msg = click.style(f"  [{idx:>3}/{len(traces)}] ✗  {effective_sid}: {exc}", fg="red")
            with _print_lock:
                click.echo(msg, err=True)
            return {"session_id": effective_sid, "status": "failed", "error": str(exc)}

    # ── Execute with thread pool ───────────────────────────────────────────────
    if to_process and not dry_run:
        import concurrent.futures as _cf
        with _cf.ThreadPoolExecutor(max_workers=workers) as pool:
            for res in pool.map(_push_trace, to_process):
                results_detail.append(res)
                if res["status"] == "pushed":
                    pushed += 1
                else:
                    failed += 1

    # ── Close persistent Neo4j connection ─────────────────────────────────────
    if not dry_run:
        writer.close()

    # ── Summary ───────────────────────────────────────────────────────────────
    summary = {
        "benchmark_dir": str(run_dir),
        "total": len(traces),
        "pushed": pushed,
        "skipped": skipped,
        "failed": failed,
        "dry_run": dry_run,
    }

    if json_out:
        click.echo(json.dumps({"summary": summary, "sessions": results_detail}, indent=2))
    else:
        click.echo()
        click.echo(f"  total   : {len(traces)}")
        click.echo(f"  pushed  : {pushed}")
        click.echo(f"  skipped : {skipped}")
        if failed:
            click.echo(click.style(f"  failed  : {failed}", fg="red"))

    if failed:
        sys.exit(1)


# ---------------------------------------------------------------------------
# mas-lab graph sessions-exported
# ---------------------------------------------------------------------------

@graph_group.command("sessions-exported")
@click.argument("benchmark_id", metavar="BENCHMARK_ID_OR_DIR")
@click.option(
    "--output-dir", "output_dir", type=Path, default=None,
    help="Override benchmark store root.",
)
@click.option(
    "--uri",      default=None, show_default="connections.yaml or NEO4J_URI env var",
)
@click.option(
    "--user",     default=None, show_default="connections.yaml or NEO4J_USER env var",
)
@click.option(
    "--database", default=None, show_default="connections.yaml or NEO4J_DATABASE env var",
)
@click.option(
    "--missing-only", is_flag=True,
    help="Print only session IDs not yet exported to Neo4j.",
)
@click.option(
    "--json-output", "json_out", is_flag=True,
    help="Print result as JSON.",
)
def sessions_exported_cmd(
    benchmark_id: str,
    output_dir: Optional[Path],
    uri: Optional[str],
    user: Optional[str],
    database: Optional[str],
    missing_only: bool,
    json_out: bool,
) -> None:
    """List session IDs from a benchmark and their Neo4j export status.

    BENCHMARK_ID_OR_DIR identifies the benchmark (same as push-benchmark).

    Each row shows:

    \b
      ✓ exported   — session is present in Neo4j
      ✗ missing    — session has a local trace but is not in Neo4j yet

    The ``--missing-only`` flag restricts output to sessions not yet exported,
    which is useful to feed a follow-up ``push-benchmark`` call.

    Examples:

    \b
      mas-lab graph sessions-exported a1b2c3d4
      mas-lab graph sessions-exported a1b2c3d4 --missing-only
      mas-lab graph sessions-exported my-lab/output/01-experiment
      mas-lab graph sessions-exported a1b2c3d4 --json-output
    """
    run_dir = _resolve_benchmark_run_dir(benchmark_id, output_dir)
    traces = _enumerate_benchmark_traces(run_dir)

    if not traces:
        click.echo(f"  No events.jsonl files found under {run_dir}", err=True)
        sys.exit(1)

    # Derive local session IDs
    local_sessions: list = []
    for trace in traces:
        sid = _session_id_from_lab(trace)
        if not sid:
            try:
                sid = f"session-{trace.parts[-3]}"
            except IndexError:
                sid = f"session-{trace.stem}"
        run_info = _load_run_info(trace)
        local_sessions.append({
            "session_id": sid,
            "trace": str(trace),
            "scenario": run_info.get("scenario", ""),
            "item_id": run_info.get("item_id", ""),
            "run_idx": run_info.get("run_idx", ""),
        })

    # Query Neo4j for existing sessions (batch)
    try:
        from neo4j import GraphDatabase  # type: ignore
    except ImportError:
        click.echo('Error: neo4j driver not installed.', err=True)
        sys.exit(1)

    conn = resolve_neo4j_conn(uri=uri, user=user, database=database)
    neo4j_uri, neo4j_user, password, neo4j_db = (
        conn["uri"], conn["user"], conn["password"], conn["database"]
    )

    lab_prefix = None
    for s in local_sessions:
        sid = s["session_id"]
        if "/" in sid:
            lab_prefix = sid.split("/")[0]
            break

    drv = GraphDatabase.driver(neo4j_uri, auth=(neo4j_user, password))
    try:
        with drv.session(database=neo4j_db) as _ns:
            if lab_prefix:
                _rows = _ns.run(
                    "MATCH (s:Session) WHERE s.sessionId STARTS WITH $p "
                    "RETURN s.sessionId AS sid, "
                    "count{(n:KGNode {sessionId: s.sessionId})} AS node_count",
                    p=lab_prefix,
                ).data()
            else:
                _rows = _ns.run(
                    "MATCH (s:Session) "
                    "RETURN s.sessionId AS sid, "
                    "count{(n:KGNode {sessionId: s.sessionId})} AS node_count"
                ).data()
        existing_map = {r["sid"]: r.get("node_count", 0) for r in _rows}
    finally:
        drv.close()

    # Annotate local sessions with exported status
    rows = []
    n_exported = 0
    n_missing = 0
    for s in local_sessions:
        sid = s["session_id"]
        if sid in existing_map:
            s["exported"] = True
            s["neo4j_nodes"] = existing_map[sid]
            n_exported += 1
        else:
            s["exported"] = False
            s["neo4j_nodes"] = 0
            n_missing += 1
        rows.append(s)

    if json_out:
        click.echo(json.dumps({
            "benchmark_dir": str(run_dir),
            "sessions": rows,
            "total": len(rows),
            "exported": n_exported,
            "missing": n_missing,
        }, indent=2))
        return

    # Table output
    click.echo(f"  benchmark dir : {run_dir}")
    click.echo(f"  total         : {len(rows)}")
    click.echo(f"  exported      : {n_exported}")
    click.echo(f"  missing       : {n_missing}")
    click.echo()

    header = f"  {'ST':<2}  {'SESSION_ID':<60}  {'NODES':>6}  {'SCENARIO':<28}  ITEM"
    sep    = "  " + "-" * 110
    click.echo(header)
    click.echo(sep)

    for s in rows:
        if missing_only and s["exported"]:
            continue
        icon = click.style("✓", fg="green") if s["exported"] else click.style("✗", fg="yellow")
        sid  = s["session_id"]
        cnt  = s["neo4j_nodes"]
        sc   = s.get("scenario", "")[:28]
        item = s.get("item_id", "")
        click.echo(f"  {icon}   {sid:<60}  {cnt:>6}  {sc:<28}  {item}")

    click.echo()
    click.echo(f"  exported {n_exported}/{len(rows)} sessions")
    if n_missing:
        click.echo(f"\n  To push missing sessions:")
        click.echo(f"    mas-lab graph push-benchmark {benchmark_id}")


# ---------------------------------------------------------------------------
# mas-lab graph datasets-list-ch
# ---------------------------------------------------------------------------

@graph_group.command("datasets-list-ch")
@click.option(
    "--ch-host", default=None, show_default="CLICKHOUSE_HOST env or localhost",
    help="ClickHouse HTTP host.",
)
@click.option(
    "--ch-port", default=None, type=int, show_default="8123",
    help="ClickHouse HTTP port.",
)
@click.option(
    "--ch-user", default=None, show_default="CLICKHOUSE_USER env or admin",
    help="ClickHouse user.",
)
@click.option(
    "--ch-database", default=None, show_default="CLICKHOUSE_DATABASE env or default",
    help="ClickHouse database.",
)
@click.option(
    "--json-output", "json_out", is_flag=True,
    help="Print result as JSON.",
)
def datasets_list_ch_cmd(
    ch_host: Optional[str],
    ch_port: Optional[int],
    ch_user: Optional[str],
    ch_database: Optional[str],
    json_out: bool,
) -> None:
    """List datasets stored in ClickHouse (sessions_mapping table).

    Example::

    \b
      mas-lab graph datasets-list-ch
      mas-lab graph datasets-list-ch --json-output
    """
    import urllib.request as _req
    import urllib.parse as _parse
    import urllib.error as _uerr

    ch_conn = resolve_clickhouse_conn(
        host=ch_host, port=ch_port, user=ch_user, database=ch_database,
    )
    host, port, user, password, database = (
        ch_conn["host"], ch_conn["port"],
        ch_conn["user"], ch_conn["password"], ch_conn["database"],
    )

    # Query sessions_mapping aggregated by dataset.
    query = """
        SELECT
            dataset_id,
            app_id,
            any(app_version)      AS app_version,
            any(dataset_version)  AS dataset_version,
            count()               AS total_sessions,
            min(timestamp)        AS created_at
        FROM sessions_mapping
        GROUP BY dataset_id, app_id
        ORDER BY created_at DESC
        FORMAT JSONEachRow
    """
    params = {"database": database, "query": query}
    url = f"http://{host}:{port}/?{_parse.urlencode(params)}"
    http_req = _req.Request(url, method="GET")
    http_req.add_header("X-ClickHouse-User", user)
    http_req.add_header("X-ClickHouse-Key", password)

    try:
        with _req.urlopen(http_req, timeout=10) as resp:
            raw = resp.read().decode()
    except _uerr.HTTPError as exc:
        body = exc.read().decode(errors="replace")
        if "doesn't exist" in body or "UNKNOWN_TABLE" in body:
            click.echo("  sessions_mapping table not found — is ClickHouse port-forwarded?")
            return
        click.echo(click.style(f"  ClickHouse error {exc.code}: {body}", fg="red"), err=True)
        sys.exit(1)
    except Exception as exc:
        click.echo(click.style(f"  Connection failed: {exc}", fg="red"), err=True)
        sys.exit(1)

    rows = [json.loads(line) for line in raw.splitlines() if line.strip()]

    if json_out:
        click.echo(json.dumps(rows, indent=2))
        return

    if not rows:
        click.echo("  No datasets found in sessions_mapping.")
        return

    click.echo(f"  {'DATASET_ID':<44} {'APP':<22} {'VERSION':<10} {'SESSIONS':>8}  CREATED_AT")
    click.echo("  " + "-" * 112)
    for row in rows:
        click.echo(
            f"  {row.get('dataset_id',''):<44}"
            f" {row.get('app_id',''):<22}"
            f" {row.get('dataset_version',''):<10}"
            f" {row.get('total_sessions',0):>8}"
            f"  {str(row.get('created_at',''))}"
        )


# ---------------------------------------------------------------------------
# ClickHouse helpers for dataset export
# ---------------------------------------------------------------------------

# sessions_mapping is the canonical CH table shared with dataset_cli.
# Schema mirrors what backend-api writes: app_id uses underscores, not dashes.


def _ch_exec(
    query: str,
    data: Optional[bytes] = None,
    host: str = "localhost",
    port: int = 8123,
    user: str = "admin",
    password: str = "",
    database: str = "default",
) -> None:
    """Execute a ClickHouse query via the HTTP interface."""
    import urllib.request as _urllib_req
    import urllib.parse as _urllib_parse
    import urllib.error as _urllib_err
    import base64 as _base64

    params = {"database": database, "query": query}
    url = f"http://{host}:{port}/?{_urllib_parse.urlencode(params)}"
    req = _urllib_req.Request(url, data=data, method="POST" if data else "POST")
    req.add_header("X-ClickHouse-User", user)
    req.add_header("X-ClickHouse-Key", password)
    if data:
        req.add_header("Content-Type", "application/octet-stream")
    try:
        with _urllib_req.urlopen(req, timeout=10) as resp:
            resp.read()  # drain
    except _urllib_err.HTTPError as exc:
        raise RuntimeError(f"ClickHouse error {exc.code}: {exc.read().decode(errors='replace')}") from exc


def _ch_write_dataset(
    dataset_id: str,
    app_name: str,
    session_map: dict,
    host: str = "localhost",
    port: int = 8123,
    user: str = "admin",
    password: str = "",
    database: str = "default",
) -> int:
    """Write sessions to the shared sessions_mapping table.

    Returns the number of session rows written.
    """
    import json as _json
    from datetime import datetime as _dt, timezone as _tz

    ch_kw = dict(host=host, port=port, user=user, password=password, database=database)

    import hashlib as _hl

    now_ts = _dt.now(_tz.utc).strftime("%Y-%m-%d %H:%M:%S")

    # Write sessions to the canonical sessions_mapping table (shared with dataset_cli).
    # dataset_run_id: deterministic SHA256 of dataset_id so re-runs are idempotent.
    # app_id: underscores convention (noa_trip_planner, not noa-trip-planner).
    if session_map:
        dataset_run_id = _hl.sha256(dataset_id.encode()).hexdigest()
        app_id = app_name.replace("-", "_")
        # Delete existing rows for this run before re-inserting (idempotency).
        # sessions_mapping is a plain MergeTree — no automatic deduplication.
        _ch_exec(
            f"DELETE FROM sessions_mapping WHERE dataset_run_id = '{dataset_run_id}'",
            **ch_kw,
        )
        rows = "\n".join(
            _json.dumps({
                "dataset_run_id": dataset_run_id,
                "app_id":         app_id,
                "app_version":    "0.1.0",
                "dataset_id":     dataset_id,
                "dataset_version": "unknown",
                "question_id":    run_key,
                "session_id":     sid,
                "timestamp":      now_ts,
                "completed":      True,
                "metadata":       "{}",
            })
            for run_key, sid in session_map.items()
        )
        _ch_exec(
            "INSERT INTO sessions_mapping FORMAT JSONEachRow",
            data=rows.encode(),
            **ch_kw,
        )

    return len(session_map)


# ---------------------------------------------------------------------------
# mas-lab graph dataset-create
# ---------------------------------------------------------------------------

@graph_group.command("dataset-create")
@click.argument("benchmark_id", metavar="BENCHMARK_ID_OR_DIR")
@click.option(
    "--output-dir", "output_dir", type=Path, default=None,
    help="Override benchmark store root.",
)
@click.option(
    "--name", default=None,
    help="Dataset name (default: derived from experiment name + short benchmark ID).",
)
@click.option(
    "--description", default="",
    help="Dataset description.",
)
@click.option(
    "--app-name", "app_name", default=None,
    help="Application name (default: derived from session_id prefix, e.g. 'trip-planner').",
)
@click.option(
    "--uri",      default=None, show_default="connections.yaml or NEO4J_URI env var",
)
@click.option(
    "--user",     default=None, show_default="connections.yaml or NEO4J_USER env var",
)
@click.option(
    "--database", default=None, show_default="connections.yaml or NEO4J_DATABASE env var",
)
@click.option(
    "--yes", "-y", is_flag=True,
    help="Skip confirmation prompt.",
)
@click.option(
    "--json-output", "json_out", is_flag=True,
    help="Print result as JSON.",
)
@click.option(
    "--clickhouse", "write_ch", is_flag=True, default=False,
    help="Also write to ClickHouse: sessions in the shared sessions_mapping table (same as dataset_cli).",
)
@click.option(
    "--ch-host", default=None, show_default="CLICKHOUSE_HOST env or localhost",
    help="ClickHouse HTTP host.",
)
@click.option(
    "--ch-port", default=None, type=int, show_default="CLICKHOUSE_PORT env or 8123",
    help="ClickHouse HTTP port.",
)
@click.option(
    "--ch-user", default=None, show_default="CLICKHOUSE_USER env or admin",
    help="ClickHouse user.",
)
@click.option(
    "--ch-database", default=None, show_default="CLICKHOUSE_DATABASE env or default",
    help="ClickHouse database.",
)
def dataset_create_cmd(
    benchmark_id: str,
    output_dir: Optional[Path],
    name: Optional[str],
    description: str,
    app_name: Optional[str],
    uri: Optional[str],
    user: Optional[str],
    database: Optional[str],
    yes: bool,
    json_out: bool,
    write_ch: bool,
    ch_host: Optional[str],
    ch_port: Optional[int],
    ch_user: Optional[str],
    ch_database: Optional[str],
) -> None:
    """Create a Dataset node in Neo4j that groups all sessions of a benchmark.

    BENCHMARK_ID_OR_DIR identifies the benchmark run (same as push-benchmark).

    A ``Dataset`` node is created (or updated) in Neo4j with:

    \b
      • datasetId    — benchmark UUID (authoritative, used for MERGE)
      • name         — auto-derived or --name
      • appName      — derived from session_id prefix or --app-name
      • benchmarkId  — the benchmark UUID
      • totalSessions — count of local traces
      • sessionMap   — JSON dict: "{scenario}/{item_id}" → session_id
      • block        — 'applications'  (MAS ontology layer)
      • layer        — 'semantic'

    Each local session_id is linked via a ``CONTAINS_SESSION`` relationship,
    using ``scenario/item_id/run_idx`` as the deduplication key — one
    relationship per scenario/item/run triplet.

    This mirrors the ``dataset-cli register-dataset`` + ``link-session``
    pattern from ``benchmark-datasets``, using the benchmark UUID as the
    ``dataset_uuid`` so the dataset can be cross-referenced from both tools.

    The command is idempotent: running it again updates the Dataset node and
    adds any new CONTAINS_SESSION links without duplicating existing ones.

    Examples:

    \b
      mas-lab graph dataset-create a1b2c3d4
      mas-lab graph dataset-create a1b2c3d4 --name "trip-planner-d3-gemini" --yes
      mas-lab graph dataset-create my-lab/output/01-experiment --yes
    """
    from datetime import datetime as _dt

    run_dir = _resolve_benchmark_run_dir(benchmark_id, output_dir)
    traces  = _enumerate_benchmark_traces(run_dir)

    if not traces:
        click.echo(f"  No events.jsonl files found under {run_dir}", err=True)
        sys.exit(1)

    # ── Resolve benchmark metadata ────────────────────────────────────────────
    bm_meta: dict = {}
    bm_uuid: str = ""
    bm_experiment: str = ""
    bm_started_at: str = ""
    metadata_path = run_dir / "metadata.yaml"
    if metadata_path.exists():
        try:
            import yaml as _yaml
            raw = _yaml.safe_load(metadata_path.read_text())
            bm_meta = raw or {}
            bm_uuid = bm_meta.get("benchmark_id", "")
            bm_experiment = bm_meta.get("experiment_name", "")
            bm_started_at = bm_meta.get("started_at", "") or _dt.utcnow().isoformat() + "Z"
        except Exception:
            pass

    # Fall back to benchmark_id from argument when not resolvable via path
    if not bm_uuid:
        p = Path(benchmark_id)
        if not (p.exists() and p.is_dir()):
            bm_uuid = benchmark_id  # it *is* the UUID

    if not bm_uuid:
        # Last resort: generate a stable UUID from the run_dir path
        import hashlib as _hl
        bm_uuid = str(__import__("uuid").uuid5(
            __import__("uuid").NAMESPACE_URL, str(run_dir)
        ))

    # ── Build session map ─────────────────────────────────────────────────────
    # Key: "{scenario}/{item_id}/{run_idx}"  →  session_id
    # (uses run_info.json fields when available; falls back to path segments)
    session_map: dict = {}
    session_ids: list = []

    for trace in traces:
        sid = _session_id_from_lab(trace)
        if not sid:
            try:
                sid = f"session-{trace.parts[-3]}"
            except IndexError:
                sid = f"session-{trace.stem}"

        run_info = _load_run_info(trace)
        scenario = run_info.get("scenario") or ""
        item_id  = run_info.get("item_id")  or ""
        run_idx  = run_info.get("run_idx")
        run_idx_str = str(run_idx) if run_idx is not None else ""

        # Stable key for deduplication: same format as session_id segments
        key = "/".join(filter(None, [scenario, item_id, run_idx_str])) or sid
        session_map[key] = sid
        session_ids.append(sid)

    if not app_name:
        # Derive from the session_id prefix (first segment before '/')
        for sid in session_ids:
            if "/" in sid:
                app_name = sid.split("/")[0]
                break
        app_name = app_name or bm_experiment or "unknown"

    dataset_name = name or f"{bm_experiment or app_name}-{bm_uuid[:8]}"
    created_at   = bm_started_at or _dt.utcnow().isoformat() + "Z"

    click.echo(f"  dataset name   : {dataset_name}")
    click.echo(f"  dataset_uuid   : {bm_uuid}")
    click.echo(f"  app_name       : {app_name}")
    click.echo(f"  total sessions : {len(session_ids)}")
    click.echo(f"  benchmark dir  : {run_dir}")
    click.echo()

    if not yes:
        click.confirm(
            f"Create/update Dataset {dataset_name!r} in Neo4j?",
            abort=True,
        )

    # ── Connect to Neo4j ──────────────────────────────────────────────────────
    try:
        from neo4j import GraphDatabase  # type: ignore
    except ImportError:
        click.echo('Error: neo4j driver not installed.', err=True)
        sys.exit(1)

    conn = resolve_neo4j_conn(uri=uri, user=user, database=database)
    neo4j_uri, neo4j_user, password, neo4j_db = (
        conn["uri"], conn["user"], conn["password"], conn["database"]
    )

    session_map_json = json.dumps(session_map, ensure_ascii=False)

    drv = GraphDatabase.driver(neo4j_uri, auth=(neo4j_user, password))
    try:
        with drv.session(database=neo4j_db) as _ns:
            # ── MERGE Dataset node ────────────────────────────────────────────
            _ns.run(
                """
                MERGE (d:Dataset {datasetId: $dataset_id})
                SET d.name         = $name,
                    d.uuid         = $dataset_uuid,
                    d.benchmarkId  = $dataset_id,
                    d.description  = $description,
                    d.appName      = $app_name,
                    d.experimentName = $experiment,
                    d.createdAt    = $created_at,
                    d.totalSessions = $total_sessions,
                    d.sessionMap   = $session_map_json,
                    d.block        = 'applications',
                    d.layer        = 'semantic',
                    d.source       = 'mas-lab'
                """,
                dataset_id=bm_uuid,
                name=dataset_name,
                dataset_uuid=bm_uuid,
                description=description,
                app_name=app_name,
                experiment=bm_experiment,
                created_at=created_at,
                total_sessions=len(session_ids),
                session_map_json=session_map_json,
            )

            # ── MERGE Session nodes + CONTAINS_SESSION relationships ──────────
            # Use the scenario/item_id/run_idx triplet as the relationship key
            # so that re-running the command updates rather than duplicates.
            links_created = 0
            for map_key, sid in session_map.items():
                result = _ns.run(
                    """
                    MATCH (d:Dataset {datasetId: $dataset_id})
                    MERGE (s:Session {sessionId: $session_id})
                    WITH d, s
                    MERGE (d)-[r:CONTAINS_SESSION {runKey: $run_key}]->(s)
                    ON CREATE SET r.createdAt = $created_at
                    RETURN count(r) AS cnt
                    """,
                    dataset_id=bm_uuid,
                    session_id=sid,
                    run_key=map_key,
                    created_at=created_at,
                )
                rec = result.single(strict=False)
                links_created += int((rec or {}).get("cnt", 0))

    finally:
        drv.close()

    summary = {
        "dataset_id":     bm_uuid,
        "name":           dataset_name,
        "app_name":       app_name,
        "total_sessions": len(session_ids),
        "links_created":  links_created,
    }

    # ── Write to ClickHouse (opt-in via --clickhouse) ─────────────────────────
    ch_written = 0
    if write_ch:
        try:
            ch_conn = resolve_clickhouse_conn(
                host=ch_host,
                port=ch_port,
                user=ch_user,
                database=ch_database,
            )
            ch_written = _ch_write_dataset(
                dataset_id=bm_uuid,
                app_name=app_name,
                session_map=session_map,
                **ch_conn,
            )
            summary["ch_sessions_written"] = ch_written
        except Exception as exc:
            click.echo(
                click.style(f"  ⚠ ClickHouse write failed: {exc}", fg="yellow"),
                err=True,
            )

    if json_out:
        click.echo(json.dumps(summary, indent=2))
    else:
        click.echo(click.style(f"  ✓ Dataset created/updated: {dataset_name!r}", fg="green"))
        for k, v in summary.items():
            click.echo(f"    {k}: {v}")
        click.echo()
        click.echo(f"  To list exported sessions for this dataset:")
        click.echo(f"    mas-lab graph sessions-exported {bm_uuid[:8]}")
