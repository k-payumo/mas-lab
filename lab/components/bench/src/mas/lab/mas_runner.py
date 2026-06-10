"""MAS end-to-end test runner.

Executes MAS with test scenarios and validates outputs.
"""

import asyncio
import json
import logging
from pathlib import Path
from typing import Dict, List, Optional, Any
from dataclasses import dataclass
import sys
from datetime import datetime

logger = logging.getLogger(__name__)


@dataclass
class TestScenario:
    """Test scenario from mas.json test_knowledge."""
    name: str
    user_prompt: str
    expected_output: Optional[Dict[str, Any]] = None
    validation: Optional[Dict[str, Any]] = None
    knowledge_context: Optional[Dict[str, Any]] = None
    
    @classmethod
    def from_dict(cls, data: Dict) -> "TestScenario":
        return cls(
            name=data.get("name", "Unnamed"),
            user_prompt=data["user_prompt"],
            expected_output=data.get("expected_output"),
            validation=data.get("validation", {}),
            knowledge_context=data.get("knowledge_context")
        )


@dataclass
class TestResult:
    """Result of running a test scenario."""
    scenario_name: str
    success: bool
    output: Optional[str]
    validation_results: Dict[str, bool]
    error: Optional[str] = None
    execution_time_ms: Optional[float] = None
    
    def summary(self) -> str:
        status = "✅" if self.success else "❌"
        return f"{status} {self.scenario_name}: {self._status_detail()}"
    
    def _status_detail(self) -> str:
        if self.error:
            return f"ERROR - {self.error}"
        if not self.validation_results:
            return "PASSED (no validation)"
        
        passed = sum(1 for v in self.validation_results.values() if v)
        total = len(self.validation_results)
        if passed == total:
            return f"PASSED ({passed}/{total} validations)"
        else:
            return f"FAILED ({passed}/{total} validations passed)"


class MASTestRunner:
    """End-to-end test runner for MAS specifications."""
    
    def __init__(self, spec_path: Path, flavour: Optional[str] = None,
                 patches: Optional[List[str]] = None):
        """Initialize test runner.
        
        Args:
            spec_path: Path to mas.json or mas.yaml
            flavour: Runtime flavour name or path (overrides YAML default_flavour).
                     When None, resolved from the spec's metadata.default_flavour
                     or from the presence of a flavours/local.yaml file.
            patches: Ordered list of patch names or file paths (applied after
                     flavour and config are loaded, same resolution as ``mas-ctl
                     run-mas --patch``).
        """
        self.spec_path = spec_path
        self._flavour_override = flavour  # explicit CLI override
        self.flavour: Optional[str] = flavour
        self.patches: List[str] = list(patches or [])
        self.spec: Optional[Dict] = None
        self.test_scenarios: List[TestScenario] = []
        self.results: List[TestResult] = []

    @property
    def agent_card(self) -> Optional[Dict]:
        """Return the MAS agent card derived from ``intent``.

        The agent card exposes:
        - ``summary``        — human-readable description of what the MAS can do
        - ``skills``         — OASF skill definitions (inputs, outputs, constraints)
        - ``knowledge_refs`` — resolved external knowledge: each ref contains the
          original metadata (id, path, description) plus a ``data`` key with the
          loaded file contents. This is the canonical source of domain knowledge
          (e.g., Arborian Network city list, SRE service catalogue) for user
          emulation agents building grounded queries.

        Knowledge refs are resolved relative to the spec file's directory.
        Missing files are logged as warnings and included with ``_error``.

        Returns ``None`` when the spec has not yet been loaded or has no
        ``intent`` section.
        """
        if self.spec is None:
            return None
        intent = self.spec.get("intent") or self.spec.get("mas_intent")
        if intent is None:
            return None

        # Resolve knowledge_refs: load each referenced file and embed under 'data'
        resolved_refs = []
        for ref in intent.get("knowledge_refs", []):
            entry = dict(ref)  # shallow copy — don't mutate the spec
            ref_path = self.spec_path.parent / ref["path"]
            if ref_path.exists():
                try:
                    import yaml as _yaml
                    entry["data"] = _yaml.safe_load(ref_path.read_text())
                except Exception as exc:
                    logger.warning(f"Failed to load knowledge ref {ref_path}: {exc}")
                    entry["data"] = {"_error": str(exc)}
            else:
                logger.warning(f"Knowledge ref not found: {ref_path}")
                entry["data"] = {"_error": "file_not_found", "_path": str(ref_path)}
            resolved_refs.append(entry)

        return {
            "mas_id": self.spec.get("metadata", {}).get("id"
                      ) or self.spec.get("metadata", {}).get("name"),
            "summary": intent.get("summary", ""),
            "skills": intent.get("skills", []),
            "knowledge_refs": resolved_refs,
        }
    
    def load_spec(self) -> bool:
        """Load MAS specification and test scenarios.

        Supports both JSON (``*.json``) and YAML formats.
        For YAML files:
        - ``kind: App`` or ``kind: Workflow`` → loaded directly via ``YAMLMASLoader``.
        - ``kind: Overlay`` → sibling ``mas.yaml`` is loaded and overlay
          ``test_knowledge`` is merged on top.
        """
        import yaml as _yaml

        suffix = Path(self.spec_path).suffix.lower()
        try:
            if suffix in (".yaml", ".yml"):
                # Peek at kind to decide code path.
                with open(self.spec_path) as _f:
                    _peek = _yaml.safe_load(_f)
                from mas.runtime.manifest.overlay_kinds import is_overlay_kind
                if isinstance(_peek, dict) and is_overlay_kind(_peek.get("kind")):
                    self._load_spec_from_overlay(_peek)
                else:
                    from mas.runtime.manifest.loaders.yaml_mas import YAMLMASLoader
                    manifest = YAMLMASLoader().load_mas(self.spec_path)
                    self.spec = manifest._raw
            else:
                with open(self.spec_path) as f:
                    self.spec = json.load(f)

            # Extract test scenarios
            if "test_knowledge" in self.spec and "scenarios" in self.spec["test_knowledge"]:
                for scenario_data in self.spec["test_knowledge"]["scenarios"]:
                    self.test_scenarios.append(TestScenario.from_dict(scenario_data))

                # Auto-inject intent as knowledge_context for scenarios that
                # don't declare one. This ensures user emulation agents receive
                # grounded domain knowledge (city list, service names, etc.)
                # without having to repeat it in every scenario definition.
                card = self.agent_card
                if card:
                    for scenario in self.test_scenarios:
                        if scenario.knowledge_context is None:
                            scenario.knowledge_context = {"intent": card}

                logger.info(f"Loaded {len(self.test_scenarios)} test scenarios")
            else:
                logger.warning("No test_knowledge.scenarios found in spec")

            # Resolve flavour from spec when not explicitly overridden by caller
            if self._flavour_override is None:
                declared = (
                    self.spec.get("metadata", {}).get("default_flavour")
                    or self.spec.get("default_flavour")
                )
                if declared:
                    self.flavour = declared
                    logger.info(f"Flavour resolved from spec: {self.flavour}")

            return True
        except Exception as e:
            logger.error(f"Failed to load spec: {e}")
            return False

    def _load_spec_from_overlay(self, overlay: dict) -> None:
        """Load spec from a ``kind: Overlay`` file by delegating to the shared loader utility."""
        from mas.runtime.manifest.loaders.yaml_mas import load_overlay_as_spec
        self.spec = load_overlay_as_spec(self.spec_path, overlay)

    
    def run_all_tests(self) -> List[TestResult]:
        """Run all test scenarios.
        
        Returns:
            List of test results
        """
        self.results = []
        
        if not self.test_scenarios:
            logger.warning("No test scenarios to run")
            return self.results
        
        logger.info(f"Running {len(self.test_scenarios)} test scenarios...")
        
        for i, scenario in enumerate(self.test_scenarios):
            logger.info(f"[{i+1}/{len(self.test_scenarios)}] Running: {scenario.name}")
            result = self._run_scenario(scenario)
            self.results.append(result)
            print(f"  {result.summary()}")
        
        return self.results
    
    def _run_scenario(self, scenario: TestScenario) -> TestResult:
        """Run a single test scenario.

        When ``spec_path`` is an OASF YAML file (``mas.yaml``) the test
        scenarios are read from ``test_knowledge`` (already handled in
        ``load_spec``) but the MAS runtime needs a fully-resolved JSON config.
        The runner automatically falls back to the first ``*.json`` it finds in
        an adjacent ``configs/`` directory (``configs/baseline.json`` preferred).

        Args:
            scenario: Test scenario to execute

        Returns:
            Test result with validation
        """
        start_time = datetime.now()

        try:
            # Import agent-runtime dynamically
            sys.path.insert(0, str(Path(__file__).parents[3] / "agent-runtime" / "src"))
            from mas.runtime.runtime import MasRuntime
            from mas.runtime.config import load_config_from_dir

            # Determine the execution config.
            # YAML manifests carry test scenarios but not file refs — resolve a
            # sibling overlay (OASF MASOverlay) or JSON scenario config.
            spec_suffix = self.spec_path.suffix.lower()
            if spec_suffix in (".yaml", ".yml"):
                exec_path = self._resolve_yaml_exec_config()
                config, config_path = self._load_config_from_exec_path(exec_path)
            else:
                config_dir = self.spec_path.parent
                config = load_config_from_dir(str(config_dir), self.spec_path.stem)
                config_path = self.spec_path

            # Inject test knowledge if provided
            if scenario.knowledge_context:
                self._inject_knowledge_context(config, scenario.knowledge_context)

            # Resolve and load flavour manifest
            flavour_manifest = self._resolve_flavour_manifest(config_path)

            # Apply patches (Flavour first, then MAS config)
            if self.patches:
                try:
                    from mas.ctl._runner import load_patch_manifest  # type: ignore[import]
                    from mas.runtime.manifest.flavour_manifest import FlavourManifest as _FM
                    _loaded_patches = [
                        pm for name in self.patches
                        if (pm := load_patch_manifest(name, self.spec_path)) is not None
                    ]
                    f_name = flavour_manifest.name if flavour_manifest else "local"
                    for pm in _loaded_patches:
                        if pm.matches("flavour", f_name):
                            raw = dict(flavour_manifest._raw) if flavour_manifest else {}
                            pm.apply(raw)
                            flavour_manifest = _FM.from_dict(raw)
                    _mas_id = (config.get("mas") or {}).get("id") or config_path.stem
                    for pm in _loaded_patches:
                        if pm.matches("mas", _mas_id):
                            pm.apply(config)
                except Exception as _pe:
                    logger.warning("Patch application failed (%s) — continuing", _pe)

            # Create runtime and run once
            runtime = MasRuntime(config, str(config_path), flavour=flavour_manifest)
            result_dict = runtime.run(prompt=scenario.user_prompt)

            # Extract content from result
            output = result_dict.get("content", str(result_dict))

            # Validate output
            validation_results = self._validate_output(output, scenario)

            execution_time = (datetime.now() - start_time).total_seconds() * 1000
            success = all(validation_results.values()) if validation_results else True

            return TestResult(
                scenario_name=scenario.name,
                success=success,
                output=output,
                validation_results=validation_results,
                execution_time_ms=execution_time
            )

        except Exception as e:
            logger.error(f"Test scenario '{scenario.name}' failed: {e}")
            execution_time = (datetime.now() - start_time).total_seconds() * 1000
            return TestResult(
                scenario_name=scenario.name,
                success=False,
                output=None,
                validation_results={},
                error=str(e),
                execution_time_ms=execution_time
            )

    def _resolve_flavour_manifest(self, config_path: Path) -> "Any | None":
        """Load a FlavourManifest from the flavour name or path stored in self.flavour.

        Resolution order (mirrors mas-controller _resolve_flavour):
        1. ``self.flavour`` is an existing file path → load directly
        2. ``self.flavour`` is a name → ``<mas_dir>/flavours/<name>.yaml``
        3. ``self.flavour`` is None → try ``<mas_dir>/flavours/local.yaml``
        4. No file found → return None (runtime uses its per-agent config)
        """
        try:
            from mas.runtime.manifest.flavour_manifest import FlavourManifest
        except ImportError:
            logger.debug("FlavourManifest not available — skipping flavour load")
            return None

        # The flavours/ directory sits next to the mas.yaml (or mas.json)
        mas_dir = self.spec_path.parent

        flavour_arg = self.flavour

        if flavour_arg:
            p = Path(flavour_arg)
            if p.exists():
                candidate = p
            else:
                candidate = mas_dir / "flavours" / f"{flavour_arg}.yaml"
        else:
            candidate = mas_dir / "flavours" / "local.yaml"

        if candidate.exists():
            manifest = FlavourManifest.load(candidate)
            logger.info(f"Flavour: {manifest.name} ({candidate})")
            return manifest

        logger.info(f"No flavour file found at {candidate} — running without flavour")
        return None

    def _resolve_yaml_exec_config(self) -> Path:
        """Find the execution config to use when spec is a YAML file.

        Search order:
        1. ``{spec_dir}/overlays/baseline.yaml``  (OASF MASOverlay — preferred)
        2. First ``*.yaml`` found in ``{spec_dir}/overlays/``
        3. ``{spec_dir}/configs/baseline.json``   (legacy fallback)
        4. First ``*.json`` found in ``{spec_dir}/configs/``
        5. ``{spec_dir}/baseline.json``
        6. First ``*.json`` in the spec directory itself

        Raises:
            FileNotFoundError: When no config can be located.
        """
        spec_dir = self.spec_path.parent

        # 1. Prefer OASF overlays
        overlays_dir = spec_dir / "overlays"
        preferred_overlay = overlays_dir / "baseline.yaml"
        if preferred_overlay.exists():
            logger.info(f"YAML check-run: using OASF overlay {preferred_overlay}")
            return preferred_overlay
        if overlays_dir.is_dir():
            for yaml_file in sorted(overlays_dir.glob("*.yaml")):
                logger.info(f"YAML check-run: using OASF overlay {yaml_file}")
                return yaml_file

        # 2. Legacy JSON fallback
        candidates = [spec_dir / "configs" / "baseline.json"]
        configs_dir = spec_dir / "configs"
        if configs_dir.is_dir():
            for json_file in sorted(configs_dir.glob("*.json")):
                if json_file not in candidates:
                    candidates.append(json_file)
        for json_file in sorted(spec_dir.glob("*.json")):
            candidates.append(json_file)

        for candidate in candidates:
            if candidate.exists():
                logger.info(f"YAML check-run: using execution config {candidate}")
                return candidate

        raise FileNotFoundError(
            f"No overlay or JSON execution config found for YAML spec {self.spec_path}. "
            f"Expected *.yaml in {spec_dir}/overlays/ or *.json in {spec_dir}/configs/."
        )

    def _load_config_from_exec_path(self, exec_path: Path) -> tuple[dict, Path]:
        """Load the effective MAS config dict from an exec path.

        - For ``.json`` paths: plain JSON load from its parent directory.
        - For OASF overlay ``.yaml`` paths: load sibling ``mas.yaml``, apply overlay.

        Returns:
            (config_dict, base_path) where base_path is the directory anchor
            for relative-ref resolution in MasRuntime.
        """
        if exec_path.suffix.lower() == ".json":
            from mas.runtime.config import load_config_from_dir
            config = load_config_from_dir(str(exec_path.parent), exec_path.stem)
            return config, exec_path

        # OASF Patch — load sibling mas.yaml and apply patch
        mas_yaml = self.spec_path  # spec_path is always the mas.yaml here
        try:
            import yaml
            from mas.runtime.manifest.loaders import YAMLMASLoader
            mas_manifest = YAMLMASLoader().load_mas(mas_yaml)
            config = dict(mas_manifest._raw)

            with open(exec_path, "r", encoding="utf-8") as f:
                overlay = yaml.safe_load(f)
            overlay_spec = overlay.get("spec", {}).get("patch", {})
            if "capabilities" in overlay_spec:
                config.setdefault("capabilities", {}).update(overlay_spec["capabilities"])
            if "telemetry" in overlay_spec:
                config.setdefault("mas", {}).setdefault("telemetry", {}).update(
                    overlay_spec["telemetry"]
                )

            return config, mas_yaml
        except Exception as e:
            raise RuntimeError(
                f"Failed to load OASF overlay {exec_path} with base {mas_yaml}: {e}"
            ) from e
    
    def _inject_knowledge_context(self, config: Dict, knowledge_context: Dict):
        """Inject test knowledge into MAS configuration."""
        # Add knowledge as context for agents to access
        if "test_context" not in config:
            config["test_context"] = {}
        
        config["test_context"].update(knowledge_context)
        
        # Make it available via memory stores or tool context
        # This allows agents to query test-specific knowledge
        # (e.g., city names for trip planner, service names for SRE triage)
    
    def _validate_output(self, output: str, scenario: TestScenario) -> Dict[str, bool]:
        """Validate MAS output against scenario expectations.
        
        Args:
            output: MAS output text
            scenario: Test scenario with validation rules
            
        Returns:
            Dictionary of validation name -> passed/failed
        """
        validation_results = {}
        
        if not scenario.validation:
            return validation_results
        
        # Validation types:
        # 1. contains: output contains specific strings
        if "contains" in scenario.validation:
            for expected_substring in scenario.validation["contains"]:
                key = f"contains_{expected_substring[:20]}"
                validation_results[key] = expected_substring.lower() in output.lower()
        
        # 2. not_contains: output must NOT contain strings
        if "not_contains" in scenario.validation:
            for forbidden_substring in scenario.validation["not_contains"]:
                key = f"not_contains_{forbidden_substring[:20]}"
                validation_results[key] = forbidden_substring.lower() not in output.lower()
        
        # 3. min_length: output has minimum length
        if "min_length" in scenario.validation:
            min_len = scenario.validation["min_length"]
            validation_results["min_length"] = len(output) >= min_len
        
        # 4. max_length: output has maximum length
        if "max_length" in scenario.validation:
            max_len = scenario.validation["max_length"]
            validation_results["max_length"] = len(output) <= max_len
        
        # 5. regex_match: output matches regex pattern
        if "regex_match" in scenario.validation:
            import re
            pattern = scenario.validation["regex_match"]
            validation_results["regex_match"] = bool(re.search(pattern, output))
        
        # 6. json_valid: output is valid JSON
        if scenario.validation.get("json_valid"):
            try:
                json.loads(output)
                validation_results["json_valid"] = True
            except json.JSONDecodeError:
                validation_results["json_valid"] = False
        
        # 7. custom_validator: call custom Python function
        if "custom_validator" in scenario.validation:
            validator_path = scenario.validation["custom_validator"]
            # TODO: import and call custom validator function
            # validation_results["custom"] = validator_fn(output, scenario.expected_output)
        
        return validation_results
    
    def generate_report(self) -> str:
        """Generate test report summary.
        
        Returns:
            Formatted test report
        """
        if not self.results:
            return "No tests run"
        
        passed = sum(1 for r in self.results if r.success)
        failed = len(self.results) - passed
        
        lines = [
            "=" * 80,
            "MAS TEST REPORT",
            "=" * 80,
            f"Total scenarios: {len(self.results)}",
            f"Passed: {passed}",
            f"Failed: {failed}",
            f"Success rate: {passed/len(self.results)*100:.1f}%",
            "",
            "SCENARIO RESULTS:",
            "-" * 80,
        ]
        
        for result in self.results:
            lines.append(result.summary())
            if result.error:
                lines.append(f"  Error: {result.error}")
            if result.execution_time_ms:
                lines.append(f"  Time: {result.execution_time_ms:.0f}ms")
        
        lines.append("=" * 80)
        
        return "\n".join(lines)
