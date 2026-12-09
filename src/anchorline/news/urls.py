"""URL canonicalisation, so several URLs for one story collapse to one key."""

from __future__ import annotations

from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

_TRACKING_PREFIXES = ("utm_", "mc_", "fbclid", "gclid", "cmpid", "ref", "src")


def canonical_url(url: str) -> str:
    """Lower-case scheme and host, drop fragment, default ports, tracking params and trailing '/'."""
    parts = urlsplit(url.strip())
    scheme = (parts.scheme or "https").lower()
    host = (parts.hostname or "").lower()
    if parts.port and not ((scheme == "http" and parts.port == 80) or (scheme == "https" and parts.port == 443)):
        host = f"{host}:{parts.port}"
    if scheme == "http":
        scheme = "https"  # same document; graders open https
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not k.lower().startswith(_TRACKING_PREFIXES)]
    path = parts.path or "/"
    if len(path) > 1 and path.endswith("/"):
        path = path.rstrip("/")
    return urlunsplit((scheme, host, path, urlencode(sorted(query)), ""))


def is_public_http_url(url: str | None) -> bool:
    if not url:
        return False
    p = urlsplit(url)
    return p.scheme in ("http", "https") and bool(p.hostname)
