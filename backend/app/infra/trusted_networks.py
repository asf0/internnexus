"""Parsing of the TRUSTED_PROXY_IPS allowlist.

Kept free of app imports: settings validation and the rate limiter both use it,
and the rate limiter itself imports settings.
"""

from __future__ import annotations

import ipaddress


def parse_trusted_networks(raw: str) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    """Parse a comma-separated list of IPs/CIDRs, raising ValueError on any bad entry.

    An entry that fails to parse must never be skipped: dropping the only
    entry would leave an empty allowlist, and an unrestricted proxy trust
    lets any caller choose its own rate-limit key.
    """
    networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for entry in raw.split(","):
        token = entry.strip()
        if not token:
            continue
        if "/" in token:
            networks.append(ipaddress.ip_network(token, strict=False))
        else:
            # Interpret a single address as a /32 or /128 network.
            ip = ipaddress.ip_address(token)
            suffix = "/32" if ip.version == 4 else "/128"
            networks.append(ipaddress.ip_network(f"{ip}{suffix}", strict=False))
    return networks
