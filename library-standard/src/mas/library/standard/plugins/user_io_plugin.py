"""User I/O Plugin.

Abstractions for different user interaction modalities (CLI, API, GUI).

Hooks:
- None (provides I/O methods)

Example:
    # CLI mode
    cli = CLIUserIOPlugin()
    user_input = cli.get_user_input("Enter your query")
    cli.send_user_output("Processing...", "info")
    
    # API mode
    api = APIUserIOPlugin()
    api.set_input("User's API request")
    result = api.get_user_input()
"""

from typing import Any, Optional

from mas.runtime.contracts.sensor_contract import SensorContract, SensorEvent


class UserIOPlugin(SensorContract):
    """Base class for human-facing I/O.

    ``UserIOPlugin`` is a **SensorContract** whose signal source is a
    human communicating over some channel (CLI, WebChat, API, voice, …).

    Modality defaults to ``"text"``; subclasses override ``get_modality()``
    for ``"voice"``, ``"image"``, etc.

    Pull model: the runtime calls ``pull()`` which delegates to the
    legacy ``get_user_input()`` for backward compatibility.  New
    implementations should override ``pull()`` directly.
    """
    """Base user I/O abstraction. Implements core IOProtocol."""
    
    async def send_message(self, target: str, content: Any, msg_type: str = "text") -> None:
        """Send message (routes to user output)."""
        self.send_user_output(f"[To {target}] {content}", "info")

    async def broadcast(self, content: Any, msg_type: str = "text") -> None:
        """Broadcast message (routes to user output)."""
        self.send_user_output(f"[Broadcast] {content}", "info")
    
    # ------------------------------------------------------------------
    # SensorContract implementation
    # ------------------------------------------------------------------

    def get_source(self) -> str:
        """Channel source identifier (override in subclasses)."""
        return "user_io"

    def get_modality(self) -> str:
        """Default modality is text. Override for voice / image."""
        return "text"

    async def pull(self) -> Optional[SensorEvent]:
        """Pull next user input as a SensorEvent.

        Delegates to the legacy sync ``get_user_input()`` for backward
        compatibility.  New implementations should override ``pull()`` directly
        using an async queue or channel handler.

        Returns ``None`` if no input is available (non-blocking check).
        """
        try:
            text = self.get_user_input("")
            if text is None:
                return None
            return SensorEvent(
                source=self.get_source(),
                modality=self.get_modality(),
                content=text,
            )
        except NotImplementedError:
            return None

    async def push_reply(self, session_id: str, content: Any) -> None:
        """Send a reply back to the user via ``send_user_output``."""
        self.send_user_output(str(content))

    async def get_input(self, timeout: float = None) -> Optional[Any]:
        """Get interactive user input (backward-compat async wrapper)."""
        return self.get_user_input("")

    # ------------------------------------------------------------------
    # Legacy sync API (kept for backward compatibility)
    # ------------------------------------------------------------------

    def get_user_input(self, prompt: str) -> str:
        """Legacy sync method for getting user input."""
        raise NotImplementedError

    def send_user_output(
        self,
        message: str,
        message_type: str = "info",
    ) -> None:
        """Legacy sync method for sending user output."""
        raise NotImplementedError



class CLIUserIOPlugin(UserIOPlugin):
    """Command-line interface for user interaction."""

    def get_source(self) -> str:
        return "cli"

    def __init__(self, **kwargs):
        """Initialize CLI User I/O.

        Args:
            **kwargs: Configuration arguments (ignored in CLI mode,
                     but allows compatibility when overriding other plugins like A2APlugin)
        """
        super().__init__()
        self.config = kwargs
        
    def get_user_input(self, prompt: str) -> str:
        """Get input from CLI.
        
        Args:
            prompt: Prompt to display
        
        Returns:
            User input from stdin
        """
        return input(f"{prompt}: ")
    
    def send_user_output(
        self,
        message: str,
        message_type: str = "info",
    ) -> None:
        """Send output to CLI.
        
        Args:
            message: Message to display
            message_type: Type of message
        """
        icons = {
            "info": "ℹ️",
            "warning": "⚠️",
            "error": "❌",
            "success": "✅",
        }
        
        icon = icons.get(message_type, "•")
        print(f"{icon} {message}")

    # Local Communication Facade
    # This aligns user/agent I/O under a single protocol
    
    async def broadcast(self, content: Any) -> None:
        """Simulate broadcasting a message (prints to user)."""
        self.send_user_output(f"[Broadcast] {content}", "info")

    async def send_message(self, recipient: str, content: Any) -> None:
        """Simulate sending a message (prints to user)."""
        self.send_user_output(f"[To {recipient}] {content}", "info")



class APIUserIOPlugin(UserIOPlugin):
    """REST API interface for user interaction.

    For job-based or request-response patterns.
    """

    def get_source(self) -> str:
        return "api"

    def __init__(self):
        """Initialize API I/O."""
        super().__init__()
        self._api_user_input: Optional[str] = None
        self._api_outputs: list = []
    
    def set_input(self, user_input: str) -> None:
        """Set input (from API request).
        
        Args:
            user_input: User's input from API
        """
        self._api_user_input = user_input
    
    def get_user_input(self, prompt: str = "") -> str:
        """Get input from API (already set).
        
        Args:
            prompt: Ignored in API mode
        
        Returns:
            User input from API request
        """
        if self._api_user_input is None:
            raise RuntimeError(
                "API user input not set. "
                "Call set_input() before get_user_input()."
            )
        
        return self._api_user_input
    
    def send_user_output(
        self,
        message: str,
        message_type: str = "info",
    ) -> None:
        """Send output (buffer for API response).
        
        Args:
            message: Message to send
            message_type: Type of message
        """
        self._api_outputs.append({
            "message": message,
            "type": message_type,
        })
    
    def get_outputs(self) -> list:
        """Get buffered outputs for API response.
        
        Returns:
            List of output messages
        """
        return self._api_outputs


class GUIUserIOPlugin(UserIOPlugin):
    """GUI interface for user interaction.
    
    Placeholder for future GUI integration.
    """
    
    def get_user_input(self, prompt: str) -> str:
        """Get input from GUI.
        
        Args:
            prompt: Prompt to display
        
        Returns:
            User input
        """
        raise NotImplementedError("GUI not yet implemented")
    
    def send_user_output(
        self,
        message: str,
        message_type: str = "info",
    ) -> None:
        """Send output to GUI.
        
        Args:
            message: Message to display
            message_type: Type of message
        """
        raise NotImplementedError("GUI not yet implemented")
