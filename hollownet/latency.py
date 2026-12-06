"""Per-site latency profiles.

Each named profile is a (min_ms, max_ms) band that models a class of link, from
a fast LAN to a slow satellite hop. A site draws a stable base delay from its
band, derived from its name, so the same site always feels the same on the wire.
Optional jitter varies each request a little, the way a real network does, and
'vary' spreads sites across several profiles so a lab holds a mix of fast and
slow sites instead of one flat delay.
"""
from __future__ import annotations

import hashlib
import random

# name -> (min_ms, max_ms)
PROFILES: dict[str, tuple[int, int]] = {
    "none": (0, 0),
    "lan": (1, 5),
    "broadband": (15, 60),
    "dsl": (40, 120),
    "mobile": (60, 200),
    "dialup": (150, 400),
    "satellite": (500, 800),
}

# Profiles that 'vary' spreads sites across, weighted from common to rare by how
# often each name appears.
VARY_MIX: tuple[str, ...] = (
    "lan", "broadband", "broadband", "broadband",
    "dsl", "dsl", "mobile", "mobile", "satellite",
)


def _digest(text: str) -> int:
    return int.from_bytes(hashlib.sha256(text.encode()).digest()[:8], "big")


def base_delay_ms(host: str, min_ms: int, max_ms: int) -> int:
    """A stable delay in [min_ms, max_ms] for one host."""
    if max_ms <= 0:
        return 0
    span = max(max_ms - min_ms, 0)
    return min_ms + (_digest(host) % (span + 1))


def site_band(host: str, min_ms: int, max_ms: int, vary: bool) -> tuple[int, int]:
    """The (min, max) band a host draws its delay from.

    With 'vary', each host is pinned to one profile from VARY_MIX by its name, so
    the mix is stable across restarts. Without it, every host shares [min, max].
    """
    if vary:
        name = VARY_MIX[_digest("profile|" + host) % len(VARY_MIX)]
        return PROFILES.get(name, (min_ms, max_ms))
    return (min_ms, max_ms)


def delay_ms(host: str, min_ms: int, max_ms: int, jitter_ms: int = 0,
             vary: bool = False, rng: random.Random | None = None) -> int:
    """Delay in milliseconds for one request to host, never negative."""
    low, high = site_band(host, min_ms, max_ms, vary)
    base = base_delay_ms(host, low, high)
    if jitter_ms > 0:
        r = rng or random
        base += r.randint(-jitter_ms, jitter_ms)
    return max(0, base)
