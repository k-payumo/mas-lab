"""Click wrappers for ``mas-lab check`` and ``mas-lab check-run``."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import click


@click.command("check")
@click.argument("mas_spec", type=Path, metavar="MAS_SPEC")
@click.option("-v", "--verbose", count=True, default=0,
              help="Verbosity: -v all checks, -vv debug, -vvv full debug.")
@click.option("--base-dir", type=Path, default=None,
              help="Base directory for resolving relative file references.")
@click.option("--strict/--no-strict", default=True, show_default=True,
              help="Strict mode (default): warn on missing recommended fields "
                   "(spec.role.description, spec.design_pattern, metadata.description). "
                   "Use --no-strict to suppress those warnings.")
def check_cmd(mas_spec: Path, verbose: int, base_dir: Path | None,
              strict: bool) -> None:
    """Validate a MAS specification (mas.json / mas.yaml).

    For ``kind: MAS`` files the full MASSpecValidator tree is run (agents,
    overlays, workflows, …).  For any other kind (Agent, Patch, Flavour,
    Tool, …) the manifest is validated directly against its JSON Schema.
    """
    from mas.runtime.logging_setup import setup_logging
    setup_logging(verbosity=verbose)

    # -----------------------------------------------------------------------
    # Peek at the top-level ``kind`` so we can decide whether this is a MAS
    # spec (full tree validation) or a standalone manifest (schema only).
    # -----------------------------------------------------------------------
    import yaml as _yaml_mod

    try:
        _raw = _yaml_mod.safe_load(mas_spec.read_text()) or {}
    except Exception as exc:
        print(f"\n❌ Cannot read {mas_spec}: {exc}\n")
        raise SystemExit(1)

    _kind = _raw.get("kind", "")

    # Single-file validation for all non-MAS manifest kinds.
    if _kind not in ("MAS", "App", ""):
        from mas.runtime.manifest.validator import validate_data, ManifestValidationError

        try:
            validate_data(
                _raw,
                str(mas_spec),
                strict=strict,
                base_dir=base_dir or mas_spec.parent,
            )
            print(f"\n✅  {mas_spec.name}  [{_kind}]  schema OK\n")
            raise SystemExit(0)
        except ManifestValidationError as exc:
            for v in exc.violations:
                print(f"  ❌  {v}")
            print(f"\n❌ Validation failed for {mas_spec.name} "
                  f"[{_kind}] — {len(exc.violations)} error(s)\n")
            raise SystemExit(1)

    # Full MAS-tree validation (kind: MAS / kind: App / unknown).
    from mas.lab.mas_validator import MASSpecValidator

    validator = MASSpecValidator(mas_spec, base_dir, strict=strict)
    result = validator.validate()

    print(f"\n{result.summary()}\n")

    if verbose or result.has_errors():
        for error in result.errors:
            print(error)

    if verbose or result.has_warnings():
        for warning in result.warnings:
            print(warning)

    if verbose:
        for info in result.info:
            print(info)

    raise SystemExit(0 if result.valid else 1)


@click.command("check-run")
@click.argument("mas_spec", type=Path, required=False, default=None, metavar="MAS_SPEC")
@click.option("--flavour", "-f", default="local",
              show_default=True,
              help="Runtime flavour name or path to a flavour YAML.")
@click.option("--patch", "patch_list", multiple=True, metavar="NAME_OR_PATH",
              help="Apply a named or path-specified patch (repeatable, applied in order).  "
                   "Example: --patch mock-llm --patch my-patches/custom.yaml")
@click.option("--report", "-r", type=Path, default=None,
              help="Save test report to file (JSON format).")
@click.option("-v", "--verbose", count=True, default=0,
              help="Verbosity: -v exchange log, -vv debug, -vvv full debug.")
@click.pass_context
def check_run_cmd(ctx: click.Context, mas_spec: Path | None, flavour: str | None,
                  patch_list: tuple, report: Path | None, verbose: int) -> None:
    """Run a MAS end-to-end with test scenarios and validate outputs."""
    from mas.runtime.logging_setup import setup_logging
    setup_logging(verbosity=verbose)

    ws = ctx.obj.get("workspace")

    # Resolve spec from workspace config when not given explicitly.
    ws_patches: list[str] = []
    if mas_spec is None:
        if ws and getattr(ws, "found", False):
            mas_spec = ws.resolve_path("mas_lab", "manifest") or Path.cwd() / "mas.yaml"
            if not flavour:
                flavour = ws.get("mas_lab", "flavour")
            if report is None:
                report = ws.resolve_path("mas_lab", "report")
            raw = ws.get("mas_lab", "patches") or []
            ws_patches = [raw] if isinstance(raw, str) else list(raw)
        else:
            mas_spec = Path.cwd() / "mas.yaml"

    # Workspace patches first, CLI additions appended.
    patches = ws_patches + list(patch_list)

    from mas.lab.mas_runner import MASTestRunner

    runner = MASTestRunner(mas_spec, flavour, patches=patches or None)

    if not runner.load_spec():
        print("❌ Failed to load MAS specification")
        raise SystemExit(1)

    print(f"Running MAS tests with flavour: {runner.flavour or 'none (per-agent config)'}\n")

    if not runner.test_scenarios:
        print("⚠️  No test scenarios found.")
        print("   Add a scenarios.yaml to the associated lab (e.g. sre-triage.lab/datasets/scenarios.yaml)")
        raise SystemExit(1)

    run_started = datetime.now()
    results = runner.run_all_tests()
    run_finished = datetime.now()

    _report_str = runner.generate_report()
    print(f"\n{_report_str}")

    if report:
        report_data = {
            "spec_path": str(mas_spec),
            "flavour": flavour,
            "timestamp": run_started.isoformat(),
            "results": [
                {
                    "scenario": r.scenario_name,
                    "success": r.success,
                    "validation_results": r.validation_results,
                    "error": r.error,
                    "execution_time_ms": r.execution_time_ms,
                }
                for r in results
            ],
        }
        report.write_text(json.dumps(report_data, indent=2))
        print(f"\n✓ Test report saved to: {report}")

    # ── Persist a lightweight run record so the bench UI can surface it ──────
    try:
        from mas.lab import paths as _mas_paths

        # Derive a short app name from the spec path:
        #   …/sre-triage/mas.yaml  →  "sre-triage"
        #   …/trip-planner/mas.yaml → "trip-planner"
        spec_resolved = mas_spec.resolve()
        _parts = spec_resolved.parts
        # Walk up from the file: skip the filename itself, then use the parent
        # that is NOT a generic name like "configs", "overlays", "flavours".
        _skip = {"configs", "overlays", "flavours", "scenarios", "agents", "skills"}
        app_name = next(
            (p for p in reversed(_parts[:-1]) if p.lower() not in _skip),
            spec_resolved.stem,
        )

        passed = sum(1 for r in results if r.success)
        total  = len(results)
        duration_ms = (run_finished - run_started).total_seconds() * 1000
        status = "passed" if results and all(r.success for r in results) else "failed"

        record = {
            "kind":              "standalone",
            "id":                run_started.strftime("%Y%m%dT%H%M%S") + f"-{app_name}",
            "timestamp":         run_started.isoformat(),
            "app":               app_name,
            "spec_path":         str(spec_resolved),
            "flavour":           runner.flavour or flavour or "local",
            "status":            status,
            "scenarios_total":   total,
            "scenarios_passed":  passed,
            "duration_ms":       round(duration_ms, 1),
        }

        runs_dir = _mas_paths.standalone_runs_root()
        runs_dir.mkdir(parents=True, exist_ok=True)
        record_path = runs_dir / f"{record['id']}.json"
        record_path.write_text(json.dumps(record, indent=2))
    except Exception as _e:  # never break the main flow
        pass

    raise SystemExit(0 if all(r.success for r in results) else 1)


@click.command("check-config")
@click.argument("workspace", type=Path, default=None, required=False,
                metavar="[WORKSPACE_DIR]")
@click.option("--fix", is_flag=True, default=False,
              help="(reserved) Auto-fix trivial violations. Not yet implemented.")
def check_config_cmd(workspace: Path | None, fix: bool) -> None:  # noqa: FBT001
    """Check YAML/JSON manifests for config hygiene violations.

    Enforces the declarative-config separation rule:

    \b
    MODEL_IN_NON_AGENT    model: key in flavour/overlay/infra/mas.yaml
                          (model selection belongs in agent manifests)
    ACCESS_IN_NON_FLAVOUR api_base/api_key_env/provider in agent.yaml,
                          overlays, or mas.yaml
                          (access config belongs in flavour files)

    Exits 0 when no violations are found, 1 otherwise.
    """
    from mas.lab.config_hygiene import run_hygiene_check

    ws = Path(workspace).resolve() if workspace else Path.cwd()
    report = run_hygiene_check(ws)
    print(report.format_full())
    raise SystemExit(0 if report.ok else 1)
