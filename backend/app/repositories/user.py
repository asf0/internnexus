"""User repository for database operations."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import User
from app.repositories.base import BaseRepository


class UserRepository(BaseRepository[User]):
    """Repository for User model operations."""

    def __init__(self, session: AsyncSession):
        super().__init__(User, session)

    async def get_by_email_ci(self, email: str) -> User | None:
        """Get a user by email, ignoring case (exact-case, then verified, then oldest wins if several match)."""
        stmt = (
            select(User)
            .where(func.lower(User.email) == email.lower())
            .order_by((User.email == email).desc(), User.email_verified.desc(), User.created_at, User.id)
            .limit(1)
        )
        result = await self.session.execute(stmt)
        return result.scalars().first()

    async def create_user(
        self,
        email: str,
        name: str | None = None,
        image: str | None = None,
        email_verified: bool = False,
    ) -> User:
        """Create a new user."""
        return await self.create(
            email=email,
            name=name,
            image=image,
            email_verified=email_verified,
        )
