"""Base repository with common CRUD operations."""

from __future__ import annotations

from typing import Protocol, cast
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.infra.db import Base


class _ModelFactory[TModel: Base](Protocol):
    def __call__(self, **kwargs: object) -> TModel: ...


class BaseRepository[TModel: Base]:
    """Base repository providing common database operations."""

    def __init__(self, model: type[TModel], session: AsyncSession):
        self.model = model
        self.session = session

    async def get_by_id(self, id: UUID) -> TModel | None:
        """Get a record by ID."""
        return await self.session.get(self.model, id)

    async def create(self, **kwargs: object) -> TModel:
        """Create a new record."""
        model_factory = cast(_ModelFactory[TModel], self.model)
        instance = model_factory(**kwargs)
        self.session.add(instance)
        await self.session.flush()
        return instance

    async def refresh(self, instance: TModel) -> TModel:
        """Refresh a record from the database."""
        await self.session.refresh(instance)
        return instance
