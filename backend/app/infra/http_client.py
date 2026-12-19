"""Compatibility re-export — implementation moved to internnexus-core."""

import logging

from internnexus_core.http_client import close_http_client, get_http_client

__all__ = ["get_http_client", "close_http_client", "quiet_http_client_logs"]


def quiet_http_client_logs() -> None:
    """Keep httpx/httpcore from logging every outbound request at INFO.

    httpx logs the full request URL. Provider URLs can carry credentials in
    the query string, and none of that belongs in container logs.
    """
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)
