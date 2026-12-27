from __future__ import annotations

import ipaddress
from functools import lru_cache

from slowapi import Limiter
from slowapi.util import get_remote_address

from app.infra.config import get_settings
from app.infra.trusted_networks import parse_trusted_networks


def _parse_ip(value: str | None) -> str | None:
    """Return canonical IP string, or None if value is invalid.

    An IPv4-mapped IPv6 address (``::ffff:1.2.3.4``, what a dual-stack socket
    reports) is the IPv4 host it names.
    """
    if not value:
        return None
    candidate = value.strip()
    if not candidate:
        return None
    try:
        address = ipaddress.ip_address(candidate)
    except ValueError:
        return None
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        return str(address.ipv4_mapped)
    return str(address)


@lru_cache(maxsize=16)
def _parse_trusted_networks_cached(
    raw: str,
) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    return tuple(parse_trusted_networks(raw))


def _get_trusted_proxy_networks() -> (
    list[ipaddress.IPv4Network | ipaddress.IPv6Network]
):
    return list(_parse_trusted_networks_cached(get_settings().trusted_proxy_ips))


def _request_source_ip(request) -> str:
    return _parse_ip(get_remote_address(request)) or "127.0.0.1"


def _should_trust_proxy_headers(request) -> bool:
    """Trust forwarded headers only when enabled and only from allowlisted sources.

    Settings validation refuses TRUST_PROXY_HEADERS without a valid
    TRUSTED_PROXY_IPS, so an empty allowlist here means "trust nobody".
    """
    settings = get_settings()
    if not settings.trust_proxy_headers:
        return False
    networks = _get_trusted_proxy_networks()
    if not networks:
        return False
    source_ip = ipaddress.ip_address(_request_source_ip(request))
    return any(source_ip in network for network in networks)


def get_real_client_ip(request):
    """Return client IP for rate limiting with proxy-trust safeguards."""
    source_ip = _request_source_ip(request)

    if not _should_trust_proxy_headers(request):
        return source_ip

    cf_ip = _parse_ip(request.headers.get("CF-Connecting-IP"))
    if cf_ip:
        return cf_ip

    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        # Walk right-to-left: the rightmost entries were appended by our own
        # proxies; everything left of the first untrusted hop is client-controlled.
        networks = _get_trusted_proxy_networks()
        for token in reversed(forwarded.split(",")):
            parsed = _parse_ip(token)
            if not parsed:
                # Malformed entry: cannot be attributed, stop trusting the chain.
                break
            addr = ipaddress.ip_address(parsed)
            if any(addr in network for network in networks):
                continue
            return parsed

    return source_ip


def _caller_bucket(client_ip: str) -> str:
    """The address one caller is counted under: the /64 for IPv6, else the address.

    A /64 is the smallest block a provider hands to one customer, so counting
    single IPv6 addresses gave anyone 2**64 separate allowances.
    """
    address = ipaddress.ip_address(client_ip)
    if isinstance(address, ipaddress.IPv6Address):
        return str(ipaddress.IPv6Network((int(address), 64), strict=False))
    return client_ip


def visitor_key(request) -> str | None:
    """Who is calling, or None for our own frontend calling without a visitor."""
    client_ip = get_real_client_ip(request)
    if client_ip == _request_source_ip(request) and _should_trust_proxy_headers(request):
        return None
    return _caller_bucket(client_ip)


def rate_limit_key(request) -> str:
    """Bucket key for one caller.

    Buckets are per caller and per endpoint function (``key_style="endpoint"``),
    not per URL: with per-URL buckets every ``/jobs/{id}`` path got a fresh
    allowance, so cycling ids made the limits meaningless.

    The one caller that must not share a single bucket is our own frontend
    rendering pages server-side: those requests arrive from a trusted proxy
    address with no visitor address attached, and one bucket for all of them
    would 429 page renders as soon as a crawler walked the job pages. They
    keep a bucket per path instead.
    """
    return visitor_key(request) or f"internal:{request.url.path}"


def _build_limiter() -> Limiter:
    settings = get_settings()
    if settings.redis_url:
        return Limiter(
            key_func=rate_limit_key,
            key_style="endpoint",
            storage_uri=settings.redis_url,
            # A Redis outage must degrade to per-process limits, not turn
            # every rate-limited route into a 500.
            in_memory_fallback_enabled=True,
        )
    return Limiter(key_func=rate_limit_key, key_style="endpoint")


_PER_MINUTE_60 = "60/minute"
_PER_MINUTE_30 = "30/minute"
_PER_MINUTE_20 = "20/minute"
_PER_MINUTE_5 = "5/minute"

RATE_LIMITS = {
    "match": _PER_MINUTE_60,
    "jobs_list": _PER_MINUTE_60,
    "jobs_detail": _PER_MINUTE_60,
    "filters": _PER_MINUTE_30,
    # Related jobs are fetched server-side on every job page render, so all
    # visitors of one job share a bucket; 30/minute emptied the module on a
    # busy posting.
    "jobs_related": "120/minute",
    # A daily revalidation generates one chunk per 50k jobs (about 15 for the
    # current catalogue) in a burst; 10/minute rejected the later chunks with
    # 429s, leaving the sitemap partially generated. The limit still stops a
    # multi-megabyte response from being hammered.
    "sitemap": _PER_MINUTE_60,
    "health": "1000/minute",
    "auth_oauth": _PER_MINUTE_20,
    "user_me": _PER_MINUTE_60,
    "user_update": _PER_MINUTE_20,
    "user_delete": "5/hour",
    "job_click": _PER_MINUTE_30,
    "admin": _PER_MINUTE_30,
    "admin_read": _PER_MINUTE_60,
    "admin_write": _PER_MINUTE_20,
    "admin_destructive": _PER_MINUTE_5,
    "admin_bulk": "3/minute",
}
limiter = _build_limiter()
