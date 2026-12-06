"""The set of simulated sites and what kind of site each one is."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from .pki import site_of

CATEGORIES = ("news", "shop", "search", "video", "social", "reference", "docs", "corporate", "forum",
              "blog", "wiki", "gov", "education")
DATA = Path(__file__).parent / "data" / "sites.json"


@dataclass(frozen=True)
class Site:
    host: str       # registrable name, the identity of the site
    title: str
    category: str
    real: bool      # True when the name belongs to a real-world site
    known: bool     # False for a name outside the catalog (catch-all)


def _digest(*parts: str) -> int:
    return int.from_bytes(hashlib.sha256("|".join(parts).encode()).digest()[:8], "big")


class Catalog:
    def __init__(self, seed: str = "hollownet", path: Path = DATA):
        self.seed = seed
        raw = json.loads(Path(path).read_text())
        self._sites: dict[str, Site] = {}
        for row in raw["sites"]:
            self._sites[row["host"]] = Site(
                row["host"], row["title"], row["category"], bool(row.get("real")), True
            )
        self.hosts = sorted(self._sites)

    def lookup(self, host: str) -> Site:
        """Return the site for any host name. Unknown names get a stable guess."""
        exact = host.split(":")[0].strip(".").lower()
        exact = exact[4:] if exact.startswith("www.") else exact
        name = site_of(exact)
        found = self._sites.get(exact) or self._sites.get(name)
        if found:
            return found
        label = name.split(".")[0]
        title = label.replace("-", " ").title() or "Untitled"
        category = CATEGORIES[_digest(self.seed, name, "category") % len(CATEGORIES)]
        return Site(name, title, category, False, False)

    def export(self, port: str = "") -> list[dict]:
        """Start URLs for a bot driver."""
        return [
            {"url": f"https://{s.host}{port}/", "title": s.title, "category": s.category, "real": s.real}
            for s in self._sites.values()
        ]
