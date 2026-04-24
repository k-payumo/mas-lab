"""final_answer tool — signal that the agent has a complete report ready.

This tool is the terminal tool for specialist agents: when called, the
agent's response is considered complete and is returned to the orchestrator.
It always succeeds — it is infrastructure-independent.
"""

from __future__ import annotations

from typing import Any, Dict

from mas.runtime.contracts import ToolContract


class FinalAnswerTool(ToolContract):
    """Provide the final structured report (impact assessment, test plan, query result)."""

    def get_name(self) -> str:
        return "final_answer"

    def get_description(self) -> str:
        return (
            "Provide the final report in markdown format. "
            "Use this tool when the analysis is complete and you have a full report ready. "
            "The report will be returned directly to the requesting agent or user."
        )

    def get_parameters_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "report": {
                    "type": "string",
                    "description": (
                        "The complete report in markdown format. "
                        "For impact assessments: include Affected Devices, Potential Downtime, "
                        "Network Performance, Network Security sections. "
                        "For test plans: include Test Objectives, Test Cases table, Exclusions. "
                        "For NDM queries: include the query results in a structured format."
                    ),
                }
            },
            "required": ["report"],
        }

    def execute(self, **kwargs) -> Dict[str, Any]:
        report = kwargs.get("report", "")
        return {"status": "ok", "report": report}
