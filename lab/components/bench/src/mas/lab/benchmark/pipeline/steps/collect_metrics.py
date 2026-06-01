"""CollectMetricsStep — gather per-run data from one or more sources into a tidy CSV.

Walks ``<output_dir>/<scenario>/item*/r*/`` and reads data files from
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
run_glob     str           Glob for run directories (default: "*/item*/r*").
scenarios    list[str]     Optional scenario filter (legacy mode only).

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
                           Default: scenario from ``_parent.2``,
                           item_id from ``_parent.1`` with ``(\\d+)`` regex,
                           run_idx from ``_parent.0`` with ``(\\d+)`` regex.

Example YAML — multi-source::

    - name: collect
      type: collect_metrics
      config:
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

Example YAML — collect from per-run CSVs::

    - name: collect
      type: collect_metrics
      config:
        sources:
          - file: eval_detailed.csv
            columns: [precision, recall, f1]
        output: eval_summary.csv
"""
from __future__ import annotations

import csv
import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

from mas.lab.benchmark.pipeline.pipeline import PipelineStep, StepOutput
from mas.lab.benchmark.pipeline.steps.to_dataframe import (
    _resolve_json_path,
    _parse_column_spec,
    _apply_transform,
)

logger = logging.getLogger(__name__)

# Default identity: extract scenario/item_id/run_idx from run dir path
_DEFAULT_IDENTITY: Dict[str, str] = {
    "scenario": "_parent.2",
    "item_id": r"_parent.1|re:(\d+)",
    "run_idx": r"_parent.0|re:(\d+)",
}


class CollectMetricsStep(PipelineStep):
    """Collect per-run data from one or more sources into a tidy CSV."""

    type = "collect_metrics"

    async def execute(self, ctx: "ExecutionContext") -> StepOutput:
        self._ctx = ctx
        config = self.config
        sources = config.get("sources")

        if sources is None:
            return await self._execute_legacy(config)
        return await self._execute_sources(config, sources)

    # ------------------------------------------------------------------
    # Legacy mode (backward compatible)
    # ------------------------------------------------------------------

    async def _execute_legacy(self, config: dict) -> StepOutput:
        output_dir_raw = config.get("output_dir", "")
        output_dir = Path(output_dir_raw) if output_dir_raw else self._ctx.output_dir

        output_path_raw = config.get("output", "results.csv")
        output_path = Path(output_path_raw)
        if not output_path.is_absolute():
            output_path = output_dir / output_path

        scenario_filter: Optional[List[str]] = config.get("scenarios")
        if scenario_filter:
            scenarios = scenario_filter
        else:
            scenarios = sorted(
                d.name for d in output_dir.iterdir()
                if d.is_dir() and not d.name.startswith(".") and d.name != "data"
            )

        rows: list[dict] = []

        for sid in scenarios:
            scenario_dir = output_dir / sid
            for run_dir in sorted(scenario_dir.glob("item*/r*")):
                item_id = run_dir.parent.name.replace("item", "")
                run_idx = run_dir.name.replace("r", "")

                run_info: dict = {}
                ri_path = run_dir / "run_info.json"
                if ri_path.exists():
                    try:
                        run_info = json.loads(ri_path.read_text(encoding="utf-8"))
                    except Exception:
                        pass

                # Prefer execution data from the cache's result.json (new layout).
                # Fall back to run_info.json fields for backward compat.
                run_result: dict = {}
                run_ref_f = run_dir / ".run_ref"
                if run_ref_f.exists():
                    try:
                        from mas.lab.paths import trace_cache as _trace_cache
                        _hash = run_ref_f.read_text(encoding="utf-8").strip()
                        _result_path = _trace_cache() / _hash / "result.json"
                        if _result_path.exists():
                            run_result = json.loads(_result_path.read_text(encoding="utf-8"))
                    except Exception:
                        pass

                latency_s = run_result.get("elapsed_ms", run_info.get("elapsed_ms", 0)) / 1000.0
                model = run_info.get("model", "")  # from cache run.json via run_info (legacy) or separate lookup
                status = run_result.get("status", run_info.get("status", ""))

                m_path = run_dir / "metrics.json"
                if not m_path.exists():
                    continue
                try:
                    doc = json.loads(m_path.read_text(encoding="utf-8"))
                except Exception as exc:
                    logger.warning("Skipping %s: %s", m_path, exc)
                    continue

                session = doc.get("session", {})
                for metric_id, entry in session.items():
                    if not isinstance(entry, dict):
                        continue
                    value = entry.get("value")
                    if value is None:
                        continue
                    rows.append({
                        "scenario": sid,
                        "item_id": item_id,
                        "run_idx": run_idx,
                        "metric": metric_id,
                        "value": float(value),
                        "latency_s": latency_s,
                        "model": model,
                        "status": status,
                    })

        if not rows:
            logger.warning("CollectMetricsStep: no metrics found")
            return StepOutput(data={"rows": 0}, metadata={"error": "no data"})

        # Optional: derive extra columns from item_id prefix.
        # Config: group_prefixes: {r: recall, c: combination, n: neutral, g: guardrail}
        group_prefixes: dict[str, str] = config.get("group_prefixes", {})
        if group_prefixes:
            for row in rows:
                prefix = str(row.get("item_id", ""))[:1]
                row["item_group"] = group_prefixes.get(prefix, prefix)

        output_path.parent.mkdir(parents=True, exist_ok=True)
        fieldnames = ["scenario", "item_id", "run_idx", "metric", "value",
                      "latency_s", "model", "status"]
        if group_prefixes:
            fieldnames.append("item_group")
        with open(output_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)

        logger.info("CollectMetricsStep: %d rows → %s", len(rows), output_path)
        return StepOutput(
            data={"rows": len(rows), "csv_path": str(output_path)},
            files=[output_path],
            metadata={"output": str(output_path)},
        )

    # ------------------------------------------------------------------
    # Multi-source mode
    # ------------------------------------------------------------------

    async def _execute_sources(
        self, config: dict, sources: list[dict],
    ) -> StepOutput:
        output_dir_raw = config.get("output_dir", "")
        output_dir = Path(output_dir_raw) if output_dir_raw else self._ctx.output_dir

        output_path = Path(config.get("output", "results.csv"))
        if not output_path.is_absolute():
            output_path = output_dir / output_path

        run_glob = config.get("run_glob", "*/item*/r*")
        id_spec = config.get("identity", _DEFAULT_IDENTITY)

        run_dirs = sorted(d for d in output_dir.glob(run_glob) if d.is_dir())
        if not run_dirs:
            logger.warning("CollectMetricsStep '%s': no run dirs matching %s in %s",
                           self.name, run_glob, output_dir)
            return StepOutput(data={"rows": 0}, metadata={"error": "no run dirs"})

        all_rows: list[dict] = []

        for run_dir in run_dirs:
            identity = _parse_identity(run_dir, output_dir, id_spec)

            # Read each source for this run
            source_results: list[list[dict]] = []
            for src in sources:
                rows = _read_source(run_dir, src)
                source_results.append(rows)

            merged = _merge_run_sources(source_results, identity)
            all_rows.extend(merged)

        if not all_rows:
            logger.warning("CollectMetricsStep '%s': no data collected", self.name)
            return StepOutput(data={"rows": 0}, metadata={"error": "no data"})

        # Stable column order: identity cols first, then source cols
        id_cols = list(id_spec.keys())
        extra_cols = []
        for row in all_rows:
            for k in row:
                if k not in id_cols and k not in extra_cols:
                    extra_cols.append(k)
        fieldnames = id_cols + extra_cols

        output_path.parent.mkdir(parents=True, exist_ok=True)
        with open(output_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(all_rows)

        logger.info("CollectMetricsStep '%s': %d rows → %s",
                     self.name, len(all_rows), output_path)
        return StepOutput(
            data={"rows": len(all_rows), "csv_path": str(output_path)},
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
