"""Tutorial scenario schema — parsed from YAML scenario files.

A scenario file declares an ordered list of *sections*, each containing
*steps*.  Steps are typed: narrative, slide, command, artifact, code,
checkpoint, or animation.

The same YAML backs both the interactive (slide) and static (article)
renderings.  Steps or sections may be tagged with visibility='slide-only'
or 'article-only' to scope them to one view.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml


class StepType(str, Enum):
    """Types of tutorial steps."""

    NARRATIVE = "narrative"        # Markdown explanation text
    SLIDE = "slide"               # Marp slide (title + bullets + optional image)
    COMMAND = "command"           # Shell command to execute live
    ARTIFACT = "artifact"         # Display an artifact (JSON, table, graph, image)
    CODE = "code"                 # Code block with optional execution
    CHECKPOINT = "checkpoint"     # Pause point — user must acknowledge
    ANIMATION = "animation"       # Animated SVG/Lottie/CSS content
    QUIZ = "quiz"                 # Interactive quiz question


@dataclass
class Step:
    """A single tutorial step."""

    type: StepType
    title: str = ""
    content: str = ""                   # Markdown text or command string
    file: str = ""                      # Path to external .md file (resolved relative to scenario)
    language: str = ""                  # Code language hint
    command: str = ""                   # Shell command (for type=command)
    expected_output: str = ""           # Expected command output (shown in offline/article mode)
    expected_exit_code: int = 0
    cache_key: str = ""                 # If set, use cached output instead of live exec
    artifact_path: str = ""             # Path to artifact file (for type=artifact)
    artifact_type: str = "json"         # json | table | image | graph | text
    animation_type: str = "css"         # css | lottie | svg (for type=animation)
    visibility: str = "both"            # both | slide-only | article-only
    duration_s: float = 0.0            # Suggested display duration (for video recording)
    notes: str = ""                     # Speaker notes (not shown in tutorial)
    allowed_modes: List[str] = field(default_factory=lambda: ["offline"])  # offline always required


@dataclass
class Section:
    """A named section containing ordered steps."""

    id: str
    title: str
    description: str = ""
    visibility: str = "both"            # both | slide-only | article-only
    steps: List[Step] = field(default_factory=list)


@dataclass
class Scenario:
    """Top-level tutorial scenario."""

    name: str
    title: str
    description: str = ""
    version: str = "1.0"
    authors: List[str] = field(default_factory=list)
    tags: List[str] = field(default_factory=list)
    prerequisites: List[str] = field(default_factory=list)
    estimated_duration_min: int = 0
    sections: List[Section] = field(default_factory=list)
    # Global config
    cache_dir: str = ".tutorial-cache"
    working_dir: str = "."
    docker_image: str = ""              # Optional Docker image with all deps pre-installed
    env: Dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_yaml(cls, path: Path) -> "Scenario":
        """Load a scenario from a YAML file."""
        with open(path, encoding="utf-8") as f:
            raw = yaml.safe_load(f)
        return cls._parse(raw, path.parent)

    @classmethod
    def _parse(cls, data: Dict[str, Any], base_dir: Path) -> "Scenario":
        sections = []
        for sec_data in data.get("sections", []):
            steps = []
            for step_data in sec_data.get("steps", []):
                step_type = StepType(step_data.get("type", "narrative"))
                # Resolve file: reference — load .md content from external file
                content = step_data.get("content", "")
                file_ref = step_data.get("file", "")
                if file_ref and not content:
                    file_path = base_dir / file_ref
                    if file_path.exists():
                        content = file_path.read_text(encoding="utf-8")
                steps.append(Step(
                    type=step_type,
                    title=step_data.get("title", ""),
                    content=content,
                    file=file_ref,
                    language=step_data.get("language", ""),
                    command=step_data.get("command", ""),
                    expected_output=step_data.get("expected_output", ""),
                    expected_exit_code=step_data.get("expected_exit_code", 0),
                    cache_key=step_data.get("cache_key", ""),
                    artifact_path=step_data.get("artifact_path", ""),
                    artifact_type=step_data.get("artifact_type", "json"),
                    animation_type=step_data.get("animation_type", "css"),
                    visibility=step_data.get("visibility", "both"),
                    duration_s=step_data.get("duration_s", 0.0),
                    notes=step_data.get("notes", ""),
                    allowed_modes=step_data.get("allowed_modes", ["offline"]),
                ))
            sections.append(Section(
                id=sec_data.get("id", ""),
                title=sec_data.get("title", ""),
                description=sec_data.get("description", ""),
                visibility=sec_data.get("visibility", "both"),
                steps=steps,
            ))

        return cls(
            name=data.get("name", ""),
            title=data.get("title", ""),
            description=data.get("description", ""),
            version=data.get("version", "1.0"),
            authors=data.get("authors", []),
            tags=data.get("tags", []),
            prerequisites=data.get("prerequisites", []),
            estimated_duration_min=data.get("estimated_duration_min", 0),
            sections=sections,
            cache_dir=data.get("cache_dir", ".tutorial-cache"),
            working_dir=data.get("working_dir", "."),
            docker_image=data.get("docker_image", ""),
            env=data.get("env", {}),
        )

    @property
    def total_steps(self) -> int:
        return sum(len(s.steps) for s in self.sections)

    def flat_steps(self) -> List[tuple["Section", int, "Step"]]:
        """Return all steps flattened as (section, step_index, step) tuples."""
        result = []
        for section in self.sections:
            for i, step in enumerate(section.steps):
                result.append((section, i, step))
        return result
