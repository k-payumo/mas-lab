"""
Tests for kind: Tool manifest — ToolDocument, ToolSpec, ToolParameter, ToolImpl.
"""

import pytest
from mas.runtime.manifest.schema import (
    ToolDocument,
    ToolSpec,
    ToolParameter,
    ToolImpl,
    ToolEvent,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

CALCULATOR_DICT = {
    "apiVersion": "mas/v1",
    "kind": "Tool",
    "metadata": {
        "name": "calculator",
        "description": "Evaluates arithmetic expressions.",
        "version": "0.1.0",
        "tags": ["math"],
    },
    "spec": {
        "description": "Evaluate an arithmetic expression. Returns the numeric result.",
        "parameters": [
            {
                "name": "expression",
                "type": "string",
                "description": "Arithmetic expression to evaluate, e.g. '2 + 3'.",
                "required": True,
                "examples": ["2 + 3", "sqrt(16)", "100 / 4"],
            },
            {
                "name": "precision",
                "type": "integer",
                "description": "Number of decimal places.",
                "required": False,
                "default": 2,
            },
        ],
        "returns": {
            "type": "string",
            "description": "The numeric result formatted as a string.",
        },
        "idempotent": True,
        "timeout_seconds": 10,
        "impl": {
            "kind": "python",
            "module_path": "mas.runtime.tools.calculator_tool",
            "class_name": "CalculatorTool",
            "params": {},
        },
    },
}


# ---------------------------------------------------------------------------
# TestToolParameter
# ---------------------------------------------------------------------------


class TestToolParameter:
    def test_from_dict_required(self):
        p = ToolParameter.from_dict({
            "name": "expression",
            "type": "string",
            "description": "The expression.",
            "required": True,
            "examples": ["2+3"],
        })
        assert p.name == "expression"
        assert p.type == "string"
        assert p.required is True
        assert p.examples == ["2+3"]

    def test_from_dict_optional_defaults(self):
        p = ToolParameter.from_dict({"name": "limit", "type": "integer"})
        assert p.required is False
        assert p.description == ""
        assert p.enum == []
        assert p.examples == []
        assert p.default is None

    def test_from_dict_with_enum(self):
        p = ToolParameter.from_dict({
            "name": "op",
            "type": "string",
            "enum": ["add", "subtract", "multiply"],
        })
        assert p.enum == ["add", "subtract", "multiply"]

    def test_to_json_schema_property_minimal(self):
        p = ToolParameter.from_dict({"name": "x", "type": "number"})
        prop = p.to_json_schema_property()
        assert prop == {"type": "number"}

    def test_to_json_schema_property_full(self):
        p = ToolParameter.from_dict({
            "name": "expression",
            "type": "string",
            "description": "Math expr",
            "enum": ["sin", "cos"],
            "examples": ["sin(0)"],
            "default": "0",
        })
        prop = p.to_json_schema_property()
        assert prop["type"] == "string"
        assert prop["description"] == "Math expr"
        assert prop["enum"] == ["sin", "cos"]
        assert prop["examples"] == ["sin(0)"]
        assert prop["default"] == "0"


# ---------------------------------------------------------------------------
# TestToolImpl
# ---------------------------------------------------------------------------


class TestToolImpl:
    def test_from_dict_python(self):
        impl = ToolImpl.from_dict({
            "kind": "python",
            "module_path": "mas.runtime.tools.calculator_tool",
            "class_name": "CalculatorTool",
        })
        assert impl.kind == "python"
        assert impl.module_path == "mas.runtime.tools.calculator_tool"
        assert impl.class_name == "CalculatorTool"
        assert impl.params == {}

    def test_from_dict_defaults(self):
        impl = ToolImpl.from_dict({"module_path": "mas.runtime.tools.foo"})
        assert impl.kind == "python"
        assert impl.class_name is None

    def test_from_dict_with_params(self):
        impl = ToolImpl.from_dict({
            "module_path": "mas.runtime.tools.foo",
            "params": {"timeout": 30},
        })
        assert impl.params == {"timeout": 30}


# ---------------------------------------------------------------------------
# TestToolSpec
# ---------------------------------------------------------------------------


class TestToolSpec:
    def _make_spec(self) -> ToolSpec:
        return ToolSpec.from_dict(CALCULATOR_DICT["spec"])

    def test_parse_description(self):
        spec = self._make_spec()
        assert "numeric result" in spec.description

    def test_parse_parameters_count(self):
        spec = self._make_spec()
        assert len(spec.parameters) == 2

    def test_parse_idempotent(self):
        spec = self._make_spec()
        assert spec.idempotent is True

    def test_parse_timeout(self):
        spec = self._make_spec()
        assert spec.timeout_seconds == 10

    def test_parse_impl(self):
        spec = self._make_spec()
        assert spec.impl is not None
        assert spec.impl.class_name == "CalculatorTool"

    def test_to_json_schema_properties(self):
        spec = self._make_spec()
        schema = spec.to_json_schema()
        assert schema["type"] == "object"
        assert "expression" in schema["properties"]
        assert "precision" in schema["properties"]

    def test_to_json_schema_required(self):
        spec = self._make_spec()
        schema = spec.to_json_schema()
        assert "required" in schema
        assert "expression" in schema["required"]
        assert "precision" not in schema["required"]

    def test_to_json_schema_examples_preserved(self):
        spec = self._make_spec()
        schema = spec.to_json_schema()
        assert schema["properties"]["expression"]["examples"] == ["2 + 3", "sqrt(16)", "100 / 4"]

    def test_to_openai_function_spec(self):
        spec = self._make_spec()
        fn = spec.to_openai_function_spec("calculator")
        assert fn["type"] == "function"
        assert fn["function"]["name"] == "calculator"
        assert "parameters" in fn["function"]
        assert fn["function"]["parameters"]["type"] == "object"

    def test_to_mcp_spec(self):
        spec = self._make_spec()
        mcp = spec.to_mcp_spec("calculator")
        assert mcp["name"] == "calculator"
        assert "inputSchema" in mcp
        assert mcp["inputSchema"]["type"] == "object"

    def test_known_fields(self):
        kf = ToolSpec.known_fields()
        assert "parameters" in kf
        assert "returns" in kf
        assert "impl" in kf
        assert "idempotent" in kf
        assert "timeout_seconds" in kf
        assert "description" in kf
        assert "execution_mode" in kf
        assert "result_mode" in kf
        assert "events" in kf

    def test_empty_spec(self):
        spec = ToolSpec.from_dict({})
        assert spec.parameters == []
        assert spec.impl is None
        assert spec.idempotent is False
        assert spec.to_json_schema() == {"type": "object", "properties": {}}

    def test_no_required_params(self):
        spec = ToolSpec.from_dict({
            "parameters": [{"name": "x", "type": "string", "required": False}],
        })
        schema = spec.to_json_schema()
        assert "required" not in schema

    def test_parse_execution_and_result_modes(self):
        spec = ToolSpec.from_dict({
            "execution_mode": "realtime",
            "result_mode": "session",
            "tool_category": "output",
            "events": [
                {"name": "frame", "description": "Frame event.", "schema": {"type": "object"}}
            ],
        })
        assert spec.execution_mode == "realtime"
        assert spec.result_mode == "session"
        assert spec.tool_category == "output"
        assert spec.events == [ToolEvent(name="frame", description="Frame event.", schema={"type": "object"})]

    def test_to_contract_dict(self):
        spec = ToolSpec.from_dict({
            "description": "Stream output.",
            "execution_mode": "async",
            "result_mode": "stream",
            "events": [{"name": "delta"}],
        })
        contract = spec.to_contract_dict("stream_tool")
        assert contract["name"] == "stream_tool"
        assert contract["execution_mode"] == "async"
        assert contract["result_mode"] == "stream"
        assert contract["events"] == [{"name": "delta"}]


# ---------------------------------------------------------------------------
# TestToolDocument
# ---------------------------------------------------------------------------


class TestToolDocument:
    def test_parse_full(self):
        doc = ToolDocument.from_dict(CALCULATOR_DICT)
        assert doc.api_version == "mas/v1"
        assert doc.name == "calculator"
        assert "numeric result" in doc.spec.description
        assert len(doc.spec.parameters) == 2

    def test_name_shortcut(self):
        doc = ToolDocument.from_dict(CALCULATOR_DICT)
        assert doc.name == "calculator"

    def test_description_shortcut(self):
        doc = ToolDocument.from_dict(CALCULATOR_DICT)
        assert doc.description == "Evaluates arithmetic expressions."

    def test_impl_accessible(self):
        doc = ToolDocument.from_dict(CALCULATOR_DICT)
        assert doc.spec.impl.module_path == "mas.runtime.tools.calculator_tool"

    def test_openai_spec_roundtrip(self):
        doc = ToolDocument.from_dict(CALCULATOR_DICT)
        fn = doc.spec.to_openai_function_spec(doc.name)
        assert fn["function"]["name"] == "calculator"
        params = fn["function"]["parameters"]
        assert "expression" in params["properties"]
        assert "expression" in params["required"]

    def test_without_impl(self):
        """kind: Tool without impl is valid — useful for documentation-only tools."""
        data = {
            "apiVersion": "mas/v1",
            "kind": "Tool",
            "metadata": {"name": "mock-tool"},
            "spec": {
                "description": "A mock tool.",
                "parameters": [{"name": "query", "type": "string", "required": True}],
            },
        }
        doc = ToolDocument.from_dict(data)
        assert doc.spec.impl is None
        assert doc.spec.to_json_schema()["required"] == ["query"]


# ---------------------------------------------------------------------------
# TestToolDocumentPublicImport
# ---------------------------------------------------------------------------


class TestToolDocumentPublicImport:
    """Ensure all types are importable from the public schema package."""

    def test_import_tool_document(self):
        from mas.runtime.manifest.schema import ToolDocument
        assert ToolDocument is not None

    def test_import_tool_spec(self):
        from mas.runtime.manifest.schema import ToolSpec
        assert ToolSpec is not None

    def test_import_tool_parameter(self):
        from mas.runtime.manifest.schema import ToolParameter
        assert ToolParameter is not None

    def test_import_tool_impl(self):
        from mas.runtime.manifest.schema import ToolImpl
        assert ToolImpl is not None
