"""Content types — polymorphic content for multimodal messages.

The OpenAI chat completion API supports two content formats:

1. **Text-only** (backwards-compatible):
   ``{"role": "user", "content": "Hello"}``

2. **Multimodal** (content parts array):
   ``{"role": "user", "content": [{"type": "text", "text": "Analyse this:"}, {"type": "image_url", ...}]}``

This module provides:
- ``ContentPart`` — a single part of a multimodal content array
- ``Content`` — type alias ``str | List[ContentPart]``
- Helper functions for normalizing, converting, and introspecting content

Design Principle
────────────────
**Text-only content stays as ``str``.**  The multimodal list form is used
ONLY when non-text parts are present.  This ensures zero overhead for
text-only applications and full compatibility with existing code that does
``isinstance(content, str)`` or ``len(content) // 4``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Literal, Optional, Sequence, Union


# ---------------------------------------------------------------------------
# Content part — one element in a multimodal content array
# ---------------------------------------------------------------------------

ContentPartType = Literal["text", "image_url", "image_file", "input_audio", "file"]


@dataclass
class ContentPart:
    """One element of a multimodal content array.

    Mirrors the OpenAI content part schema:
    - ``{"type": "text", "text": "..."}``
    - ``{"type": "image_url", "image_url": {"url": "...", "detail": "auto"}}``
    - ``{"type": "image_file", "image_file": {"file_id": "..."}}``
    - ``{"type": "input_audio", "input_audio": {"data": "base64...", "format": "wav"}}``
    - ``{"type": "file", "file": {"file_id": "...", "filename": "..."}}``
    """

    type: ContentPartType = "text"
    text: Optional[str] = None

    # Image
    image_url: Optional[Dict[str, str]] = None      # {"url": "...", "detail": "auto|low|high"}
    image_file: Optional[Dict[str, str]] = None      # {"file_id": "..."}

    # Audio
    input_audio: Optional[Dict[str, str]] = None     # {"data": "base64...", "format": "wav|mp3"}

    # File (PDFs, etc.)
    file: Optional[Dict[str, str]] = None            # {"file_id": "...", "filename": "..."}

    # Metadata (not sent to LLM — for pipeline tracking)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """Convert to OpenAI API format."""
        d: Dict[str, Any] = {"type": self.type}
        if self.type == "text":
            d["text"] = self.text or ""
        elif self.type == "image_url" and self.image_url:
            d["image_url"] = self.image_url
        elif self.type == "image_file" and self.image_file:
            d["image_file"] = self.image_file
        elif self.type == "input_audio" and self.input_audio:
            d["input_audio"] = self.input_audio
        elif self.type == "file" and self.file:
            d["file"] = self.file
        return d

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "ContentPart":
        """Parse from OpenAI API format."""
        return cls(
            type=d.get("type", "text"),
            text=d.get("text"),
            image_url=d.get("image_url"),
            image_file=d.get("image_file"),
            input_audio=d.get("input_audio"),
            file=d.get("file"),
            metadata=d.get("metadata", {}),
        )

    @classmethod
    def text_part(cls, text: str) -> "ContentPart":
        """Create a text content part."""
        return cls(type="text", text=text)

    @classmethod
    def image_url_part(
        cls, url: str, detail: str = "auto"
    ) -> "ContentPart":
        """Create an image URL content part (URL or base64 data URI)."""
        return cls(type="image_url", image_url={"url": url, "detail": detail})

    @classmethod
    def audio_part(cls, data: str, fmt: str = "wav") -> "ContentPart":
        """Create an audio content part from base64 data."""
        return cls(type="input_audio", input_audio={"data": data, "format": fmt})

    @classmethod
    def file_part(cls, file_id: str, filename: str = "") -> "ContentPart":
        """Create a file content part."""
        return cls(type="file", file={"file_id": file_id, "filename": filename})


# ---------------------------------------------------------------------------
# Content — the polymorphic type alias
# ---------------------------------------------------------------------------

Content = Union[str, List[ContentPart]]
"""Polymorphic message content: ``str`` for text-only, ``List[ContentPart]``
for multimodal.  Every place in the runtime that stores message content
should accept this type."""


# ---------------------------------------------------------------------------
# Helper functions
# ---------------------------------------------------------------------------


def normalize_content(content: Any) -> Content:
    """Normalize any content value to the canonical ``Content`` type.

    Rules:
    - ``str`` → returned as-is (text-only fast path)
    - ``list`` of dicts → parsed as ContentPart dicts
    - ``list`` of ContentPart → returned as-is
    - ``None`` → ``""``
    - anything else → ``str(value)``

    This function NEVER wraps a plain string in a list — text stays as ``str``.
    """
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        if not content:
            return ""
        if isinstance(content[0], ContentPart):
            return content
        if isinstance(content[0], dict):
            return [ContentPart.from_dict(d) for d in content]
    return str(content)


def content_to_api(content: Content) -> Any:
    """Convert ``Content`` to the OpenAI API message format.

    - ``str`` → ``str`` (the API accepts this directly)
    - ``List[ContentPart]`` → ``list[dict]`` (the multimodal array format)

    This is used right before sending to the LLM.
    """
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return [p.to_dict() if isinstance(p, ContentPart) else p for p in content]
    return str(content)


def content_to_str(content: Content) -> str:
    """Extract the text portion of any content value.

    For multimodal content, concatenates all text parts and adds
    placeholder markers for non-text parts.

    Used for:
    - Token estimation
    - Logging
    - Fallback when a model doesn't support vision
    """
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for p in content:
            if isinstance(p, ContentPart):
                if p.type == "text" and p.text:
                    parts.append(p.text)
                else:
                    parts.append(f"[{p.type}]")
            elif isinstance(p, dict):
                if p.get("type") == "text":
                    parts.append(p.get("text", ""))
                else:
                    parts.append(f"[{p.get('type', 'unknown')}]")
        return " ".join(parts) if parts else ""
    return str(content)


def estimate_content_tokens(content: Content) -> int:
    """Estimate token count for any content type.

    Text: ``len(text) // 4`` (standard heuristic).
    Images: ~85 tokens for low detail, ~765 for high detail (OpenAI estimate).
    Audio: ~25 tokens per second (estimated from whisper tokenization).
    """
    if isinstance(content, str):
        return len(content) // 4

    total = 0
    for part in content:
        if isinstance(part, ContentPart):
            if part.type == "text":
                total += len(part.text or "") // 4
            elif part.type in ("image_url", "image_file"):
                detail = "auto"
                if part.image_url:
                    detail = part.image_url.get("detail", "auto")
                total += 85 if detail == "low" else 765
            elif part.type == "input_audio":
                # Rough: 25 tokens/sec, assume 5 sec average
                total += 125
            elif part.type == "file":
                total += 500  # rough estimate for document
        elif isinstance(part, dict):
            if part.get("type") == "text":
                total += len(part.get("text", "")) // 4
            elif part.get("type") in ("image_url", "image_file"):
                detail = (part.get("image_url") or {}).get("detail", "auto")
                total += 85 if detail == "low" else 765
            else:
                total += 100
    return total


def is_multimodal(content: Content) -> bool:
    """Check if content contains non-text parts."""
    if isinstance(content, str):
        return False
    if isinstance(content, list):
        for part in content:
            if isinstance(part, ContentPart):
                if part.type != "text":
                    return True
            elif isinstance(part, dict):
                if part.get("type") != "text":
                    return True
    return False


def strip_non_text(content: Content) -> str:
    """Strip non-text parts, returning only the text content.

    Used as a fallback when a model doesn't support multimodal input.
    """
    return content_to_str(content) if isinstance(content, list) else content


def make_multimodal(text: str, parts: Sequence[ContentPart]) -> Content:
    """Combine text with additional content parts.

    If ``parts`` is empty, returns the plain string (text-only fast path).
    Otherwise, returns a ContentPart list with text first, then the extra parts.
    """
    if not parts:
        return text
    result: List[ContentPart] = [ContentPart.text_part(text)]
    result.extend(parts)
    return result


def merge_content(a: Content, b: Content, separator: str = "\n\n") -> Content:
    """Merge two content values.

    - str + str → concatenated str
    - str + list → text part prepended to list
    - list + str → text part appended to list
    - list + list → concatenated lists
    """
    a_is_str = isinstance(a, str)
    b_is_str = isinstance(b, str)

    if a_is_str and b_is_str:
        return f"{a}{separator}{b}" if a and b else a or b

    # At least one is multimodal — convert both to parts
    a_parts = [ContentPart.text_part(a)] if a_is_str and a else (a if isinstance(a, list) else [])
    b_parts = [ContentPart.text_part(b)] if b_is_str and b else (b if isinstance(b, list) else [])

    combined = list(a_parts) + list(b_parts)
    # If result is all text parts, collapse back to str
    if all(isinstance(p, ContentPart) and p.type == "text" for p in combined):
        texts = [p.text or "" for p in combined if isinstance(p, ContentPart)]
        return separator.join(t for t in texts if t)

    return combined
