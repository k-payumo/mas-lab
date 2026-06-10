"""Example: Using Pydantic models in runtime code.

This demonstrates how to integrate the new Pydantic manifest models
into existing runtime code (e.g., cli.py, builder.py).
"""

from pathlib import Path
from typing import Optional
import yaml

from mas.runtime.manifest.models import (
    AgentManifestModel,
    FlavourManifestModel,
    InfraManifestModel,
)
from pydantic import ValidationError


# ---------------------------------------------------------------------------
# Example 1: Load and validate a Flavour manifest
# ---------------------------------------------------------------------------


def load_flavour_safe(path: Path) -> Optional[FlavourManifestModel]:
    """Load a Flavour manifest with error handling."""
    try:
        flavour = FlavourManifestModel.from_yaml_file(str(path))
        print(f"✓ Loaded flavour: {flavour.metadata.name}")
        return flavour
    except ValidationError as e:
        print(f"✗ Validation failed for {path}:")
        for error in e.errors():
            loc = ".".join(str(x) for x in error["loc"])
            print(f"  - {loc}: {error['msg']}")
        return None
    except Exception as e:
        print(f"✗ Failed to load {path}: {e}")
        return None


# ---------------------------------------------------------------------------
# Example 2: Create default Agent manifest in memory (no temp file)
# ---------------------------------------------------------------------------


def create_default_agent() -> AgentManifestModel:
    """Create a default agent manifest in memory using Pydantic."""
    return AgentManifestModel(
        apiVersion="mas/v1",
        kind="Agent",
        metadata={"name": "default", "version": "0.1.0"},
        spec={
            "role": {
                "instructions": "You are a helpful AI assistant."
            },
            "design_pattern": {"type": "react"}
        }
    )


# ---------------------------------------------------------------------------
# Example 3: Merge overlays onto Agent manifest (Pydantic approach)
# ---------------------------------------------------------------------------


def apply_overlay_pydantic(
    agent: AgentManifestModel,
    overlay_dict: dict
) -> AgentManifestModel:
    """Apply an overlay to an agent manifest using Pydantic's model_dump/validate."""
    # Export to dict
    agent_dict = agent.model_dump(mode="json", exclude_none=True)
    
    # Deep merge overlay (simplified — real impl needs recursive merge)
    if "spec" in overlay_dict:
        agent_dict.setdefault("spec", {}).update(overlay_dict["spec"])
    
    # Re-validate merged dict
    return AgentManifestModel.model_validate(agent_dict)


# ---------------------------------------------------------------------------
# Example 4: CLI manifest loading with Pydantic (replacement for cli.py logic)
# ---------------------------------------------------------------------------


def load_agent_manifest_pydantic(
    manifest_path: Optional[Path],
    cli_overlay: Optional[dict] = None
) -> AgentManifestModel:
    """Load agent manifest from file or create default, with CLI overlay.
    
    This is how cli.py could be refactored to use Pydantic models directly:
    - No temp file creation needed
    - Validation happens automatically
    - Clear error messages on validation failure
    """
    # Create or load base manifest
    if manifest_path is None:
        print("Using default agent (no manifest provided)")
        agent = create_default_agent()
    else:
        print(f"Loading agent from {manifest_path}")
        agent = AgentManifestModel.from_yaml_file(str(manifest_path))
    
    # Apply CLI overlay if provided
    if cli_overlay:
        print(f"Applying CLI overlay: {cli_overlay}")
        agent = apply_overlay_pydantic(agent, cli_overlay)
    
    return agent


# ---------------------------------------------------------------------------
# Example 5: Integration with AgentBuilder
# ---------------------------------------------------------------------------


def build_agent_from_pydantic(agent_model: AgentManifestModel) -> None:
    """Demonstrate how AgentBuilder could accept Pydantic models.
    
    Future enhancement to AgentBuilder:
    
    class AgentBuilder:
        @classmethod
        def from_pydantic(
            cls,
            manifest: AgentManifestModel,
            base_path: Path,
            flavour: Optional[str] = None
        ) -> "AgentBuilder":
            # Convert Pydantic model to internal representation
            manifest_dict = manifest.model_dump(mode="json", exclude_none=True)
            return cls._from_parsed_manifest(manifest_dict, base_path, ...)
    """
    print(f"Building agent: {agent_model.metadata.name}")
    print(f"  Version: {agent_model.metadata.version}")
    print(f"  Pattern: {agent_model.spec.design_pattern.type}")
    print(f"  Models: {len(agent_model.spec.models)}")
    for model in agent_model.spec.models:
        print(f"    - {model.id}: {model.model} (temp={model.temperature})")


# ---------------------------------------------------------------------------
# Example 6: Validate existing YAML files
# ---------------------------------------------------------------------------


def validate_manifest_directory(manifest_dir: Path) -> None:
    """Validate all YAML manifests in a directory.
    
    Useful for:
    - CI/CD validation step
    - Pre-commit hooks
    - Manual manifest audits
    """
    print(f"\nValidating manifests in {manifest_dir}...")
    
    for yaml_file in manifest_dir.glob("**/*.yaml"):
        # Try to infer manifest type from content
        try:
            with open(yaml_file) as f:
                data = yaml.safe_load(f)
            
            kind = data.get("kind", "Unknown")
            
            if kind == "Agent":
                AgentManifestModel.model_validate(data)
                print(f"  ✓ {yaml_file.name} (Agent)")
            elif kind == "Flavour":
                FlavourManifestModel.model_validate(data)
                print(f"  ✓ {yaml_file.name} (Flavour)")
            elif kind in ("LLMProxy", "LLMLocal", "Infrastructure"):
                InfraManifestModel.model_validate(data)
                print(f"  ✓ {yaml_file.name} ({kind})")
            else:
                print(f"  ? {yaml_file.name} (Unknown kind: {kind})")
        
        except ValidationError as e:
            print(f"  ✗ {yaml_file.name}:")
            for error in e.errors():
                loc = ".".join(str(x) for x in error["loc"])
                print(f"      {loc}: {error['msg']}")
        except Exception as e:
            print(f"  ✗ {yaml_file.name}: {e}")


# ---------------------------------------------------------------------------
# Main demo
# ---------------------------------------------------------------------------


if __name__ == "__main__":
    print("=" * 70)
    print("Pydantic Manifest Models — Usage Examples")
    print("=" * 70)
    
    # Example 1: Load flavour
    print("\n[Example 1] Load Flavour manifest:")
    flavour_path = Path("flavours/local.yaml")
    if flavour_path.exists():
        flavour = load_flavour_safe(flavour_path)
        if flavour:
            print(f"  Provider: {flavour.spec.llm.provider}")
            print(f"  Temperature: {flavour.spec.llm.temperature}")
    else:
        print(f"  (Skipped — {flavour_path} not found)")
    
    # Example 2: Create default agent
    print("\n[Example 2] Create default Agent in memory:")
    default_agent = create_default_agent()
    print(f"  Agent ID: {default_agent.metadata.name}")
    print(f"  Instructions: {default_agent.spec.role.instructions}")
    
    # Example 3: Apply overlay
    print("\n[Example 3] Apply CLI overlay:")
    overlay = {
        "spec": {
            "context": {
                "role": "You are a pirate",
                "language": "en"
            }
        }
    }
    modified_agent = apply_overlay_pydantic(default_agent, overlay)
    print(f"  Context: {modified_agent.spec.context}")
    
    # Example 4: CLI-style loading
    print("\n[Example 4] CLI-style manifest loading:")
    agent = load_agent_manifest_pydantic(None, cli_overlay=overlay)
    print(f"  Loaded agent: {agent.metadata.name}")
    
    # Example 5: Build agent
    print("\n[Example 5] Build agent from Pydantic model:")
    build_agent_from_pydantic(agent)
    
    # Example 6: Validate directory
    print("\n[Example 6] Validate manifest directory:")
    validate_manifest_directory(Path("infra"))
