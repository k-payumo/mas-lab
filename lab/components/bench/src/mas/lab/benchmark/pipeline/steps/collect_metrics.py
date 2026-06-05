"""CollectMetricsStep — gather per-run data from one or more sources into a tidy CSV.

Walks ``<output_dir>/<scenario>/<item_id>/r<n>/`` and reads data files from
each run directory.  Supports two modes:

Legacy mode (no ``sources``)
    Reads ``metrics.json`` (flatten ``session``) + ``run_info.json``
    for latency/model/status.  Output columns:
    scenario, item_id, run_idx, metric, value, latency_s, model, status

Multi-source mode (``sources`` list)
    Each source specifies a per-run file to read, with its own
    column mapping.  Sources are merged per run: single-row sources
    broadcast their columns into multi-row (flattened) sources.

Configuration
-------------
output_dir   str           Root output directory.
output       str           Output CSV path (default: "results.csv").
run_glob     str           Glob for run directories relative to output_dir.
                           Default: ``"*/*/r*"`` (scenario/item_id/run).
scenarios    list[str]     Optional scenario filter (legacy mode only).

dataset      str | dict    Optional: path to a dataset YAML/JSON file (or
                           shorthand: just the path string).  When provided,
                           item metadata is joined into every row so that
                           downstream steps can group by any item field
                           without path heuristics.  Dict form::

                               dataset:
                                 path: datasets/mas-necessity.yaml
                                 join_on: item_id       # default
                                 columns: [group, complexity]   # default: all scalar fields

                           ``columns`` supports dotted paths into nested dicts,
                           e.g. ``tags.n_agents_min``, which will be flattened
                           into a column named ``n_agents_min``.

                           The step resolves the path relative to the pipeline
                           config file if it is a relative path.

sources      list[dict]    Per-run data sources.  Each source:
    file       str           Filename to read in each run directory.
    flatten    str           Optional: flatten a nested dict into rows.
    columns    dict | list   Column mapping (dict) or selection (list).
                             Dict values support the same path syntax as
                             ``to_dataframe``: dot-paths, ``_key``,
                             ``_entry.*``, ``|re:PATTERN``.
    optional   bool          If true, skip silently when file is missing
                             (default: true).

identity     dict          Identity column mapping from run-dir path.
                           Keys = output column names, values = path specs.
                           Default::

                               scenario: "_parent.2"
                               item_id:  "_parent.1"          # exact dir name
                               run_idx:  "_parent.0|re:r(\\d+)"  # strip "r" prefix

                           NOTE: ``item_id`` is the **exact** directory name
                           (e.g. ``"mn1"``, not ``"1"``).  Do not use a regex
                           that strips the alphabetic prefix.

Example YAML — legacy mode with dataset enrichment::

    - name: collect-metrics
      type: collect_metrics
      config:
        dataset: ../../../library-samples/datasets/mas-necessity.yaml
        output: results.csv

    # Downstream steps can now group by item metadata:
    - name: compute-ci
      type: compute_ci
      config:
        data: "@collect-metrics"
        groupby: [scenario, group, complexity, metric]

Example YAML — multi-source mode::

    - name: collect
      type: collect_metrics
      config:
        dataset:
          path: datasets/mas-necessity.yaml
          columns: [group, complexity]
        sources:
          - file: metrics.json
            flatten: session
            columns:
              metric: _key
              value: _entry.value
          - file: run_info.json
            columns:
              latency_s: elapsed_ms
              model: model
              status: status
        output: results.csv
"""
from __future__ import annotations

import csv
import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Tuple

from mas.lab.benchmark.pipeline.pipeline import PipelineStep, StepOutput
from mas.lab.benchmark.pipeline.resources import Artifact, Scope
from mas.lab.benchmark.pipeline.steps.to_dataframe import (
    _resolve_json_path,
    _parse_column_spec,
    _apply_transform,
)

logger = logging.getLogger(__name__)

# Default identity: derives identity from the benchmark's directory convention.
# Benchmark always creates: <output_dir>/<scenario>/item<id>/r<n>/
# _parent.0 = run dir ("r1"), _parent.1 = item dir ("itemmn1"), _parent.2 = scenario dir.
# The "item" prefix is stripped from _parent.1 via regex — this is a structural
# property of the benchmark layout, not a heuristic.
_DEFAULT_IDENTITY: Dict[str, str] = {
    "scenario": "_parent.2",
    "item_id":  r"_parent.1|re:item(.+)",  # "itemmn1" → "mn1", "item3" → "3"
    "run_idx":  r"_parent.0|re:r(\d+)",    # "r1" → "1"
}


class CollectMetricsStep(PipelineStep):
    """Collect per-run data from one or more sources into a tidy CSV."""

    type = "collect_metrics"

    @property
    def output_artifacts(self) -> List[Tuple[str, Artifact]]:
        output_dir_raw = self.config.get("output_dir", "")
        base = Path(output_dir_raw) if output_dir_raw else None
        output_raw = self.config.get("output", "results.csv")
        output_path = Path(output_raw)
        # Resolve to absolute only when we have a base dir from config;
        # otherwise the Artifact path resolution is deferred to the executor.
        name = output_path.stem
        artifact = Artifact(name=name, format="csv", scope=Scope.EXPERIMENT)
        # Attach the resolved path directly so the executor doesn't need ctx.
        if base is not None and not output_path.is_absolute():
            artifact._resolved_path = base / output_path  # type: ignore[attr-defined]
        elif output_path.is_absolute():
            artifact._resolved_path = output_path  # type: ignore[attr-defined]
        return [("csv_path", artifact)]

    async def execute(self, ctx: "ExecutionContext") -> StepOutput:
        self._ctx = ctx
        config = self.config
        sources = config.get("sources")

        # Resolve dataset lookup for both modes
        dataset_lookup = _load_dataset_lookup(
            config.get("dataset"),
            config_path=ctx.pipeline.config_path,
        )

        if sources is None:
            return await self._execute_legacy(config, dataset_lookup)
        return await self._execute_sources(config, sources, dataset_lookup)

    # ------------------------------------------------------------------
    # Legacy mode (backward compatible)
    # ------------------------------------------------------------------

    async def _execute_legacy(self, config: dict, dataset_lookup: dict) -> StepOutput:
        output_dir_raw = config.get("output_dir", "")
        output_dir = Path(output_dir_raw) if output_dir_raw else self._ctx.output_dir

        output_path_raw = config.get("output", "results.csv")
        output_path = Path(output_path_raw)
        if not output_path.is_absolute():
            output_path = output_dir / output_path

        run_glob = config.get("run_glob", "*/*/r*")
        id_spec = config.get("identity", _DEFAULT_IDENTITY)
        scenarios_filter: set[str] = set(config.get("scenarios", []))
        dataset_columns: list[str] = _dataset_columns_from_config(config.get("dataset"))

        run_dirs = sorted(d for d in output_dir.glob(run_glob) if d.is_dir())
        if scenarios_filter:
            run_dirs = [d for d in run_dirs
                        if _parse_identity(d, output_dir, id_spec).get("scenario", "") in scenarios_filter]

        fieldnames = ["scenario", "item_id", "run_idx", "metric", "value",
                      "cache_key", "run_hash",
                      "latency_s", "n_llm_calls", "n_tool_calls",
                      "model", "status",
                      "n_warnings", "n_errors", "run_status"] + dataset_columns
        output_path.parent.mkdir(parents=True, exist_ok=True)

        rows: list[dict] = []
        with open(output_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
            writer.writeheader()

            for run_dir in run_dirs:
                identity = _parse_identity(run_dir, output_dir, id_spec)
                item_id = identity.get("item_id", "")

                run_info: dict = {}
                ri_path = run_dir / "run_info.json"
                if ri_path.exists():
                    try:
                        run_info = json.loads(ri_path.read_text(encoding="utf-8"))
                    except Exception:
                        pass

                run_result: dict = {}
                n_llm_calls = 0
                n_tool_calls = 0
                run_hash: str = ""
                run_ref_f = run_dir / ".run_ref"
                if run_ref_f.exists():
                    try:
                        from mas.lab.paths import trace_cache as _trace_cache
                        _hash = run_ref_f.read_text(encoding="utf-8").strip()
                        run_hash = _hash
                        _cache_dir = _trace_cache() / _hash
                        _result_path = _cache_dir / "result.json"
                        if _result_path.exists():
                            run_result = json.loads(_result_path.read_text(encoding="utf-8"))
                        _events_path = _cache_dir / "traces" / "events.jsonl"
                        if _events_path.exists():
                            for _line in _events_path.read_text(encoding="utf-8").splitlines():
                                _line = _line.strip()
                                if not _line:
                                    continue
                                try:
                                    _ev_kind = json.loads(_line).get("kind", "")
                                    if _ev_kind == "llm_call_start":
                                        n_llm_calls += 1
                                    elif _ev_kind == "tool_call_start":
                                        n_tool_calls += 1
                                except Exception:
                                    pass
                    except Exception:
                        pass

                latency_s = run_result.get("elapsed_ms", run_info.get("elapsed_ms", 0)) / 1000.0
                model = run_info.get("model", "")
                status = run_result.get("status", run_info.get("status", ""))

                m_path = run_dir / config.get("metrics_filename", "metrics.json")
                if not m_path.exists():
                    continue
                try:
                    doc = json.loads(m_path.read_text(encoding="utf-8"))
                except Exception as exc:
                    logger.warning("Skipping %s: %s", m_path, exc)
                    continue

                item_meta = dataset_lookup.get(item_id, {})
                session = doc.get("session", {})
                rq = doc.get("run_quality", {})
                n_warnings = len(rq.get("warnings", []))
                n_errors = len(rq.get("errors", []))
                run_status_val = rq.get("status", "ok")
                # cache_key embedded in metrics.json by eval_mce (schema v2+)
                doc_cache_key: str = doc.get("cache_key", "")
                for metric_id, entry in session.items():
                    if not isinstance(entry, dict):
                        continue
                    value = entry.get("value")
                    if value is None:
                        continue
                    row = {
                        **identity,
                        "metric": metric_id,
                        "value": float(value),
                        "cache_key": doc_cache_key or "",
                        "run_hash": run_hash,
                        "latency_s": latency_s,
                        "n_llm_calls": n_llm_calls,
                        "n_tool_calls": n_tool_calls,
                        "model": model,
                        "status": status,
                        "n_warnings": n_warnings,
                        "n_errors": n_errors,
                        "run_status": run_status_val,
                        **{col: None for col in dataset_columns},  # ensure columns always present
                        **item_meta,
                    }
                    rows.append(row)
                    writer.writerow(row)

        if not rows:
            logger.warning("CollectMetricsStep: no metrics found")
            return StepOutput(data={"rows": 0, "df": None}, metadata={"error": "no data"})

        import pandas as pd
        df = pd.DataFrame(rows)
        logger.info("CollectMetricsStep: %d rows → %s", len(rows), output_path)

        # Soft schema validation — logs warnings, never blocks execution
        try:
            from mas.lab.benchmark.schema.validation import validate_metrics_csv
            validate_metrics_csv(output_path)
            logger.debug("CollectMetricsStep: schema validation passed")
        except Exception as _ve:
            logger.warning("CollectMetricsStep: schema validation warning: %s", _ve)

        return StepOutput(
            data={"rows": len(rows), "csv_path": str(output_path), "df": df},
            files=[output_path],
            metadata={"output": str(output_path)},
        )

    # ------------------------------------------------------------------
    # Multi-source mode
    # ------------------------------------------------------------------

    async def _execute_sources(
        self, config: dict, sources: list[dict], dataset_lookup: dict,
    ) -> StepOutput:
        output_dir_raw = config.get("output_dir", "")
        output_dir = Path(output_dir_raw) if output_dir_raw else self._ctx.output_dir

        output_path = Path(config.get("output", "results.csv"))
        if not output_path.is_absolute():
            output_path = output_dir / output_path

        run_glob = config.get("run_glob", "*/*/r*")
        id_spec = config.get("identity", _DEFAULT_IDENTITY)
        dataset_columns: list[str] = _dataset_columns_from_config(config.get("dataset"))

        run_dirs = sorted(d for d in output_dir.glob(run_glob) if d.is_dir())
        if not run_dirs:
            logger.warning("CollectMetricsStep '%s': no run dirs matching %s in %s",
                           self.name, run_glob, output_dir)
            return StepOutput(data={"rows": 0, "df": None}, metadata={"error": "no run dirs"})

        # Determine fieldnames from identity + a first-pass sample
        id_cols = list(id_spec.keys())

        output_path.parent.mkdir(parents=True, exist_ok=True)
        all_rows: list[dict] = []

        for run_dir in run_dirs:
            identity = _parse_identity(run_dir, output_dir, id_spec)
            item_id = identity.get("item_id", "")
            item_meta = dataset_lookup.get(item_id, {})

            source_results: list[list[dict]] = []
            for src in sources:
                src_rows = _read_source(run_dir, src)
                source_results.append(src_rows)

            merged = _merge_run_sources(source_results, {**identity, **item_meta})
            all_rows.extend(merged)

        if not all_rows:
            logger.warning("CollectMetricsStep '%s': no data collected", self.name)
            return StepOutput(data={"rows": 0, "df": None}, metadata={"error": "no data"})

        # Stable column order: identity cols, dataset cols, then source cols
        extra_cols = []
        for row in all_rows:
            for k in row:
                if k not in id_cols and k not in dataset_columns and k not in extra_cols:
                    extra_cols.append(k)
        fieldnames = id_cols + dataset_columns + extra_cols

        with open(output_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(all_rows)

        import pandas as pd
        df = pd.DataFrame(all_rows)
        logger.info("CollectMetricsStep '%s': %d rows → %s",
                     self.name, len(all_rows), output_path)
        return StepOutput(
            data={"rows": len(all_rows), "csv_path": str(output_path), "df": df},
            files=[output_path],
            metadata={"output": str(output_path)},
        )


# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------

def _parse_identity(
    run_dir: Path, output_dir: Path, id_spec: Dict[str, str],
) -> dict:
    """Extract identity columns from a run directory path."""
    rel = run_dir.relative_to(output_dir)
    rel_parts = list(rel.parts)
    rel_parts.reverse()  # _parent.0 = immediate parent directory

    path_ctx: dict[str, str] = {"_parent": run_dir.name}
    for i, name in enumerate(rel_parts):
        path_ctx[f"_parent.{i}"] = name

    identity: dict[str, Any] = {}
    for col_name, col_spec in id_spec.items():
        col_path, col_re = _parse_column_spec(col_spec)
        raw_val = path_ctx.get(col_path, "")
        identity[col_name] = _apply_transform(raw_val, col_re)
    return identity


def _read_source(run_dir: Path, src_config: dict) -> list[dict]:
    """Read a single source from a run directory."""
    filename = src_config.get("file", "")
    if not filename:
        return []

    filepath = run_dir / filename
    if not filepath.exists():
        if not src_config.get("optional", True):
            logger.warning("CollectMetrics: required file missing: %s", filepath)
        return []

    if filepath.suffix == ".csv":
        return _read_csv_source(filepath, src_config)
    return _read_json_source(filepath, src_config)


def _read_json_source(filepath: Path, src_config: dict) -> list[dict]:
    """Read a JSON file and extract columns."""
    try:
        doc = json.loads(filepath.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning("Skipping %s: %s", filepath, exc)
        return []

    columns: dict = src_config.get("columns", {})
    flatten_key: str | None = src_config.get("flatten")

    if flatten_key:
        nested = doc.get(flatten_key, {}) if isinstance(doc, dict) else {}
        if not isinstance(nested, dict):
            return []
        rows: list[dict] = []
        for key, entry in nested.items():
            ctx: dict[str, Any] = {"_key": key}
            if isinstance(entry, dict):
                for ek, ev in entry.items():
                    ctx[f"_entry.{ek}"] = ev
            else:
                ctx["_entry"] = entry
            row: dict[str, Any] = {}
            for col_name, col_spec in columns.items():
                col_path, col_re = _parse_column_spec(col_spec)
                if col_path.startswith("_"):
                    row[col_name] = _apply_transform(ctx.get(col_path, ""), col_re)
                else:
                    row[col_name] = _apply_transform(
                        _resolve_json_path(doc, col_path), col_re,
                    )
            rows.append(row)
        return rows

    # Non-flattened JSON: one row per file
    if not columns:
        return [doc] if isinstance(doc, dict) else []
    row = {}
    for col_name, col_spec in columns.items():
        col_path, col_re = _parse_column_spec(col_spec)
        row[col_name] = _apply_transform(
            _resolve_json_path(doc, col_path), col_re,
        )
    return [row]


def _read_csv_source(filepath: Path, src_config: dict) -> list[dict]:
    """Read a CSV file and optionally select/rename columns."""
    import pandas as pd

    df = pd.read_csv(filepath)
    columns = src_config.get("columns")
    if columns:
        if isinstance(columns, list):
            # Select subset of columns
            df = df[[c for c in columns if c in df.columns]]
        elif isinstance(columns, dict):
            # Dict mapping: {output_name: csv_column}
            available = {v: k for k, v in columns.items() if v in df.columns}
            df = df[list(available.keys())]
            df = df.rename(columns=available)
    return df.to_dict("records")


def _merge_run_sources(
    source_results: list[list[dict]], identity: dict,
) -> list[dict]:
    """Merge results from multiple sources for a single run.

    Single-row sources broadcast their columns into multi-row sources.
    If all sources are single-row, produces one combined row.
    """
    if not source_results or all(not r for r in source_results):
        return []

    # Separate multi-row (flattened) from single-row (wide) sources
    long_source: list[dict] | None = None
    wide_cols: dict[str, Any] = {}

    for rows in source_results:
        if not rows:
            continue
        if len(rows) == 1:
            wide_cols.update(rows[0])
        else:
            if long_source is None:
                long_source = rows
            else:
                # Multiple multi-row sources: extend the existing one.
                # This produces a row-concatenation; use join_dataframe
                # for proper SQL-style merge of multiple long sources.
                long_source.extend(rows)

    if long_source is None:
        # All sources single-row — one combined row
        return [{**identity, **wide_cols}]

    # Broadcast wide columns into every long row
    return [{**identity, **wide_cols, **row} for row in long_source]


# ------------------------------------------------------------------
# Dataset enrichment helpers
# ------------------------------------------------------------------

def _load_dataset_lookup(
    dataset_config: Any,
    *,
    config_path: Optional[Path] = None,
) -> Dict[str, Dict[str, Any]]:
    """Build an ``{item_id: {col: value, ...}}`` lookup from a dataset file.

    ``dataset_config`` can be:
    - ``None`` — no enrichment, returns ``{}``
    - ``str`` — path to dataset YAML/JSON; all scalar fields from each item added
    - ``dict`` with keys ``path``, ``join_on`` (default ``"id"``),
      ``columns`` (default: all scalar fields)

    Columns support dotted paths for nested fields, e.g. ``"tags.n_agents_min"``,
    which is flattened to column ``"n_agents_min"``.
    """
    import yaml

    if dataset_config is None:
        return {}

    if isinstance(dataset_config, str):
        ds_path_raw = dataset_config
        join_on = "id"
        requested_columns: Optional[list] = None
    elif isinstance(dataset_config, dict):
        ds_path_raw = dataset_config.get("path", "")
        ds_name = dataset_config.get("name", "")
        join_on = dataset_config.get("join_on", "id")
        requested_columns = dataset_config.get("columns")
        # Resolve by name if path not provided
        if not ds_path_raw and ds_name:
            from mas.lab.benchmark.experiment import _resolve_dataset_by_name
            try:
                resolved = _resolve_dataset_by_name(
                    config_path.parent if config_path else Path("."),
                    ds_name,
                    locator=None,
                )
                ds_path_raw = str(resolved)
            except Exception as exc:
                logger.warning("collect_metrics: cannot resolve dataset name '%s': %s", ds_name, exc)
                return {}
    else:
        logger.warning("collect_metrics: invalid dataset config type %s — skipping enrichment", type(dataset_config))
        return {}

    if not ds_path_raw:
        return {}

    ds_path = Path(ds_path_raw)
    if not ds_path.is_absolute() and config_path is not None:
        ds_path = (config_path.parent / ds_path).resolve()

    if not ds_path.exists():
        logger.warning("collect_metrics: dataset file not found: %s — skipping enrichment", ds_path)
        return {}

    try:
        with ds_path.open(encoding="utf-8") as fh:
            raw = yaml.safe_load(fh) if ds_path.suffix in (".yaml", ".yml") else json.load(fh)
    except Exception as exc:
        logger.warning("collect_metrics: cannot load dataset %s: %s", ds_path, exc)
        return {}

    # Normalise to list of items
    if isinstance(raw, dict) and raw.get("kind") == "Dataset":
        items = raw.get("spec", {}).get("items", [])
    elif isinstance(raw, dict) and "items" in raw:
        items = raw["items"]
    elif isinstance(raw, list):
        items = raw
    else:
        logger.warning("collect_metrics: unrecognised dataset format in %s", ds_path)
        return {}

    lookup: Dict[str, Dict[str, Any]] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        key = str(item.get(join_on, item.get("id", "")))
        if not key:
            continue
        meta = _extract_item_columns(item, requested_columns)
        lookup[key] = meta

    logger.debug("collect_metrics: loaded %d items from dataset %s", len(lookup), ds_path.name)
    return lookup


def _extract_item_columns(item: dict, columns: Optional[list]) -> Dict[str, Any]:
    """Extract flat columns from a dataset item dict.

    If ``columns`` is None, extracts all top-level scalar fields
    (excluding ``id``, ``prompt``, ``ground_truth``, ``rationale``).
    If ``columns`` is a list, extracts those fields (dotted paths supported).
    The output column name is the last segment of the dotted path.
    """
    _SKIP_DEFAULT = {"id", "prompt", "ground_truth", "rationale"}

    if columns is None:
        result = {}
        for k, v in item.items():
            if k in _SKIP_DEFAULT:
                continue
            if isinstance(v, (str, int, float, bool)) or v is None:
                result[k] = v
        return result

    result = {}
    for col_spec in columns:
        parts = col_spec.split(".")
        col_name = parts[-1]
        val: Any = item
        for part in parts:
            if isinstance(val, dict):
                val = val.get(part)
            else:
                val = None
                break
        if isinstance(val, (str, int, float, bool)) or val is None:
            result[col_name] = val
        elif isinstance(val, list):
            result[col_name] = ",".join(str(v) for v in val)
    return result


def _dataset_columns_from_config(dataset_config: Any) -> list[str]:
    """Return the ordered list of column names that dataset enrichment will add.

    Used to determine fieldnames before rows are collected so the CSV header
    can be written in one pass.
    """
    if dataset_config is None:
        return []
    if isinstance(dataset_config, str):
        return []  # all scalars — determined at collection time; empty default here
    if isinstance(dataset_config, dict):
        cols = dataset_config.get("columns")
        if cols is None:
            return []
        return [c.split(".")[-1] for c in cols]
    return []

