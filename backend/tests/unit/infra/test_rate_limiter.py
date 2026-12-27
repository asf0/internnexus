from __future__ import annotations

import ipaddress
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.infra import rate_limiter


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
        lambda: _settings_mock(trust_proxy_headers=True, trusted_proxy_ips="10.0.0.0/8"),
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
    assert _xff_ip(monkeypatch, "10.0.0.0/8", "1.2.3.4, 198.51.100.77") == "198.51.100.77"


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
    assert _xff_ip(monkeypatch, "10.0.0.0/8", "203.0.113.44, unknown") == "10.0.0.5"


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


def test_empty_allowlist_trusts_nobody(monkeypatch):
    """Trust without an allowlist used to mean "trust every source"."""
    monkeypatch.setattr(
        rate_limiter,
        "get_settings",
        lambda: _settings_mock(trust_proxy_headers=True, trusted_proxy_ips=""),
    )
    monkeypatch.setattr(rate_limiter, "get_remote_address", lambda request: request.client.host)

    request = _request(remote_ip="203.0.113.10", headers={"CF-Connecting-IP": "198.51.100.9"})

    assert rate_limiter.get_real_client_ip(request) == "203.0.113.10"


def test_invalid_allowlist_entry_is_an_error():
    from app.infra.trusted_networks import parse_trusted_networks

    with pytest.raises(ValueError):
        parse_trusted_networks("172.16.0.0/12,not-an-ip")
    assert [str(net) for net in parse_trusted_networks(" 10.0.0.0/8 , 192.168.1.7 ")] == [
        "10.0.0.0/8",
        "192.168.1.7/32",
    ]


def _keyed_request(monkeypatch, *, remote_ip: str, headers: dict[str, str], path: str):
    monkeypatch.setattr(
        rate_limiter,
        "get_settings",
        lambda: _settings_mock(trust_proxy_headers=True, trusted_proxy_ips="172.16.0.0/12"),
    )
    monkeypatch.setattr(rate_limiter, "get_remote_address", lambda request: request.client.host)
    request = _request(remote_ip=remote_ip, headers=headers)
    request.url = SimpleNamespace(path=path)
    return rate_limiter.rate_limit_key(request)


def test_visitor_key_is_the_client_ip_whatever_the_path(monkeypatch):
    first = _keyed_request(
        monkeypatch, remote_ip="172.18.0.4", headers={"CF-Connecting-IP": "198.51.100.9"}, path="/jobs/a/click"
    )
    second = _keyed_request(
        monkeypatch, remote_ip="172.18.0.4", headers={"CF-Connecting-IP": "198.51.100.9"}, path="/jobs/b/click"
    )

    assert first == second == "198.51.100.9"


def test_server_side_frontend_calls_keep_a_bucket_per_path(monkeypatch):
    first = _keyed_request(monkeypatch, remote_ip="172.18.0.4", headers={}, path="/jobs/a")
    second = _keyed_request(monkeypatch, remote_ip="172.18.0.4", headers={}, path="/jobs/b")

    assert first == "internal:/jobs/a"
    assert second == "internal:/jobs/b"


def test_untrusted_source_without_headers_is_keyed_by_its_own_ip(monkeypatch):
    key = _keyed_request(monkeypatch, remote_ip="203.0.113.10", headers={}, path="/jobs/a")

    assert key == "203.0.113.10"


def test_limiter_buckets_are_per_endpoint_not_per_url():
    assert rate_limiter.limiter._key_style == "endpoint"


def test_ipv6_callers_are_counted_by_their_64(monkeypatch):
    """One customer holds 2**64 addresses; each used to get its own allowance."""

    def key(ip: str) -> str:
        return _keyed_request(monkeypatch, remote_ip="172.18.0.4", headers={"CF-Connecting-IP": ip}, path="/jobs")

    assert key("2001:db8:1:2::1") == key("2001:db8:1:2:ffff:ffff:ffff:ffff") == "2001:db8:1:2::/64"
    assert key("2001:db8:1:3::1") != key("2001:db8:1:2::1")
    assert key("fe80::1%eth0") == "fe80::/64"


def test_ipv4_mapped_addresses_are_their_ipv4_host(monkeypatch):
    """Under one /64 every IPv4 caller of a dual-stack socket would share a bucket."""
    mapped = {"CF-Connecting-IP": "::ffff:198.51.100.9"}
    assert _keyed_request(monkeypatch, remote_ip="172.18.0.4", headers=mapped, path="/jobs") == "198.51.100.9"

    # The frontend seen through such a socket is still our trusted proxy.
    internal = _keyed_request(monkeypatch, remote_ip="::ffff:172.18.0.4", headers={}, path="/jobs/a")
    assert internal == "internal:/jobs/a"


def test_internal_calls_are_recognised_over_ipv6(monkeypatch):
    monkeypatch.setattr(
        rate_limiter,
        "get_settings",
        lambda: _settings_mock(trust_proxy_headers=True, trusted_proxy_ips="fd00::/8"),
    )
    monkeypatch.setattr(rate_limiter, "get_remote_address", lambda request: request.client.host)

    def key(**kwargs) -> str:
        request = _request(remote_ip="fd00::5", **kwargs)
        request.url = SimpleNamespace(path="/jobs/a")
        return rate_limiter.rate_limit_key(request)

    assert key() == "internal:/jobs/a"
    # Compared by address, not by /64: a visitor next to the frontend is still a visitor.
    assert key(headers={"CF-Connecting-IP": "fd00::9"}) == "fd00::/64"


def test_visitor_key_is_none_only_for_the_frontend_itself(monkeypatch):
    monkeypatch.setattr(
        rate_limiter,
        "get_settings",
        lambda: _settings_mock(trust_proxy_headers=True, trusted_proxy_ips="172.16.0.0/12"),
    )
    visitor = _request(remote_ip="172.18.0.4", headers={"CF-Connecting-IP": "2001:db8:1:2::9"})

    assert rate_limiter.visitor_key(_request(remote_ip="172.18.0.4")) is None
    assert rate_limiter.visitor_key(visitor) == "2001:db8:1:2::/64"
    assert rate_limiter.visitor_key(_request(remote_ip="203.0.113.10")) == "203.0.113.10"


def test_trusted_proxy_networks_reflect_reloaded_settings_without_manual_clear(monkeypatch):
    current = _settings_mock(trust_proxy_headers=True, trusted_proxy_ips="10.0.0.0/8")
    monkeypatch.setattr(rate_limiter, "get_settings", lambda: current)

    assert rate_limiter._get_trusted_proxy_networks() == [ipaddress.ip_network("10.0.0.0/8")]

    current = _settings_mock(trust_proxy_headers=True, trusted_proxy_ips="192.168.0.0/16")
    assert rate_limiter._get_trusted_proxy_networks() == [ipaddress.ip_network("192.168.0.0/16")]


def test_build_limiter_accepts_redis_url_with_installed_redis_package(monkeypatch):
    settings = SimpleNamespace(redis_url="redis://127.0.0.1:6379/0")
    monkeypatch.setattr(rate_limiter, "get_settings", lambda: settings)

    limiter = rate_limiter._build_limiter()
    assert limiter is not None
