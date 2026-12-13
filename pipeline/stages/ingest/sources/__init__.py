"""External job-source adapters and registries."""

from pipeline.stages.ingest.sources.ashby import AshbyClient
from pipeline.stages.ingest.sources.greenhouse import GreenhouseClient
from pipeline.stages.ingest.sources.lever import LeverClient
from pipeline.stages.ingest.sources.protocols import JobSourceClient
from pipeline.stages.ingest.sources.recruitee import RecruiteeClient
from pipeline.stages.ingest.sources.rippling import RipplingClient
from pipeline.stages.ingest.sources.smartrecruiters import SmartRecruitersClient
from pipeline.stages.ingest.sources.workable import WorkableClient
from pipeline.stages.ingest.sources.registry import (
    get_ashby_slugs,
    get_greenhouse_slugs,
    get_lever_eu_slugs,
    get_lever_slugs,
    get_roster_slugs,
)

__all__ = [
    "AshbyClient",
    "GreenhouseClient",
    "JobSourceClient",
    "LeverClient",
    "RecruiteeClient",
    "RipplingClient",
    "SmartRecruitersClient",
    "WorkableClient",
    "get_ashby_slugs",
    "get_greenhouse_slugs",
    "get_lever_eu_slugs",
    "get_lever_slugs",
    "get_roster_slugs",
]
