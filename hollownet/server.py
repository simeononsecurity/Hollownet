"""HTTP and HTTPS front. One certificate per site, chosen by TLS server name."""
from __future__ import annotations

import json
import socket
import ssl
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import __version__
from .catalog import Catalog
from .packs import PackStore, key_of, stub_for
from .pki import Issuer
from .render import JS, Renderer, css, svg

HANDSHAKE_TIMEOUT = 10
IDLE_TIMEOUT = 30
MAX_BODY = 1 << 20


class LeafStore:
    """Caches one TLS context per site. Issues a certificate on first use."""

    def __init__(self, issuer: Issuer, default_host: str = "localhost"):
        self.issuer = issuer
        self.default_host = default_host
        self._contexts: dict[str, tuple[float, ssl.SSLContext]] = {}
        self._lock = threading.Lock()

    def context(self, host: str | None) -> ssl.SSLContext:
        host = (host or self.default_host).lower()
        chain, key = self.issuer.ensure(host)
        stamp = chain.stat().st_mtime
        with self._lock:
            cached = self._contexts.get(str(chain))
            if cached and cached[0] == stamp:
                return cached[1]
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.minimum_version = ssl.TLSVersion.TLSv1_2
            ctx.load_cert_chain(chain, key)
            ctx.set_alpn_protocols(["http/1.1"])
            ctx.sni_callback = self._on_sni
            self._contexts[str(chain)] = (stamp, ctx)
            return ctx

    def _on_sni(self, sock: ssl.SSLSocket, name: str | None, _ctx) -> None:
        try:
            sock.context = self.context(name)
        except Exception as error:  # a bad name must not kill the listener
            print(json.dumps({"event": "sni_error", "name": name, "error": str(error)}), file=sys.stderr)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "nginx"
    sys_version = ""

    def setup(self):
        self.request.settimeout(HANDSHAKE_TIMEOUT)
        if isinstance(self.request, ssl.SSLSocket):
            self.request.do_handshake()
        self.request.settimeout(IDLE_TIMEOUT)
        super().setup()

    def version_string(self):
        return self.server_version

    def log_message(self, *args):
        pass

    # ---- plumbing -------------------------------------------------------
    def _send(self, status: int, body: bytes, ctype: str, extra: dict | None = None, kind: str = ""):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        if kind in ("mirror-asset", "stub", "img", "css", "js"):
            # Fonts and styles load across hosts. Answer the way a public asset host does.
            origin = self.headers.get("Origin")
            self.send_header("Access-Control-Allow-Origin", origin or "*")
            if origin:
                self.send_header("Access-Control-Allow-Credentials", "true")
                self.send_header("Vary", "Origin")
        for name, value in (extra or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)
        self.server.log(self, status, len(body), kind)

    def _host(self) -> str:
        host = (self.headers.get("Host") or self.server.app.default_host).split(":")[0].lower()
        return "".join(ch for ch in host if ch.isalnum() or ch in ".-")[:253] or self.server.app.default_host

    def do_HEAD(self):
        self.do_GET()

    def do_POST(self):
        # Forms accept nothing and store nothing. Drain the body, then show a page.
        length = min(int(self.headers.get("Content-Length") or 0), MAX_BODY)
        if length:
            self.rfile.read(length)
        self._send(303, b"", "text/html; charset=utf-8", {"Location": urlsplit(self.path).path or "/"}, "post")

    def do_GET(self):
        app = self.server.app
        host = self._host()
        parts = urlsplit(self.path)
        path = parts.path
        if path == "/_hn/root.crt":
            return self._send(200, app.root_pem, "application/x-x509-ca-cert",
                              {"Content-Disposition": 'attachment; filename="hollownet-root.crt"'}, "root")
        if path == "/_hn/health":
            return self._send(200, json.dumps({"ok": True, "version": __version__}).encode(), "application/json", kind="health")
        if path == "/_hn/catalog.json":
            starts = app.catalog.export(app.renderer.port) + app.packs.start_urls()
            return self._send(200, json.dumps(starts).encode(), "application/json", kind="catalog")
        if not self.server.tls and not self.server.trusted and app.redirect_http:
            port = "" if app.public_https_port == 443 else f":{app.public_https_port}"
            return self._send(301, b"", "text/html", {"Location": f"https://{host}{port}{self.path}"}, "redirect")
        cache = {"Cache-Control": "public, max-age=3600"}
        if path == "/_hn/site.css":
            query = parse_qs(parts.query)
            hue = int(query.get("h", ["200"])[0]) % 360 if query.get("h", ["200"])[0].isdigit() else 200
            category = query.get("c", ["news"])[0]
            return self._send(200, css(hue, category).encode(), "text/css; charset=utf-8", cache, "css")
        if path == "/_hn/site.js":
            return self._send(200, JS.encode(), "application/javascript", cache, "js")
        if path.startswith("/_hn/img/") or (path == "/favicon.ico" and not app.packs.find(host, self.path)):
            query = parse_qs(parts.query)
            size = [int(query.get(k, [d])[0]) if query.get(k, [d])[0].isdigit() else int(d)
                    for k, d in (("w", "64"), ("h", "64"))]
            name = host if path == "/favicon.ico" else path
            return self._send(200, svg(app.catalog.seed, name, *size).encode(), "image/svg+xml", cache, "img")
        if path == "/robots.txt":
            return self._send(200, b"User-agent: *\nAllow: /\n", "text/plain", kind="robots")
        # Mirrored content first: exact URL, then a redirect the real site issued.
        hit = app.packs.find(host, self.path)
        if hit:
            pack, entry = hit
            wanted = self.headers.get("Range")
            if wanted and not entry.get("page"):
                part = pack.blob_range(entry, wanted)
                if part is None:
                    return self._send(416, b"", entry["type"], {"Accept-Ranges": "bytes"}, "mirror-asset")
                body, first, last, size = part
                return self._send(206, body, entry["type"],
                                  {**cache, "Accept-Ranges": "bytes", "Content-Range": f"bytes {first}-{last}/{size}"},
                                  "mirror-asset")
            body = pack.blob(entry)
            if entry.get("page"):
                body = app.packs.finish_html(pack, key_of(f"//{host}{self.path}"), body,
                                             app.renderer.cross_links(pack.site, self.path))
            return self._send(200, body, entry["type"], None if entry.get("page") else {**cache, "Accept-Ranges": "bytes"},
                              "mirror-page" if entry.get("page") else "mirror-asset")
        location = app.packs.redirect(host, self.path)
        if location:
            return self._send(302, b"", "text/html", {"Location": location}, "mirror-redirect")
        stub = stub_for(path, self.headers.get("Sec-Fetch-Dest", ""))
        if stub:
            return self._send(stub[0], stub[2], stub[1], kind="stub")
        pack = app.packs.site_for(host)
        if pack:  # unmirrored URL of a mirrored site: land on a mirrored page
            return self._send(302, b"", "text/html", {"Location": app.packs.page_url(pack, self.path)}, "mirror-remap")
        page, kind = app.renderer.page(host, self.path)
        self._send(200, page.encode(), "text/html; charset=utf-8", kind=kind)


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128

    def __init__(self, address, app, tls: bool, trusted: bool = False):
        self.app, self.tls, self.trusted = app, tls, trusted
        if ":" in address[0]:
            self.address_family = socket.AF_INET6
        super().__init__(address, Handler)

    def get_request(self):
        sock, addr = self.socket.accept()
        if self.tls:
            sock = self.app.leaves.context(None).wrap_socket(
                sock, server_side=True, do_handshake_on_connect=False
            )
        return sock, addr

    def handle_error(self, request, client_address):
        error = sys.exc_info()[1]
        if isinstance(error, (ssl.SSLError, OSError)):
            return  # failed handshakes and dropped clients are normal traffic
        super().handle_error(request, client_address)

    def log(self, handler: Handler, status: int, size: int, kind: str):
        if not self.app.access_log:
            return
        record = {
            "ts": round(time.time(), 3), "client": handler.client_address[0],
            "tls": self.tls, "host": handler.headers.get("Host", ""), "method": handler.command,
            "target": handler.path[:300], "status": status, "bytes": size, "kind": kind,
            "ua": (handler.headers.get("User-Agent") or "")[:120],
        }
        print(json.dumps(record), file=self.app.access_log, flush=True)


class App:
    """Holds shared state and runs the HTTP and HTTPS listeners."""

    def __init__(self, pki_dir: Path, seed: str = "hollownet", bind: str = "0.0.0.0",
                 http_port: int = 80, https_port: int = 443, redirect_http: bool = True,
                 public_https_port: int | None = None, access_log=sys.stdout,
                 packs_dir: Path | None = None, proxy_port: int | None = None):
        pki_dir = Path(pki_dir)
        self.catalog = Catalog(seed)
        self.default_host = "localhost"
        self.leaves = LeafStore(Issuer(pki_dir), self.default_host)
        self.root_pem = (pki_dir / "root" / "root.crt").read_bytes()
        self.redirect_http = redirect_http
        self.access_log = access_log
        self.http = _Server((bind, http_port), self, tls=False)
        self.https = _Server((bind, https_port), self, tls=True)
        # Plain listener for a TLS-terminating reverse proxy in front. Serves pages, never redirects.
        self.proxy = _Server((bind, proxy_port), self, tls=False, trusted=True) if proxy_port is not None else None
        self.http_port = self.http.server_address[1]
        self.https_port = self.https.server_address[1]
        self.public_https_port = public_https_port or self.https_port
        self.packs = PackStore(packs_dir, seed, self.public_https_port)
        self.renderer = Renderer(self.catalog, self.public_https_port, self.packs)
        self._threads: list[threading.Thread] = []

    def _servers(self):
        return [s for s in (self.http, self.https, self.proxy) if s]

    def start(self) -> None:
        for server in self._servers():
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self._threads.append(thread)

    def stop(self) -> None:
        for server in self._servers():
            server.shutdown()
            server.server_close()
