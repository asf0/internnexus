from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.schemas.admin import AdminJobCreateRequest


def _payload(apply_url: str) -> dict:
    return {
        "title": "Intern",
        "company": "Acme",
        "location": "Remote",
        "apply_url": apply_url,
        "description_text": "desc",
    }


@pytest.mark.parametrize("url", ["https://example.com/a", "http://example.com/a"])
def test_http_schemes_accepted(url: str) -> None:
    assert AdminJobCreateRequest(**_payload(url)).apply_url == url


@pytest.mark.parametrize(
    "url", ["javascript:alert(1)", "data:text/html,x", "ftp://example.com/a", "//example.com", "https://"]
)
def test_non_http_schemes_rejected(url: str) -> None:
    with pytest.raises(ValidationError):
        AdminJobCreateRequest(**_payload(url))
