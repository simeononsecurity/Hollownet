"""Operating-system and browser connectivity checks.

Windows, Chrome/Android, Firefox, and Apple devices each probe a known URL to
decide whether the network has internet, and show a "no internet" warning or a
captive-portal popup when the probe fails. Answering these probes the way the
real endpoints do makes lab clients report a normal connection and stops the
popups, so a bot browses without interference.

Every response here is a fixed, well-known value. Matching is by host and path,
with the query string already removed by the caller.
"""
from __future__ import annotations

_APPLE_SUCCESS = b"<HTML><HEAD><TITLE>Success</TITLE></HEAD><BODY>Success</BODY></HTML>"

# (host, path) -> (status, content_type, body)
CHECKS: dict[tuple[str, str], tuple[int, str, bytes]] = {
    # Windows NCSI
    ("www.msftconnecttest.com", "/connecttest.txt"): (200, "text/plain", b"Microsoft Connect Test"),
    ("www.msftncsi.com", "/ncsi.txt"): (200, "text/plain", b"Microsoft NCSI"),
    ("ipv6.msftconnecttest.com", "/connecttest.txt"): (200, "text/plain", b"Microsoft Connect Test"),
    ("edge.microsoft.com", "/captiveportal/generate_204"): (204, "text/plain", b""),
    # Chrome and Android
    ("connectivitycheck.gstatic.com", "/generate_204"): (204, "text/plain", b""),
    ("www.google.com", "/generate_204"): (204, "text/plain", b""),
    ("clients1.google.com", "/generate_204"): (204, "text/plain", b""),
    ("clients3.google.com", "/generate_204"): (204, "text/plain", b""),
    ("clients4.google.com", "/generate_204"): (204, "text/plain", b""),
    ("android.clients.google.com", "/generate_204"): (204, "text/plain", b""),
    ("connectivitycheck.android.com", "/generate_204"): (204, "text/plain", b""),
    ("play.googleapis.com", "/generate_204"): (204, "text/plain", b""),
    # Firefox
    ("detectportal.firefox.com", "/success.txt"): (200, "text/plain", b"success\n"),
    ("detectportal.firefox.com", "/canonical.html"):
        (200, "text/html",
         b'<meta http-equiv="refresh" content="0;url=https://support.mozilla.org/kb/captive-portal"/>'),
    # Apple, including the alternate captive hosts Apple devices fall back to
    ("captive.apple.com", "/hotspot-detect.html"): (200, "text/html", _APPLE_SUCCESS),
    ("captive.apple.com", "/"): (200, "text/html", _APPLE_SUCCESS),
    ("www.apple.com", "/library/test/success.html"): (200, "text/html", _APPLE_SUCCESS),
    ("www.itools.info", "/"): (200, "text/html", _APPLE_SUCCESS),
    ("www.ibook.info", "/"): (200, "text/html", _APPLE_SUCCESS),
    ("www.airport.us", "/"): (200, "text/html", _APPLE_SUCCESS),
    ("www.thinkdifferent.us", "/"): (200, "text/html", _APPLE_SUCCESS),
    # Ubuntu / NetworkManager / GNOME / KDE
    ("connectivity-check.ubuntu.com", "/"): (204, "text/plain", b""),
    ("nmcheck.gnome.org", "/check_network_status.txt"): (200, "text/plain", b"NetworkManager is online\n"),
    ("networkcheck.kde.org", "/"): (200, "text/html", b"<html><body>OK</body></html>"),
}

# Hosts whose generate_204 at any path should return 204 (some clients vary the path).
GENERATE_204_HOSTS = frozenset(h for (h, p) in CHECKS if p.endswith("generate_204"))


def check(host: str, path: str):
    """Return (status, content_type, body) for a known probe, or None."""
    host = host.split(":")[0].lower()
    hit = CHECKS.get((host, path))
    if hit:
        return hit
    if host in GENERATE_204_HOSTS and path.endswith("/generate_204"):
        return 204, "text/plain", b""
    return None
