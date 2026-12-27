"""Unit tests for core text utilities."""

import pytest

from internnexus_core.text import (
    clean_text_for_embedding,
    embedding_input_hash,
    job_embedding_text,
    validate_http_url,
)


class TestCleanTextForEmbedding:
    """Test suite for clean_text_for_embedding function."""

    def test_empty_text(self):
        result = clean_text_for_embedding("")
        assert result == ""

    def test_none_text(self):
        result = clean_text_for_embedding(None)
        assert result == ""

    def test_removes_html_tags(self):
        text = "<p>This is a <strong>test</strong> with <em>HTML</em>.</p>"
        result = clean_text_for_embedding(text)
        assert "<p>" not in result
        assert "<strong>" not in result
        assert result == "This is a test with HTML ."

    def test_removes_html_entities(self):
        text = "Test &amp; example with &lt;tags&gt; and &nbsp;space"
        result = clean_text_for_embedding(text)
        assert "&amp;" not in result
        assert "&lt;" not in result
        assert "&gt;" not in result
        assert "&nbsp;" not in result

    def test_normalizes_whitespace(self):
        text = "This    has    too    much   whitespace\n\nand\t\ttabs"
        result = clean_text_for_embedding(text)
        assert "  " not in result
        assert result == "This has too much whitespace and tabs"

    def test_ascii_text_limit(self):
        text = "x" * 10000
        result = clean_text_for_embedding(text, max_chars_ascii=1000, max_chars_unicode=500)
        assert len(result) == 1000

    def test_unicode_text_limit(self):
        text = "日本語" * 1000
        result = clean_text_for_embedding(text, max_chars_ascii=6000, max_chars_unicode=100)
        assert len(result) == 100

    def test_mixed_text_uses_ascii_limit(self):
        text = "English text with a few unicode chars: café résumé and more trailing ASCII words"
        result = clean_text_for_embedding(text, max_chars_ascii=50, max_chars_unicode=10)
        assert len(result) == 50
        assert result == text[:50]

    def test_removes_markdown_code_fences(self):
        text = "```python\ndef hello():\n    print('hi')\n```\n```\nplain\n``````"
        result = clean_text_for_embedding(text)
        assert "```" not in result
        assert "def hello()" in result
        assert "plain" in result

    def test_trims_whitespace(self):
        result = clean_text_for_embedding("   surrounded by spaces   ")
        assert result == "surrounded by spaces"

    def test_complex_html_document(self):
        text = """
        <html>
            <body>
                <h1>Job Title</h1>
                <p>Description with <strong>bold</strong> text.
                And <a href="link">a link</a>.</p>
            </body>
        </html>
        """
        result = clean_text_for_embedding(text)
        assert "<" not in result
        assert ">" not in result
        assert "Job Title" in result
        assert "Description with bold text" in result
        assert "a link" in result

    def test_handles_special_characters(self):
        result = clean_text_for_embedding(
            "C++ developer with C# experience. Knowledge of SQL/NoSQL."
        )
        assert "C++" in result
        assert "C#" in result
        assert "SQL/NoSQL" in result


def test_job_embedding_text_puts_title_before_description():
    assert job_embedding_text("Backend Engineer", "Build APIs") == "Backend Engineer\n\nBuild APIs"


def test_job_embedding_text_without_title_is_the_description():
    assert job_embedding_text(None, "Build APIs") == "Build APIs"
    assert job_embedding_text("   ", "Build APIs") == "Build APIs"


def test_job_embedding_text_hash_changes_with_the_title():
    same_description = "Build APIs"
    assert embedding_input_hash(job_embedding_text("Backend Engineer", same_description)) != embedding_input_hash(
        job_embedding_text("Data Engineer", same_description)
    )


class TestStripTagsLinear:
    """The tag stripper must match the old regex exactly and never go quadratic."""

    def test_matches_reference_regex(self):
        import random
        import re

        from internnexus_core.text import _strip_tags

        rng = random.Random(7)
        alphabet = "<>a b/\n"
        for _ in range(3000):
            sample = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 40)))
            assert _strip_tags(sample) == re.sub(r"<[^>]+>", " ", sample), repr(sample)

    def test_unclosed_brackets_are_linear(self):
        import time

        started = time.perf_counter()
        result = clean_text_for_embedding("<" * 1_000_000)
        elapsed = time.perf_counter() - started

        assert result == "<" * 6000
        # The regex took minutes on this input; allow generous CI headroom.
        assert elapsed < 2.0

    def test_spaced_unclosed_brackets_are_linear(self):
        import time

        started = time.perf_counter()
        clean_text_for_embedding("< word " * 150_000)
        assert time.perf_counter() - started < 2.0


class TestValidateHttpUrl:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("https://boards.greenhouse.io/acme/jobs/1", "https://boards.greenhouse.io/acme/jobs/1"),
            ("http://example.com/job", "http://example.com/job"),
            ("HTTPS://Example.com/Job", "HTTPS://Example.com/Job"),
            ("  https://example.com/job  ", "https://example.com/job"),
        ],
    )
    def test_accepts_valid_http_and_https_urls(self, raw: str, expected: str):
        assert validate_http_url(raw) == expected

    @pytest.mark.parametrize("raw", ["", "   ", "\t\n"])
    def test_rejects_empty_and_whitespace(self, raw: str):
        with pytest.raises(ValueError, match="URL must not be empty"):
            validate_http_url(raw)
        with pytest.raises(ValueError, match="apply_url must not be empty"):
            validate_http_url(raw, field_name="apply_url")

    @pytest.mark.parametrize(
        "raw",
        [
            "javascript:alert(1)",
            "JavaScript:alert(1)",
            "data:text/html,<script>alert(1)</script>",
            "file:///etc/passwd",
            "vbscript:msgbox(1)",
            "ftp://example.com/job",
            "//example.com/job",
            "example.com/job",
            "/jobs/123",
            "https://",
            "http://",
            "https:/relative",
            "http:///path",
            " javascript:alert(1) ",
        ],
    )
    def test_rejects_non_http_and_hostless_urls(self, raw: str):
        with pytest.raises(ValueError, match="URL must be an http or https URL"):
            validate_http_url(raw)
        with pytest.raises(ValueError, match="apply_url must be an http or https URL"):
            validate_http_url(raw, field_name="apply_url")
