"""Fact verification tool.

Simulates fact-checking with a simple knowledge base for demonstration.
"""

import logging
from typing import Any, Dict

from mas.runtime.contracts import ToolContract

logger = logging.getLogger(__name__)


class VerifyFactTool(ToolContract):
    """Simulates fact verification (returns confidence score)."""

    def __init__(self):
        self.known_facts = {
            "paris is the capital of france": 1.0,
            "the earth is flat": 0.0,
            "water boils at 100 celsius": 0.95,
            "humans need oxygen": 1.0,
            "photosynthesis produces oxygen": 0.98,
            "chocolate contains sugar": 0.95,
            "tokyo has over 10 million people": 0.92,
        }

    def get_name(self) -> str:
        return "verify_fact"

    def get_description(self) -> str:
        return "Verifies a factual statement and returns confidence score (0.0 = false, 1.0 = true)"

    def get_parameters_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "statement": {
                    "type": "string",
                    "description": "The factual statement to verify",
                }
            },
            "required": ["statement"],
        }

    def execute(self, **kwargs) -> Dict[str, Any]:
        statement = kwargs.get("statement", "").lower().strip()

        if statement in self.known_facts:
            confidence = self.known_facts[statement]
            return {
                "statement": statement,
                "verified": confidence > 0.5,
                "confidence": confidence,
                "source": "knowledge_base",
            }

        for known_fact, confidence in self.known_facts.items():
            if known_fact in statement or statement in known_fact:
                return {
                    "statement": statement,
                    "verified": confidence > 0.5,
                    "confidence": confidence * 0.8,
                    "source": "partial_match",
                    "matched_fact": known_fact,
                }

        return {
            "statement": statement,
            "verified": None,
            "confidence": 0.5,
            "source": "unknown",
            "note": "Statement not in knowledge base",
        }
