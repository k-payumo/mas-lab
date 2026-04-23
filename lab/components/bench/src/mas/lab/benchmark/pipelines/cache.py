"""
Caching and fingerprinting for pipeline steps.

Determines when steps need to be rerun based on:
- Configuration changes (step config, pipeline config)
- Dependency output changes (upstream step outputs)
- Missing outputs (expected files don't exist)
"""

import json
import hashlib
from pathlib import Path
from typing import Dict, Any, Optional


class CacheManager:
    """Manages fingerprints and caching for pipeline steps."""
    
    def __init__(self, cache_dir: Path):
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        
        # In-memory cache of fingerprints
        self._fingerprints: Dict[str, str] = {}
        self._loaded = False
    
    def _load_fingerprints(self):
        """Load all fingerprints from cache directory."""
        if self._loaded:
            return
        
        for fp_file in self.cache_dir.glob("*.fingerprint"):
            step_name = fp_file.stem
            with open(fp_file, "r") as f:
                self._fingerprints[step_name] = f.read().strip()
        
        self._loaded = True
    
    def compute_fingerprint(
        self,
        step: "PipelineStep",
        dependency_outputs: Dict[str, "StepOutput"],
    ) -> str:
        """Compute fingerprint for a step.
        
        Fingerprint = hash(step config + dependency output hashes)
        
        Args:
            step: Pipeline step
            dependency_outputs: Outputs from dependency steps
            
        Returns:
            SHA256 hex digest
        """
        inputs = {
            "type": step.type,
            "config": step.config,
            "dependencies": {
                dep_name: self._hash_step_output(output)
                for dep_name, output in dependency_outputs.items()
            },
        }
        
        # Deterministic JSON serialization
        json_str = json.dumps(inputs, sort_keys=True, default=str)
        
        return hashlib.sha256(json_str.encode()).hexdigest()
    
    def _hash_step_output(self, output: "StepOutput") -> str:
        """Hash a step output.
        
        Uses:
        - Metadata (counts, timestamps excluded)
        - File hashes (for files that exist)
        - Data keys (not values, as they may be large DataFrames)
        """
        output_repr = {
            "metadata": {
                k: v for k, v in output.metadata.items()
                if k not in ["timestamp", "duration_ms"]  # Exclude timing
            },
            "data_keys": sorted(output.data.keys()),
            "files": [
                {
                    "path": str(f),
                    "hash": self._hash_file(f) if f.exists() else None
                }
                for f in output.files
            ],
        }
        
        json_str = json.dumps(output_repr, sort_keys=True)
        return hashlib.sha256(json_str.encode()).hexdigest()
    
    def _hash_file(self, path: Path) -> str:
        """Compute SHA256 of file."""
        sha256 = hashlib.sha256()
        
        with open(path, "rb") as f:
            while chunk := f.read(8192):
                sha256.update(chunk)
        
        return sha256.hexdigest()
    
    def get_cached_fingerprint(self, step_name: str) -> Optional[str]:
        """Get cached fingerprint for step."""
        self._load_fingerprints()
        return self._fingerprints.get(step_name)
    
    def save_fingerprint(self, step_name: str, fingerprint: str):
        """Save fingerprint for step."""
        fp_path = self.cache_dir / f"{step_name}.fingerprint"
        with open(fp_path, "w") as f:
            f.write(fingerprint)
        
        self._fingerprints[step_name] = fingerprint
    
    def should_rerun(
        self,
        step: "PipelineStep",
        dependency_outputs: Dict[str, "StepOutput"],
        output_dir: Path,
    ) -> bool:
        """Determine if step needs to be rerun.
        
        Returns True if:
        - No cached fingerprint (never run)
        - Fingerprint changed (config or dependency changed)
        - Expected outputs don't exist
        
        Args:
            step: Pipeline step
            dependency_outputs: Outputs from dependencies
            output_dir: Base output directory
            
        Returns:
            True if step should be rerun
        """
        # Check if outputs exist
        if not step.outputs_exist(output_dir):
            return True
        
        # Compute current fingerprint
        current_fp = self.compute_fingerprint(step, dependency_outputs)
        
        # Get cached fingerprint
        cached_fp = self.get_cached_fingerprint(step.name)
        
        if cached_fp is None:
            return True  # Never run before
        
        if current_fp != cached_fp:
            return True  # Config or dependencies changed
        
        return False  # Cache valid
    
    def invalidate(self, step_name: str):
        """Invalidate cache for a step."""
        fp_path = self.cache_dir / f"{step_name}.fingerprint"
        if fp_path.exists():
            fp_path.unlink()
        
        if step_name in self._fingerprints:
            del self._fingerprints[step_name]
    
    def clear(self):
        """Clear all cached fingerprints."""
        for fp_file in self.cache_dir.glob("*.fingerprint"):
            fp_file.unlink()
        
        self._fingerprints.clear()
