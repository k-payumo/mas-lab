import pytest

from mas.runtime.manifest.flavour_manifest import FlavourManifest
from mas.runtime.manifest.validator import ManifestValidationError


def test_flavour_load_rejects_infra_refs(tmp_path):
    flavour = tmp_path / "local.yaml"
    flavour.write_text(
        """
apiVersion: flavour/v1
kind: Flavour
metadata:
  name: local
spec:
  infra_refs:
    - team:base
""".strip()
        + "\n",
        encoding="utf-8",
    )

    with pytest.raises(ManifestValidationError, match="infra_refs is forbidden"):
        FlavourManifest.load(flavour)
