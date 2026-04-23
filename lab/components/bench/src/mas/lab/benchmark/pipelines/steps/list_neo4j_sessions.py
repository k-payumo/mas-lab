"""ListNeo4jSessionsStep — list session IDs from the Neo4j knowledge graph.

When ``dataset_id`` is provided, only sessions linked to that Dataset node via
``(:Dataset)-[:CONTAINS_SESSION]->(:Session)`` are returned.  This is the
primary filter for targeting a specific experiment dataset.

Configuration
-------------
dataset_id     str   Dataset UUID.  Filters via CONTAINS_SESSION relationship.
                     Required unless cypher_filter covers the scope.
cypher_filter  str   Optional extra WHERE clause (node alias: ``sess``).
                     Example: ``"sess.level = 'L1'"``.
limit          int   Max sessions to return.  0 = no limit (default).

Step output
-----------
data:
  session_ids  list[str]   Ordered list of session IDs.
  count        int         Length of session_ids.
  dataset_id   str|None    The dataset_id used (or None).
files: (none)
"""
from __future__ import annotations

import logging
from typing import List, Optional

from mas.lab.benchmark.pipelines.pipeline import PipelineStep, StepOutput
from mas.lab.benchmark.pipelines.executor import ExecutionContext

logger = logging.getLogger(__name__)


class ListNeo4jSessionsStep(PipelineStep):
    """List session IDs from the Neo4j knowledge graph."""

    type = "list_neo4j_sessions"

    async def execute(self, ctx: ExecutionContext) -> StepOutput:
        config = self.config

        dataset_id: Optional[str] = config.get("dataset_id") or None
        cypher_filter: Optional[str] = config.get("cypher_filter") or None
        limit: int = int(config.get("limit", 0))

        # Build query — scope to dataset when provided (preferred)
        if dataset_id:
            where_clauses = []
            if cypher_filter:
                where_clauses.append(f"({cypher_filter})")
            where_fragment = ("WHERE " + " AND ".join(where_clauses)) if where_clauses else ""
            limit_fragment = f"LIMIT {limit}" if limit > 0 else ""
            query = (
                f"MATCH (ds:Dataset {{datasetId: $dataset_id}})-[:CONTAINS_SESSION]->(sess:Session) "
                f"{where_fragment} "
                f"RETURN sess.sessionId AS sessionId "
                f"ORDER BY sess.sessionId "
                f"{limit_fragment}"
            ).strip()
            params = {"dataset_id": dataset_id}
        else:
            # No dataset_id — full scan with optional filter (use with caution)
            where_clauses = []
            if cypher_filter:
                where_clauses.append(f"({cypher_filter})")
            where_fragment = ("WHERE " + " AND ".join(where_clauses)) if where_clauses else ""
            limit_fragment = f"LIMIT {limit}" if limit > 0 else ""
            query = (
                f"MATCH (sess:Session) "
                f"{where_fragment} "
                f"RETURN sess.sessionId AS sessionId "
                f"ORDER BY sess.sessionId "
                f"{limit_fragment}"
            ).strip()
            params = {}
            logger.warning(
                "ListNeo4jSessions: no dataset_id configured — "
                "listing ALL sessions in the graph (use dataset_id to scope to a dataset)."
            )

        logger.info("ListNeo4jSessions: query=%s  params=%s", query, params)

        if ctx.dry_run:
            logger.info("[dry-run] Would execute Neo4j query; returning empty list.")
            return StepOutput(
                data={"session_ids": [], "count": 0, "dataset_id": dataset_id},
                files=[],
                metadata={"dry_run": True, "query": query},
            )

        from mce.adapters.neo4j import Neo4jGraphProvider
        provider = Neo4jGraphProvider()

        session_ids: List[str] = []
        with provider.driver.session() as neo4j_session:
            result = neo4j_session.run(query, **params)
            for record in result:
                sid = record.get("sessionId")
                if sid:
                    session_ids.append(str(sid))

        logger.info(
            "ListNeo4jSessions: found %d sessions (dataset_id=%s)",
            len(session_ids), dataset_id,
        )

        return StepOutput(
            data={"session_ids": session_ids, "count": len(session_ids), "dataset_id": dataset_id},
            files=[],
            metadata={"query": query, "dataset_id": dataset_id},
        )
