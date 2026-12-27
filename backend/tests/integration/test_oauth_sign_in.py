"""OAuth account lookup: provider identity first, then case-insensitive email."""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Account, User
from app.services.users.auth_service import AuthService
from tests.auth_helpers import oauth_sign_in


def _email(prefix: str = "oauth") -> str:
    return f"{prefix}_{uuid4().hex[:8]}@example.com"


async def _provider_id(db_session, response) -> str:
    return (
        await db_session.execute(
            select(Account.provider_account_id).where(Account.user_id == response.json()["user"]["id"])
        )
    ).scalar_one()


async def _user_count(db: AsyncSession, email: str) -> int:
    return (
        await db.execute(select(func.count()).select_from(User).where(func.lower(User.email) == email.lower()))
    ).scalar_one()


@pytest.mark.integration
class TestOAuthSignIn:
    @pytest.mark.asyncio
    async def test_first_sign_in_creates_user_and_repeat_reuses_it(self, client):
        email, pid = _email(), uuid4().hex
        first = await oauth_sign_in(client, email, provider_account_id=pid)
        second = await oauth_sign_in(client, email, provider_account_id=pid)

        assert first.status_code == 200, first.text
        assert second.status_code == 200, second.text
        assert first.json()["user"]["id"] == second.json()["user"]["id"]

    @pytest.mark.asyncio
    async def test_changed_provider_email_signs_in_same_user(self, client, db_session):
        old, new, pid = _email("old"), _email("new"), uuid4().hex
        first = await oauth_sign_in(client, old, provider_account_id=pid)
        second = await oauth_sign_in(client, new, provider_account_id=pid)

        assert second.status_code == 200, second.text
        assert second.json()["user"]["id"] == first.json()["user"]["id"]
        assert second.json()["user"]["email"] == new
        assert await _user_count(db_session, old) == 0

    @pytest.mark.asyncio
    async def test_changed_email_owned_by_another_user_keeps_old_email(self, client):
        mine, other, pid = _email("mine"), _email("other"), uuid4().hex
        first = await oauth_sign_in(client, mine, provider_account_id=pid)
        taken = await oauth_sign_in(client, other)
        again = await oauth_sign_in(client, other, provider_account_id=pid)

        assert taken.status_code == 200
        assert again.status_code == 200, again.text
        assert again.json()["user"]["id"] == first.json()["user"]["id"]
        assert again.json()["user"]["email"] == mine

    @pytest.mark.asyncio
    async def test_email_case_variant_matches_existing_user(self, client, db_session):
        email, pid = _email("case"), uuid4().hex
        first = await oauth_sign_in(client, email, provider_account_id=pid)
        # The provider now reports the address in another case: same person, same user.
        second = await oauth_sign_in(
            client, email.upper().replace("@EXAMPLE.COM", "@example.com"), provider_account_id=pid
        )

        assert second.status_code == 200, second.text
        assert second.json()["user"]["id"] == first.json()["user"]["id"]
        assert await _user_count(db_session, email) == 1

    @pytest.mark.asyncio
    async def test_other_identity_with_case_variant_email_is_not_a_new_user(self, client, db_session):
        email = _email("casedup")
        await oauth_sign_in(client, email)
        second = await oauth_sign_in(client, email.upper().replace("@EXAMPLE.COM", "@example.com"))

        assert second.status_code == 409, second.text
        assert await _user_count(db_session, email) == 1

    @pytest.mark.asyncio
    async def test_second_provider_is_not_linked_by_email_alone(self, client, db_session):
        """Matching email used to link the new provider and sign the caller in as that user."""
        email = _email("multi")
        gh = await oauth_sign_in(client, email, provider="github")
        google = await oauth_sign_in(client, email, provider="google")

        assert google.status_code == 409, google.text
        assert google.json()["detail"]["code"] == "account_exists_other_provider"
        assert "access_token" not in google.text
        providers = (
            await db_session.execute(select(Account.provider).where(Account.user_id == gh.json()["user"]["id"]))
        ).scalars().all()
        assert providers == ["github"]
        # The original provider still works.
        again = await oauth_sign_in(
            client, email, provider="github", provider_account_id=await _provider_id(db_session, gh)
        )
        assert again.status_code == 200, again.text

    @pytest.mark.asyncio
    async def test_deactivated_user_cannot_sign_in(self, client, db_session):
        email, pid = _email("off"), uuid4().hex
        first = await oauth_sign_in(client, email, provider_account_id=pid)
        user = await db_session.get(User, first.json()["user"]["id"])
        user.is_deleted = True
        await db_session.commit()

        response = await oauth_sign_in(client, email, provider_account_id=pid)

        assert response.status_code == 403, response.text
        assert response.json()["detail"]["code"] == "account_deactivated"

    @pytest.mark.asyncio
    async def test_unverified_password_account_is_claimed(self, client, db_session):
        """Legacy password-registered (unverified) rows are claimed, not crashed on."""
        email = _email("legacy")
        legacy = User(email=email, hashed_password="$argon2id$stale", email_verified=False)
        db_session.add(legacy)
        await db_session.commit()

        response = await oauth_sign_in(client, email)

        assert response.status_code == 200, response.text
        assert response.json()["user"]["id"] == str(legacy.id)
        await db_session.refresh(legacy)
        assert legacy.hashed_password is None
        assert legacy.email_verified is True

    @pytest.mark.asyncio
    async def test_concurrent_first_sign_in_race_recovers(self, db_session, monkeypatch):
        """If the create loses a unique-violation race, the winner's user is reused."""
        email, pid = _email("race"), uuid4().hex
        winner = User(email=email, email_verified=True)
        db_session.add(winner)
        await db_session.flush()
        db_session.add(Account(user_id=winner.id, provider="github", provider_account_id=pid))
        await db_session.flush()

        service = AuthService(db_session)
        real_find = service._find_oauth_user
        calls = {"n": 0}

        async def blind_first_find(provider, provider_account_id, email):
            calls["n"] += 1
            if calls["n"] == 1:
                return None, False  # the racer did not see the winner's commit yet
            return await real_find(provider, provider_account_id, email)

        monkeypatch.setattr(service, "_find_oauth_user", blind_first_find)

        user, token = await service.handle_oauth_callback("github", pid, email.upper().replace("@EXAMPLE.COM", "@example.com"))

        assert user.id == winner.id
        assert token
        assert calls["n"] == 2
        assert await _user_count(db_session, email) == 1


@pytest.mark.integration
@pytest.mark.asyncio
async def test_lost_race_for_new_email_keeps_old_email(db_session, monkeypatch):
    """Another user takes the new address between the check and the flush.

    The savepoint rollback expires the user; reading it afterwards used to
    raise MissingGreenlet (a 500) instead of keeping the old email.
    """
    pid = uuid4().hex
    old, new = _email("old"), _email("new")
    me = User(email=old, email_verified=True, name="Me")
    db_session.add_all([me, User(email=new, email_verified=True)])
    await db_session.flush()
    db_session.add(Account(user_id=me.id, provider="github", provider_account_id=pid))
    await db_session.commit()

    service = AuthService(db_session)

    async def not_yet_visible(_email: str) -> None:
        return None

    monkeypatch.setattr(service.user_repo, "get_by_email_ci", not_yet_visible)
    user, token = await service.handle_oauth_callback("github", pid, new, name="X")

    assert token
    assert user.email == old


@pytest.mark.integration
@pytest.mark.asyncio
async def test_concurrent_link_of_same_provider_account_succeeds(db_session, monkeypatch):
    """Two first sign-ins link one provider account to an existing user at once.

    The loser's insert hits uix_provider_account; it must still sign in.
    """
    pid, email = uuid4().hex, _email("link")
    me = User(email=email, email_verified=True, name="Me")
    db_session.add(me)
    await db_session.flush()
    db_session.add(Account(user_id=me.id, provider="github", provider_account_id=pid))
    await db_session.commit()

    service = AuthService(db_session)

    real_get_by_provider = service.account_repo.get_by_provider
    first_get_by_provider = True

    async def not_yet_linked(*_args: object) -> None:
        return None

    async def miss_first_get_by_provider(*args: object):
        nonlocal first_get_by_provider
        if first_get_by_provider:
            first_get_by_provider = False
            return None
        return await real_get_by_provider(*args)

    # Initial lookups miss the winner's account, as in the race; the
    # post-IntegrityError verification check sees the winner's row.
    monkeypatch.setattr(service.account_repo, "get_by_provider_account_id", not_yet_linked)
    monkeypatch.setattr(service.account_repo, "get_by_provider", miss_first_get_by_provider)

    async def no_providers_yet(*_args: object) -> list[str]:
        return []

    monkeypatch.setattr(service.account_repo, "get_oauth_providers", no_providers_yet)
    user, token = await service.handle_oauth_callback("github", pid, email, name="Me")

    assert token
    assert user.id == me.id
    accounts = (
        await db_session.execute(
            select(func.count()).select_from(Account).where(Account.provider_account_id == pid)
        )
    ).scalar_one()
    assert accounts == 1
