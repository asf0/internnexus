"""Combined admin API router."""

from __future__ import annotations

from fastapi import APIRouter

from .audit import router as audit_router
from .boards import router as boards_router
from .clicks import router as clicks_router
from .jobs import router as jobs_router
from .maintenance import router as maintenance_router
from .mcp_keys import router as mcp_keys_router
from .mcp_usage import router as mcp_usage_router
from .overview import router as overview_router
from .pipeline import router as pipeline_router
from .users import router as users_router

router = APIRouter(prefix="/admin", tags=["admin"])
router.include_router(jobs_router)
router.include_router(users_router)
router.include_router(pipeline_router)
router.include_router(clicks_router)
router.include_router(mcp_usage_router)
router.include_router(maintenance_router)
router.include_router(overview_router)
router.include_router(boards_router)
router.include_router(audit_router)
router.include_router(mcp_keys_router)

__all__ = ["router"]
