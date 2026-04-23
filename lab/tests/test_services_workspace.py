import os
import pytest

# Check if the services module is available
try:
    
    from mas.lab.services import registry as service_registry
    HAS_SERVICES = True
except ImportError:
    HAS_SERVICES = False

# Skip all tests if services module is not available
pytestmark = pytest.mark.skipif(not HAS_SERVICES, reason='mas.lab.services module not available')



def test_manual_workspace_service_profile_uses_health_check_and_env(tmp_path, monkeypatch) -> None:
    services_dir = tmp_path / "config" / "services"
    services_dir.mkdir(parents=True)
    (services_dir / "ollama.yaml").write_text(
        """
apiVersion: services/v1
kind: ServiceEndpoint
metadata:
  name: ollama
spec:
  local:
    mode: manual
  env:
    OLLAMA_BASE_URL: http://localhost:11434
  health_check:
    url: http://localhost:11434/api/tags
    timeout: 5
""".strip()
        + "\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(service_registry, "_find_workspace_root", lambda: tmp_path)
    reg = service_registry.CatalogueRegistry()
    monkeypatch.setattr(reg, "_health_check", lambda url, timeout: True)
    monkeypatch.delenv("OLLAMA_BASE_URL", raising=False)

    assert reg.start_workspace("ollama") is True
    assert os.environ["OLLAMA_BASE_URL"] == "http://localhost:11434"

    status = reg.status_workspace("ollama")

    assert status["mode"] == "manual"
    assert status["running"] is True
    assert status["healthy"] is True
    assert status["env"]["OLLAMA_BASE_URL"] == "http://localhost:11434"

    assert reg.stop_workspace("ollama") is True
    assert "OLLAMA_BASE_URL" not in os.environ