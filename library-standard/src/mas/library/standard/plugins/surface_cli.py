"""CLI surface adapter — terminal stdin/stdout interface.

A concrete ``SurfaceAdapter`` implementation that reads from stdin and
writes to stdout, proving the surface adapter pattern works end-to-end.

Usage::

    from mas.library.standard.plugins.surface_cli import CLISurfaceAdapter

    adapter = CLISurfaceAdapter(prompt_prefix="agent> ")
    adapter.start()   # enters REPL loop
    adapter.stop()    # clean shutdown

Or as a plugin registered in agent.yaml::

    plugins:
      - module_path: mas.runtime.plugins.surface_cli
        class_name: CLISurfaceAdapter
        params:
          prompt_prefix: "agent> "
"""
from __future__ import annotations

import logging
import sys
import time
from typing import Any, Dict, Optional

from mas.runtime.contracts.surface_contract import SurfaceAdapter, SurfaceEnvelope
from mas.runtime.contracts.content_types import Content, ContentPart, content_to_str, make_multimodal

logger = logging.getLogger(__name__)


class CLISurfaceAdapter(SurfaceAdapter):
    """Terminal (stdin/stdout) surface adapter.

    Translates CLI input/output into the standard SurfaceEnvelope format
    so the agent pipeline treats it identically to a Slack message, HTTP
    request, or any other surface.

    Parameters
    ----------
    prompt_prefix:
        Prefix shown before the input prompt (default: ``"> "``).
    output_prefix:
        Prefix shown before agent responses (default: ``"agent: "``).
    session_id:
        Fixed session ID for the CLI session (default: ``"cli:default"``).
    exit_commands:
        Set of commands that terminate the REPL (default: ``{"exit", "quit", "bye"}``).
    output_stream:
        Writable file object for output (default: ``sys.stdout``).
    input_stream:
        Readable file object for input (default: ``sys.stdin``).
    """

    contract_id = "surface"

    def __init__(
        self,
        prompt_prefix: str = "> ",
        output_prefix: str = "agent: ",
        session_id: str = "cli:default",
        exit_commands: Optional[set] = None,
        output_stream: Any = None,
        input_stream: Any = None,
    ) -> None:
        super().__init__()
        self.prompt_prefix = prompt_prefix
        self.output_prefix = output_prefix
        self.session_id = session_id
        self.exit_commands = exit_commands or {"exit", "quit", "bye"}
        self._output = output_stream or sys.stdout
        self._input = input_stream or sys.stdin
        self._running = False
        self._handler = None  # set by attach_handler()

    @property
    def surface_type(self) -> str:
        return "cli"

    def attach_handler(self, handler: Any) -> None:
        """Attach the agent handler for processing tasks.

        Args:
            handler: Callable(task_dict) -> response_dict.
        """
        self._handler = handler

    # ------------------------------------------------------------------
    # SurfaceAdapter interface
    # ------------------------------------------------------------------

    def ingest(self, raw_event: Dict[str, Any]) -> SurfaceEnvelope:
        """Convert raw CLI input into a SurfaceEnvelope.

        Supports ``@image:path/to/file.png`` syntax to attach images.
        Multiple attachments can be included alongside text.

        Args:
            raw_event: Dict with at least ``{"text": "user input"}``.

        Returns:
            Normalized SurfaceEnvelope.
        """
        text = raw_event.get("text", "")
        content: Content = text
        attachments: list = raw_event.get("attachments", [])

        # Parse @image:path inline references
        if "@image:" in text:
            import re
            parts_list = []
            remaining = text
            for match in re.finditer(r"@image:(\S+)", text):
                before = remaining[:remaining.index(match.group(0))]
                if before.strip():
                    parts_list.append(ContentPart.text_part(before.strip()))
                parts_list.append(ContentPart.image_url_part(match.group(1)))
                remaining = remaining[remaining.index(match.group(0)) + len(match.group(0)):]
            if remaining.strip():
                parts_list.append(ContentPart.text_part(remaining.strip()))
            if parts_list:
                content = parts_list

        return SurfaceEnvelope(
            surface_type="cli",
            channel_id="terminal",
            sender_id="user",
            thread_id=self.session_id,
            content=content,
            attachments=attachments,
            metadata={
                "timestamp": time.time(),
                "source": "stdin",
            },
        )

    def deliver(self, envelope: SurfaceEnvelope, response: Dict[str, Any]) -> Any:
        """Write agent response to stdout.

        Args:
            envelope: The inbound envelope (for context).
            response: Agent response dict (must contain ``"content"``).

        Returns:
            The content string that was written.
        """
        content = response.get("content", "")
        text = content_to_str(content) if not isinstance(content, str) else content
        if text:
            self._output.write(f"{self.output_prefix}{text}\n")
            self._output.flush()
        return text

    def start(self) -> None:
        """Start the CLI REPL loop.

        Blocks until the user types an exit command or sends EOF (Ctrl+D).
        Requires ``attach_handler()`` to have been called first.
        """
        if self._handler is None:
            raise RuntimeError(
                "CLISurfaceAdapter.start() called without a handler. "
                "Call attach_handler(fn) first."
            )

        self._running = True
        logger.info("[cli-surface] Starting CLI REPL (type 'exit' to quit)")

        while self._running:
            try:
                user_input = self._read_input()
            except (EOFError, KeyboardInterrupt):
                self._output.write("\n")
                break

            if not user_input:
                continue

            if user_input.strip().lower() in self.exit_commands:
                self._output.write("Goodbye.\n")
                self._output.flush()
                break

            # Ingest → process → deliver
            envelope = self.ingest({"text": user_input})
            try:
                response = self._handler({
                    "prompt": envelope.content,
                    "session_id": self.session_id,
                    "source": "cli",
                    "metadata": envelope.metadata,
                })
                self.deliver(envelope, response)
            except Exception as e:
                self._output.write(f"Error: {e}\n")
                self._output.flush()
                logger.exception("[cli-surface] Handler error")

        self._running = False

    def stop(self) -> None:
        """Signal the REPL to stop after the current iteration."""
        self._running = False
        logger.info("[cli-surface] Stop requested")

    # ------------------------------------------------------------------
    # Hook handler — intercept user_output for CLI delivery
    # ------------------------------------------------------------------

    def on_user_output(self, data: Any, **context: Any) -> Any:
        """Intercept user_output events targeted at the CLI surface."""
        surface = context.get("surface_type", "")
        if surface == "cli" or not surface:
            # Default: if no surface specified, CLI claims it
            if isinstance(data, str) and data.strip():
                self._output.write(f"{self.output_prefix}{data}\n")
                self._output.flush()
        return data

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _read_input(self) -> str:
        """Read a line from the input stream."""
        if self._input is sys.stdin and self._input.isatty():
            self._output.write(self.prompt_prefix)
            self._output.flush()
        line = self._input.readline()
        if not line:
            raise EOFError
        return line.rstrip("\n")
