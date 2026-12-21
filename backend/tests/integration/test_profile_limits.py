"""Length limits on the phone number and profile URLs, and rows stored before them."""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import update

from app.models import User
from tests.auth_helpers import oauth_sign_in

pytestmark = pytest.mark.integration

LONG_PHONE = "1" * 5_000
LONG_URL = "https://linkedin.com/in/" + "x" * 5_000


@pytest.fixture
async def user(client) -> dict:
    signed_in = (await oauth_sign_in(client, f"limits_{uuid4().hex[:8]}@example.com")).json()
    return {"id": signed_in["user"]["id"], "headers": {"Authorization": f"Bearer {signed_in['access_token']}"}}


@pytest.mark.parametrize(
    ("field", "accepted", "rejected"),
    [
        ("phone", "1" * 32, "1" * 33),
        ("linkedin_url", "https://linkedin.com/".ljust(2048, "x"), "https://linkedin.com/".ljust(2049, "x")),
        ("portfolio_url", "https://example.com/".ljust(2048, "x"), "https://example.com/".ljust(2049, "x")),
    ],
)
async def test_limits(client, user, field, accepted, rejected) -> None:
    async def save(value: str):
        return await client.put("/users/me", headers=user["headers"], json={field: value})

    assert (await save(accepted)).status_code == 200
    refused = await save(rejected)
    assert refused.status_code == 422
    (error,) = refused.json()["detail"]
    assert (error["type"], error["loc"]) == ("string_too_long", ["body", field])


async def test_a_profile_with_old_oversized_values_can_be_read_and_saved(client, db_session, user) -> None:
    await db_session.execute(
        update(User).where(User.id == user["id"]).values(phone=LONG_PHONE, linkedin_url=LONG_URL, portfolio_url=LONG_URL)
    )
    await db_session.commit()

    profile = await client.get("/users/me", headers=user["headers"])
    assert profile.status_code == 200
    assert profile.json()["phone"] == LONG_PHONE

    # The settings form sends every field back, changed or not.
    fields = ("phone", "linkedin_url", "portfolio_url")
    unchanged = {field: profile.json()[field] for field in fields}
    saved = await client.put("/users/me", headers=user["headers"], json={**unchanged, "bio": "New bio"})
    assert saved.status_code == 200, saved.text
    assert (saved.json()["bio"], saved.json()["phone"]) == ("New bio", LONG_PHONE)

    assert (await client.put("/users/me", headers=user["headers"], json={"phone": LONG_PHONE + "2"})).status_code == 422
    cleared = await client.put("/users/me", headers=user["headers"], json=dict.fromkeys(fields))
    assert cleared.json()["phone"] is None
