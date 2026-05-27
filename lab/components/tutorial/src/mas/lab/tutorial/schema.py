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


@dataclass
class FixtureSeed:
    """Declares a file (or directory) to copy from fixtures into $MAS_TEMP at startup.

    Used when the tutorial runs in live mode: the fixture provides offline
    parity data that seeds $MAS_TEMP so steps that depend on earlier live
    steps can still work even when jumping ahead in the tutorial.

    Example YAML::

        fixtures_seed:
          - src: fixtures/events.jsonl
            dst: events.jsonl          # → $MAS_TEMP/events.jsonl
          - src: fixtures/kg.json
            dst: kg.json
    """

    src: str    # path relative to working_dir (or scenario_dir)
    dst: str    # path relative to $MAS_TEMP (empty = use src basename)


@dataclass
class VizFilter:
    """A named pre-computed sub-view (server-side jq-style filter)."""

    name: str                       # display name in the filter selector
    expr: str = ""                  # jq expression (evaluated server-side)
    content: str = ""               # pre-computed result (empty = compute from expr at build time)
    viz: str = ""                   # which viz to use for the result (default: json)


@dataclass
class VizConfig:
    """Per-step visualization configuration embedded in the YAML."""

    # For output_viz on command steps: which artifact type to interpret the output as
    type: str = "json"
    # Human-readable panel label (used in inline-artifact summary)
    label: str = ""
    # Explicit whitelist — only these viz names are shown (empty = show all)
    allow: List[str] = field(default_factory=list)
    # Explicit blacklist — these viz names are hidden
    deny: List[str] = field(default_factory=list)
    # Which viz name is active by default (empty = first registered)
    default: str = ""
    # Per-viz parameters: {viz_name: {param_key: value}}
    params: Dict[str, Any] = field(default_factory=dict)
    # Named pre-computed filters shown as a filter selector inside a viz
    filters: List[VizFilter] = field(default_factory=list)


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
    # Visualization plugins: how to display this step's artifact
    viz: Optional[VizConfig] = None      # for type=artifact — which vizzes to show
    output_viz: Optional[VizConfig] = None  # for type=command — render stdout as artifact
    # Output file produced by this command, read after execution and shown as
    # an inline artifact panel using the viz plugin registered for output_file_type.
    # May contain $MAS_TEMP.  Offline fallback is auto-resolved from fixtures_seed
    # (matching on dst filename) or from output_file_offline.
    output_file: str = ""              # e.g. "$MAS_TEMP/kg.json"
    output_file_type: str = ""         # artifact type (default: inferred from extension)
    output_file_offline: str = ""      # explicit offline fallback path (optional)


def _parse_viz_config(data: Any) -> Optional[VizConfig]:
    """Parse a viz/output_viz block from YAML into a VizConfig (or None)."""
    if not data:
        return None
    if isinstance(data, str):
        # shorthand: output_viz: events  → VizConfig(type="events")
        return VizConfig(type=data)
    if not isinstance(data, dict):
        return None
    filters = [
        VizFilter(
            name=f.get("name", ""),
            expr=f.get("expr", ""),
            content=f.get("content", ""),
            viz=f.get("viz", ""),
        )
        for f in data.get("filters", [])
    ]
    return VizConfig(
        type=data.get("type", "json"),
        label=data.get("label", ""),
        allow=data.get("allow", []),
        deny=data.get("deny", []),
        default=data.get("default", ""),
        params=data.get("params", {}),
        filters=filters,
    )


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
    # Per-tutorial temp-dir prefix (default: scenario name); affects $MAS_TEMP path display.
    temp_dir_prefix: str = ""
    # Files/dirs to copy from fixtures → $MAS_TEMP at live startup.
    # In offline mode these are not copied (fixtures are used in-place).
    fixtures_seed: List[FixtureSeed] = field(default_factory=list)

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
                    viz=_parse_viz_config(step_data.get("viz")),
                    output_viz=_parse_viz_config(step_data.get("output_viz")),
                    output_file=step_data.get("output_file", ""),
                    output_file_type=step_data.get("output_file_type", ""),
                    output_file_offline=step_data.get("output_file_offline", ""),
                ))
            sections.append(Section(
                id=sec_data.get("id", ""),
                title=sec_data.get("title", ""),
                description=sec_data.get("description", ""),
                visibility=sec_data.get("visibility", "both"),
                steps=steps,
            ))

        fixtures_seed = [
            FixtureSeed(
                src=f.get("src", ""),
                dst=f.get("dst", ""),
            )
            for f in data.get("fixtures_seed", [])
        ]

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
            temp_dir_prefix=data.get("temp_dir_prefix", ""),
            fixtures_seed=fixtures_seed,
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
