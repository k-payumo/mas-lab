"""Skill eligibility checker — YAML frontmatter prerequisite validation.

OpenClaw equivalence
--------------------
Reproduces the behavior from OpenClaw's ``skills/workspace.ts``
(series 06 §6): "The skills workspace module loads skill entries from the
workspace and related roots, filters them by policy and eligibility."

In OpenClaw, skill files can declare prerequisites in their YAML
frontmatter (``requires:`` block).  A skill is only included in the
prompt surface if all its prerequisites are satisfied at runtime.

Design
------
Skill Markdown files (especially AgentSkills.io ``SKILL.md`` format)
may contain YAML frontmatter with a ``requires:`` key::

    ---
    name: kubernetes-triage
    requires:
      binaries: [kubectl, helm]
      env: [KUBECONFIG]
      config:
        model_supports_tools: true
    ---

    # Kubernetes Triage Skill
    ...

The ``SkillEligibilityChecker`` parses these requirements and validates
them against the current runtime environment:

- **binaries**: Checks that each command is available on ``$PATH`` via
  ``shutil.which()``.
- **env**: Checks that each environment variable is set and non-empty.
- **config**: Checks that each key-value pair matches the provided
  runtime config dict.

Only skills that pass all checks are eligible for injection.

Integration
-----------
Use as a pre-filter in ``SkillPlugin._load_docs()`` or standalone::

    checker = SkillEligibilityChecker(runtime_config={"model_supports_tools": True})
    eligible = checker.check_file(Path("skills/k8s-triage/SKILL.md"))
    if eligible.passed:
        # Load the skill
"""

from __future__ import annotations

import logging
import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


@dataclass
class EligibilityResult:
    """Result of a skill eligibility check."""

    skill_name: str
    passed: bool
    missing_binaries: List[str] = field(default_factory=list)
    missing_env: List[str] = field(default_factory=list)
    config_mismatches: Dict[str, Any] = field(default_factory=dict)

    @property
    def reasons(self) -> List[str]:
        """Human-readable reasons for failure."""
        reasons = []
        if self.missing_binaries:
            reasons.append(f"Missing binaries: {', '.join(self.missing_binaries)}")
        if self.missing_env:
            reasons.append(f"Missing env vars: {', '.join(self.missing_env)}")
        if self.config_mismatches:
            for k, v in self.config_mismatches.items():
                reasons.append(f"Config mismatch: {k} (expected={v.get('expected')}, got={v.get('actual')})")
        return reasons


def parse_frontmatter(content: str) -> Optional[Dict[str, Any]]:
    """Parse YAML frontmatter from a Markdown string.

    Returns the parsed dict, or None if no frontmatter is present.
    Uses a minimal YAML subset parser to avoid requiring PyYAML.
    """
    if not content.startswith("---"):
        return None

    parts = content.split("---", 2)
    if len(parts) < 3:
        return None

    raw = parts[1].strip()
    if not raw:
        return None

    # Try PyYAML first (if available)
    try:
        import yaml  # type: ignore[import-untyped]
        return yaml.safe_load(raw)
    except ImportError:
        pass

    # Minimal subset parser for common patterns
    return _mini_yaml_parse(raw)


def _mini_yaml_parse(raw: str) -> Dict[str, Any]:
    """Minimal YAML parser for frontmatter (handles simple key-value and lists)."""
    result: Dict[str, Any] = {}
    current_key: Optional[str] = None
    current_list: Optional[List[str]] = None
    current_dict: Optional[Dict[str, Any]] = None

    for line in raw.split("\n"):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        # Inline list: key: [val1, val2]
        m = re.match(r'^(\w[\w-]*):\s*\[([^\]]*)\]\s*$', line)
        if m:
            if current_key and current_list is not None:
                result[current_key] = current_list
            elif current_key and current_dict is not None:
                result[current_key] = current_dict
            current_key = None
            current_list = None
            current_dict = None
            key = m.group(1)
            vals = [v.strip().strip("'\"") for v in m.group(2).split(",") if v.strip()]
            result[key] = vals
            continue

        # Simple key: value
        m = re.match(r'^(\w[\w-]*):\s*(.+)$', line)
        if m and not m.group(2).strip() == '':
            if current_key and current_list is not None:
                result[current_key] = current_list
            elif current_key and current_dict is not None:
                result[current_key] = current_dict
            current_key = None
            current_list = None
            current_dict = None
            key = m.group(1)
            val = m.group(2).strip().strip("'\"")
            # Parse booleans
            if val.lower() in ("true", "yes"):
                result[key] = True
            elif val.lower() in ("false", "no"):
                result[key] = False
            else:
                try:
                    result[key] = int(val)
                except ValueError:
                    result[key] = val
            continue

        # Key with no inline value (starts a block)
        m = re.match(r'^(\w[\w-]*):\s*$', line)
        if m:
            if current_key and current_list is not None:
                result[current_key] = current_list
            elif current_key and current_dict is not None:
                result[current_key] = current_dict
            current_key = m.group(1)
            current_list = None
            current_dict = None
            continue

        # List item under current key
        m = re.match(r'^\s+-\s+(.+)$', stripped)
        if m and current_key:
            if current_list is None:
                current_list = []
            current_list.append(m.group(1).strip().strip("'\""))
            continue

        # Nested key: value under current key
        m = re.match(r'^\s+(\w[\w-]*):\s*(.+)$', line)
        if m and current_key:
            if current_dict is None:
                current_dict = {}
            val = m.group(2).strip().strip("'\"")
            if val.lower() in ("true", "yes"):
                current_dict[m.group(1)] = True
            elif val.lower() in ("false", "no"):
                current_dict[m.group(1)] = False
            else:
                try:
                    current_dict[m.group(1)] = int(val)
                except ValueError:
                    current_dict[m.group(1)] = val
            continue

    # Flush trailing block
    if current_key and current_list is not None:
        result[current_key] = current_list
    elif current_key and current_dict is not None:
        result[current_key] = current_dict

    return result


class SkillEligibilityChecker:
    """Check whether a skill's ``requires:`` frontmatter prerequisites are met.

    Parameters
    ----------
    runtime_config:
        A dict of runtime config values to check against
        ``requires.config`` entries.
    binary_checker:
        A callable ``(name) -> bool`` for checking binary availability.
        Default: ``shutil.which(name) is not None``.
    env_checker:
        A callable ``(name) -> bool`` for checking env var availability.
        Default: ``os.environ.get(name, "") != ""``.
    """

    def __init__(
        self,
        runtime_config: Optional[Dict[str, Any]] = None,
        binary_checker: Optional[Any] = None,
        env_checker: Optional[Any] = None,
    ) -> None:
        self._config = runtime_config or {}
        self._check_binary = binary_checker or (lambda name: shutil.which(name) is not None)
        self._check_env = env_checker or (lambda name: os.environ.get(name, "") != "")

    def check(
        self, skill_name: str, requires: Dict[str, Any]
    ) -> EligibilityResult:
        """Check a parsed ``requires:`` dict against the runtime.

        Args:
            skill_name: Name of the skill (for logging).
            requires: The ``requires:`` dict from frontmatter.

        Returns:
            ``EligibilityResult`` with ``passed`` and failure details.
        """
        missing_binaries: List[str] = []
        missing_env: List[str] = []
        config_mismatches: Dict[str, Any] = {}

        # Check binaries
        for binary in requires.get("binaries", []):
            if not self._check_binary(binary):
                missing_binaries.append(binary)

        # Check env vars
        for env_var in requires.get("env", []):
            if not self._check_env(env_var):
                missing_env.append(env_var)

        # Check config
        for key, expected in (requires.get("config") or {}).items():
            actual = self._config.get(key)
            if actual != expected:
                config_mismatches[key] = {"expected": expected, "actual": actual}

        passed = not (missing_binaries or missing_env or config_mismatches)
        result = EligibilityResult(
            skill_name=skill_name,
            passed=passed,
            missing_binaries=missing_binaries,
            missing_env=missing_env,
            config_mismatches=config_mismatches,
        )

        if not passed:
            logger.info(
                "Skill %s ineligible: %s",
                skill_name,
                "; ".join(result.reasons),
            )

        return result

    def check_content(
        self, skill_name: str, content: str
    ) -> EligibilityResult:
        """Check a skill's Markdown content (with frontmatter) for eligibility.

        Args:
            skill_name: Name of the skill.
            content: Full Markdown content including optional frontmatter.

        Returns:
            ``EligibilityResult``. Always passes if no ``requires:`` found.
        """
        fm = parse_frontmatter(content)
        if fm is None or "requires" not in fm:
            return EligibilityResult(skill_name=skill_name, passed=True)

        return self.check(skill_name, fm["requires"])

    def check_file(self, path: Path) -> EligibilityResult:
        """Check a skill file for eligibility.

        Args:
            path: Path to a ``.md`` skill file.

        Returns:
            ``EligibilityResult``. Always passes on read errors (fail-open).
        """
        skill_name = path.parent.name if path.name == "SKILL.md" else path.stem
        try:
            content = path.read_text(encoding="utf-8")
        except Exception as exc:
            logger.warning("Cannot read skill file %s: %s", path, exc)
            return EligibilityResult(skill_name=skill_name, passed=True)

        return self.check_content(skill_name, content)

    def filter_skills(
        self, docs: Dict[str, str]
    ) -> Dict[str, str]:
        """Filter a dict of {stem: content} by eligibility.

        Returns only the skills that pass eligibility checks.
        """
        return {
            stem: content
            for stem, content in docs.items()
            if self.check_content(stem, content).passed
        }
