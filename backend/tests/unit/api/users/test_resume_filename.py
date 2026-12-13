from __future__ import annotations

from app.api.users.resume import _truncate_filename


def test_short_filename_unchanged() -> None:
    assert _truncate_filename("cv.pdf") == "cv.pdf"


def test_long_filename_truncated_preserving_extension() -> None:
    result = _truncate_filename("a" * 400 + ".pdf")
    assert len(result) == 255
    assert result.endswith(".pdf")


def test_long_filename_without_dot_is_cut() -> None:
    assert len(_truncate_filename("b" * 400)) == 255
