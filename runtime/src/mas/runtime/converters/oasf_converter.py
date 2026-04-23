"""
OASF Converter — export a ``kind: App`` manifest as an OASF registry record.

OASF (Open Agentic Schema Framework) is a flat JSON record used for agent
capability discovery in a directory.  It is an *advertisement* artefact
generated from our manifest metadata at build/deploy time.

Structure produced
------------------
{
    "name": str,
    "version": str,
    "description": str,
    "schema_version": "1.0.0",
    "authors": [],
    "created_at": ISO8601,
    "domains": [{"id": int, "name": str}],
    "skills": [{"name": str}],
    "modules": [
        {"id": int, "name": "integration/agentspec",
         "data": {"deployment_options": [...]}}
    ],
    "locators": []
}

Keyword arguments
-----------------
url : str, optional
    Deployed agent endpoint (used in ``deployment_options``).
runtime_framework : str, optional
    Runtime framework name (default: ``"mas-framework"``).
authors : list[str], optional
    Author names (default: ``[]``).
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from mas.runtime.converters import SpecConverter


# Tag → OASF domain id/name mapping (extend as needed).
_TAG_TO_DOMAIN: dict[str, tuple[int, str]] = {
    "sre":               (101, "infrastructure/sre"),
    "incident-triage":   (102, "infrastructure/incident_management"),
    "nlp":               (201, "natural_language_processing"),
    "education":         (301, "education/pedagogy"),
    "healthcare":        (401, "healthcare"),
    "finance":           (501, "finance"),
}


def _skill_name_from_ref(ref: str) -> str:
    """Derive an OASF-style skill name from a skills_ref path.

    ``artifacts/skills/latency-analysis.md``
    → ``"infrastructure/latency_analysis"``
    """
    stem = Path(ref).stem.replace("-", "_")
    return f"infrastructure/{stem}"


class OASFConverter(SpecConverter):
    """Export ``kind: App`` manifest → OASF discovery record."""

    schema_id = "oasf"
    schema_version = "1.0.0"
    description = "Open Agentic Schema Framework — agent capability discovery record (agntcy.org)"

    def export(self, manifest: dict, **kwargs: Any) -> dict:
        """
        Parameters
        ----------
        manifest:
            Parsed ``kind: App`` manifest dict (from ``mas.yaml``).
            Optionally, a list of parsed ``kind: Workflow`` dicts may be
            passed as kwarg ``workflows`` to enrich skill coverage.
        url:
            Deployed agent endpoint URL, used in deployment_options module.
        runtime_framework:
            Runtime framework name (default ``"mas-framework"``).
        authors:
            List of author strings.
        """
        meta = manifest.get("metadata", {})
        spec = manifest.get("spec", {})

        url: str = kwargs.get("url", "")
        runtime_framework: str = kwargs.get("runtime_framework", "mas-framework")
        authors: list[str] = kwargs.get("authors", [])
        workflows: list[dict] = kwargs.get("workflows", [])

        # Domains from tags
        tags: list[str] = meta.get("tags", [])
        domains = []
        for tag in tags:
            if tag in _TAG_TO_DOMAIN:
                did, dname = _TAG_TO_DOMAIN[tag]
                domains.append({"id": did, "name": dname})

        # Skills — collect from all workflow agents' skills_refs
        skill_names: list[str] = []
        for wf in workflows:
            for agent in wf.get("spec", {}).get("agents", []):
                for ref in agent.get("skills_refs", []):
                    name = _skill_name_from_ref(ref)
                    if name not in skill_names:
                        skill_names.append(name)

        skills = [{"name": n} for n in sorted(skill_names)]

        # Modules
        modules: list[dict] = []
        deployment_options: list[dict] = []
        if url:
            deployment_options.append({
                "protocol": {"type": "A2A", "url": url},
                "runtime_framework": runtime_framework,
            })
        modules.append({
            "id": 1,
            "name": "integration/agentspec",
            "data": {"deployment_options": deployment_options},
        })

        return {
            "name": meta.get("name", ""),
            "version": meta.get("version", "0.0.0"),
            "description": meta.get("description", ""),
            "schema_version": self.schema_version,
            "authors": authors,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "domains": domains,
            "skills": skills,
            "modules": modules,
            "locators": [],
        }
