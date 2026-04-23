"""Schema for ``kind: ToolBundle`` manifests (``apiVersion: mas/v1``).

A ToolBundle is the ConfigMap of tools in the MAS framework: a named,
fully declarative collection of tool definitions that agents resolve via
``tools_ref``, and that the MCP server loads to spawn a functional endpoint.

K8s analogy
-----------
  ``kind: ToolBundle``   →  ``kind: ConfigMap``
  ``metadata.name``      →  ConfigMap name
  ``spec.tools.<id>``    →  individual tool definition (entry)

MCP analogy
-----------
Each ``spec.tools.<id>`` entry directly maps to an MCP tool:
  - ``description``   → ``tool.description``
  - ``input_schema``  → ``tool.inputSchema``
  - ``module_path``   → Python implementation loaded at serve time
  - ``class_name``    → class implementing ``ToolContract``

Serving tools via MCP
---------------------
  # K8s / Docker (stateless, horizontally scalable)
  agent-runtime mcp-serve --bundle sre-tools.yaml --port 9090

  # CLI (local development)
  mas-lab mcp serve sre-tools.yaml --port 9090

  # Browse / call
  mas-lab mcp tools --endpoint http://localhost:9090
  mas-lab mcp call check-service-health --params '{"service_name": "payments"}' \\
      --endpoint http://localhost:9090

Machine-readable schema:
    ``agent-runtime/src/mas/runtime/manifest/schema/tool_bundle.schema.yaml``

Human-readable reference:
    ``docs/manifests/mas-manifest-reference.md`` § kind: ToolBundle
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


# ---------------------------------------------------------------------------
# Tool entry
# ---------------------------------------------------------------------------


@dataclass
class ToolEntry:
    """Declarative definition of a single tool in a ``kind: ToolBundle``.

    Fields
    ------
    description:
        What the tool does and when to call it.  Published verbatim as the
        ``tool.description`` field in the MCP protocol and in the LLM tool-use
        spec.  Write it from the caller's perspective:
        "Call this tool when you need X. It returns Y."

    module_path:
        Fully-qualified Python module path (importlib-style).
        E.g. ``mas.runtime.tools.calculator_tool``.
        The module is imported lazily at serve time.

    class_name:
        Name of the class inside ``module_path`` that implements
        ``ToolContract``.  E.g. ``CalculatorTool``.

    input_schema:
        Flat dict of parameter definitions.  Each key is a parameter name,
        each value is a parameter spec dict::

            service_name:
              type: string          # JSON Schema type
              description: "…"
              required: true        # convenience alias (moves to JSON Schema required[])
              default: null         # optional default value
              enum: […]             # optional allowed values

        When the implementing class defines ``class Input(BaseModel)``,
        the manifest ``input_schema`` takes priority over the class schema
        for documentation and MCP exposure.  The class ``Input`` model
        still enforces types at execution time (stricter).

    output_schema:
        Flat dict of output field definitions.  Documentation-only.
        Not enforced at runtime (use the class's return type hints instead).

    tags:
        Optional labels (e.g. ``[health, monitoring, external-api]``).

    idempotent:
        Declare whether calling this tool twice with the same arguments
        produces the same result.  Used by the governance layer for safe
        retries.  Default: ``False`` (conservative).

    timeout_seconds:
        Max allowed wall-clock execution time.  The runtime enforcer
        (``pre_tool_call`` hook) uses this to set tool-level deadlines.
        Default: ``30``.
    """

    description: str = ""
    """What the tool does — published in MCP tool spec and LLM system messages."""

    module_path: Optional[str] = None
    """Python import path: ``mas.runtime.tools.calculator_tool``."""

    class_name: Optional[str] = None
    """Class implementing ``ToolContract``: ``CalculatorTool``."""

    input_schema: Dict[str, Any] = field(default_factory=dict)
    """Flat param dict: {name: {type, description, required, default, enum}}."""

    output_schema: Dict[str, Any] = field(default_factory=dict)
    """Flat output-field dict (documentation only)."""

    tags: List[str] = field(default_factory=list)
    idempotent: bool = False
    timeout_seconds: int = 30

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ToolEntry":
        return cls(
            description=data.get("description", ""),
            module_path=data.get("module_path"),
            class_name=data.get("class_name"),
            input_schema=data.get("input_schema") or {},
            output_schema=data.get("output_schema") or {},
            tags=data.get("tags", []),
            idempotent=bool(data.get("idempotent", False)),
            timeout_seconds=int(data.get("timeout_seconds", 30)),
        )

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def to_mcp_spec(self, tool_id: str) -> Dict[str, Any]:
        """Build the MCP ``tool`` spec dict (``name``, ``description``, ``inputSchema``).

        This is what the MCP server returns in ``/tools/list``.
        """
        return {
            "name": tool_id,
            "description": self.description,
            "inputSchema": self.to_json_schema(),
        }

    def to_json_schema(self) -> Dict[str, Any]:
        """Convert flat ``input_schema`` to proper JSON Schema Draft-07."""
        if not self.input_schema:
            return {"type": "object", "properties": {}}
        properties: Dict[str, Any] = {}
        required: List[str] = []
        for name, spec in self.input_schema.items():
            if isinstance(spec, str):
                # shorthand: just a type string
                prop: Dict[str, Any] = {"type": spec}
            else:
                prop = {k: v for k, v in spec.items() if k not in ("required", "default")}
                if "default" in spec:
                    prop["default"] = spec["default"]
            properties[name] = prop
            if isinstance(spec, dict) and spec.get("required", False):
                required.append(name)
        schema: Dict[str, Any] = {"type": "object", "properties": properties}
        if required:
            schema["required"] = required
        return schema


# ---------------------------------------------------------------------------
# ToolBundleSpec
# ---------------------------------------------------------------------------


@dataclass
class ToolBundleSpec:
    """``spec:`` block for ``kind: ToolBundle``."""

    tools: Dict[str, ToolEntry] = field(default_factory=dict)
    """Dict of tool-id → :class:`ToolEntry`.

    The tool-id is the canonical name used in MCP calls and in agent manifests
    via ``tools_ref``.  It must match ``[a-z0-9][a-z0-9_-]*``."""

    @classmethod
    def known_fields(cls) -> frozenset:
        return frozenset(f.name for f in dataclasses.fields(cls))

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ToolBundleSpec":
        raw = data.get("tools", {}) or {}
        return cls(
            tools={
                tool_id: ToolEntry.from_dict(entry)
                for tool_id, entry in raw.items()
                if isinstance(entry, dict)
            }
        )


# ---------------------------------------------------------------------------
# Top-level document
# ---------------------------------------------------------------------------


@dataclass
class ToolBundleDocument:
    """Parsed ``kind: ToolBundle`` YAML document.

    Example::

        apiVersion: mas/v1
        kind: ToolBundle

        metadata:
          name: sre-tools
          description: "Tools for the SRE triage MAS"

        spec:
          tools:
            check-service-health:
              description: >
                Check the health of a running service. Call me when you need
                to verify a service is up and measure its response latency.
                Returns: {healthy: bool, latency_ms: float, status_code: int}
              module_path: mas.runtime.tools.check_health_tool
              class_name: CheckHealthTool
              input_schema:
                service_name:
                  type: string
                  description: "Service name or URL to check"
                  required: true
                timeout_seconds:
                  type: integer
                  description: "Max wait time in seconds"
                  default: 5
              output_schema:
                healthy:
                  type: boolean
                latency_ms:
                  type: number
              tags: [health, monitoring]
              idempotent: true
              timeout_seconds: 10
    """

    api_version: str
    metadata: Dict[str, Any]
    spec: ToolBundleSpec

    @property
    def name(self) -> str:
        return self.metadata.get("name", "")

    def get_tool(self, tool_id: str) -> Optional[ToolEntry]:
        return self.spec.tools.get(tool_id)

    def mcp_tool_list(self) -> List[Dict[str, Any]]:
        """Return the list of MCP tool specs for ``/tools/list``."""
        return [entry.to_mcp_spec(tid) for tid, entry in self.spec.tools.items()]

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ToolBundleDocument":
        return cls(
            api_version=data.get("apiVersion", "mas/v1"),
            metadata=data.get("metadata", {}),
            spec=ToolBundleSpec.from_dict(data.get("spec", {})),
        )
