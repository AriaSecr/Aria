import ipaddress
import socket
from datetime import datetime
from urllib.parse import urlparse


def clip(s, n=500):
    s = str(s)
    return s if len(s) <= n else s[:n] + f"... [truncated {len(s) - n} chars]"


def url_ok(url):
    """Allow only public http(s) URLs (blocks localhost / LAN / file://)."""
    try:
        u = urlparse(url)
    except Exception:
        return False, "malformed URL"
    if u.scheme not in ("http", "https") or not u.hostname:
        return False, "only http(s) URLs are allowed"
    try:
        for info in socket.getaddrinfo(u.hostname, None):
            ip = ipaddress.ip_address(info[4][0])
            if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
                    or ip.is_multicast or ip.is_unspecified):
                # covers localhost, RFC1918/RFC4193 LAN ranges, 169.254.0.0/16 (also used for
                # cloud instance metadata endpoints, a common SSRF target), 0.0.0.0, etc.
                return False, "private/local/reserved addresses are blocked"
    except socket.gaierror:
        return False, "cannot resolve that host"
    return True, ""


def parse_when(s):
    """ISO-8601 string -> timezone-aware datetime (naive = local time)."""
    dt = datetime.fromisoformat(str(s).strip().replace("Z", "+00:00"))
    return dt.astimezone() if dt.tzinfo is None else dt


def fmt_local(dt):
    return dt.astimezone().strftime("%a %d %b %Y, %H:%M")
