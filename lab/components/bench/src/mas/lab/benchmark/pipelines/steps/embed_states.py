"""EmbedStatesStep — embed every State node in the KG.

Reads kg.json produced by normalize_events, extracts all State nodes,
and computes a vector embedding for each State's `content` field.

This implements the ontology relation:
    State --hasEmbedding--> VectorEmbedding

The output follows the same storage convention as EmbedStep but operates
on individual KG States (not trajectory-level session I/O):

Storage layout::

    {run_dir}/embeddings/
        states.jsonl      ← one record per State node

Each record::

    {
      "run_id":        str,
      "state_id":      str,       # stateNodeId from KG
      "call_id":       str,       # sourceCallId (links to AgentCall/LLMCall)
      "semantic_type": str,       # "initial" | "final"
      "content":       str,       # raw text (truncated for storage)
      "model":         str,
      "dim":           int,
      "vector":        list[float],
    }

Config keys::

    model: str            embedding model  (default: "text-embedding-3-small")
    api_base: str         OpenAI-compatible endpoint
    api_key_env: str      env-var name for the API key (default: "OPENAI_API_KEY")
    batch_size: int       number of texts per API call (default: 64)
    overwrite: bool       re-embed already-present states (default: false)
    max_content: int      max characters stored in record (default: 500)
"""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from mas.lab.benchmark.pipelines.pipeline import PipelineStep, StepOutput
from mas.lab.benchmark.pipelines.executor import ExecutionContext

logger = logging.getLogger(__name__)


class EmbedStatesStep(PipelineStep):
    """Embed every State node in the KG (hasEmbedding relation)."""

    type = "embed_states"

    async def execute(self, ctx: ExecutionContext) -> StepOutput:
        bench_dir = ctx.output_dir
        kg_path = bench_dir / "kg.json"

        if not kg_path.exists():
            logger.error("kg.json not found — run normalize_events first")
            return StepOutput(metadata={"embedded": 0})

        model = self.config.get("model", "text-embedding-3-small")
        api_base = self.config.get("api_base", "")
        api_key_env = self.config.get("api_key_env", "OPENAI_API_KEY")
        batch_size = int(self.config.get("batch_size", 64))
        overwrite = self.config.get("overwrite", False)
        max_content = int(self.config.get("max_content", 500))

        api_key = os.environ.get(api_key_env, "")

        # Load KG
        kg = json.loads(kg_path.read_text(encoding="utf-8"))
        nodes = kg.get("nodes", [])
        run_id = kg.get("run_id", "")

        # Extract State nodes
        states = [n for n in nodes if n.get("node_type") == "State"]
        if not states:
            logger.warning("EmbedStates: no State nodes found in kg.json")
            return StepOutput(metadata={"embedded": 0})

        # Output
        embeddings_dir = bench_dir / "embeddings"
        embeddings_dir.mkdir(parents=True, exist_ok=True)
        out_path = embeddings_dir / "states.jsonl"

        # Skip already-embedded states
        existing_ids: set[str] = set()
        if out_path.exists() and not overwrite:
            for line in out_path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    try:
                        existing_ids.add(json.loads(line).get("state_id", ""))
                    except json.JSONDecodeError:
                        pass

        to_embed = [
            s for s in states
            if s.get("id", s.get("stateNodeId", "")) not in existing_ids
            and s.get("content", "").strip()
        ]

        if not to_embed:
            logger.info("EmbedStates: all %d states already embedded", len(existing_ids))
            return StepOutput(
                data={"embeddings_path": str(out_path)},
                files=[out_path],
                metadata={"embedded": 0, "total_states": len(states)},
            )

        # Extract texts
        texts = [s.get("content", "")[:4096] for s in to_embed]  # API limit guard

        logger.info("EmbedStates: embedding %d states (model=%s)", len(texts), model)
        vectors = _embed_batch(texts, model=model, api_base=api_base,
                               api_key=api_key, batch_size=batch_size)

        ts = datetime.now(timezone.utc).isoformat()
        embedded = 0
        with open(out_path, "a", encoding="utf-8") as f:
            for state, vector in zip(to_embed, vectors):
                if vector is None:
                    continue
                state_id = state.get("id", state.get("stateNodeId", ""))
                rec = {
                    "run_id": run_id,
                    "state_id": state_id,
                    "call_id": state.get("sourceCallId", ""),
                    "semantic_type": state.get("semanticType", ""),
                    "content": state.get("content", "")[:max_content],
                    "model": model,
                    "dim": len(vector),
                    "vector": vector,
                    "computed_at": ts,
                }
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                embedded += 1

        logger.info("EmbedStates done: %d/%d states embedded", embedded, len(states))
        return StepOutput(
            data={"embeddings_path": str(out_path)},
            files=[out_path],
            metadata={"embedded": embedded, "total_states": len(states)},
        )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _embed_batch(
    texts: list[str],
    model: str,
    api_base: str,
    api_key: str,
    batch_size: int,
) -> list[list[float] | None]:
    """Call the embedding endpoint in batches. Returns one vector per text."""
    try:
        from openai import OpenAI
    except ImportError:
        logger.error("openai package required for embeddings")
        return [None] * len(texts)

    client_kwargs: dict[str, Any] = {"api_key": api_key}
    if api_base:
        client_kwargs["base_url"] = api_base
    client = OpenAI(**client_kwargs)

    all_vectors: list[list[float] | None] = []
    for i in range(0, len(texts), batch_size):
        batch = texts[i:i + batch_size]
        # Filter empty strings
        non_empty = [(idx, t) for idx, t in enumerate(batch) if t.strip()]
        batch_results: list[list[float] | None] = [None] * len(batch)

        if non_empty:
            try:
                resp = client.embeddings.create(
                    model=model,
                    input=[t for _, t in non_empty],
                )
                for j, (orig_idx, _) in enumerate(non_empty):
                    batch_results[orig_idx] = resp.data[j].embedding
            except Exception as exc:
                logger.error("Embedding API error (batch %d): %s", i // batch_size, exc)

        all_vectors.extend(batch_results)
    return all_vectors
