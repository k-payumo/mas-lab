"""
Regression tests for the tutorial HTML renderer.

Guards against:
- </script> injection via embedded step HTML (script block termination bug)
- Literal newlines inside JS string/regex literals (Python escape interpretation bug)
- Broken STEPS_DATA JSON (parse failure → SyntaxError in browser)
- send() ReferenceError (wsSend naming regression)
- Default exec mode must be 'offline' for static export

Run:
  cd lab/components/tutorial
  python -m pytest tests/test_renderer_html.py -v
"""
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

# ── Fixture: locate the scenario file ────────────────────────────────────────

SCENARIOS_DIR = Path(__file__).parent.parent / "scenarios"
SCENARIO_FILE = SCENARIOS_DIR / "normalization-verification.yaml"

# ── Fixture: generate HTML once per session ───────────────────────────────────

@pytest.fixture(scope="session")
def exported_html(tmp_path_factory) -> str:
    """Generate the tutorial HTML; skip if the scenario or deps are missing."""
    if not SCENARIO_FILE.exists():
        pytest.skip(f"Scenario file not found: {SCENARIO_FILE}")

    sys.path.insert(0, str(Path(__file__).parent.parent / "src"))
    try:
        from mas.lab.tutorial.cli import tutorial_cli  # noqa: PLC0415
    except ImportError as e:
        pytest.skip(f"Tutorial deps not installed: {e}")

    from click.testing import CliRunner

    out = tmp_path_factory.mktemp("html") / "tutorial.html"
    runner = CliRunner()
    result = runner.invoke(
        tutorial_cli,
        ["export", str(SCENARIO_FILE), "--out", str(out), "--mode", "interactive"],
    )
    if result.exit_code != 0:
        pytest.fail(f"Export failed: {result.output}\n{result.exception}")

    return out.read_text(encoding="utf-8")


# ── Helper: extract STEPS_DATA JSON block ─────────────────────────────────────

def _extract_steps_data(html: str) -> str:
    start = html.find("const STEPS_DATA = ")
    end = html.find("\nlet currentIndex", start)
    assert start != -1 and end != -1, "STEPS_DATA assignment not found"
    return html[start + 19 : end].rstrip(";\n")


# ── Helper: extract main JS block ─────────────────────────────────────────────

def _extract_main_js(html: str) -> str:
    body_pos = html.find("</head>")
    m = re.search(
        r"<script>\n(// All steps pre-rendered.*?)\n</script>",
        html[body_pos:],
        re.DOTALL,
    )
    assert m is not None, "Main <script> block not found after </head>"
    return m.group(1)


# ══════════════════════════════════════════════════════════════════════════════
# Unit-level: template source checks (no scenario needed)
# ══════════════════════════════════════════════════════════════════════════════

class TestTemplateSource:
    """Check the Python source template directly for common escaping bugs."""

    RENDERER = (
        Path(__file__).parent.parent
        / "src/mas/lab/tutorial/web_renderer.py"
    )

    @pytest.fixture(autouse=True)
    def _src(self):
        self.src_bytes = self.RENDERER.read_bytes()

    def test_no_single_backslash_n_in_js_string_literals(self):
        """JS '\\n' in template must be '\\\\n' (double backslash) so Python stores
        backslash+n, not a real newline character."""
        # Look for the exact pattern: single-quote backslash-n single-quote
        # i.e. bytes 27 5c 6e 27 — Python will read this as a newline char in the string
        bad = re.findall(rb"'\\n'", self.src_bytes)
        assert not bad, (
            f"Found {len(bad)} occurrence(s) of '\\n' (single backslash) in JS template. "
            "Use '\\\\n' (double backslash) so Python stores backslash+n, not newline."
        )

    def test_no_send_function_reference(self):
        """Template must not reference bare `send(` — use wsSend() instead."""
        # Look for send( not preceded by . (method call), w (wsSend), or word chars
        bad_lines = []
        for i, line in enumerate(self.src_bytes.split(b"\n"), 1):
            # Exclude: ws.send(, wsSend(, onmessage, send_
            if re.search(rb"(?<!\.)(?<!w)(?<!send_)(?<!\w)send\s*\(", line):
                bad_lines.append((i, line.decode(errors="replace")))
        assert not bad_lines, (
            f"Found bare send() call at lines {[l for l, _ in bad_lines]}. "
            "Use wsSend() instead."
        )

    def test_default_exec_mode_is_offline(self):
        """Static-export HTML must default to execMode = 'offline'."""
        assert b"execMode = 'offline'" in self.src_bytes, (
            "Template must set execMode = 'offline' as default (not 'online')"
        )

    def test_offline_button_is_initially_active(self):
        """The Offline button must be marked active-offline in initial HTML."""
        assert b'class="active-offline" data-mode="offline"' in self.src_bytes, (
            "Offline button must have class='active-offline' in the initial navbar HTML"
        )


# ══════════════════════════════════════════════════════════════════════════════
# Functional: generated HTML checks (require scenario + export)
# ══════════════════════════════════════════════════════════════════════════════

class TestExportedHTML:

    def test_export_produces_html_file(self, exported_html):
        assert len(exported_html) > 10_000, "Exported HTML seems too small"
        assert "<!DOCTYPE html>" in exported_html

    def test_steps_data_is_valid_json(self, exported_html):
        raw = _extract_steps_data(exported_html)
        data = json.loads(raw)  # raises JSONDecodeError on failure
        assert len(data) > 0, "STEPS_DATA must contain at least one step"

    def test_steps_data_has_no_unescaped_script_close(self, exported_html):
        """</script> inside STEPS_DATA terminates the <script> block early."""
        raw = _extract_steps_data(exported_html)
        assert "</script>" not in raw, (
            "</script> found in STEPS_DATA JSON — must be escaped as <\\/script>"
        )

    def test_main_js_has_no_real_newlines_in_string_literals(self, exported_html):
        """Literal newlines inside JS string literals are a SyntaxError.
        Only checks the main script block, not CSS or STEPS_DATA."""
        js = _extract_main_js(exported_html)
        # Match: single-quote, optional non-quote chars, real newline, optional non-quote chars, single-quote
        # Only flag when both sides of the newline are short (not multi-line code)
        # This avoids false positives from matching end-of-statement quote followed by newline
        bad = re.findall(r"(?<![;)}])\s*'[^';)}\n]{0,40}\n[^';)}\n]{0,40}'", js)
        # Further filter: must contain actual identifier/keyword chars on BOTH sides
        real_bad = [s for s in bad if re.search(r"[a-zA-Z_$]", s.split("\n")[0]) and
                    re.search(r"[a-zA-Z_$]", s.split("\n")[1])]
        assert not real_bad, (
            f"Found {len(real_bad)} JS single-quoted string(s) containing literal newlines: "
            f"{[s[:50] for s in real_bad[:2]]}"
        )

    def test_main_js_has_no_real_newlines_in_regex_literals(self, exported_html):
        """Literal newlines inside JS regex literals /.../ are a SyntaxError."""
        js = _extract_main_js(exported_html)
        # Simple check: regex chars followed by newline (not in STEPS_DATA)
        bad = re.findall(r"/[a-z\\]{1,5}\n[a-z\\]{1,5}/[gim]*", js)
        assert not bad, (
            f"Found {len(bad)} JS regex literal(s) containing literal newlines: {bad[:3]}"
        )

    @pytest.mark.skipif(
        subprocess.run(["which", "node"], capture_output=True).returncode != 0,
        reason="Node.js not available for syntax check",
    )
    def test_main_js_syntax_is_valid(self, exported_html, tmp_path):
        """Node.js --check must pass on the main <script> block."""
        js = _extract_main_js(exported_html)
        js_file = tmp_path / "main.js"
        js_file.write_text(js, encoding="utf-8")
        result = subprocess.run(
            ["node", "--check", str(js_file)],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, (
            f"Node.js syntax error in main script:\n{result.stderr}"
        )

    def test_default_exec_mode_is_offline(self, exported_html):
        assert "execMode = 'offline'" in exported_html

    def test_offline_button_is_active(self, exported_html):
        assert 'class="active-offline" data-mode="offline"' in exported_html

    def test_wssend_not_bare_send(self, exported_html):
        """No bare send() call in the main JS block — must use wsSend()."""
        js = _extract_main_js(exported_html)
        # Exclude ws.send() (WebSocket API) and wsSend() (our wrapper)
        bad = re.findall(r"(?<!\.)(?<!ws)(?<![Ww][Ss])(?<!\w)send\s*\(", js)
        assert not bad, f"Found bare send() calls in main JS: {bad}"

    def test_steps_data_all_have_required_keys(self, exported_html):
        raw = _extract_steps_data(exported_html)
        data = json.loads(raw)
        required = {"index", "title", "section_title", "section_id", "html", "step_type"}
        for step in data:
            missing = required - step.keys()
            assert not missing, f"Step {step.get('index')} missing keys: {missing}"

    def test_command_steps_have_cmd_output(self, exported_html):
        raw = _extract_steps_data(exported_html)
        data = json.loads(raw)
        cmd_steps = [s for s in data if s["step_type"] == "command"]
        assert cmd_steps, "Expected at least one command step"
        for step in cmd_steps:
            assert "cmd_output" in step, f"Command step {step['index']} missing cmd_output"
