"""The in-environment control panel.

Served at a reserved host (hollownet.net by default) inside an isolated lab, so
an operator or a bot in the simulation can, without touching the host:

- issue and download a certificate for any name, signed by the lab authority;
- set a DNS record that points a name at an address in the environment;
- upload a payload and give it a download likelihood, so links to it appear on
  generated pages at that rate and a crawling bot picks it up at random.

This accepts input and stores it, unlike the rest of the service. Run it only on
isolated lab networks. State lives under <state>/control: dns.json, payloads.json,
and payloads/.
"""
from __future__ import annotations

import hmac
import html
import ipaddress
import json
import random
import re
import threading
from datetime import datetime, timezone
from pathlib import Path

from .pki import valid_host

NAME_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
MAX_PAYLOAD = 16 << 20  # 16 MiB per payload


def _safe_name(name: str) -> str | None:
    name = (name or "").strip()
    return name if NAME_OK.match(name) and "/" not in name and ".." not in name else None


class ControlStore:
    """DNS records, payloads, and certificate access for the control panel."""

    def __init__(self, control_dir: Path, issuer, leaves_default: str = "localhost"):
        self.dir = Path(control_dir)
        self.issuer = issuer
        self.payloads_dir = self.dir / "payloads"
        self.dns_path = self.dir / "dns.json"
        self.meta_path = self.dir / "payloads.json"
        self.audit_path = self.dir / "audit.log"
        self._lock = threading.Lock()
        self._audit_lock = threading.Lock()
        self.payloads_dir.mkdir(parents=True, exist_ok=True)

    # ---- audit log ------------------------------------------------------
    def log(self, action: str, target: str, client: str, ok: bool) -> None:
        """Append one control action to the audit log as a JSON line."""
        entry = {"time": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                 "action": action, "target": target, "client": client, "ok": bool(ok)}
        with self._audit_lock:
            with self.audit_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry) + "\n")

    def recent_audit(self, limit: int = 15) -> list[dict]:
        """The most recent audit entries, newest first."""
        try:
            lines = self.audit_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        out = []
        for line in reversed(lines[-limit:]):
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
        return out

    # ---- DNS records ----------------------------------------------------
    def dns_records(self) -> dict[str, str]:
        try:
            return json.loads(self.dns_path.read_text())
        except (OSError, ValueError):
            return {}

    def add_dns(self, name: str, address: str) -> str | None:
        name = (name or "").strip(".").lower()
        if not valid_host(name):
            return "not a valid host name"
        try:
            ipaddress.ip_address(address.strip())
        except ValueError:
            return "not a valid IP address"
        with self._lock:
            records = self.dns_records()
            records[name] = address.strip()
            self.dns_path.write_text(json.dumps(records, indent=2, sort_keys=True))
        return None

    def remove_dns(self, name: str) -> None:
        with self._lock:
            records = self.dns_records()
            records.pop((name or "").strip(".").lower(), None)
            self.dns_path.write_text(json.dumps(records, indent=2, sort_keys=True))

    # ---- payloads -------------------------------------------------------
    def payloads(self) -> dict[str, dict]:
        try:
            return json.loads(self.meta_path.read_text())
        except (OSError, ValueError):
            return {}

    def add_payload(self, name: str, data: bytes, weight: int, content_type: str) -> str | None:
        safe = _safe_name(name)
        if not safe:
            return "name may use letters, digits, dot, dash, underscore"
        if not data:
            return "no file content"
        if len(data) > MAX_PAYLOAD:
            return f"payload over {MAX_PAYLOAD >> 20} MiB"
        weight = max(0, min(100, int(weight)))
        with self._lock:
            (self.payloads_dir / safe).write_bytes(data)
            meta = self.payloads()
            meta[safe] = {"weight": weight, "type": content_type or "application/octet-stream",
                          "size": len(data)}
            self.meta_path.write_text(json.dumps(meta, indent=2, sort_keys=True))
        return None

    def remove_payload(self, name: str) -> None:
        safe = _safe_name(name)
        if not safe:
            return
        with self._lock:
            meta = self.payloads()
            meta.pop(safe, None)
            self.meta_path.write_text(json.dumps(meta, indent=2, sort_keys=True))
            target = self.payloads_dir / safe
            if target.exists():
                target.unlink()

    def payload_bytes(self, name: str) -> tuple[bytes, str] | None:
        safe = _safe_name(name)
        if not safe:
            return None
        meta = self.payloads().get(safe)
        target = self.payloads_dir / safe
        if not meta or not target.is_file():
            return None
        return target.read_bytes(), meta["type"]

    def pick_payload(self, rng: random.Random) -> str | None:
        """Choose a payload to link, each independently by its weight percent."""
        for name, meta in sorted(self.payloads().items()):
            if rng.random() < meta.get("weight", 0) / 100.0:
                return name
        return None

    DOWNLOAD_WORDS = ("Download", "Get the file", "Direct link", "Mirror",
                      "Free download", "Grab it here", "Latest build")

    def page_links(self, rng: random.Random) -> list[tuple[str, str]]:
        """Payload links to drop into a generated page, each rolled by its weight."""
        links = []
        for name, meta in sorted(self.payloads().items()):
            if rng.random() < meta.get("weight", 0) / 100.0:
                links.append((f"/_hn/dl/{name}", f"{rng.choice(self.DOWNLOAD_WORDS)}: {name}"))
        return links

    # ---- certificates ---------------------------------------------------
    def issue(self, host: str) -> bool:
        host = (host or "").strip(".").lower()
        if not valid_host(host):
            return False
        self.issuer.ensure(host)  # writes the leaf under the PKI tree
        return True

    def cert_text(self, host: str, which: str) -> str | None:
        host = (host or "").strip(".").lower()
        if not valid_host(host):
            return None
        try:
            chain, key = self.issuer.ensure(host)
        except ValueError:
            return None
        path = chain if which == "cert" else key
        try:
            return Path(path).read_text()
        except OSError:
            return None


def prompt_html(control_host: str) -> str:
    """A small token-entry page, shown when the panel is protected by a token."""
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Hollownet Control</title>
<style>body{{margin:0;height:100vh;display:grid;place-items:center;font:15px system-ui,sans-serif;
background:#0d1117;color:#e6edf3}}form{{background:#161b22;border:1px solid #30363d;border-radius:10px;
padding:24px;display:grid;gap:12px;width:280px}}h1{{margin:0;font-size:18px}}
input,button{{font:inherit;padding:9px 10px;border-radius:6px;border:1px solid #30363d;background:#0d1117;color:#e6edf3}}
button{{background:#1f6feb;border-color:#1f6feb;color:#fff;cursor:pointer}}</style></head><body>
<form method="get" action="/"><h1>Hollownet Control <span style="color:#8b949e;font-weight:400">{html.escape(control_host)}</span></h1>
<input name="token" type="password" placeholder="control token" autofocus required>
<button>Enter</button></form></body></html>"""


def panel_html(store: ControlStore, control_host: str, port: str, token: str = "") -> str:
    """The control panel page: current state plus the three forms."""
    tok = f'<input type="hidden" name="token" value="{html.escape(token, True)}">' if token else ""
    audit_rows = "".join(
        f'<tr><td>{html.escape(e.get("time", ""))}</td><td>{html.escape(e.get("action", ""))}</td>'
        f'<td>{html.escape(str(e.get("target", "")))}</td><td>{html.escape(e.get("client", ""))}</td>'
        f'<td>{"ok" if e.get("ok") else "denied"}</td></tr>'
        for e in store.recent_audit()) or '<tr><td colspan="5" class="empty">no actions yet</td></tr>'
    dns_rows = "".join(
        f"<tr><td>{html.escape(n)}</td><td>{html.escape(a)}</td>"
        f'<td><form method="post" action="/dns/delete"><input type="hidden" name="name" value="{html.escape(n, True)}">{tok}'
        f'<button>remove</button></form></td></tr>'
        for n, a in sorted(store.dns_records().items())) or '<tr><td colspan="3" class="empty">no records yet</td></tr>'
    pay_rows = "".join(
        f'<tr><td><a href="/_hn/dl/{html.escape(n, True)}">{html.escape(n)}</a></td>'
        f'<td>{meta.get("weight", 0)}%</td><td>{meta.get("size", 0):,} B</td>'
        f'<td><form method="post" action="/payload/delete"><input type="hidden" name="name" value="{html.escape(n, True)}">{tok}'
        f'<button>remove</button></form></td></tr>'
        for n, meta in sorted(store.payloads().items())) or '<tr><td colspan="4" class="empty">no payloads yet</td></tr>'
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Hollownet Control</title>
<style>
:root{{--a:#1f6feb;--bg:#0d1117;--panel:#161b22;--fg:#e6edf3;--mut:#8b949e;--line:#30363d}}
*{{box-sizing:border-box}}
body{{margin:0;font:15px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:var(--bg);color:var(--fg)}}
header{{padding:18px 28px;background:var(--panel);border-bottom:1px solid var(--line)}}
h1{{margin:0;font-size:20px}}h1 span{{color:var(--mut);font-weight:400;font-size:14px}}
main{{max-width:900px;margin:0 auto;padding:24px;display:grid;gap:22px}}
section{{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:18px 20px}}
h2{{margin:0 0 4px;font-size:16px}}p.hint{{margin:0 0 14px;color:var(--mut);font-size:13px}}
form.row{{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin:0 0 10px}}
input,button{{font:inherit;border-radius:6px;border:1px solid var(--line);padding:8px 10px;background:#0d1117;color:var(--fg)}}
input[type=range]{{padding:0}}button{{background:var(--a);border-color:var(--a);color:#fff;cursor:pointer}}
table{{width:100%;border-collapse:collapse;margin-top:8px;font-size:14px}}
th,td{{text-align:left;padding:6px 8px;border-bottom:1px solid var(--line)}}th{{color:var(--mut);font-weight:600}}
td.empty{{color:var(--mut)}}a{{color:#58a6ff}}
.warn{{background:#3d1d00;border:1px solid #7d4e00;color:#ffce88;padding:10px 14px;border-radius:8px;font-size:13px}}
.out{{display:flex;gap:14px;flex-wrap:wrap;margin-top:6px;font-size:14px}}
</style></head><body>
<header><h1>Hollownet Control <span>{html.escape(control_host)}</span></h1></header>
<main>
<div class="warn">Self-service for an isolated lab: anyone who reaches this page can issue certificates,
set DNS, and host payloads. Do not expose it outside the simulation.</div>

<section><h2>Certificates</h2>
<p class="hint">Issue a certificate for any name, signed by this deployment's authority,
and download the certificate and key to use on your own service in the environment.</p>
<form class="row" method="post" action="/cert">{tok}
  <input name="host" placeholder="shop.internal.example" size="30" required>
  <button>Issue</button>
</form>
<form class="row" method="get" action="/cert/download">{tok}
  <input name="host" placeholder="name already issued" size="30" required>
  <button name="which" value="cert">Download certificate</button>
  <button name="which" value="key">Download key</button>
</form>
</section>

<section><h2>DNS records</h2>
<p class="hint">Point a name at any address in the environment. The responder answers these before anything else.</p>
<form class="row" method="post" action="/dns">{tok}
  <input name="name" placeholder="intranet.example" size="24" required>
  <input name="address" placeholder="10.9.1.50" size="16" required>
  <button>Add record</button>
</form>
<table><tr><th>name</th><th>answers with</th><th></th></tr>{dns_rows}</table>
</section>

<section><h2>Payloads</h2>
<p class="hint">Upload a file and set how often links to it appear on generated pages.
A bot browsing the simulation picks it up at roughly that rate.</p>
<form class="row" method="post" action="/payload" enctype="multipart/form-data">{tok}
  <input name="name" placeholder="update.bin" size="18" required>
  <input type="file" name="file" required>
  <label>likelihood <input type="number" name="weight" min="0" max="100" value="10" style="width:70px"> %</label>
  <button>Upload</button>
</form>
<table><tr><th>payload</th><th>link rate</th><th>size</th><th></th></tr>{pay_rows}</table>
</section>

<section><h2>Recent actions</h2>
<p class="hint">The audit log of control actions, newest first. The full log is at
&lt;state&gt;/control/audit.log.</p>
<table><tr><th>time (UTC)</th><th>action</th><th>target</th><th>client</th><th>result</th></tr>{audit_rows}</table>
</section>
</main></body></html>"""


def parse_urlencoded(body: bytes) -> dict[str, str]:
    from urllib.parse import parse_qs
    return {k: v[0] for k, v in parse_qs(body.decode("utf-8", "replace")).items()}


def parse_multipart(body: bytes, boundary: str) -> tuple[dict[str, str], dict[str, tuple[str, bytes]]]:
    """Minimal multipart/form-data reader: returns text fields and uploaded files."""
    fields: dict[str, str] = {}
    files: dict[str, tuple[str, bytes]] = {}
    sep = b"--" + boundary.encode()
    for part in body.split(sep):
        part = part.strip(b"\r\n")
        if not part or part == b"--":
            continue
        head, _, data = part.partition(b"\r\n\r\n")
        headers = head.decode("utf-8", "replace")
        name = _field(headers, "name")
        if name is None:
            continue
        filename = _field(headers, "filename")
        if filename is not None:
            files[name] = (filename, data)
        else:
            fields[name] = data.decode("utf-8", "replace").strip()
    return fields, files


def _field(headers: str, key: str) -> str | None:
    m = re.search(rf'{key}="([^"]*)"', headers)
    return m.group(1) if m else None


def _boundary(content_type: str) -> str:
    """Pull the boundary from a Content-Type, quoted or not."""
    m = re.search(r'boundary="?([^";]+)"?', content_type or "")
    return m.group(1).strip() if m else ""


def _cookie(cookie_header: str, name: str) -> str:
    for part in (cookie_header or "").split(";"):
        key, _, value = part.strip().partition("=")
        if key == name:
            return value
    return ""


class ControlRouter:
    """Maps the control host's GET and POST requests onto a ControlStore.

    When a token is set, the panel, the certificate download, and every action
    require it. The token travels as the ?token= query, an hn_control cookie set
    on first entry, or a hidden form field. Reading a payload is never gated, so
    bots still pick payloads up.
    """

    COOKIE = "hn_control"

    def __init__(self, store: ControlStore, control_host: str, port: str, token: str | None = None):
        self.store = store
        self.control_host = control_host
        self.port = port
        self.token = token or None

    def _authed(self, presented: str) -> bool:
        return not self.token or hmac.compare_digest(presented or "", self.token)

    def handle_get(self, path: str, query: dict[str, str], cookie: str = "", client: str = ""):
        """Return (status, body, content_type, extra_headers) or None to fall through."""
        presented = query.get("token") or _cookie(cookie, self.COOKIE)
        if path in ("", "/"):
            if not self._authed(presented):
                return (200, prompt_html(self.control_host).encode(), "text/html; charset=utf-8",
                        {"Cache-Control": "no-store"})
            extra = {"Cache-Control": "no-store"}
            if self.token and query.get("token"):
                extra["Set-Cookie"] = f"{self.COOKIE}={self.token}; Path=/; HttpOnly; SameSite=Strict"
            body = panel_html(self.store, self.control_host, self.port, self.token or "").encode()
            return 200, body, "text/html; charset=utf-8", extra
        if path == "/cert/download":
            if not self._authed(presented):
                return 403, b"forbidden", "text/plain", {}
            which = "key" if query.get("which") == "key" else "cert"
            host_q = query.get("host", "")
            text = self.store.cert_text(host_q, which)
            self.store.log("cert_download", f"{host_q} {which}", client, text is not None)
            if text is None:
                return 404, b"no such certificate", "text/plain", {}
            host = (host_q or "host").strip(".").lower()
            fname = f"{host}.{'key' if which == 'key' else 'crt'}"
            return (200, text.encode(), "application/x-pem-file",
                    {"Content-Disposition": f'attachment; filename="{fname}"', "Cache-Control": "no-store"})
        return None

    def handle_post(self, path: str, content_type: str, body: bytes, cookie: str = "", client: str = "") -> str:
        """Process a form submission. Return the path to redirect to."""
        ctype = (content_type or "").lower()
        if path == "/payload" and "multipart/form-data" in ctype:
            boundary = _boundary(content_type)
            fields, files = parse_multipart(body, boundary) if boundary else ({}, {})
        else:
            fields, files = parse_urlencoded(body), {}
        presented = fields.get("token") or _cookie(cookie, self.COOKIE)
        if not self._authed(presented):
            self.store.log("denied", path, client, False)
            return "/"
        if path == "/payload":
            name = fields.get("name", "")
            filename, data = files.get("file", ("", b""))
            if not name and filename:
                name = filename
            try:
                weight = int(fields.get("weight", "0"))
            except ValueError:
                weight = 0
            err = self.store.add_payload(name, data, weight, _guess_type(filename))
            self.store.log("payload_add", name, client, err is None)
            return "/"
        if path == "/cert":
            host = fields.get("host", "")
            ok = self.store.issue(host)
            self.store.log("cert_issue", host, client, ok)
            return f"/?issued={host}" if host else "/"
        if path == "/dns":
            name, address = fields.get("name", ""), fields.get("address", "")
            err = self.store.add_dns(name, address)
            self.store.log("dns_add", f"{name} -> {address}", client, err is None)
            return "/"
        if path == "/dns/delete":
            name = fields.get("name", "")
            self.store.remove_dns(name)
            self.store.log("dns_remove", name, client, True)
            return "/"
        if path == "/payload/delete":
            name = fields.get("name", "")
            self.store.remove_payload(name)
            self.store.log("payload_remove", name, client, True)
            return "/"
        return "/"


def _guess_type(filename: str) -> str:
    import mimetypes
    return mimetypes.guess_type(filename)[0] or "application/octet-stream"
