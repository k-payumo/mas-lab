"""Tests for SkillPlugin."""

import sys
from pathlib import Path

import pytest

# Add src to path
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from mas.library.standard.plugins.skills.plugin import (
    Skill,
    SkillPlugin,
    SkillRegistry,
    get_global_skill_registry,
)


class TestSkill:
    """Test Skill class."""
    
    def test_skill_creation(self):
        """Test creating a skill."""
        skill = Skill(
            name="test_skill",
            capability="util",
            implementation=lambda x: x * 2,
            description="Double a number",
        )
        
        assert skill.name == "test_skill"
        assert skill.capability == "util"
        assert skill.description == "Double a number"
        assert skill.execute(5) == 10
    
    def test_skill_with_metadata(self):
        """Test skill with metadata."""
        skill = Skill(
            name="sentiment",
            capability="nlp",
            implementation=lambda text: {"sentiment": "positive"},
            metadata={"tags": ["analysis", "sentiment"], "version": "1.0"},
        )
        
        assert skill.metadata["tags"] == ["analysis", "sentiment"]
        assert skill.metadata["version"] == "1.0"


class TestSkillRegistry:
    """Test SkillRegistry."""
    
    def test_register_and_get(self):
        """Test registering and retrieving skills."""
        registry = SkillRegistry()
        
        skill = Skill("test", "util", lambda x: x)
        registry.register(skill)
        
        retrieved = registry.get("test")
        assert retrieved is skill
    
    def test_discover_by_capability(self):
        """Test discovering skills by capability."""
        registry = SkillRegistry()
        
        registry.register(Skill("skill1", "nlp", lambda: None))
        registry.register(Skill("skill2", "nlp", lambda: None))
        registry.register(Skill("skill3", "math", lambda: None))
        
        nlp_skills = registry.discover(capability="nlp")
        assert len(nlp_skills) == 2
        assert all(s.capability == "nlp" for s in nlp_skills)
    
    def test_discover_by_tags(self):
        """Test discovering skills by metadata tags."""
        registry = SkillRegistry()
        
        registry.register(
            Skill("skill1", "util", lambda: None, metadata={"tags": ["fast", "simple"]})
        )
        registry.register(
            Skill("skill2", "util", lambda: None, metadata={"tags": ["slow", "complex"]})
        )
        
        fast_skills = registry.discover(tags=["fast"])
        assert len(fast_skills) == 1
        assert fast_skills[0].name == "skill1"
    
    def test_list_capabilities(self):
        """Test listing all capabilities."""
        registry = SkillRegistry()
        
        registry.register(Skill("s1", "nlp", lambda: None))
        registry.register(Skill("s2", "math", lambda: None))
        registry.register(Skill("s3", "nlp", lambda: None))
        
        capabilities = registry.list_capabilities()
        assert set(capabilities) == {"nlp", "math"}


class TestSkillPlugin:
    """Test SkillPlugin."""
    
    def test_plugin_creation(self):
        """Test creating a skill plugin."""
        plugin = SkillPlugin()
        assert plugin.registry is not None
        assert len(plugin.local_skills) == 0
    
    def test_register_skill(self):
        """Test registering a skill."""
        plugin = SkillPlugin()
        
        skill = Skill("test", "util", lambda x: x * 2)
        plugin.register_skill(skill)
        
        assert "test" in plugin.local_skills
        assert plugin.list_skills() == ["test"]
    
    def test_define_skill(self):
        """Test defining a skill via helper method."""
        plugin = SkillPlugin()
        
        skill = plugin.define_skill(
            name="double",
            capability="math",
            implementation=lambda x: x * 2,
            description="Double a number",
        )
        
        assert skill.name == "double"
        assert "double" in plugin.local_skills
    
    def test_execute_skill(self):
        """Test executing a skill."""
        plugin = SkillPlugin()
        
        plugin.define_skill("add", "math", lambda a, b: a + b)
        
        result = plugin.execute_skill("add", 3, 5)
        assert result == 8
    
    def test_execute_nonexistent_skill(self):
        """Test executing a skill that doesn't exist."""
        plugin = SkillPlugin()
        
        with pytest.raises(KeyError, match="Skill 'nonexistent' not found"):
            plugin.execute_skill("nonexistent")
    
    def test_discover_skills(self):
        """Test discovering skills."""
        plugin = SkillPlugin()
        
        plugin.define_skill("s1", "nlp", lambda: None)
        plugin.define_skill("s2", "nlp", lambda: None)
        plugin.define_skill("s3", "math", lambda: None)
        
        nlp_skills = plugin.discover_skills(capability="nlp")
        assert len(nlp_skills) == 2
    
    def test_shared_registry(self):
        """Test skills shared across plugins via registry."""
        registry = SkillRegistry()
        
        plugin1 = SkillPlugin(registry=registry)
        plugin2 = SkillPlugin(registry=registry)
        
        # Plugin 1 registers a skill
        plugin1.define_skill("shared", "util", lambda x: x * 2)
        
        # Plugin 2 can discover and use it
        discovered = plugin2.discover_skills()
        assert len(discovered) == 1
        assert discovered[0].name == "shared"
    
    def test_global_registry(self):
        """Test global skill registry."""
        global_reg = get_global_skill_registry()
        assert isinstance(global_reg, SkillRegistry)
        
        # Should return same instance
        global_reg2 = get_global_skill_registry()
        assert global_reg is global_reg2


# =====================================================================
# SK3: Skill activation provenance
# =====================================================================


class TestSkillActivationProvenance:
    """SK3: Verify that skill queries emit structured provenance metadata."""

    def _create_plugin_with_docs(self):
        """Create a SkillPlugin with in-memory docs for testing."""
        plugin = SkillPlugin(check_eligibility=False)
        plugin._docs = {
            "latency_analysis": "How to analyze latency issues in microservices. SLO SLI monitoring.",
            "deployment_guide": "Steps for deploying to Kubernetes clusters with helm charts.",
            "memory_protocol": "The memory protocol for agent persistence and session management.",
        }
        return plugin

    def test_query_metadata_direct_match(self):
        plugin = self._create_plugin_with_docs()
        result = plugin._keyword_search("latency_analysis")
        assert result["source"] == "direct"
        meta = plugin.last_query_metadata
        assert meta["match_type"] == "direct"
        assert meta["selected_skill"] == "latency_analysis"
        assert meta["reason"] == "stem_match"
        assert meta["candidates"] == 3

    def test_query_metadata_keyword_match(self):
        plugin = self._create_plugin_with_docs()
        result = plugin._keyword_search("kubernetes deployment helm")
        assert result["source"] == "keyword"
        meta = plugin.last_query_metadata
        assert meta["match_type"] == "keyword"
        assert meta["selected_skill"] is not None
        assert "keyword_score" in meta["reason"]
        assert meta["candidates"] == 3
        # Scores should be populated for all docs
        assert len(meta["scores"]) == 3

    def test_query_metadata_no_match(self):
        plugin = self._create_plugin_with_docs()
        result = plugin._keyword_search("quantum computing entanglement")
        meta = plugin.last_query_metadata
        assert meta["match_type"] == "keyword"
        assert meta["selected_skill"] is None
        assert meta["reason"] == "no_keyword_match"
        # All scores should be 0
        assert all(s == 0 for s in meta["scores"].values())

    def test_query_metadata_no_docs(self):
        plugin = SkillPlugin(check_eligibility=False)
        plugin._docs = {}
        plugin._keyword_search("anything")
        meta = plugin.last_query_metadata
        assert meta["candidates"] == 0
        assert meta["match_type"] == "none"
        assert meta["reason"] == "no_docs_loaded"

    def test_query_metadata_scores_ranked(self):
        plugin = self._create_plugin_with_docs()
        # "latency monitoring" should score latency_analysis higher
        plugin._keyword_search("latency monitoring issues")
        meta = plugin.last_query_metadata
        if meta["selected_skill"]:
            assert meta["scores"]["latency_analysis"] > 0

    def test_eligibility_audit_trail(self):
        """Verify _eligibility_audit tracks load decisions."""
        import os
        import tempfile
        tmpdir = tempfile.mkdtemp()
        try:
            # Create test skill files
            (Path(tmpdir) / "alpha.md").write_text("Alpha skill content")
            (Path(tmpdir) / "beta.md").write_text("Beta skill content")
            (Path(tmpdir) / "gamma.md").write_text("Gamma skill content")

            plugin = SkillPlugin(
                skills_dir=tmpdir,
                include_patterns=["alpha", "beta"],
                check_eligibility=False,
            )
            audit = plugin._eligibility_audit
            assert audit["alpha"]["status"] == "loaded"
            assert audit["beta"]["status"] == "loaded"
            assert audit["gamma"]["status"] == "excluded"
            assert audit["gamma"]["reason"] == "include_filter"
        finally:
            import shutil
            shutil.rmtree(tmpdir, ignore_errors=True)

    def test_eligibility_audit_exclude_filter(self):
        import tempfile
        tmpdir = tempfile.mkdtemp()
        try:
            (Path(tmpdir) / "public.md").write_text("Public content")
            (Path(tmpdir) / "secret.md").write_text("Secret content")

            plugin = SkillPlugin(
                skills_dir=tmpdir,
                exclude_patterns=["secret"],
                check_eligibility=False,
            )
            audit = plugin._eligibility_audit
            assert audit["public"]["status"] == "loaded"
            assert audit["secret"]["status"] == "excluded"
            assert audit["secret"]["reason"] == "exclude_filter"
        finally:
            import shutil
            shutil.rmtree(tmpdir, ignore_errors=True)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
