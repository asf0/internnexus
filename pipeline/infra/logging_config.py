"""Shared logging setup for pipeline CLI entry points."""

from __future__ import annotations

import logging

from internnexus_core.http_client import quiet_http_client_logs


def configure_logging(
    format: str = "%(asctime)s [%(levelname)s] %(message)s",
    datefmt: str = "%Y-%m-%d %H:%M:%S",
    level: int = logging.INFO,
) -> None:
    """Configure root logging and quiet noisy third-party request loggers."""
    logging.basicConfig(level=level, format=format, datefmt=datefmt)
    quiet_http_client_logs()
