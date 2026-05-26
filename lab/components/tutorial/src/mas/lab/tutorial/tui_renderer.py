"""TUI renderer — Textual-based rich terminal interface for tutorials.

Provides a split-pane layout:
- Left: outline/navigation tree
- Center: step content (narrative, terminal output, slides)
- Bottom: controls + progress
"""

from __future__ import annotations

from mas.lab.tutorial.engine import StepResult, TutorialEngine
from mas.lab.tutorial.schema import Section, Step, StepType


def run_tui(engine: TutorialEngine) -> None:
    """Launch the Textual TUI app."""
    try:
        from textual.app import App, ComposeResult
        from textual.containers import Horizontal, Vertical
        from textual.widgets import (
            Footer,
            Header,
            Markdown,
            Static,
            Tree,
        )
    except ImportError:
        import click
        click.echo(click.style("Error: ", fg="red") + "textual is required for TUI mode.")
        click.echo("Install with: uv add textual")
        raise SystemExit(1)

    class TutorialApp(App):
        """Interactive tutorial TUI application."""

        TITLE = engine.scenario.title
        CSS = """
        #sidebar { width: 32; background: $surface; border-right: tall $primary; }
        #content { width: 1fr; padding: 1 2; }
        #output { height: 12; background: $surface; border-top: tall $primary; padding: 1; }
        .step-badge { color: $accent; }
        """
        BINDINGS = [
            ("n", "next_step", "Next"),
            ("p", "prev_step", "Prev"),
            ("s", "skip_step", "Skip"),
            ("space", "next_step", "Next"),
            ("q", "quit", "Quit"),
        ]

        def compose(self) -> ComposeResult:
            yield Header()
            with Horizontal():
                with Vertical(id="sidebar"):
                    tree = Tree(engine.scenario.name, id="nav-tree")
                    tree.root.expand()
                    for sec in engine.outline():
                        branch = tree.root.add(f"§{sec['id']} {sec['title']}", expand=True)
                        for step in sec["steps"]:
                            branch.add_leaf(f"[{step['type']}] {step['title']}")
                    yield tree
                with Vertical(id="content"):
                    yield Static("", id="section-header")
                    yield Markdown("", id="step-content")
                    yield Static("", id="output")
            yield Footer()

        def on_mount(self) -> None:
            self._show_current()

        def action_next_step(self) -> None:
            result = engine.next()
            if result:
                self._render_result(result)
            else:
                self.query_one("#step-content", Markdown).update("# Tutorial Complete\n\nAll steps finished.")

        def action_prev_step(self) -> None:
            engine.prev()
            self._show_current()

        def action_skip_step(self) -> None:
            engine.skip()
            self._show_current()

        def _show_current(self) -> None:
            current = engine.current_step()
            if current is None:
                return
            section, _, step = current
            header = self.query_one("#section-header", Static)
            header.update(f"§{section.id}: {section.title}  [{engine.state.current_index + 1}/{engine.state.total_steps}]")
            content = self.query_one("#step-content", Markdown)
            content.update(self._step_to_markdown(step))

        def _render_result(self, result: StepResult) -> None:
            self._show_current()
            output = self.query_one("#output", Static)
            if result.step.type == StepType.COMMAND:
                text = f"$ {result.step.command}\n{result.output[:500]}"
                if result.cached:
                    text += "\n(cached)"
                output.update(text)
            elif result.error:
                output.update(f"ERROR: {result.error}")
            else:
                output.update("")

        def _step_to_markdown(self, step: Step) -> str:
            title = f"## {step.title}\n\n" if step.title else ""
            if step.type == StepType.NARRATIVE:
                return title + step.content
            elif step.type == StepType.SLIDE:
                return title + "---\n\n" + step.content + "\n\n---"
            elif step.type == StepType.COMMAND:
                return title + f"```bash\n$ {step.command}\n```"
            elif step.type == StepType.CODE:
                return title + f"```{step.language}\n{step.content}\n```"
            elif step.type == StepType.ARTIFACT:
                return title + f"*Artifact:* `{step.artifact_path}` ({step.artifact_type})"
            elif step.type == StepType.CHECKPOINT:
                return title + "**⏸ Checkpoint** — press `n` to continue"
            elif step.type == StepType.QUIZ:
                opts = "\n".join(f"- {o}" for o in (step.options or []))
                return title + step.content + "\n\n" + opts
            return title + (step.content or "")

    app = TutorialApp()
    app.run()
