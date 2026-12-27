"""Profile resume upload, metadata and deletion."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile, status
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_current_user
from app.infra.commit import commit_or_500
from app.infra.db import get_db
from app.infra.rate_limiter import RATE_LIMITS, limiter
from app.models import User, UserNotification, UserResume
from app.schemas.users import UserResumeResponse
from app.services.matching.cache import MatchCacheService, get_match_cache_service
from app.services.users.query_embedding import resume_embedding_signature
from app.services.users.resume import (
    ResumeProcessingError,
    compute_hash,
    embed_resume_text,
    encrypt_resume_text,
    parse_uploaded_resume,
)

router = APIRouter()
logger = logging.getLogger(__name__)

_MAX_FILENAME_LENGTH = 255  # user_resumes.file_name is String(255)
_RESUME_METADATA_FIELDS = (
    "id",
    "file_name",
    "file_hash",
    "content_hash",
    "status",
    "embedding_model",
    "embedding_dim",
    "last_embedded_at",
    "embedding_error",
    "uploaded_at",
    "updated_at",
)


def _map_first_upload_commit_error(exc: SQLAlchemyError) -> HTTPException | None:
    """Two first uploads at once race on the one-resume-per-user constraint."""
    if isinstance(exc, IntegrityError):
        return HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Another resume upload for this account just finished. Please try again.",
        )
    return None


def _truncate_filename(filename: str) -> str:
    """Fit a filename into the column, keeping the (.pdf/.txt) extension."""
    if len(filename) <= _MAX_FILENAME_LENGTH:
        return filename
    stem, dot, ext = filename.rpartition(".")
    if not dot:
        return filename[:_MAX_FILENAME_LENGTH]
    return stem[: _MAX_FILENAME_LENGTH - len(ext) - 1] + "." + ext


def _resume_response(resume: UserResume, *, has_embedding: bool) -> UserResumeResponse:
    data = UserResumeResponse.model_validate(resume)
    data.has_embedding = has_embedding
    return data


@router.get("/me/resume", response_model=UserResumeResponse | None)
@limiter.limit(RATE_LIMITS["user_me"])
async def get_resume_metadata(
    request: Request,
    current_user: Annotated[User, Depends(get_current_user)],
    db: AsyncSession = Depends(get_db),
) -> UserResumeResponse | None:
    result = await db.execute(select(UserResume).where(UserResume.user_id == current_user.id))
    resume = result.scalar_one_or_none()
    if resume is None:
        return None
    return _resume_response(resume, has_embedding=resume.resume_embedding is not None)


@router.post("/me/resume", response_model=UserResumeResponse)
@limiter.limit(RATE_LIMITS["user_update"])
async def upload_resume_metadata(
    request: Request,
    current_user: Annotated[User, Depends(get_current_user)],
    db: AsyncSession = Depends(get_db),
    file: UploadFile = File(...),
    cache_service: MatchCacheService = Depends(get_match_cache_service),
) -> UserResumeResponse:
    user_id = current_user.id  # read before commits expire the ORM instance
    # End the transaction authentication opened: waiting for a parser slot,
    # parsing and the embedding call below can take a long time, and holding a
    # pooled connection through them let a few uploads starve the whole API.
    await db.rollback()
    if not file.filename:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="File is required")

    filename = _truncate_filename(file.filename.strip())
    lower = filename.lower()
    if not (lower.endswith(".pdf") or lower.endswith(".txt")):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only PDF and TXT files are accepted",
        )

    normalized_text, file_hash = await parse_uploaded_resume(user_id, file, filename)
    content_hash = compute_hash(normalized_text)
    try:
        encrypted_text = encrypt_resume_text(normalized_text)
    except ResumeProcessingError as exc:
        # Only a missing RESUME_ENCRYPTION_KEY gets here: a deployment fault,
        # not something the uploader can fix.
        logger.error("Resume upload failed: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Resume storage is temporarily unavailable. Please try again later.",
        ) from exc

    embedding = await embed_resume_text(normalized_text)

    # The account can be deleted while the file is parsed and embedded. The lock
    # keeps it from being deleted between this check and the commit.
    active_user = await db.scalar(
        select(User.id).where(User.id == user_id, User.is_deleted.is_(False)).with_for_update()
    )
    if active_user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Account has been deleted",
            headers={"WWW-Authenticate": "Bearer"},
        )

    existing_result = await db.execute(select(UserResume).where(UserResume.user_id == user_id))
    existing = existing_result.scalar_one_or_none()
    is_new = existing is None
    resume = UserResume(user_id=user_id) if existing is None else existing
    resume.file_name = filename
    resume.file_hash = file_hash
    resume.content_hash = content_hash
    resume.encrypted_resume_text = encrypted_text
    resume.resume_embedding = embedding
    resume.embedding_model = resume_embedding_signature()
    resume.embedding_dim = len(embedding)
    resume.last_embedded_at = datetime.now(timezone.utc)
    resume.embedding_error = None
    resume.status = "ready"
    if is_new:
        db.add(resume)
    db.add(
        UserNotification(
            user_id=user_id,
            type="resume.uploaded" if is_new else "resume.updated",
            payload={"file_name": filename},
        )
    )
    await commit_or_500(
        db,
        operation="create resume metadata" if is_new else "update resume metadata",
        detail="Failed to create resume metadata" if is_new else "Failed to update resume metadata",
        error_mapper=_map_first_upload_commit_error if is_new else None,
    )
    await cache_service.invalidate_user_sessions(user_id)
    await db.refresh(resume, attribute_names=_RESUME_METADATA_FIELDS)
    return _resume_response(resume, has_embedding=True)


@router.delete("/me/resume")
@limiter.limit(RATE_LIMITS["user_update"])
async def delete_resume_metadata(
    request: Request,
    current_user: Annotated[User, Depends(get_current_user)],
    db: AsyncSession = Depends(get_db),
    cache_service: MatchCacheService = Depends(get_match_cache_service),
) -> dict[str, str]:
    user_id = current_user.id  # read before commit expires the ORM instance
    await db.execute(delete(UserResume).where(UserResume.user_id == user_id))
    await commit_or_500(db, operation="delete resume metadata")
    await cache_service.invalidate_user_sessions(user_id)
    return {"message": "Resume metadata deleted"}
