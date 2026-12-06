"""Operator-supplied pages and files, served verbatim at a chosen URL.

A custom overlay lets the operator place exact content in the simulation: a
landing page for a scenario, a file a bot is meant to download, an EICAR test
file or a red-team payload for a controlled exercise. Hollownet serves the
bytes the operator puts there and generates nothing.

Layout under the custom directory (default: <state>/custom, or --custom):

    custom/<host>/<path>              a file served at https://<host>/<path>
    custom/<host>/index.html          served at https://<host>/
    custom/routes.json                optional per-URL settings

routes.json maps "host/path" (no scheme, no query) to options:

    {
      "files.example.com/update.bin": {
        "file": "payloads/stage1.bin",
        "type": "application/octet-stream",
        "download": "update.bin",
        "status": 200,
        "headers": {"X-Scenario": "phish-01"}
      },
      "login.bank.example/": {"file": "bank-login.html"}
    }

A routes.json entry wins over a file found by its path. `file` is resolved
under the custom directory and may not escape it. Everything the overlay
serves is content the operator placed by hand, so it is served as given,
with no link rewriting and no page generation.
"""
from __future__ import annotations

import json
import mimetypes
import threading
import time
from pathlib import Path

from .packs import _CONTROL, key_of
from .pki import valid_host

RESCAN_SECONDS = 5
SAFE_HOST = ".-_"  # a host folder name holds a DNS name; these extra characters are allowed


class CustomStore:
    def __init__(self, root: Path | None):
        self.root = Path(root) if root else None
        self.routes: dict[str, dict] = {}
        self._checked = 0.0
        self._stamp = None
        self._lock = threading.Lock()
        self.reload(force=True)

    def reload(self, force: bool = False) -> None:
        if not self.root or not self.root.is_dir():
            self.routes = {}
            return
        now = time.monotonic()
        if not force and now - self._checked < RESCAN_SECONDS:
            return
        with self._lock:
            self._checked = now
            routes_file = self.root / "routes.json"
            stamp = routes_file.stat().st_mtime_ns if routes_file.exists() else 0
            if stamp == self._stamp:
                return
            self._stamp = stamp
            routes = {}
            if routes_file.exists():
                try:
                    for key, value in json.loads(routes_file.read_text()).items():
                        if isinstance(value, dict) and value.get("file"):
                            routes[key_of("//" + key)] = value
                except (ValueError, OSError):
                    routes = {}
            self.routes = routes

    def _safe_file(self, relative: str) -> Path | None:
        # No parent segments: a URL or route must not climb out of its host folder
        # or reach routes.json and other operator files at the overlay root.
        parts = [p for p in relative.replace("\\", "/").split("/") if p not in ("", ".")]
        if any(p == ".." for p in parts) or not parts:
            return None
        try:
            target = (self.root / "/".join(parts)).resolve()
        except (OSError, ValueError):
            return None
        root = self.root.resolve()
        if target.is_file() and target != root / "routes.json" and target.is_relative_to(root) and target.parent != root:
            return target
        return None

    def find(self, host: str, target: str):
        """Return (body, content-type, status, extra headers) or None."""
        if not self.root:
            return None
        self.reload()
        key = key_of(f"//{host}{target}")
        path_key = key.split("?", 1)[0]
        route = self.routes.get(key) or self.routes.get(path_key)
        if route:
            file = self._safe_file(route["file"])
            if not file:
                return None
            ctype = route.get("type") or _guess(file)
            status = route.get("status", 200)
            headers = {str(k): str(v) for k, v in (route.get("headers") or {}).items()
                       if not _CONTROL.search(f"{k}{v}")}
            if route.get("download"):
                name = str(route["download"]).replace('"', "")
                headers["Content-Disposition"] = f'attachment; filename="{name}"'
            return file.read_bytes(), ctype, int(status), headers
        # No route entry: look for a file at the path under the host folder.
        host = host.split(":")[0].lower()
        if not valid_host(host):
            return None
        rel = path_key.split("/", 1)[1] if "/" in path_key else ""
        rel = rel or "index.html"
        file = self._safe_file(f"{host}/{rel}")
        if file is None and not rel.endswith((".html", ".htm")) and "/" not in rel.rstrip("/"):
            file = self._safe_file(f"{host}/{rel.rstrip('/')}/index.html")
        if file:
            return file.read_bytes(), _guess(file), 200, {}
        return None


    def start_urls(self) -> list[dict]:
        """Custom pages that look like a landing page, for the bot catalog."""
        if not self.root:
            return []
        out = []
        for key, route in self.routes.items():
            host = key.split("/", 1)[0]
            if (route.get("type") or "").startswith("text/html") or route["file"].endswith((".html", ".htm")):
                out.append({"url": f"https://{key}", "title": host, "category": "custom", "real": False})
        for index in self.root.glob("*/index.html"):
            host = index.parent.name
            url = f"https://{host}/"
            if not any(o["url"] == url for o in out):
                out.append({"url": url, "title": host, "category": "custom", "real": False})
        return out


def _guess(path: Path) -> str:
    ctype, _ = mimetypes.guess_type(path.name)
    if path.suffix.lower() in (".bin", ".exe", ".dll", ""):
        return "application/octet-stream"
    return ctype or "application/octet-stream"
