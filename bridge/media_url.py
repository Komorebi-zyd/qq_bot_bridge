"""Syntax-only validation for URLs sent to QQ; no local DNS or IP policy."""
import ipaddress
import re
from urllib.parse import urlsplit


# Also reject backslashes to avoid differences in authority parsing between clients.
UNSAFE_URL_CHARS = re.compile(r'[\s\x00-\x1f\x7f-\x9f\\]')
_AUTHORITY = re.compile(r'(?:\[[^\[\]]+\]|[^:\[\]]+)(?::[0-9]+)?\Z')
_HOST = re.compile(r'[a-z0-9._-]+\Z')


def validate_media_url(url, allowed_hosts=None):
    """Return the host for an HTTP(S) media URL, or raise a sanitized ValueError."""
    try:
        if not isinstance(url, str) or not url or len(url) > 8192 or UNSAFE_URL_CHARS.search(url):
            raise ValueError
        parts = urlsplit(url)
        if (parts.scheme not in ('http', 'https') or parts.username is not None
                or parts.password is not None or not _AUTHORITY.fullmatch(parts.netloc)):
            raise ValueError
        _ = parts.port  # Reject out-of-range ports (urlsplit parses them lazily).
        host = (parts.hostname or '').encode('idna').decode('ascii').lower()
        if parts.netloc.startswith('['):
            ipaddress.IPv6Address(host)
            if '%' in host:
                raise ValueError
        elif not _HOST.fullmatch(host) or any(not label for label in host.removesuffix('.').split('.')):
            raise ValueError
        if allowed_hosts and host not in {h.strip().lower() for h in allowed_hosts if h.strip()}:
            raise ValueError
        return host
    except (ValueError, UnicodeError):
        raise ValueError('media_url must be an HTTP or HTTPS link to the media file') from None


async def validate_public_media_url(url, allowed_hosts=None):
    """Compatibility wrapper for native forwarding; does not check public reachability."""
    validate_media_url(url, allowed_hosts)
    return url
