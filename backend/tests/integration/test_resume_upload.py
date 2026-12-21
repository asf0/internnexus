"""The profile resume upload endpoint end to end (parser and provider stubbed at their edges)."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch
from uuid import UUID, uuid4

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.infra.commit import commit_or_500
from app.infra.config import get_settings
from app.infra.db import get_db
from app.main import app
from app.models import User, UserResume
from app.services.users import resume as resume_service
from app.services.users.user import UserService
from tests.auth_helpers import oauth_sign_in

pytestmark = pytest.mark.integration


@pytest.fixture
def resume_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "resume_encryption_key", Fernet.generate_key().decode())


async def _sign_in(client) -> tuple[dict[str, str], UUID]:
    response = await oauth_sign_in(client, f"upload_{uuid4().hex[:8]}@example.com")
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}, UUID(response.json()["user"]["id"])


def _embedder(vector: list[float]):
    service = AsyncMock()
    service.embed.return_value = vector
    return patch("app.api.users.resume.QueryEmbeddingService", return_value=service)


async def test_upload_then_replace_stores_one_encrypted_resume(client, db_session, resume_key) -> None:
    headers, user_id = await _sign_in(client)
    dim = UserResume.__table__.c.resume_embedding.type.dim

    with _embedder([0.1] * dim):
        first = await client.post(
            "/users/me/resume", headers=headers, files={"file": ("cv.txt", b"Python developer intern", "text/plain")}
        )
        assert first.status_code == 200, first.text
        second = await client.post(
            "/users/me/resume", headers=headers, files={"file": ("cv2.txt", b"Rust developer intern", "text/plain")}
        )
        assert second.status_code == 200, second.text

    db_session.expire_all()
    rows = (await db_session.execute(select(UserResume).where(UserResume.user_id == user_id))).scalars().all()
    assert len(rows) == 1
    assert rows[0].file_name == "cv2.txt"
    assert "Rust" not in rows[0].encrypted_resume_text
    assert resume_service.decrypt_resume_text(rows[0].encrypted_resume_text) == "Rust developer intern"
    assert second.json()["has_embedding"] is True


async def test_busy_parser_returns_503_with_retry_after(client, resume_key, monkeypatch) -> None:
    headers, _ = await _sign_in(client)

    async def busy(_filename: str, _content: bytes) -> str:
        raise resume_service.ResumeParserBusyError

    monkeypatch.setattr("app.api.users.resume.extract_resume_text", busy)

    response = await client.post(
        "/users/me/resume", headers=headers, files={"file": ("cv.pdf", b"%PDF-1.4 x", "application/pdf")}
    )

    assert response.status_code == 503, response.text
    assert response.headers["retry-after"] == "20"


async def test_missing_encryption_key_is_a_503_not_a_crash(client, monkeypatch) -> None:
    headers, _ = await _sign_in(client)
    monkeypatch.setattr(get_settings(), "resume_encryption_key", "")

    response = await client.post(
        "/users/me/resume", headers=headers, files={"file": ("cv.txt", b"Python developer", "text/plain")}
    )

    assert response.status_code == 503, response.text
    assert "RESUME_ENCRYPTION_KEY" not in response.text


@pytest.mark.parametrize(
    ("path", "target"),
    [("/users/me/resume", "app.api.users.resume"), ("/match", "app.api.matching")],
)
async def test_a_second_upload_is_refused_before_it_is_read(client, resume_key, monkeypatch, path, target) -> None:
    headers, user_id = await _sign_in(client)
    read = AsyncMock()
    monkeypatch.setattr(f"{target}.read_resume_upload", read)

    with resume_service.resume_processing_slot(user_id):
        response = await client.post(
            path, headers=headers, files={"file": ("cv.pdf", b"%PDF-1.4 x", "application/pdf")}
        )

    assert response.status_code == 429, response.text
    assert response.headers["retry-after"] == "10"
    read.assert_not_awaited()


async def test_a_failed_upload_frees_the_users_slot(client, resume_key) -> None:
    headers, _ = await _sign_in(client)
    for _ in range(2):
        response = await client.post(
            "/users/me/resume", headers=headers, files={"file": ("cv.pdf", b"not a pdf", "application/pdf")}
        )
        assert response.status_code == 400, response.text


async def test_resume_is_not_stored_for_an_account_deleted_meanwhile(client, db_session, resume_key) -> None:
    headers, user_id = await _sign_in(client)
    dim = UserResume.__table__.c.resume_embedding.type.dim

    async def delete_account_then_embed(_text: str) -> list[float]:
        deleted = await client.delete("/users/me", headers=headers)
        assert deleted.status_code == 200, deleted.text
        return [0.1] * dim

    embedder = AsyncMock()
    embedder.embed.side_effect = delete_account_then_embed
    with patch("app.api.users.resume.QueryEmbeddingService", return_value=embedder):
        response = await client.post(
            "/users/me/resume", headers=headers, files={"file": ("cv.txt", b"Python developer", "text/plain")}
        )

    assert response.status_code == 401, response.text
    assert response.json()["detail"] == "Account has been deleted"
    db_session.expire_all()
    assert (await db_session.execute(select(UserResume).where(UserResume.user_id == user_id))).first() is None


async def test_account_deletion_waits_for_an_upload_and_removes_its_resume(engine) -> None:
    """Two real transactions: the upload has the user row locked but has not committed."""
    factory = async_sessionmaker(engine, autoflush=False)  # as in production
    async with factory() as setup:
        user = User(email=f"race_{uuid4().hex[:8]}@example.com")
        setup.add(user)
        await setup.commit()
        await setup.refresh(user)
        user_id = user.id

    try:
        async with factory() as upload, factory() as deletion:
            await upload.execute(select(User.id).where(User.id == user_id).with_for_update())
            upload.add(
                UserResume(user_id=user_id, file_name="cv.txt", file_hash="h", content_hash="h", status="ready")
            )
            await upload.flush()

            account = await deletion.get(User, user_id)
            deleting = asyncio.create_task(UserService(deletion).delete_account(account))
            await asyncio.sleep(0.2)
            assert not deleting.done()
            await upload.commit()
            await deleting

        async with factory() as check:
            assert (await check.execute(select(UserResume.id).where(UserResume.user_id == user_id))).first() is None
    finally:
        async with factory() as cleanup:
            await cleanup.execute(delete(User).where(User.id == user_id))
            await cleanup.commit()


async def test_the_upload_endpoint_blocks_account_deletion_until_it_commits(
    client, engine, resume_key, monkeypatch
) -> None:
    """Real transactions: deletion starts after the endpoint's check, before its commit."""
    factory = async_sessionmaker(engine, autoflush=False)
    dim = UserResume.__table__.c.resume_embedding.type.dim
    deletion_finished_early: list[bool] = []
    deleting: list[asyncio.Task] = []

    async def own_session():
        async with factory() as session:
            yield session

    async def delete_account(user_id: UUID) -> None:
        async with factory() as session:
            await UserService(session).delete_account(await session.get(User, user_id))

    async def delete_then_commit(db, **kwargs) -> None:
        deleting.append(asyncio.create_task(delete_account(user_id)))
        await asyncio.sleep(0.2)
        deletion_finished_early.append(deleting[0].done())
        await commit_or_500(db, **kwargs)

    app.dependency_overrides[get_db] = own_session
    headers, user_id = await _sign_in(client)
    monkeypatch.setattr("app.api.users.resume.commit_or_500", delete_then_commit)
    try:
        with _embedder([0.1] * dim):
            await client.post(
                "/users/me/resume", headers=headers, files={"file": ("cv.txt", b"Python developer", "text/plain")}
            )
        await deleting[0]

        assert deletion_finished_early == [False]
        async with factory() as check:
            assert (await check.execute(select(UserResume.id).where(UserResume.user_id == user_id))).first() is None
    finally:
        async with factory() as cleanup:
            await cleanup.execute(delete(User).where(User.id == user_id))
            await cleanup.commit()
