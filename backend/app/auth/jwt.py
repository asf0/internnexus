from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

import jwt
from jwt.exceptions import InvalidTokenError

from app.infra.config import get_settings


def create_access_token(
    data: dict[str, Any],
    expires_delta: timedelta | None = None,
    *,
    jti: str | None = None,
    issued_at: datetime | None = None,
    expires_at: datetime | None = None,
) -> str:
    """Create a JWT access token.

    Args:
        data: The data to encode in the token (typically contains user_id, email)
        expires_delta: Optional custom expiration time, defaults to 24 hours

    Returns:
        The encoded JWT token string
    """
    to_encode = data.copy()
    settings = get_settings()

    now = issued_at or datetime.now(timezone.utc)
    to_encode["jti"] = jti or str(uuid4())
    to_encode["iat"] = now

    if expires_at is not None:
        expire = expires_at
    elif expires_delta:
        expire = now + expires_delta
    else:
        expire = now + timedelta(hours=settings.jwt_expiration_hours)

    to_encode.update({"exp": expire})

    encoded_jwt = jwt.encode(to_encode, settings.auth_secret, algorithm=settings.jwt_algorithm)

    return encoded_jwt


def decode_access_token(token: str) -> dict[str, Any] | None:
    """Decode and validate a JWT access token.

    Args:
        token: The JWT token string to decode

    Returns:
        The decoded token payload if valid, None otherwise
    """
    try:
        settings = get_settings()
        payload = jwt.decode(
            token,
            settings.auth_secret,
            algorithms=[settings.jwt_algorithm],
            options={"require": ["sub", "jti", "iat", "exp"]},
        )
        return payload
    except InvalidTokenError:
        return None
