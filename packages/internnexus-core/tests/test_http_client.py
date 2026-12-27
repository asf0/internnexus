"""Unit tests for core HTTP client builder."""

from __future__ import annotations

import pytest


class TestHttpClientDefaults:
    """Test HTTP client configuration defaults."""

    def test_get_http_client_returns_async_client(self):
        from internnexus_core.http_client import get_http_client
        import httpx

        client = get_http_client()
        assert isinstance(client, httpx.AsyncClient)

    def test_get_http_client_timeout_defaults(self):
        from internnexus_core.http_client import get_http_client

        client = get_http_client()
        assert client.timeout.connect == 10.0
        assert client.timeout.read == 30.0
        assert client.timeout.write == 30.0
        assert client.timeout.pool == 30.0

    @pytest.mark.asyncio
    async def test_get_http_client_connection_limits(self, monkeypatch: pytest.MonkeyPatch):
        import httpx

        from internnexus_core import http_client as http_client_mod

        captured_limits: list[httpx.Limits] = []
        real_async_client = httpx.AsyncClient

        def _capture_client(*args, **kwargs):
            captured_limits.append(kwargs["limits"])
            return real_async_client(*args, **kwargs)

        await http_client_mod.close_http_client()
        monkeypatch.setattr(http_client_mod.httpx, "AsyncClient", _capture_client)
        try:
            client = http_client_mod.get_http_client()
            assert isinstance(client, real_async_client)
            assert captured_limits == [
                httpx.Limits(
                    max_connections=100,
                    max_keepalive_connections=20,
                    keepalive_expiry=30.0,
                )
            ]
        finally:
            await http_client_mod.close_http_client()

    def test_get_http_client_is_singleton(self):
        from internnexus_core.http_client import get_http_client

        client_a = get_http_client()
        client_b = get_http_client()
        assert client_a is client_b

    @pytest.mark.asyncio
    async def test_close_http_client_resets_singleton(self):
        from internnexus_core.http_client import get_http_client, close_http_client

        client = get_http_client()
        assert client is not None

        await close_http_client()

        # After close, the singleton is reset — next call creates a new client
        from internnexus_core import http_client as http_client_mod
        assert http_client_mod._http_client is None

    @pytest.mark.asyncio
    async def test_close_http_client_is_idempotent(self):
        from internnexus_core.http_client import close_http_client

        await close_http_client()
        await close_http_client()


def test_quiet_http_client_logs_sets_httpx_and_httpcore_to_warning():
    import logging

    from internnexus_core.http_client import quiet_http_client_logs

    httpx_logger = logging.getLogger("httpx")
    httpcore_logger = logging.getLogger("httpcore")
    prev_httpx = httpx_logger.level
    prev_httpcore = httpcore_logger.level
    try:
        httpx_logger.setLevel(logging.INFO)
        httpcore_logger.setLevel(logging.DEBUG)

        quiet_http_client_logs()

        assert httpx_logger.level == logging.WARNING
        assert httpcore_logger.level == logging.WARNING
        assert not httpx_logger.isEnabledFor(logging.INFO)
        assert not httpcore_logger.isEnabledFor(logging.INFO)
    finally:
        httpx_logger.setLevel(prev_httpx)
        httpcore_logger.setLevel(prev_httpcore)
