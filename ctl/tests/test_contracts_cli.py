import json
from pathlib import Path
import pytest

from click.testing import CliRunner
import yaml

from mas.ctl.cli import app
from mas.ctl.cli.commands.contracts import _build_effective_view


REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.skip(reason="Test data from cognitive-mas not available in this repository")
def test_contracts_effective_exposes_workflow_and_infra(monkeypatch) -> None:
    runner = CliRunner()
    monkeypatch.chdir(REPO_ROOT)

    manifest = REPO_ROOT / "cognitive-mas" / "examples" / "sre-triage" / "mas.yaml"
    result = runner.invoke(app, ["contracts", "effective", str(manifest)])

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)

    assert payload["manifest"]["mas_id"] == "sre-triage"
    assert payload["workflow"]["entry"] == "sre"
    assert payload["workflow"]["type"] == "dynamic"

    sre_node = next(node for node in payload["workflow"]["nodes"] if node["id"] == "sre")
    assert "telemetry" in sre_node["delegates_to"]
    assert "verifier" in sre_node["delegates_to"]

    assert payload["flavour"]["name"] == "local"
    assert payload["flavour"]["agent_comm"]["protocol"] == "a2a-slim"
    assert payload["infra"]["resolved"]["proxy"]["api_base"]


def test_contracts_effective_cli_output_is_clean_for_legacy_manifest(monkeypatch) -> None:
    runner = CliRunner()
    monkeypatch.chdir(REPO_ROOT)

    manifest = (
        REPO_ROOT
        / "ctl"
        / "examples"
        / "user-emulation-mas-statemachine"
        / "mas.yaml"
    )
    result = runner.invoke(app, ["contracts", "effective", str(manifest)])

    assert result.exit_code == 0, result.output
    assert result.output.lstrip().startswith("{"), result.output
    assert "OpenTelemetry SDK not available" not in result.output

    # Verify output is valid JSON
    payload = json.loads(result.output)
    assert payload["manifest"]["mas_id"] == "noa-statemachine"
    assert payload["manifest"]["path"]


def test_contracts_effective_yaml_output_is_clean_for_legacy_manifest(monkeypatch) -> None:
    runner = CliRunner()
    monkeypatch.chdir(REPO_ROOT)

    manifest = (
        REPO_ROOT
        / "ctl"
        / "examples"
        / "user-emulation-mas-statemachine"
        / "mas.yaml"
    )
    result = runner.invoke(app, ["contracts", "effective", str(manifest), "--format", "yaml"])

    assert result.exit_code == 0, result.output
    assert result.output.lstrip().startswith("manifest:"), result.output
    assert "OpenTelemetry SDK not available" not in result.output

    # Verify output is valid YAML
    payload = yaml.safe_load(result.output)
    assert payload["manifest"]["mas_id"] == "noa-statemachine"
    assert payload["manifest"]["path"]


def test_all_repo_mas_manifests_still_load_into_effective_view(monkeypatch) -> None:
    monkeypatch.chdir(REPO_ROOT)

    manifests = [
        path
        for path in sorted(REPO_ROOT.glob("**/mas.yaml"))
        if "docs" not in path.parts
    ]
    assert manifests

    failed: list[str] = []
    for manifest in manifests:
        try:
            payload = _build_effective_view(manifest.resolve(), None)
            assert payload["manifest"]["path"]
        except Exception as exc:  # pragma: no cover - failure path is reported below
            failed.append(f"{manifest}: {exc}")

    assert not failed, "\n".join(failed)