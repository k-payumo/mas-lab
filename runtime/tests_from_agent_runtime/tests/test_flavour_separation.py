"""Tests for FlavourSeparationValidator — infra_refs must NOT appear in flavours."""

import pytest

from mas.runtime.manifest.validator import (
    FlavourSeparationValidator,
    ManifestValidationError,
)


def _flavour(spec: dict | None = None) -> dict:
    """Minimal valid flavour manifest with given spec."""
    return {
        "apiVersion": "flavour/v1",
        "kind": "Flavour",
        "metadata": {"name": "test"},
        "spec": spec or {},
    }


class TestFlavourInfraRefsRejected:
    """spec.infra_refs and spec.infra_ref are forbidden in a Flavour."""

    def test_infra_refs_list_rejected(self):
        data = _flavour({"infra_refs": ["claris:llm-proxy"]})
        with pytest.raises(ManifestValidationError, match="infra_refs is forbidden"):
            FlavourSeparationValidator.validate(data, "test.yaml")

    def test_infra_ref_string_rejected(self):
        data = _flavour({"infra_ref": "claris:llm-proxy"})
        with pytest.raises(ManifestValidationError, match="infra_ref is forbidden"):
            FlavourSeparationValidator.validate(data, "test.yaml")

    def test_empty_infra_refs_passes(self):
        data = _flavour({"infra_refs": []})
        FlavourSeparationValidator.validate(data, "test.yaml")  # no error

    def test_no_infra_refs_passes(self):
        data = _flavour({"llm": {"provider": "openai"}})
        FlavourSeparationValidator.validate(data, "test.yaml")  # no error

    def test_raw_api_key_still_rejected(self):
        data = _flavour({"llm": {"api_key": "sk-secret123"}})
        with pytest.raises(ManifestValidationError, match="raw secret"):
            FlavourSeparationValidator.validate(data, "test.yaml")

    def test_both_violations_reported(self):
        data = _flavour({
            "infra_refs": ["claris:base"],
            "llm": {"api_key": "sk-secret123"},
        })
        with pytest.raises(ManifestValidationError) as exc_info:
            FlavourSeparationValidator.validate(data, "test.yaml")
        msg = str(exc_info.value)
        assert "infra_refs" in msg
        assert "raw secret" in msg

    def test_non_strict_warns_instead(self, caplog):
        data = _flavour({"infra_refs": ["claris:base"]})
        FlavourSeparationValidator.validate(data, "test.yaml", strict=False)
        assert "infra_refs" in caplog.text
