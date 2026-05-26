"""CLI renderer — terminal-based tutorial playback with rich formatting."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional

import click

from mas.lab.tutorial.engine import EngineState, StepResult, TutorialEngine
from mas.lab.tutorial.schema import Scenario, Section, Step, StepType


def _style_step_type(step_type: StepType) -> str:
    """Return a colored badge for the step type."""
    colors = {
        StepType.NARRATIVE: "blue",
        StepType.SLIDE: "magenta",
        StepType.COMMAND: "green",
        StepType.ARTIFACT: "yellow",
        StepType.CODE: "cyan",
        StepType.ANIMATION: "bright_magenta",
        StepType.CHECKPOINT: "red",
    }
    return click.style(f"[{step_type.value}]", fg=colors.get(step_type, "white"))


class CLIRenderer:
    """Renders the tutorial in a terminal with interactive navigation."""

    def __init__(self, engine: TutorialEngine, *, auto_advance: bool = False):
        self.engine = engine
        self.auto_advance = auto_advance
        engine.on_step_start = self._on_step_start
        engine.on_step_complete = self._on_step_complete
        engine.on_section_enter = self._on_section_enter

    def run(self) -> None:
        """Main interactive loop."""
        self._print_header()
        self._print_outline()
        click.echo()

        while True:
            current = self.engine.current_step()
            if current is None:
                self._print_complete()
                break

            if self.engine.state.paused:
                self._wait_for_user("Press Enter to continue (or 'q' to quit)...")
                self.engine.resume()
                continue

            result = self.engine.next()
            if result is None:
                break

            if not self.auto_advance:
                action = self._prompt_navigation()
                if action == "q":
                    break
                elif action == "s":
                    self.engine.skip()
                elif action == "p":
                    self.engine.prev()
                    self.engine.prev()  # Go back 2 (we already advanced)
                elif action == "o":
                    self._print_outline()
                elif action.isdigit():
                    self.engine.goto(int(action))

    def _print_header(self) -> None:
        click.echo()
        click.echo(click.style("=" * 70, fg="bright_white"))
        click.echo(click.style(f"  {self.engine.scenario.title}", fg="bright_white", bold=True))
        if self.engine.scenario.description:
            click.echo(click.style(f"  {self.engine.scenario.description}", dim=True))
        click.echo(click.style("=" * 70, fg="bright_white"))
        click.echo(f"  Steps: {self.engine.state.total_steps} | "
                   f"Duration: ~{self.engine.scenario.estimated_duration_min} min")

    def _print_outline(self) -> None:
        click.echo()
        click.echo(click.style("  Outline:", bold=True))
        for sec in self.engine.outline():
            marker = "→" if sec["start_index"] == self.engine.state.current_index else " "
            click.echo(f"  {marker} {sec['id']}. {sec['title']} ({sec['step_count']} steps)")

    def _on_section_enter(self, section: Section) -> None:
        click.echo()
        click.echo(click.style(f"━━━ § {section.id}: {section.title} ━━━", fg="bright_cyan", bold=True))
        if section.description:
            click.echo(click.style(f"    {section.description}", dim=True))

    def _on_step_start(self, section: Section, step: Step, index: int) -> None:
        progress = f"[{index + 1}/{self.engine.state.total_steps}]"
        click.echo()
        click.echo(
            f"  {click.style(progress, dim=True)} "
            f"{_style_step_type(step.type)} "
            f"{click.style(step.title, bold=True) if step.title else ''}"
        )

    def _on_step_complete(self, result: StepResult) -> None:
        step = result.step

        if step.type == StepType.NARRATIVE:
            # Render markdown as indented text
            for line in result.output.splitlines():
                click.echo(f"    {line}")

        elif step.type == StepType.SLIDE:
            click.echo(click.style("    ┌" + "─" * 60 + "┐", dim=True))
            for line in result.output.splitlines():
                click.echo(click.style(f"    │ ", dim=True) + f"{line}")
            click.echo(click.style("    └" + "─" * 60 + "┘", dim=True))

        elif step.type == StepType.COMMAND:
            click.echo(click.style(f"    $ {step.command}", fg="green"))
            if result.cached:
                click.echo(click.style("    (cached)", dim=True))
            if result.output:
                for line in result.output.splitlines()[:30]:
                    click.echo(f"      {line}")
                if len(result.output.splitlines()) > 30:
                    click.echo(click.style(f"      ... ({len(result.output.splitlines()) - 30} more lines)", dim=True))
            if result.error:
                click.echo(click.style(f"    ERROR: {result.error}", fg="red"))

        elif step.type == StepType.ARTIFACT:
            click.echo(click.style(f"    📄 {step.artifact_path} ({step.artifact_type})", fg="yellow"))
            if result.output:
                for line in result.output.splitlines()[:20]:
                    click.echo(f"      {line}")

        elif step.type == StepType.CODE:
            click.echo(click.style(f"    ```{step.language}", dim=True))
            for line in step.content.splitlines():
                click.echo(f"    {line}")
            click.echo(click.style("    ```", dim=True))

        elif step.type == StepType.CHECKPOINT:
            click.echo(click.style("    ⏸  CHECKPOINT — pausing here", fg="red", bold=True))

    def _prompt_navigation(self) -> str:
        """Prompt user for navigation action."""
        click.echo()
        hint = click.style("  [Enter]=next  [s]=skip  [p]=prev  [o]=outline  [N]=jump  [q]=quit", dim=True)
        click.echo(hint)
        try:
            action = click.prompt("", default="", show_default=False, prompt_suffix="  > ")
            return action.strip().lower()
        except (EOFError, KeyboardInterrupt):
            return "q"

    def _wait_for_user(self, msg: str) -> None:
        click.echo(click.style(f"    {msg}", fg="yellow"))
        try:
            input()
        except (EOFError, KeyboardInterrupt):
            pass

    def _print_complete(self) -> None:
        click.echo()
        click.echo(click.style("=" * 70, fg="bright_green"))
        click.echo(click.style("  ✓ Tutorial complete!", fg="bright_green", bold=True))
        click.echo(click.style("=" * 70, fg="bright_green"))
        click.echo()
