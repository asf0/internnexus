"""Keyed, non-reversible pseudonyms for client IP addresses."""

from __future__ import annotations

import hashlib
import hmac

from app.infra.config import get_settings


def pseudonymize_ip(client_ip: str, *, purpose: str) -> str:
    """Return a stable 16-hex-char pseudonym for ``client_ip``.

    ``purpose`` separates uses, so a value from the request log cannot be
    joined against click analytics. Stable per deployment key: the same
    address always maps to the same value, which is all abuse triage needs.
    """
    secret = get_settings().resolved_ip_hash_secret.encode("utf-8")
    payload = f"{purpose}:{client_ip}".encode("utf-8")
    return hmac.new(secret, payload, hashlib.sha256).hexdigest()[:16]
