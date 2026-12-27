from __future__ import annotations

import pytest
from pydantic import ValidationError

from internnexus_core.jobs import JobType, WorkMode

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


class TestAdminJobUpdateRequestValidation:
    """PATCH /admin/jobs/{id} bodies must be rejected up front (422), not 500 at flush."""

    @pytest.mark.parametrize(
        "payload",
        [
            {"job_type": "contractor"},
            {"work_mode": "office"},
            {"title": None},
            {"company": None},
            {"location": None},
            {"is_active": None},
            {"job_category": "x" * 101},
        ],
    )
    def test_invalid_payloads_are_rejected(self, payload) -> None:
        from pydantic import ValidationError

        from app.schemas.admin import AdminJobUpdateRequest

        with pytest.raises(ValidationError):
            AdminJobUpdateRequest(**payload)

    def test_valid_payload_and_nullable_clears(self) -> None:
        from app.schemas.admin import AdminJobUpdateRequest

        req = AdminJobUpdateRequest(job_type="internship", work_mode="on_site", job_category=None)
        assert req.model_dump(exclude_unset=True) == {
            "job_type": JobType.internship,
            "work_mode": WorkMode.on_site,
            "job_category": None,
        }


def test_admin_job_create_and_bulk_reject_invalid_enums() -> None:
    from uuid import uuid4

    from app.schemas.admin import AdminJobBulkRequest

    with pytest.raises(ValidationError):
        AdminJobCreateRequest(**_payload("https://example.com/a"), job_type="contractor")
    with pytest.raises(ValidationError):
        AdminJobCreateRequest(**_payload("https://example.com/a"), work_mode="office")
    with pytest.raises(ValidationError):
        AdminJobBulkRequest(job_ids=[uuid4()], action="purge")
