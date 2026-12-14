"""Account repository for database operations."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Account
from app.repositories.base import BaseRepository


class AccountRepository(BaseRepository[Account]):
    """Repository for Account model operations."""

    def __init__(self, session: AsyncSession):
        super().__init__(Account, session)

    async def get_by_provider(
        self,
        user_id: UUID,
        provider: str,
        provider_account_id: str,
    ) -> Account | None:
        """Get an account by provider and provider account ID."""
        stmt = select(Account).where(
            Account.user_id == user_id,
            Account.provider == provider,
            Account.provider_account_id == provider_account_id,
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_provider_account_id(
        self,
        provider: str,
        provider_account_id: str,
    ) -> Account | None:
        """Get an account by its provider identity, whichever user owns it."""
        stmt = select(Account).where(
            Account.provider == provider,
            Account.provider_account_id == provider_account_id,
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_oauth_providers(self, user_id: UUID) -> list[str]:
        """Get list of OAuth provider names for a user."""
        stmt = select(Account.provider).where(
            Account.user_id == user_id,
            Account.provider.in_(["google", "github"]),
        )
        result = await self.session.execute(stmt)
        return [p.capitalize() for p in result.scalars().all()]

    async def create_oauth_account(
        self,
        user_id: UUID,
        provider: str,
        provider_account_id: str,
    ) -> Account:
        """Create a new OAuth account."""
        return await self.create(
            user_id=user_id,
            provider=provider,
            provider_account_id=provider_account_id,
        )
