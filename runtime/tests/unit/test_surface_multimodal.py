"""Tests for multimodal support in surface adapters."""

import io

import pytest
from mas.library.standard.plugins.surface.cli import CLISurfaceAdapter
from mas.library.standard.plugins.surface.websocket import WebSocketSurfaceAdapter
from mas.runtime.contracts.content_types import ContentPart, content_to_str


class TestCLISurfaceMultimodal:
    def test_ingest_plain_text(self):
        adapter = CLISurfaceAdapter()
        env = adapter.ingest({"text": "hello world"})
        assert env.content == "hello world"
        assert isinstance(env.content, str)

    def test_ingest_image_reference(self):
        adapter = CLISurfaceAdapter()
        env = adapter.ingest({"text": "describe @image:photo.png please"})
        assert isinstance(env.content, list)
        assert len(env.content) >= 2
        # Should have text + image parts
        types = [p.type for p in env.content]
        assert "text" in types
        assert "image_url" in types

    def test_ingest_multiple_images(self):
        adapter = CLISurfaceAdapter()
        env = adapter.ingest({"text": "compare @image:a.png and @image:b.png"})
        assert isinstance(env.content, list)
        image_parts = [p for p in env.content if p.type == "image_url"]
        assert len(image_parts) == 2

    def test_deliver_multimodal_response(self):
        output = io.StringIO()
        adapter = CLISurfaceAdapter(output_stream=output)
        env = adapter.ingest({"text": "test"})
        # Deliver a multimodal response (text extraction)
        parts = [ContentPart.text_part("Here is the analysis"), ContentPart.image_url_part("http://x.com/result.png")]
        adapter.deliver(env, {"content": parts})
        written = output.getvalue()
        assert "analysis" in written

    def test_deliver_plain_string(self):
        output = io.StringIO()
        adapter = CLISurfaceAdapter(output_stream=output)
        env = adapter.ingest({"text": "test"})
        adapter.deliver(env, {"content": "plain response"})
        assert "plain response" in output.getvalue()


class TestWebSocketSurfaceMultimodal:
    def test_ingest_plain_text(self):
        adapter = WebSocketSurfaceAdapter()
        env = adapter.ingest({"text": "hello", "connection_id": "c1"})
        assert env.content == "hello"
        assert isinstance(env.content, str)

    def test_ingest_with_image_attachment(self):
        adapter = WebSocketSurfaceAdapter()
        env = adapter.ingest({
            "text": "describe this",
            "attachments": [{"type": "image", "url": "http://x.com/photo.png"}],
            "connection_id": "c1",
        })
        assert isinstance(env.content, list)
        assert len(env.content) == 2  # text + image

    def test_ingest_with_audio_attachment(self):
        adapter = WebSocketSurfaceAdapter()
        env = adapter.ingest({
            "text": "transcribe",
            "attachments": [{"type": "audio", "url": "http://x.com/audio.mp3"}],
            "connection_id": "c1",
        })
        assert isinstance(env.content, list)
        types = [p.type for p in env.content]
        assert "input_audio" in types

    def test_ingest_with_file_attachment(self):
        adapter = WebSocketSurfaceAdapter()
        env = adapter.ingest({
            "text": "analyze",
            "attachments": [{"type": "file", "url": "http://x.com/doc.pdf"}],
            "connection_id": "c1",
        })
        assert isinstance(env.content, list)

    def test_ingest_no_attachments_stays_string(self):
        adapter = WebSocketSurfaceAdapter()
        env = adapter.ingest({"text": "just text", "connection_id": "c1"})
        assert isinstance(env.content, str)

    def test_attachments_preserved_in_envelope(self):
        adapter = WebSocketSurfaceAdapter()
        atts = [{"type": "image", "url": "http://x.com/img.png"}]
        env = adapter.ingest({"text": "hi", "attachments": atts, "connection_id": "c1"})
        assert env.attachments == atts
