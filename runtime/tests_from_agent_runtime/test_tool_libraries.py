"""Tests for the 6 new tool libraries (F16)."""

import json
import os
import tempfile
from pathlib import Path

import pytest

from mas.runtime.tools import (
    DateTimeTool,
    FileOpsTool,
    HttpTool,
    JsonTool,
    ShellTool,
    TextTool,
)


# ══════════════════════════════════════════════════════════════════════════
# DateTimeTool
# ══════════════════════════════════════════════════════════════════════════


class TestDateTimeTool:
    def setup_method(self):
        self.tool = DateTimeTool()

    def test_name(self):
        assert self.tool.get_name() == "datetime"

    def test_default_iso(self):
        result = self.tool.execute()
        assert "datetime" in result
        assert result["format"] == "iso"
        # ISO 8601 basic check
        assert "T" in result["datetime"]

    def test_unix_format(self):
        result = self.tool.execute(format="unix")
        assert "timestamp" in result
        assert isinstance(result["timestamp"], float)
        assert result["format"] == "unix"

    def test_strftime_format(self):
        result = self.tool.execute(format="%Y-%m-%d")
        assert "datetime" in result
        # Should be a date string like 2026-04-11
        parts = result["datetime"].split("-")
        assert len(parts) == 3

    def test_timezone_offset(self):
        result = self.tool.execute(timezone="+05:30")
        assert "datetime" in result
        assert "+05:30" in result["datetime"]


# ══════════════════════════════════════════════════════════════════════════
# JsonTool
# ══════════════════════════════════════════════════════════════════════════


class TestJsonTool:
    def setup_method(self):
        self.tool = JsonTool()

    def test_name(self):
        assert self.tool.get_name() == "json"

    def test_parse(self):
        result = self.tool.execute(operation="parse", data='{"a": 1}')
        assert result["status"] == "ok"
        assert result["result"] == {"a": 1}

    def test_format(self):
        result = self.tool.execute(operation="format", data='{"a":1}')
        assert result["status"] == "ok"
        assert "\n" in result["result"]  # pretty-printed

    def test_get_nested(self):
        result = self.tool.execute(
            operation="get",
            data='{"a": {"b": {"c": 42}}}',
            path="a.b.c",
        )
        assert result["status"] == "ok"
        assert result["result"] == 42

    def test_get_array_index(self):
        result = self.tool.execute(
            operation="get", data='[10, 20, 30]', path="1"
        )
        assert result["status"] == "ok"
        assert result["result"] == 20

    def test_get_missing_key(self):
        result = self.tool.execute(
            operation="get", data='{"a": 1}', path="b"
        )
        assert result["status"] == "error"

    def test_merge(self):
        result = self.tool.execute(
            operation="merge",
            data='{"a": 1}',
            merge_with='{"b": 2}',
        )
        assert result["status"] == "ok"
        assert result["result"] == {"a": 1, "b": 2}

    def test_invalid_json(self):
        result = self.tool.execute(operation="parse", data="not json")
        assert result["status"] == "error"
        assert "Invalid JSON" in result["error"]


# ══════════════════════════════════════════════════════════════════════════
# TextTool
# ══════════════════════════════════════════════════════════════════════════


class TestTextTool:
    def setup_method(self):
        self.tool = TextTool()

    def test_name(self):
        assert self.tool.get_name() == "text"

    def test_count(self):
        result = self.tool.execute(operation="count", text="hello world")
        assert result["characters"] == 11
        assert result["words"] == 2
        assert result["lines"] == 1

    def test_count_multiline(self):
        result = self.tool.execute(operation="count", text="a\nb\nc")
        assert result["lines"] == 3

    def test_search(self):
        result = self.tool.execute(
            operation="search", text="foo bar baz foo", pattern="foo"
        )
        assert result["status"] == "ok"
        assert result["count"] == 2

    def test_replace(self):
        result = self.tool.execute(
            operation="replace",
            text="hello world",
            pattern="world",
            replacement="earth",
        )
        assert result["result"] == "hello earth"

    def test_extract(self):
        result = self.tool.execute(
            operation="extract",
            text="Phone: 123-456, Fax: 789-012",
            pattern=r"\d{3}-\d{3}",
        )
        assert result["status"] == "ok"
        assert result["matches"] == ["123-456", "789-012"]

    def test_split(self):
        result = self.tool.execute(
            operation="split", text="a,b,c", delimiter=","
        )
        assert result["parts"] == ["a", "b", "c"]
        assert result["count"] == 3

    def test_truncate(self):
        result = self.tool.execute(
            operation="truncate", text="a" * 200, max_length=50
        )
        assert result["truncated"] is True
        assert len(result["result"]) == 51  # 50 chars + ellipsis

    def test_truncate_no_op(self):
        result = self.tool.execute(
            operation="truncate", text="short", max_length=100
        )
        assert result["truncated"] is False

    def test_invalid_regex(self):
        result = self.tool.execute(
            operation="search", text="test", pattern="[invalid"
        )
        assert result["status"] == "error"


# ══════════════════════════════════════════════════════════════════════════
# FileOpsTool
# ══════════════════════════════════════════════════════════════════════════


class TestFileOpsTool:
    def setup_method(self):
        self.tool = FileOpsTool()
        self.tmpdir = tempfile.mkdtemp()
        # Set workspace via config
        self.tool.config = {"workspace": self.tmpdir}

    def test_name(self):
        assert self.tool.get_name() == "file_ops"

    def test_write_and_read(self):
        result = self.tool.execute(
            operation="write", path="test.txt", content="hello"
        )
        assert result["status"] == "ok"

        result = self.tool.execute(operation="read", path="test.txt")
        assert result["status"] == "ok"
        assert result["content"] == "hello"

    def test_list_directory(self):
        Path(self.tmpdir, "a.txt").write_text("a")
        Path(self.tmpdir, "b.txt").write_text("b")
        result = self.tool.execute(operation="list", path=".")
        assert result["status"] == "ok"
        names = [e["name"] for e in result["entries"]]
        assert "a.txt" in names
        assert "b.txt" in names

    def test_stat(self):
        Path(self.tmpdir, "test.txt").write_text("hello")
        result = self.tool.execute(operation="stat", path="test.txt")
        assert result["status"] == "ok"
        assert result["size"] == 5
        assert result["is_file"] is True

    def test_exists(self):
        result = self.tool.execute(operation="exists", path="nope.txt")
        assert result["exists"] is False

    def test_read_missing_file(self):
        result = self.tool.execute(operation="read", path="missing.txt")
        assert result["status"] == "error"

    def test_path_traversal_blocked(self):
        result = self.tool.execute(
            operation="read", path="../../etc/passwd"
        )
        assert result["status"] == "error"
        assert "traversal" in result["error"].lower()

    def test_write_creates_directory(self):
        result = self.tool.execute(
            operation="write", path="sub/dir/file.txt", content="nested"
        )
        assert result["status"] == "ok"
        assert (Path(self.tmpdir) / "sub" / "dir" / "file.txt").read_text() == "nested"


# ══════════════════════════════════════════════════════════════════════════
# ShellTool
# ══════════════════════════════════════════════════════════════════════════


class TestShellTool:
    def setup_method(self):
        self.tool = ShellTool()

    def test_name(self):
        assert self.tool.get_name() == "shell"

    def test_echo(self):
        result = self.tool.execute(command="echo hello")
        assert result["status"] == "ok"
        assert result["exit_code"] == 0
        assert "hello" in result["stdout"]

    def test_exit_code(self):
        result = self.tool.execute(command="false")
        assert result["status"] == "ok"
        assert result["exit_code"] != 0

    def test_blocked_rm(self):
        result = self.tool.execute(command="rm -rf /")
        assert result["status"] == "error"
        assert "Blocked" in result["error"]

    def test_blocked_sudo(self):
        result = self.tool.execute(command="sudo ls")
        assert result["status"] == "error"
        assert "Blocked" in result["error"]

    def test_empty_command(self):
        result = self.tool.execute(command="")
        assert result["status"] == "error"

    def test_timeout(self):
        result = self.tool.execute(command="sleep 10", timeout=1)
        assert result["status"] == "error"
        assert "timed out" in result["error"]

    def test_path_traversal_blocked(self):
        self.tool.config = {"workspace": "/tmp/test-workspace"}
        result = self.tool.execute(
            command="ls", working_directory="../../../etc"
        )
        assert result["status"] == "error"


# ══════════════════════════════════════════════════════════════════════════
# HttpTool
# ══════════════════════════════════════════════════════════════════════════


class TestHttpTool:
    def setup_method(self):
        self.tool = HttpTool()

    def test_name(self):
        assert self.tool.get_name() == "http"

    def test_missing_url(self):
        result = self.tool.execute()
        assert result["status"] == "error"

    def test_ssrf_localhost_blocked(self):
        result = self.tool.execute(url="http://localhost:8080/secret")
        assert result["status"] == "error"
        assert "private" in result["error"].lower() or "not allowed" in result["error"].lower()

    def test_ssrf_127_blocked(self):
        result = self.tool.execute(url="http://127.0.0.1/secret")
        assert result["status"] == "error"

    def test_ssrf_metadata_blocked(self):
        result = self.tool.execute(url="http://169.254.169.254/latest/meta-data")
        assert result["status"] == "error"

    def test_ssrf_private_ip_blocked(self):
        result = self.tool.execute(url="http://10.0.0.1/internal")
        assert result["status"] == "error"

    def test_invalid_url(self):
        result = self.tool.execute(url="not-a-url")
        assert result["status"] == "error"

    def test_schema(self):
        schema = self.tool.get_parameters_schema()
        assert schema["type"] == "object"
        assert "url" in schema["properties"]
        assert "url" in schema["required"]
