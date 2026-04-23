"""Schema for ``kind: PromptBundle`` manifests (``apiVersion: mas/v1``).

A PromptBundle is the ConfigMap of the MAS framework: a named collection of
prompt entries (system prompts, few-shot examples, application intents)
referenced from agent manifests via XPointer or ``@lib`` refs.

K8s analogy
-----------
  ``kind: PromptBundle``   →  ``kind: ConfigMap``
  ``metadata.name``        →  ConfigMap name
  ``spec.entries.<key>``   →  ConfigMap data key

Usage in agent manifests
------------------------
  spec:
    role:
      instructions_ref: ./prompts/sre-prompts.yaml#broker-role   # XPointer
      examples:
        - ref: @sre-prompts#broker-examples                      # @lib shorthand

Machine-readable schema:
    ``agent-runtime/src/mas/runtime/manifest/schema/prompt_bundle.schema.yaml``
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


# ---------------------------------------------------------------------------
# Entry types
# ---------------------------------------------------------------------------


@dataclass
class PromptEntry:
    """A single named entry inside a PromptBundle.

    Fields
    ------
    type:
        ``system``   — a system prompt (injected as the first system message).
        ``few-shot`` — a list of few-shot examples (``items`` required).
        ``intent``   — application-level intent text (used by ``kind: App``).
    text:
        Prompt text (required for ``system`` and ``intent`` entries).
        Supports Jinja2 templating.
    items:
        Few-shot pairs (required for ``few-shot`` entries).
        Each item has ``prompt:`` and ``response:`` fields.
    tags:
        Optional labels for filtering (e.g. ``[positive, latency]``).
    """

    type: str = "system"
    """Entry type: ``system`` | ``few-shot`` | ``intent``."""

    text: Optional[str] = None
    """Prompt text (for ``system`` and ``intent`` entries)."""

    items: List[Dict[str, Any]] = field(default_factory=list)
    """Few-shot pairs (for ``few-shot`` entries): [{prompt: ..., response: ...}]."""

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "PromptEntry":
        return cls(
            type=data.get("type", "system"),
            text=data.get("text"),
            items=data.get("items", []),
        )


# ---------------------------------------------------------------------------
# PromptBundleSpec
# ---------------------------------------------------------------------------


@dataclass
class PromptBundleSpec:
    """``spec:`` block for ``kind: PromptBundle``.

    ``entries`` is a flat dict: key → :class:`PromptEntry`.
    Agents reference entries via XPointer (``./file.yaml#key``)
    or library ref (``@lib-name#key``).
    """

    entries: Dict[str, PromptEntry] = field(default_factory=dict)

    @classmethod
    def known_fields(cls) -> frozenset:
        return frozenset(f.name for f in dataclasses.fields(cls))

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "PromptBundleSpec":
        raw_entries = data.get("entries", {}) or {}
        return cls(
            entries={
                key: PromptEntry.from_dict(val) if isinstance(val, dict) else PromptEntry(text=str(val))
                for key, val in raw_entries.items()
            }
        )


# ---------------------------------------------------------------------------
# Top-level document
# ---------------------------------------------------------------------------


@dataclass
class PromptBundleDocument:
    """Parsed ``kind: PromptBundle`` YAML document.

    Example::

        apiVersion: mas/v1
        kind: PromptBundle

        metadata:
          name: sre-prompts
          description: "Shared prompts for the SRE triage MAS"

        spec:
          entries:
            broker-role:
              type: system
              text: |
                You are an expert SRE orchestrator ...
            broker-examples:
              type: few-shot
              items:
                - prompt: "P95 latency on payment-service spiked to 3.5 s"
                  response: "Root cause: connection pool exhaustion on payments-db."
                  tags: [positive, latency]
            app-intent:
              type: intent
              text: >
                This application diagnoses production incidents and returns
                root-cause analyses with verified remediation steps.
    """

    api_version: str
    metadata: Dict[str, Any]
    spec: PromptBundleSpec

    @property
    def name(self) -> str:
        return self.metadata.get("name", "")

    def get_entry(self, key: str) -> Optional[PromptEntry]:
        """Return the entry for *key*, or ``None`` if not present."""
        return self.spec.entries.get(key)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "PromptBundleDocument":
        return cls(
            api_version=data.get("apiVersion", "mas/v1"),
            metadata=data.get("metadata", {}),
            spec=PromptBundleSpec.from_dict(data.get("spec", {})),
        )
