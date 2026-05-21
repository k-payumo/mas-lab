"""LoCoMo pipeline steps for the benchmark runner.

Three steps are provided:

LoCoMoCsvEvalStep (phase: post)
    Reads the benchmark output CSV, computes official LoCoMo per-category
    F1 scores (T1–T5), and writes ``locomo_metrics.json``.

LoCoMoIngestStep (phase: pre)
    Pre-populates memory stores from the pre-computed data in
    ``locomo10.json`` (observations, session summaries, dialog turns)
    **before** the benchmark inference loop runs.  This is the missing
    piece that makes RAG scenarios meaningful.

LoCoMoMemoryBuildStep (phase: pre)
    Builds memory **organically** by replaying LoCoMo conversations through
    a memory provider (mem0).  Unlike ``LoCoMoIngestStep`` which uses
    pre-computed observations, this step feeds raw dialog turns to the
    provider, which autonomously extracts and stores atomic facts.
    Required for mem0 scenarios in exp-01 and exp-03.

Registration in experiment YAML::

    pipeline:
      # Ingest before inference
      - name: locomo-ingest
        type: "mas.lab.benchmark.pipeline.steps.locomo:LoCoMoIngestStep"
        phase: pre
        config:
          locomo_source: "../../data/locomo10.json"
          obs_db_path: "~/mas-data/locomo/shared/observations.db"
          summary_db_path: "~/mas-data/locomo/shared/summaries.db"
          dialog_store_dir: "~/mas-data/locomo/shared/sessions"
          embed_api_base: "http://localhost:11434/v1"
          embed_model: "nomic-embed-text"
          force: false

      # Evaluate after inference
      - name: locomo-csv-eval
        type: "mas.lab.benchmark.pipeline.steps.locomo:LoCoMoCsvEvalStep"
        phase: post
        config:
          output_dir: "~/mas-data/locomo/02-paper-reproduction"
          dataset_path: "../../data/locomo_qa_dataset.json"
          groundtruth_path: "../../data/locomo_qa_gt.json"
          paper_reference: "paper_reference.json"
          tolerance: 5.0
"""
from __future__ import annotations

import csv
import json
import logging
import os
import re
import sqlite3
import string
import time
from collections import Counter
from glob import glob
from pathlib import Path
from typing import Any, Dict, List, Optional

from mas.lab.benchmark.pipeline.pipeline import PipelineStep, StepOutput
from mas.lab.benchmark.pipeline.resources import Artifact, Scope

logger = logging.getLogger(__name__)


def _semantic_db_path(collection_name: str) -> Path:
    """Return the filesystem path for a semantic memory collection.

    Uses the same convention as ``OpenClawSemanticMemory`` so that both the
    ingest step and the inference plugin always reference the same file without
    either needing a hardcoded path in their configs.

    Convention: ``~/.mas/memory/{collection_name}.db``
    """
    return Path(os.path.expanduser("~/.mas/memory")) / f"{collection_name}.db"


# ---------------------------------------------------------------------------
# Optional provider import
# ---------------------------------------------------------------------------

try:
    from mas.lab.eval.providers.locomo import compute_score_for_item  # type: ignore
    _HAS_PROVIDER = True
except ImportError:
    _HAS_PROVIDER = False

# ---------------------------------------------------------------------------
# Fallback scoring (if provider not installed)
# ---------------------------------------------------------------------------

try:
    from nltk.stem import PorterStemmer as _PS
    _STEMMER = _PS()
except ImportError:
    _STEMMER = None


def _normalize(s: str) -> str:
    s = s.replace(",", "")
    s = re.sub(r"\b(a|an|the|and)\b", " ", s.lower())
    s = "".join(c for c in s if c not in string.punctuation)
    return " ".join(s.split())


def _stem(w: str) -> str:
    return _STEMMER.stem(w) if _STEMMER else w


def _tf1(pred: str, gt: str) -> float:
    p = [_stem(w) for w in _normalize(pred).split()]
    g = [_stem(w) for w in _normalize(gt).split()]
    if not p or not g:
        return float(p == g)
    common = Counter(p) & Counter(g)
    n = sum(common.values())
    if n == 0:
        return 0.0
    precision = n / len(p)
    recall = n / len(g)
    return 2 * precision * recall / (precision + recall)


def _adversarial(pred: str) -> float:
    pl = pred.lower()
    if "not mentioned" in pl or "no information available" in pl:
        return 1.0
    if pl.strip() in ("(a)", "a"):
        return 1.0
    return 0.0


def _score_item_local(
    prediction: str,
    answers: List[str],
    category: str,
    category_int: int,
) -> float:
    if not answers:
        return 0.0
    if category == "T5" or category_int == 5:
        return _adversarial(prediction)
    if category == "T4" or category_int == 3:
        answers = [a.split(";")[0].strip() for a in answers]
    if category == "T2" or category_int == 1:
        import numpy as np
        preds = [p.strip() for p in prediction.split(",")]
        gts = [g.strip() for g in answers[0].split(",")]
        return float(np.mean([max(_tf1(p, g) for p in preds) for g in gts]))
    return max(_tf1(prediction, a) for a in answers)


# ---------------------------------------------------------------------------
# Core evaluation logic (shared by LoCoMoCsvEvalStep)
# ---------------------------------------------------------------------------

def evaluate_csv(
    csv_path: Path,
    gt: Dict[str, List[str]],
    meta: Dict[str, Dict[str, Any]],
) -> Dict[str, Dict[str, Any]]:
    """Evaluate all rows in the benchmark CSV.

    Returns per-scenario metrics dict.
    """
    scenario_scores: Dict[str, Dict[str, List[float]]] = {}

    with open(csv_path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            if row.get("status", "ok") != "ok":
                continue
            item_id = row.get("item_id", "")
            scenario = row.get("scenario", "unknown")
            prediction = row.get("output", "")
            # For cache-hit rows the output column contains "(cached)".  Read
            # the actual model output from the trace file instead.
            if prediction == "(cached)":
                _trace_path = row.get("trace_path", "")
                if _trace_path:
                    try:
                        for _line in Path(_trace_path).read_text().splitlines():
                            _ev = json.loads(_line)
                            if _ev.get("kind") == "user_output":
                                prediction = _ev.get("message", "") or _ev.get("content", "")
                                break
                    except Exception:
                        pass  # keep "(cached)" if trace unreadable
            if not item_id:
                continue
            answers = gt.get(item_id, [])
            item_meta = meta.get(item_id, {})
            category = item_meta.get("category", "T1")
            category_int = int(item_meta.get("category_int", 4))
            if _HAS_PROVIDER:
                score = compute_score_for_item(prediction, answers, category, category_int)
            else:
                score = _score_item_local(prediction, answers, category, category_int)
            if scenario not in scenario_scores:
                scenario_scores[scenario] = {cat: [] for cat in ["T1", "T2", "T3", "T4", "T5"]}
            scenario_scores[scenario][category].append(score)

    results: Dict[str, Dict[str, Any]] = {}
    for scenario, cat_scores in scenario_scores.items():
        all_scores = [s for scores in cat_scores.values() for s in scores]
        overall_f1 = (sum(all_scores) / len(all_scores) * 100) if all_scores else 0.0
        metrics: Dict[str, Any] = {
            "locomo_f1": round(overall_f1, 2),
            "n_items": len(all_scores),
        }
        for t_label, scores in cat_scores.items():
            key = f"locomo_f1_{t_label.lower()}"
            if scores:
                metrics[key] = round(sum(scores) / len(scores) * 100, 2)
                metrics[f"n_{t_label.lower()}"] = len(scores)
            else:
                metrics[key] = None
                metrics[f"n_{t_label.lower()}"] = 0
        results[scenario] = metrics
    return results


def compute_discrepancies(
    our_results: Dict[str, Dict[str, Any]],
    reference: Dict[str, Any],
    tolerance: float = 5.0,
) -> Dict[str, Any]:
    discrepancies: Dict[str, Any] = {}
    for scenario, ref_metrics in reference.items():
        if scenario not in our_results:
            continue
        scenario_disc: Dict[str, Any] = {}
        for metric, paper_val in ref_metrics.items():
            our_val = our_results[scenario].get(metric)
            if our_val is None or paper_val is None:
                continue
            delta = round(float(our_val) - float(paper_val), 2)
            scenario_disc[metric] = {
                "ours": our_val,
                "paper": paper_val,
                "delta": delta,
                "flag": abs(delta) > tolerance,
            }
        if scenario_disc:
            discrepancies[scenario] = scenario_disc
    return discrepancies


# ---------------------------------------------------------------------------
# LoCoMoCsvEvalStep
# ---------------------------------------------------------------------------

class LoCoMoCsvEvalStep(PipelineStep):
    """Post-phase step: evaluate benchmark CSV using official LoCoMo metrics.

    Config:
        output_dir (str):       directory containing mas_benchmark_*.csv
                                (defaults to ctx.output_dir if omitted)
        dataset_path (str):     path to locomo_qa_dataset.json
        groundtruth_path (str): path to locomo_qa_gt.json
        paper_reference (str):  optional path to paper_reference.json
        tolerance (float):      delta threshold for flagging discrepancies (default 5.0)
        force (bool):           re-run even if locomo_metrics.json exists
    """

    type = "locomo_csv_eval"

    def outputs_exist(self, output_dir: Path) -> bool:
        return False  # always re-evaluate after a run

    async def execute(self, ctx: Any) -> StepOutput:
        cfg = self.config

        pipeline_config_path: Optional[Path] = getattr(
            getattr(ctx, "pipeline", None), "config_path", None
        )
        exp_dir: Path = pipeline_config_path.parent if pipeline_config_path else Path(".")
        ctx_output_dir: Path = getattr(ctx, "output_dir", Path("."))

        def _resolve(raw: str) -> Path:
            p = Path(raw).expanduser()
            return (exp_dir / p).resolve() if not p.is_absolute() else p.resolve()

        raw_out = cfg.get("output_dir", "")
        output_dir: Path = _resolve(raw_out) if raw_out else ctx_output_dir
        dataset_path = _resolve(cfg.get("dataset_path", "../../data/locomo_qa_dataset.json"))
        gt_path = _resolve(cfg.get("groundtruth_path", "../../data/locomo_qa_gt.json"))
        tolerance = float(cfg.get("tolerance", 5.0))
        force = bool(cfg.get("force", False))

        metrics_out = output_dir / "locomo_metrics.json"
        if not force and metrics_out.exists():
            logger.info("LoCoMoCsvEvalStep: %s exists; skipped (set force=true).", metrics_out)
            return StepOutput(
                data={"skipped": True, "metrics_path": str(metrics_out)},
                metadata={"skipped": True},
            )

        csv_path_fixed = output_dir / "results.csv"
        if csv_path_fixed.exists():
            csv_files = [str(csv_path_fixed)]
        else:
            csv_files = sorted(glob(str(output_dir / "mas_benchmark_*.csv")))
        if not csv_files:
            logger.error("LoCoMoCsvEvalStep: no results.csv found in %s", output_dir)
            return StepOutput(
                data={"error": f"No results.csv found in {output_dir}"},
                metadata={"error": True},
            )
        csv_path = Path(csv_files[-1])
        logger.info("LoCoMoCsvEvalStep: evaluating %s", csv_path)

        if not gt_path.exists():
            logger.error("LoCoMoCsvEvalStep: ground truth not found: %s", gt_path)
            return StepOutput(
                data={"error": f"Ground truth not found: {gt_path}"},
                metadata={"error": True},
            )
        with open(gt_path, encoding="utf-8") as f:
            gt: Dict[str, List[str]] = json.load(f)

        if not dataset_path.exists():
            logger.error("LoCoMoCsvEvalStep: dataset not found: %s", dataset_path)
            return StepOutput(
                data={"error": f"Dataset not found: {dataset_path}"},
                metadata={"error": True},
            )
        with open(dataset_path, encoding="utf-8") as f:
            dataset_doc = json.load(f)
        meta: Dict[str, Dict[str, Any]] = {
            item["id"]: {
                "category": item.get("category", "T1"),
                "category_int": item.get("category_int", 4),
            }
            for item in dataset_doc.get("items", [])
        }

        scenario_metrics = evaluate_csv(csv_path, gt, meta)

        ref_raw = cfg.get("paper_reference", "")
        reference_path = _resolve(ref_raw) if ref_raw else None
        paper_reference: Dict[str, Any] = {}
        if reference_path and reference_path.exists():
            with open(reference_path, encoding="utf-8") as f:
                paper_reference = json.load(f)

        discrepancies = (
            compute_discrepancies(scenario_metrics, paper_reference, tolerance)
            if paper_reference
            else {}
        )

        result_data = {
            "scenarios": scenario_metrics,
            "discrepancies": discrepancies,
            "csv_evaluated": str(csv_path),
            "paper_reference": paper_reference,
        }
        output_dir.mkdir(parents=True, exist_ok=True)
        with open(metrics_out, "w", encoding="utf-8") as f:
            json.dump(result_data, f, indent=2)

        summary_lines = ["LoCoMo evaluation results:"]
        for scenario, m in sorted(scenario_metrics.items()):
            f1 = m.get("locomo_f1", "?")
            n = m.get("n_items", 0)
            summary_lines.append(f"  {scenario}: F1={f1} (n={n})")

        if discrepancies:
            flagged = [
                f"  {sc}.{mt}: ours={v['ours']} paper={v['paper']} delta={v['delta']:+.1f}"
                for sc, mets in discrepancies.items()
                for mt, v in mets.items()
                if v.get("flag")
            ]
            if flagged:
                summary_lines.append(f"\n  ⚠ Flagged discrepancies (Δ>{tolerance}):")
                summary_lines.extend(flagged)

        summary = "\n".join(summary_lines)
        logger.info(summary)
        print(summary)

        return StepOutput(
            data=result_data,
            files=[metrics_out],
            metadata={"scenarios": scenario_metrics, "metrics_path": str(metrics_out)},
        )


# ---------------------------------------------------------------------------
# LoCoMoIngestStep
# ---------------------------------------------------------------------------

class LoCoMoIngestStep(PipelineStep):
    """Pre-phase step: ingest LoCoMo conversations into memory stores.

    Reads pre-computed data from the LoCoMo dataset and populates the memory
    stores used by RAG scenarios **before** the benchmark inference loop.

    The step supports three ingest modes (all enabled by default):
      - ``observations`` — atomic assertions per session/speaker → semantic DB
      - ``summaries``    — session-level summaries → semantic DB
      - ``dialog``       — raw dialog turns → FileSessionStore

    **Path resolution — no paths in config:**

    - Dialog sessions (SHARED artifact): ``<workspace_data>/<lab>/shared/sessions/``
      where ``workspace_data`` comes from ``MAS_DATA`` env var (default ``~/mas-data``).
    - Semantic DBs: ``~/.mas/memory/locomo_observations.db`` and
      ``~/.mas/memory/locomo_summaries.db`` — same convention as
      ``OpenClawSemanticMemory(collection_name=…)`` so both sides always agree.
    - Dataset source: resolved from ``ctx.lab_data_dir / "locomo10.json"`` (the
      lab's ``data/`` directory), no path needed in experiment config.

    Config:
        dialog_agent_id (str):  agent manifest name (``metadata.name``), used as
                                the session store sub-directory.  Must match the
                                runtime agent_id. (default: ``qa``)
        ingest_obs (bool):      ingest observations (default: true)
        ingest_summaries (bool): ingest session summaries (default: true)
        ingest_dialog (bool):   ingest dialog turns (default: true)
        embed_api_base (str):   embedding server URL
                                (default: http://localhost:11434/v1)
        embed_model (str):      embedding model name (default: nomic-embed-text)
        embed_batch_size (int): number of texts per embedding call (default: 8)
        force (bool):           re-ingest even if stores already exist
    """

    type = "locomo_ingest"

    # ---------------------------------------------------------------------------
    # Artifact declarations — paths are fully derived from ExecutionContext.
    # No hardcoded directories anywhere in this class.
    #
    # DIALOG uses the SHARED-scope Artifact system (workspace_data + lab_name).
    # Semantic DBs (OBS_DB, SUMMARY_DB) use _semantic_db_path() to mirror the
    # OpenClawSemanticMemory convention (~/.mas/memory/{collection}.db) so both
    # the ingest step and the inference plugin resolve to the same file without
    # any path in their configs.
    # ---------------------------------------------------------------------------
    DIALOG = Artifact("sessions", format="session_store", scope=Scope.SHARED)

    def outputs_exist(self, output_dir: Path) -> bool:
        # Let force config decide
        return False

    async def execute(self, ctx: Any) -> StepOutput:
        cfg = self.config

        # --- Resolve input dataset ---
        # Prefer ctx.lab_data_dir (set by PipelineExecutor from lab.yaml),
        # fall back to relative path from experiment dir for legacy configs.
        lab_data: Optional[Path] = getattr(ctx, "lab_data_dir", None)
        if lab_data and (lab_data / "locomo10.json").exists():
            locomo_source = lab_data / "locomo10.json"
        else:
            pipeline_config_path: Optional[Path] = getattr(
                getattr(ctx, "pipeline", None), "config_path", None
            )
            exp_dir: Path = pipeline_config_path.parent if pipeline_config_path else Path(".")
            # Legacy fallback — kept for backward compat; remove once all labs migrated
            _src_raw = cfg.get("locomo_source", "../../data/locomo10.json")
            _src = Path(_src_raw).expanduser()
            locomo_source = (_src if _src.is_absolute() else (exp_dir / _src)).resolve()

        # --- Resolve output artifact paths via ctx ---
        obs_db     = _semantic_db_path("locomo_observations")
        summary_db = _semantic_db_path("locomo_summaries")
        dialog_dir = self.DIALOG.resolve_path(ctx)

        # dialog_agent_id: not a path — it's the agent's runtime identity
        dialog_agent_id = cfg.get("dialog_agent_id", "qa")

        ingest_obs       = bool(cfg.get("ingest_obs", cfg.get("ingest_observations", True)))
        ingest_summaries = bool(cfg.get("ingest_summaries", True))
        ingest_dialog    = bool(cfg.get("ingest_dialog", True))
        force            = bool(cfg.get("force", False))

        embed_api_base  = cfg.get("embed_api_base", "http://localhost:11434/v1")
        embed_model     = cfg.get("embed_model", "nomic-embed-text")
        embed_batch_size = int(cfg.get("embed_batch_size", 8))

        if not locomo_source.exists():
            logger.error("LoCoMoIngestStep: locomo source not found: %s", locomo_source)
            return StepOutput(
                data={"error": f"locomo_source not found: {locomo_source}"},
                metadata={"error": True},
            )

        with open(locomo_source, encoding="utf-8") as f:
            conversations: List[Dict[str, Any]] = json.load(f)

        logger.info(
            "LoCoMoIngestStep: loaded %d conversations from %s",
            len(conversations), locomo_source,
        )

        # Build embed function using the OpenAI-compatible API
        def _make_embed_fn(api_base: str, model: str, batch_size: int):
            try:
                from openai import OpenAI
                client = OpenAI(api_key="ollama", base_url=api_base)

                def embed_fn(texts: List[str]) -> List[List[float]]:
                    results = []
                    for i in range(0, len(texts), batch_size):
                        batch = texts[i: i + batch_size]
                        resp = client.embeddings.create(model=model, input=batch)
                        results.extend([e.embedding for e in resp.data])
                    return results

                return embed_fn
            except Exception as exc:
                logger.warning(
                    "LoCoMoIngestStep: could not create embed_fn (%s) — will use FTS only", exc
                )
                return None

        embed_fn = _make_embed_fn(embed_api_base, embed_model, embed_batch_size)

        counts: Dict[str, int] = {"observations": 0, "summaries": 0, "dialog_turns": 0}

        # --- Ingest observations ---
        if ingest_obs:
            if not force and obs_db.exists():
                logger.info("LoCoMoIngestStep: obs DB exists at %s — skipping (force=false)", obs_db)
            else:
                obs_db.parent.mkdir(parents=True, exist_ok=True)
                if obs_db.exists():
                    obs_db.unlink()
                counts["observations"] = _ingest_observations(conversations, obs_db, embed_fn)
                logger.info(
                    "LoCoMoIngestStep: ingested %d observations → %s",
                    counts["observations"], obs_db,
                )

        # --- Ingest summaries ---
        if ingest_summaries:
            if not force and summary_db.exists():
                logger.info("LoCoMoIngestStep: summary DB exists at %s — skipping (force=false)", summary_db)
            else:
                summary_db.parent.mkdir(parents=True, exist_ok=True)
                if summary_db.exists():
                    summary_db.unlink()
                counts["summaries"] = _ingest_summaries(conversations, summary_db, embed_fn)
                logger.info(
                    "LoCoMoIngestStep: ingested %d summaries → %s",
                    counts["summaries"], summary_db,
                )

        # --- Ingest dialog turns ---
        if ingest_dialog:
            _agent_sessions_dir = dialog_dir / "agents" / dialog_agent_id / "sessions"
            if not force and _agent_sessions_dir.exists() and any(_agent_sessions_dir.iterdir()):
                logger.info("LoCoMoIngestStep: dialog sessions exist at %s — skipping (force=false)", _agent_sessions_dir)
            else:
                dialog_dir.mkdir(parents=True, exist_ok=True)
                counts["dialog_turns"] = _ingest_dialog(conversations, dialog_dir, agent_id=dialog_agent_id)
                logger.info(
                    "LoCoMoIngestStep: ingested %d dialog turns → %s",
                    counts["dialog_turns"], dialog_dir,
                )

        summary = (
            f"LoCoMoIngestStep complete: "
            f"{counts['observations']} observations, "
            f"{counts['summaries']} summaries, "
            f"{counts['dialog_turns']} dialog turns"
        )
        logger.info(summary)
        print(summary)

        return StepOutput(
            data=counts,
            metadata={
                "obs_db": str(obs_db),
                "summary_db": str(summary_db),
                "dialog_dir": str(dialog_dir),
                **counts,
            },
        )


# ---------------------------------------------------------------------------
# Ingest helpers — write to SemanticMemoryPlugin's SQLite schema directly
# ---------------------------------------------------------------------------

def _init_semantic_db(conn: sqlite3.Connection) -> None:
    """Create tables matching SemanticMemoryPlugin's schema."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS documents (
            id TEXT PRIMARY KEY,
            source TEXT NOT NULL,
            content TEXT NOT NULL,
            metadata TEXT NOT NULL DEFAULT '{}',
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS chunks (
            id TEXT PRIMARY KEY,
            doc_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
            text TEXT NOT NULL,
            embedding TEXT,
            char_start INTEGER,
            char_end INTEGER,
            token_estimate INTEGER,
            created_at REAL NOT NULL
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_chunks_doc_id ON chunks(doc_id)")
    try:
        conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(text, content=chunks, content_rowid=rowid)")
        # Create triggers so FTS stays in sync with chunks on INSERT/DELETE
        conn.execute("""
            CREATE TRIGGER IF NOT EXISTS chunks_fts_ai AFTER INSERT ON chunks BEGIN
                INSERT INTO chunks_fts(rowid, text) VALUES (new.rowid, new.text);
            END
        """)
        conn.execute("""
            CREATE TRIGGER IF NOT EXISTS chunks_fts_ad AFTER DELETE ON chunks BEGIN
                INSERT INTO chunks_fts(chunks_fts, rowid, text) VALUES ('delete', old.rowid, old.text);
            END
        """)
        conn.execute("""
            CREATE TRIGGER IF NOT EXISTS chunks_fts_au AFTER UPDATE ON chunks BEGIN
                INSERT INTO chunks_fts(chunks_fts, rowid, text) VALUES ('delete', old.rowid, old.text);
                INSERT INTO chunks_fts(rowid, text) VALUES (new.rowid, new.text);
            END
        """)
    except sqlite3.OperationalError:
        pass  # fts5 not available
    conn.execute("PRAGMA journal_mode=WAL")
    conn.commit()


def _index_document(
    conn: sqlite3.Connection,
    doc_id: str,
    source: str,
    content: str,
    metadata: Dict[str, Any],
    embed_fn: Any,
    chunk_tokens: int = 128,
) -> None:
    """Write a document + its chunks to the SemanticMemoryPlugin-compatible schema."""
    import hashlib
    now = time.time()
    meta_json = json.dumps(metadata)

    conn.execute(
        "INSERT OR REPLACE INTO documents (id, source, content, metadata, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (doc_id, source, content, meta_json, now, now),
    )
    conn.execute("DELETE FROM chunks WHERE doc_id = ?", (doc_id,))

    # Simple chunking: split by sentences/newlines, ~chunk_tokens tokens each
    chunks = _simple_chunk(content, chunk_tokens)
    texts = [c["text"] for c in chunks]
    embeddings: Optional[List[List[float]]] = None
    if embed_fn is not None and texts:
        try:
            embeddings = embed_fn(texts)
        except Exception as exc:
            logger.warning("_index_document: embed_fn failed (%s) — storing without embeddings", exc)

    for i, chunk in enumerate(chunks):
        chunk_id = f"{doc_id}:{i}"
        emb_json = json.dumps(embeddings[i]) if embeddings and i < len(embeddings) else None
        conn.execute(
            "INSERT INTO chunks (id, doc_id, text, embedding, char_start, char_end, token_estimate, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (chunk_id, doc_id, chunk["text"], emb_json,
             chunk["char_start"], chunk["char_end"], chunk["token_estimate"], now),
        )
    conn.commit()


def _simple_chunk(text: str, chunk_tokens: int = 128, overlap: int = 16) -> List[Dict[str, Any]]:
    """Split text into overlapping chunks of approximately chunk_tokens tokens."""
    # Rough token estimate: 4 chars per token
    chunk_chars = chunk_tokens * 4
    overlap_chars = overlap * 4

    if len(text) <= chunk_chars:
        return [{
            "text": text,
            "char_start": 0,
            "char_end": len(text),
            "token_estimate": max(1, len(text) // 4),
        }]

    chunks = []
    start = 0
    while start < len(text):
        end = min(start + chunk_chars, len(text))
        chunk_text = text[start:end]
        chunks.append({
            "text": chunk_text,
            "char_start": start,
            "char_end": end,
            "token_estimate": max(1, len(chunk_text) // 4),
        })
        if end >= len(text):
            break
        start = end - overlap_chars
    return chunks


def _ingest_observations(
    conversations: List[Dict[str, Any]],
    db_path: Path,
    embed_fn: Any,
) -> int:
    """Ingest per-session observations into a SemanticMemoryPlugin-compatible SQLite DB."""
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    _init_semantic_db(conn)

    count = 0
    for conv in conversations:
        conv_id = conv.get("sample_id", "unknown")
        obs_data = conv.get("observation", {})
        for session_key, speakers_data in obs_data.items():
            # speakers_data: {speaker: [[statement, dia_id], ...], ...}
            for speaker, observations in speakers_data.items():
                for obs_entry in observations:
                    if isinstance(obs_entry, list) and obs_entry:
                        statement = obs_entry[0]
                        dia_id = obs_entry[1] if len(obs_entry) > 1 else ""
                    elif isinstance(obs_entry, str):
                        statement = obs_entry
                        dia_id = ""
                    else:
                        continue

                    import hashlib
                    doc_id = hashlib.sha256(
                        f"{conv_id}:{session_key}:{speaker}:{statement}".encode()
                    ).hexdigest()[:16]

                    _index_document(
                        conn=conn,
                        doc_id=doc_id,
                        source=f"locomo:{conv_id}/{session_key}/{speaker}",
                        content=statement,
                        metadata={
                            "conversation_id": conv_id,
                            "session": session_key,
                            "speaker": speaker,
                            "dia_id": dia_id,
                            "type": "observation",
                        },
                        embed_fn=embed_fn,
                    )
                    count += 1

    conn.close()
    return count


def _ingest_summaries(
    conversations: List[Dict[str, Any]],
    db_path: Path,
    embed_fn: Any,
) -> int:
    """Ingest session summaries into a SemanticMemoryPlugin-compatible SQLite DB."""
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    _init_semantic_db(conn)

    count = 0
    for conv in conversations:
        conv_id = conv.get("sample_id", "unknown")
        summaries = conv.get("session_summary", {})
        for session_key, summary_text in summaries.items():
            if not summary_text or not isinstance(summary_text, str):
                continue

            import hashlib
            doc_id = hashlib.sha256(
                f"{conv_id}:{session_key}:summary".encode()
            ).hexdigest()[:16]

            _index_document(
                conn=conn,
                doc_id=doc_id,
                source=f"locomo:{conv_id}/{session_key}",
                content=summary_text,
                metadata={
                    "conversation_id": conv_id,
                    "session": session_key,
                    "type": "summary",
                },
                embed_fn=embed_fn,
            )
            count += 1

    conn.close()
    return count


def _ingest_dialog(
    conversations: List[Dict[str, Any]],
    store_dir: Path,
    agent_id: str = "qa",
) -> int:
    """Write dialog turns as session JSON files for FileSessionStore.

    Sessions are written in FileWorkspace-compatible layout:
        {store_dir}/agents/{agent_id}/sessions/{conv_id}/messages.json

    The ``agent_id`` must match the agent manifest ``metadata.name`` so that
    ``FileSessionStore.load_session(agent_id, session_id)`` resolves to the
    correct path.
    """
    count = 0
    store_dir.mkdir(parents=True, exist_ok=True)

    for conv in conversations:
        conv_id = conv.get("sample_id", "unknown")
        conv_data = conv.get("conversation", {})

        speaker_a = conv_data.get("speaker_a", "Person A")
        speaker_b = conv_data.get("speaker_b", "Person B")

        all_messages = []

        # Collect all sessions in order
        session_keys = sorted(
            k for k in conv_data.keys()
            if k.startswith("session_") and not k.endswith("_date_time")
        )

        for session_key in session_keys:
            date_key = f"{session_key}_date_time"
            date_str = conv_data.get(date_key, "")
            turns = conv_data.get(session_key, [])

            if date_str:
                all_messages.append({
                    "role": "system",
                    "content": f"[Session date: {date_str}]",
                })

            for turn in turns:
                speaker = turn.get("speaker", "")
                text = turn.get("text", "")
                role = "user" if speaker == speaker_a else "assistant"
                all_messages.append({
                    "role": role,
                    "content": f"{speaker}: {text}",
                })
                count += 1

        # Write in FileWorkspace-compatible layout:
        # {store_dir}/agents/{agent_id}/sessions/{conv_id}/messages.json
        session_file = store_dir / "agents" / agent_id / "sessions" / conv_id / "messages.json"
        session_file.parent.mkdir(parents=True, exist_ok=True)
        session_data = {
            "session_id": conv_id,
            "agent_id": agent_id,
            "messages": all_messages,
            "metadata": {
                "speaker_a": speaker_a,
                "speaker_b": speaker_b,
                "conversation_id": conv_id,
            },
        }
        with open(session_file, "w", encoding="utf-8") as f:
            json.dump(session_data, f, indent=2)

    return count


# ===========================================================================
# LoCoMoMemoryBuildStep — organic memory construction via mem0
# ===========================================================================


def _format_conv_messages(conv: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Format a LoCoMo conversation as a list of chat messages for mem0.

    Speaker A maps to ``user`` role, speaker B to ``assistant``.
    Each session is preceded by a system message with the date.
    """
    conv_data = conv.get("conversation", {})
    speaker_a = conv_data.get("speaker_a", "Person A")
    speaker_b = conv_data.get("speaker_b", "Person B")

    messages: List[Dict[str, Any]] = []

    session_keys = sorted(
        k for k in conv_data.keys()
        if k.startswith("session_") and not k.endswith("_date_time")
        and not k.endswith("_observation")
    )

    for session_key in session_keys:
        date_key = f"{session_key}_date_time"
        date_str = conv_data.get(date_key, "")
        turns = conv_data.get(session_key, [])

        if date_str:
            messages.append({
                "role": "system",
                "content": f"[Session date: {date_str}]",
            })

        for turn in turns:
            speaker = turn.get("speaker", "")
            text = turn.get("text", "")
            caption = turn.get("blip_caption", "")
            content = f"{speaker}: {text}"
            if caption:
                content += f" [image: {caption}]"
            role = "user" if speaker == speaker_a else "assistant"
            messages.append({"role": role, "content": content})

    return messages


class LoCoMoMemoryBuildStep(PipelineStep):
    """Pre-phase: build memory organically by replaying LoCoMo conversations.

    For memory systems like mem0 that extract facts autonomously during
    conversation (as opposed to RAG-Observation which uses pre-extracted
    observations), this step feeds the raw dialog turns to the provider
    **before** the QA benchmark loop.

    The provider (mem0) uses its internal LLM to extract atomic facts from
    each conversation and stores them in its vector database, indexed by
    ``user_id = <conversation_id>``.  After this step, the mem0 store is
    ready for retrieval during the QA phase.

    Configuration::

        - name: locomo-memory-build
          type: "mas.lab.benchmark.pipeline.steps.locomo:LoCoMoMemoryBuildStep"
          phase: pre
          config:
            locomo_source: "../../data/locomo10.json"
            provider_type: "mem0"
            mem0_config:
              llm:
                provider: ollama
                config:
                  model: llama3.1:8b
                  ollama_base_url: "http://localhost:11434"
              embedder:
                provider: ollama
                config:
                  model: nomic-embed-text
                  ollama_base_url: "http://localhost:11434"
              vector_store:
                provider: qdrant
                config:
                  collection_name: locomo_mem0_local
                  path: "~/.mas/memory/mem0-qdrant-local"
            state_marker: "~/.mas/memory/.locomo_mem0_local_built"
            force: false
            max_conversations: null   # null → all 10

    Notes
    -----
    - ``force: true`` deletes the state marker and re-builds from scratch.
    - mem0 deduplicates facts at write time; re-running without ``force``
      is safe but slow (the marker avoids unnecessary re-runs).
    - Each conversation is stored under ``user_id = <sample_id>`` so
      retrieval can be scoped per conversation during QA.
    """

    type = "locomo_memory_build"

    async def execute(self, ctx) -> StepOutput:  # type: ignore[override]
        import os

        cfg = self.config
        _src_raw = cfg.get("locomo_source", "../../data/locomo10.json")
        _src = Path(_src_raw).expanduser()
        if not _src.is_absolute():
            pipeline_config_path: Optional[Path] = getattr(
                getattr(ctx, "pipeline", None), "config_path", None
            )
            exp_dir: Path = pipeline_config_path.parent if pipeline_config_path else Path(".")
            _src = (exp_dir / _src).resolve()
        locomo_src = _src
        provider_type = cfg.get("provider_type", "mem0").lower()
        mem0_cfg = cfg.get("mem0_config") or {}
        force: bool = bool(cfg.get("force", False))
        max_conv: Optional[int] = cfg.get("max_conversations") or None

        raw_marker = cfg.get("state_marker") or _derive_marker(mem0_cfg)
        state_marker = Path(os.path.expanduser(raw_marker)) if raw_marker else None

        if provider_type != "mem0":
            raise ValueError(
                f"LoCoMoMemoryBuildStep: unsupported provider_type={provider_type!r}. "
                "Only 'mem0' is currently supported."
            )

        # --- Idempotency check ---
        if state_marker and state_marker.exists() and not force:
            logger.info(
                "LoCoMoMemoryBuildStep: state marker %s exists — skipping build (force=false)",
                state_marker,
            )
            print(f"LoCoMoMemoryBuildStep: already built (marker={state_marker}) — skipping.")
            return StepOutput(data={"skipped": True}, metadata={"state_marker": str(state_marker)})

        if state_marker and force and state_marker.exists():
            state_marker.unlink()
            logger.info("LoCoMoMemoryBuildStep: deleted stale marker %s", state_marker)

        # --- Load conversations ---
        if not locomo_src.exists():
            raise FileNotFoundError(
                f"LoCoMoMemoryBuildStep: locomo_source not found: {locomo_src}"
            )
        with open(locomo_src, encoding="utf-8") as f:
            conversations: List[Dict[str, Any]] = json.load(f)

        if max_conv is not None:
            conversations = conversations[:max_conv]

        logger.info(
            "LoCoMoMemoryBuildStep: building mem0 memory for %d conversations",
            len(conversations),
        )
        print(f"LoCoMoMemoryBuildStep: building mem0 memory for {len(conversations)} conversations…")

        # --- Resolve mem0 config paths ---
        resolved_cfg = _resolve_mem0_config(mem0_cfg)

        # --- Run memory build ---
        counts = _build_mem0_memory(conversations, resolved_cfg)

        # --- Write state marker ---
        if state_marker and counts["facts_added"] > 0:
            state_marker.parent.mkdir(parents=True, exist_ok=True)
            state_marker.write_text(
                json.dumps({
                    "built_at": time.time(),
                    "n_conversations": len(conversations),
                    "n_facts_added": counts["facts_added"],
                }),
                encoding="utf-8",
            )
            logger.info("LoCoMoMemoryBuildStep: wrote state marker %s", state_marker)
        elif state_marker and counts["facts_added"] == 0:
            logger.warning(
                "LoCoMoMemoryBuildStep: 0 facts added — skipping state marker write "
                "so the build will be retried on next run"
            )

        summary = (
            f"LoCoMoMemoryBuildStep complete: "
            f"{len(conversations)} conversations, "
            f"{counts['facts_added']} facts added, "
            f"{counts['errors']} errors"
        )
        logger.info(summary)
        print(summary)

        return StepOutput(
            data=counts,
            metadata={
                "provider_type": provider_type,
                "n_conversations": len(conversations),
                "state_marker": str(state_marker) if state_marker else None,
                **counts,
            },
        )


def _derive_marker(mem0_cfg: Dict[str, Any]) -> str:
    """Derive a state marker path from the collection name in mem0 config."""
    try:
        coll = mem0_cfg["vector_store"]["config"]["collection_name"]
        return f"~/.mas/memory/.{coll}_built"
    except (KeyError, TypeError):
        return "~/.mas/memory/.locomo_mem0_built"


def _resolve_mem0_config(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Expand ~ in vector_store.config.path if present."""
    import os
    import copy

    resolved = copy.deepcopy(cfg)
    try:
        p = resolved["vector_store"]["config"]["path"]
        resolved["vector_store"]["config"]["path"] = os.path.expanduser(p)
    except (KeyError, TypeError):
        pass
    return resolved


def _build_mem0_memory(
    conversations: List[Dict[str, Any]],
    mem0_cfg: Dict[str, Any],
) -> Dict[str, int]:
    """Feed all conversations to mem0 and return fact counts."""
    try:
        from mem0 import Memory as Mem0Memory  # type: ignore
    except ImportError:
        raise ImportError(
            "mem0ai is required for LoCoMoMemoryBuildStep. "
            "Install with: uv add mem0ai"
        )

    mem0 = Mem0Memory.from_config(config_dict=mem0_cfg) if mem0_cfg else Mem0Memory()

    facts_added = 0
    errors = 0

    for i, conv in enumerate(conversations):
        conv_id = conv.get("sample_id", f"conv_{i}")
        messages = _format_conv_messages(conv)

        if not messages:
            logger.warning("LoCoMoMemoryBuildStep: no messages for conv %s — skipping", conv_id)
            continue

        logger.info(
            "LoCoMoMemoryBuildStep: processing conv %s (%d messages)",
            conv_id, len(messages),
        )
        print(f"  [{i+1}/{len(conversations)}] {conv_id}: {len(messages)} messages…", end="", flush=True)

        # Feed turn-by-turn (pairs of user+assistant) to avoid context-length errors.
        # nomic-embed-text and small LLMs have limited context (~2K–8K tokens), so
        # sending all 400+ messages at once always overflows.
        n_added = 0
        conv_errors = 0
        window = 2  # user + assistant turn pair
        for j in range(0, len(messages), window):
            chunk = messages[j:j + window]
            try:
                result = mem0.add(chunk, user_id=conv_id)
                n_added += len(result.get("results", [])) if isinstance(result, dict) else 0
            except Exception as exc:
                conv_errors += 1
                logger.warning(
                    "LoCoMoMemoryBuildStep: skipping chunk %d for conv %s: %s",
                    j, conv_id, exc,
                )
        if conv_errors:
            errors += 1
        facts_added += n_added
        print(f" +{n_added} facts ({conv_errors} chunk errors)")

    # Release migrations_qdrant lock before returning so that subsequent
    # Memory.from_config() calls (from Mem0MemoryProvider during inference)
    # can acquire it without conflict (Bug 17 mitigation for build path).
    try:
        _mc = getattr(mem0, "_migrations_client", None)
        if _mc is not None and hasattr(_mc, "close"):
            _mc.close()
        mem0._migrations_client = None  # type: ignore[attr-defined]
    except Exception:
        pass
    return {"facts_added": facts_added, "errors": errors}
