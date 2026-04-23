"""Tests for mas.runtime.contracts.content_types — multimodal content primitives."""

import pytest
from mas.runtime.contracts.content_types import (
    Content,
    ContentPart,
    ContentPartType,
    content_to_api,
    content_to_str,
    estimate_content_tokens,
    is_multimodal,
    make_multimodal,
    merge_content,
    normalize_content,
    strip_non_text,
)


# ---------------------------------------------------------------------------
# ContentPart construction
# ---------------------------------------------------------------------------

class TestContentPart:
    def test_text_part(self):
        p = ContentPart.text_part("hello")
        assert p.type == "text"
        assert p.text == "hello"
        d = p.to_dict()
        assert d == {"type": "text", "text": "hello"}

    def test_image_url_part_default_detail(self):
        p = ContentPart.image_url_part("https://example.com/img.png")
        assert p.type == "image_url"
        d = p.to_dict()
        assert d["type"] == "image_url"
        assert d["image_url"]["url"] == "https://example.com/img.png"
        assert d["image_url"]["detail"] == "auto"

    def test_image_url_part_custom_detail(self):
        p = ContentPart.image_url_part("https://x.com/a.jpg", detail="high")
        d = p.to_dict()
        assert d["image_url"]["detail"] == "high"

    def test_audio_part(self):
        p = ContentPart.audio_part("base64data", fmt="mp3")
        assert p.type == "input_audio"
        d = p.to_dict()
        assert d["type"] == "input_audio"
        assert d["input_audio"]["data"] == "base64data"
        assert d["input_audio"]["format"] == "mp3"

    def test_file_part(self):
        p = ContentPart.file_part("file-1234", filename="report.pdf")
        assert p.type == "file"
        d = p.to_dict()
        assert d["type"] == "file"


# ---------------------------------------------------------------------------
# normalize_content
# ---------------------------------------------------------------------------

class TestNormalizeContent:
    def test_string_stays_string(self):
        assert normalize_content("hello") == "hello"

    def test_empty_string(self):
        assert normalize_content("") == ""

    def test_none_becomes_empty_string(self):
        assert normalize_content(None) == ""

    def test_list_passthrough(self):
        parts = [ContentPart.text_part("hi")]
        assert normalize_content(parts) is parts


# ---------------------------------------------------------------------------
# content_to_api
# ---------------------------------------------------------------------------

class TestContentToApi:
    def test_string_passthrough(self):
        assert content_to_api("hello") == "hello"

    def test_list_of_content_parts(self):
        parts = [ContentPart.text_part("describe"), ContentPart.image_url_part("http://x.com/i.png")]
        result = content_to_api(parts)
        assert isinstance(result, list)
        assert len(result) == 2
        assert result[0] == {"type": "text", "text": "describe"}
        assert result[1]["type"] == "image_url"

    def test_already_dict_list(self):
        raw = [{"type": "text", "text": "hi"}]
        result = content_to_api(raw)
        assert result == raw


# ---------------------------------------------------------------------------
# content_to_str
# ---------------------------------------------------------------------------

class TestContentToStr:
    def test_string(self):
        assert content_to_str("hello") == "hello"

    def test_list_extracts_text(self):
        parts = [ContentPart.text_part("part1"), ContentPart.image_url_part("http://x.com/i.png"), ContentPart.text_part("part2")]
        result = content_to_str(parts)
        assert "part1" in result
        assert "part2" in result

    def test_empty_list(self):
        assert content_to_str([]) == ""


# ---------------------------------------------------------------------------
# estimate_content_tokens
# ---------------------------------------------------------------------------

class TestEstimateContentTokens:
    def test_string_tokens(self):
        text = "a" * 400
        assert estimate_content_tokens(text) == 100  # 400 / 4

    def test_image_low_detail(self):
        p = ContentPart.image_url_part("http://x.com/i.png", detail="low")
        tokens = estimate_content_tokens([p])
        assert tokens == 85

    def test_image_high_detail(self):
        p = ContentPart.image_url_part("http://x.com/i.png", detail="high")
        tokens = estimate_content_tokens([p])
        assert tokens == 765

    def test_mixed_content(self):
        parts = [ContentPart.text_part("a" * 400), ContentPart.image_url_part("http://x.com/i.png")]
        tokens = estimate_content_tokens(parts)
        # 100 (text) + 765 (image auto=high)
        assert tokens == 865


# ---------------------------------------------------------------------------
# is_multimodal / strip_non_text
# ---------------------------------------------------------------------------

class TestMultimodalHelpers:
    def test_string_not_multimodal(self):
        assert is_multimodal("hello") is False

    def test_text_only_list_not_multimodal(self):
        assert is_multimodal([ContentPart.text_part("hi")]) is False

    def test_image_is_multimodal(self):
        assert is_multimodal([ContentPart.text_part("hi"), ContentPart.image_url_part("http://x.com/i.png")]) is True

    def test_strip_non_text_string(self):
        assert strip_non_text("hello") == "hello"

    def test_strip_non_text_removes_images(self):
        parts = [ContentPart.text_part("hello"), ContentPart.image_url_part("http://x.com/i.png"), ContentPart.text_part("world")]
        result = strip_non_text(parts)
        assert isinstance(result, str)
        assert "hello" in result
        assert "world" in result


# ---------------------------------------------------------------------------
# make_multimodal
# ---------------------------------------------------------------------------

class TestMakeMultimodal:
    def test_string_with_image(self):
        img_part = ContentPart.image_url_part("http://x.com/i.png")
        result = make_multimodal("describe this", [img_part])
        assert isinstance(result, list)
        assert len(result) == 2
        assert result[0].type == "text"
        assert result[1].type == "image_url"

    def test_string_without_attachments(self):
        result = make_multimodal("just text", [])
        assert result == "just text"


# ---------------------------------------------------------------------------
# merge_content
# ---------------------------------------------------------------------------

class TestMergeContent:
    def test_str_str(self):
        result = merge_content("hello", "world")
        assert result == "hello\n\nworld"

    def test_str_list(self):
        parts = [ContentPart.image_url_part("http://x.com/i.png")]
        result = merge_content("hello", parts)
        assert isinstance(result, list)
        assert len(result) == 2  # text + image

    def test_list_str(self):
        parts = [ContentPart.image_url_part("http://x.com/i.png")]
        result = merge_content(parts, "hello")
        assert isinstance(result, list)
        assert len(result) == 2

    def test_list_list(self):
        a = [ContentPart.text_part("a")]
        b = [ContentPart.image_url_part("http://x.com/i.png")]
        result = merge_content(a, b)
        assert isinstance(result, list)
        assert len(result) == 2

    def test_empty_merge(self):
        result = merge_content("", "hello")
        assert "hello" in str(result)
