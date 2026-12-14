from __future__ import annotations

import ipaddress
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.infra import rate_limiter


@pytest.fixture(autouse=True)
def clear_network_cache():
    rate_limiter._get_trusted_proxy_networks.cache_clear()
    yield
    rate_limiter._get_trusted_proxy_networks.cache_clear()


def _settings_mock(*, trust_proxy_headers: bool, trusted_proxy_ips: str):
    settings = MagicMock()
    settings.trust_proxy_headers = trust_proxy_headers
    settings.trusted_proxy_ips = trusted_proxy_ips
    return settings


def _request(
    *,
    remote_ip: str,
    headers: dict[str, str] | None = None,
):
    return SimpleNamespace(
        headers=headers or {},
        client=SimpleNamespace(host=remote_ip),
    )


def test_untrusted_proxy_ignores_forwarded_headers(monkeypatch):
    monkeypatch.setattr(
        rate_limiter,
        "get_settings",
        lambda: _settings_mock(trust_proxy_headers=False, trusted_proxy_ips=""),
    )
    monkeypatch.setattr(rate_limiter, "get_remote_address", lambda request: request.client.host)

    request = _request(
        remote_ip="203.0.113.10",
        headers={
            "CF-Connecting-IP": "198.51.100.8",
            "X-Forwarded-For": "198.51.100.7",
        },
    )

    assert rate_limiter.get_real_client_ip(request) == "203.0.113.10"


def test_trusted_proxy_prefers_cf_connecting_ip(monkeypatch):
    monkeypatch.setattr(
        rate_limiter,
        "get_settings",
        lambda: _settings_mock(trust_proxy_headers=True, trusted_proxy_ips=""),
    )
    monkeypatch.setattr(rate_limiter, "get_remote_address", lambda request: request.client.host)

    request = _request(
        remote_ip="10.0.0.5",
        headers={
            "CF-Connecting-IP": "198.51.100.9",
            "X-Forwarded-For": "203.0.113.33",
        },
    )

    assert rate_limiter.get_real_client_ip(request) == "198.51.100.9"


def test_trusted_proxy_with_allowlist_rejects_untrusted_source(monkeypatch):
    monkeypatch.setattr(
        rate_limiter,
        "get_settings",
        lambda: _settings_mock(trust_proxy_headers=True, trusted_proxy_ips="10.0.0.0/8"),
    )
    monkeypatch.setattr(rate_limiter, "get_remote_address", lambda request: request.client.host)

    request = _request(
        remote_ip="192.168.1.10",
        headers={"X-Forwarded-For": "198.51.100.99"},
    )

    assert rate_limiter.get_real_client_ip(request) == "192.168.1.10"


def _xff_ip(monkeypatch, trusted: str, xff: str, remote_ip: str = "10.0.0.5"):
    monkeypatch.setattr(
        rate_limiter,
        "get_settings",
        lambda: _settings_mock(trust_proxy_headers=True, trusted_proxy_ips=trusted),
    )
    monkeypatch.setattr(rate_limiter, "get_remote_address", lambda request: request.client.host)
    request = _request(remote_ip=remote_ip, headers={"X-Forwarded-For": xff})
    return rate_limiter.get_real_client_ip(request)


def test_x_forwarded_for_ignores_spoofed_leftmost_entry(monkeypatch):
    # Attacker sends "1.2.3.4"; our proxy appends the real client 198.51.100.77.
    assert _xff_ip(monkeypatch, "", "1.2.3.4, 198.51.100.77") == "198.51.100.77"


def test_x_forwarded_for_skips_trusted_proxies_from_the_right(monkeypatch):
    got = _xff_ip(
        monkeypatch,
        "10.0.0.0/8",
        "9.9.9.9, 203.0.113.44, 10.1.1.1, 10.2.2.2",
    )
    assert got == "203.0.113.44"


def test_x_forwarded_for_all_trusted_falls_back_to_source(monkeypatch):
    assert _xff_ip(monkeypatch, "10.0.0.0/8", "10.1.1.1, 10.2.2.2") == "10.0.0.5"


def test_x_forwarded_for_malformed_rightmost_falls_back_to_source(monkeypatch):
    assert _xff_ip(monkeypatch, "", "203.0.113.44, unknown") == "10.0.0.5"


def test_frontend_container_forwards_cf_ip_from_private_network(monkeypatch):
    """The frontend container (private source) forwards the visitor's CF IP."""
    monkeypatch.setattr(
        rate_limiter,
        "get_settings",
        lambda: _settings_mock(
            trust_proxy_headers=True,
            trusted_proxy_ips="172.16.0.0/12,192.168.0.0/16,10.0.0.0/8",
        ),
    )
    request = _request(
        remote_ip="172.18.0.5",
        headers={"CF-Connecting-IP": "198.51.100.9"},
    )
    assert rate_limiter.get_real_client_ip(request) == "198.51.100.9"


def test_public_source_cannot_spoof_cf_ip_even_with_trust_enabled(monkeypatch):
    monkeypatch.setattr(
        rate_limiter,
        "get_settings",
        lambda: _settings_mock(
            trust_proxy_headers=True,
            trusted_proxy_ips="172.16.0.0/12,192.168.0.0/16,10.0.0.0/8",
        ),
    )
    request = _request(
        remote_ip="203.0.113.10",
        headers={"CF-Connecting-IP": "198.51.100.9"},
    )
    assert rate_limiter.get_real_client_ip(request) == "203.0.113.10"
