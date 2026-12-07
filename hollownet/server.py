"""HTTP and HTTPS front. One certificate per site, chosen by TLS server name."""
from __future__ import annotations

import json
import socket
import ssl
import sys
import threading
import time
from collections import Counter, OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import __version__
from .catalog import Catalog
from .connectivity import check as connectivity_check
from .control import ControlRouter, ControlStore
from .custom import CustomStore
from .latency import delay_ms as _delay_ms
from .packs import PackStore, key_of, stub_for
from .pki import Issuer, valid_host
from .render import JS, Renderer, css, svg

HANDSHAKE_TIMEOUT = 10
IDLE_TIMEOUT = 30
MAX_BODY = 1 << 20
CONTROL_MAX_BODY = (16 << 20) + (1 << 20)  # a payload plus its multipart envelope


def _header_safe(value: str) -> str:
    """Drop CR and LF so a reflected or derived value can never split the response."""
    return value.replace("\r", "").replace("\n", "")


class Metrics:
    """Running counts of what the service served, for watching a bot run."""

    def __init__(self):
        self._lock = threading.Lock()
        self.requests = 0
        self.sites: Counter = Counter()
        self.payloads: Counter = Counter()

    def request(self) -> None:
        with self._lock:
            self.requests += 1

    def site(self, host: str) -> None:
        with self._lock:
            self.sites[host] += 1

    def payload(self, name: str) -> None:
        with self._lock:
            self.payloads[name] += 1

    def snapshot(self) -> dict:
        with self._lock:
            return {"requests": self.requests, "sites": dict(self.sites.most_common()),
                    "payloads": dict(self.payloads.most_common())}
MAX_CONTEXTS = 2048      # TLS contexts kept in memory
MAX_CONNECTIONS = 512    # per listener; further clients are dropped at accept


class LeafStore:
    """Caches one TLS context per site. Issues a certificate on first use."""

    def __init__(self, issuer: Issuer, default_host: str = "localhost"):
        self.issuer = issuer
        self.default_host = default_host
        self._contexts: OrderedDict[str, tuple[float, ssl.SSLContext]] = OrderedDict()
        self._lock = threading.Lock()

    def context(self, host: str | None) -> ssl.SSLContext:
        host = (host or self.default_host).lower()
        try:
            chain, key = self.issuer.ensure(host)
        except ValueError:
            # Not a host name, or a limit was reached: answer with the default certificate.
            chain, key = self.issuer.ensure(self.default_host)
        stamp = chain.stat().st_mtime
        with self._lock:
            cached = self._contexts.get(str(chain))
            if cached and cached[0] == stamp:
                self._contexts.move_to_end(str(chain))
                return cached[1]
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.minimum_version = ssl.TLSVersion.TLSv1_2
            ctx.load_cert_chain(chain, key)
            ctx.set_alpn_protocols(["http/1.1"])
            ctx.sni_callback = self._on_sni
            self._contexts[str(chain)] = (stamp, ctx)
            while len(self._contexts) > MAX_CONTEXTS:
                self._contexts.popitem(last=False)
            return ctx

    def _on_sni(self, sock: ssl.SSLSocket, name: str | None, _ctx) -> None:
        try:
            sock.context = self.context(name)
        except Exception as error:  # a bad name must not kill the listener
            print(json.dumps({"event": "sni_error", "name": name, "error": str(error)}), file=sys.stderr)


class RandomHosts:
    """The set of host names that serve a fresh random page each request.

    Names come from the command line and from a text file (one name per line,
    blank lines and lines starting with # ignored). A leading dot matches a
    whole subtree, so ".bots.lab" matches a.bots.lab and b.bots.lab. The file is
    reread at most every few seconds, so a bot operator edits it without a restart.
    """

    def __init__(self, names: list[str] | None, path: Path | None):
        self.path = Path(path) if path else None
        self._cli = {n.strip().lower() for n in (names or []) if n.strip()}
        self._file: set[str] = set()
        self._checked = 0.0
        self._stamp = None
        self._reload(force=True)

    def _reload(self, force: bool = False) -> None:
        if not self.path:
            return
        now = time.monotonic()
        if not force and now - self._checked < 5:
            return
        self._checked = now
        try:
            stamp = self.path.stat().st_mtime_ns
        except OSError:
            self._file = set()
            self._stamp = None
            return
        if stamp == self._stamp:
            return
        self._stamp = stamp
        self._file = {line.strip().lower() for line in self.path.read_text().splitlines()
                      if line.strip() and not line.strip().startswith("#")}

    def match(self, host: str) -> bool:
        host = host.split(":")[0].lower()
        self._reload()
        for name in self._cli | self._file:
            if name.startswith("."):
                if host == name[1:] or host.endswith(name):
                    return True
            elif host == name:
                return True
        return False

    @property
    def names(self) -> set[str]:
        self._reload()
        return self._cli | self._file


def _small_int(text: str, default: int) -> int:
    return int(text) if text.isdigit() and len(text) <= 5 else default


# Mirrored content comes from the open web. It must never run script in a lab browser.
MIRROR_HEADERS = {"Content-Security-Policy": "script-src 'none'; object-src 'none'; base-uri 'none'",
                  "X-Content-Type-Options": "nosniff"}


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
            self.send_header("Access-Control-Allow-Origin", _header_safe(origin) if origin else "*")
            if origin:
                self.send_header("Access-Control-Allow-Credentials", "true")
                self.send_header("Vary", "Origin")
        for name, value in (extra or {}).items():
            self.send_header(name, _header_safe(str(value)))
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
        app = self.server.app
        raw = self.headers.get("Content-Length") or "0"
        if not raw.isdigit() or len(raw) > 12:
            self.close_connection = True
            return self._send(400, b"", "text/plain", kind="bad-request")
        host = self._host()
        control = app.control_router is not None and host == app.control_host
        cap = CONTROL_MAX_BODY if control else MAX_BODY
        if int(raw) > cap:
            self.close_connection = True  # the rest is never read
        left = min(int(raw), cap)
        buf = bytearray()
        while left > 0:
            chunk = self.rfile.read(min(left, 65536))
            if not chunk:
                break
            buf += chunk
            left -= len(chunk)
        if control:
            # The control host accepts forms: cert requests, DNS records, payloads.
            where = app.control_router.handle_post(urlsplit(self.path).path,
                                                   self.headers.get("Content-Type", ""), bytes(buf),
                                                   self.headers.get("Cookie", ""), self.client_address[0])
            return self._send(303, b"", "text/html; charset=utf-8", {"Location": where}, "control")
        # Every other host accepts nothing and stores nothing: just redirect back.
        self._send(303, b"", "text/html; charset=utf-8", {"Location": urlsplit(self.path).path or "/"}, "post")

    def _latency(self, host: str) -> None:
        app = self.server.app
        if app.max_latency_ms <= 0 and not app.latency_vary:
            return
        # A stable per-host delay, optionally drawn from a per-site profile and
        # nudged by jitter, so each site has its own feel on the wire.
        ms = _delay_ms(host, app.min_latency_ms, app.max_latency_ms,
                       app.latency_jitter_ms, app.latency_vary)
        if ms > 0:
            time.sleep(ms / 1000.0)

    def do_GET(self):
        app = self.server.app
        host = self._host()
        parts = urlsplit(self.path)
        path = parts.path
        app.metrics.request()
        if path == "/_hn/root.crt":
            return self._send(200, app.root_pem, "application/x-x509-ca-cert",
                              {"Content-Disposition": 'attachment; filename="hollownet-root.crt"'}, "root")
        if path == "/_hn/ask":
            # A TLS proxy in front asks here before it issues a certificate for a name.
            name = parse_qs(parts.query).get("domain", [""])[0]
            return self._send(200 if valid_host(name) else 403, b"", "text/plain", kind="ask")
        if path == "/_hn/health":
            return self._send(200, json.dumps({"ok": True, "version": __version__}).encode(), "application/json", kind="health")
        if path == "/_hn/metrics":
            return self._send(200, json.dumps(app.metrics.snapshot()).encode(), "application/json",
                              {"Cache-Control": "no-store"}, "metrics")
        if path == "/_hn/catalog.json":
            starts = app.catalog.export(app.renderer.port) + app.packs.start_urls() + app.custom.start_urls()
            starts += [{"url": f"https://{n}{app.renderer.port}/", "title": n, "category": "random", "real": False}
                       for n in sorted(app.random_hosts.names) if not n.startswith(".")]
            return self._send(200, json.dumps(starts).encode(), "application/json", kind="catalog")
        if app.control is not None and path.startswith("/_hn/dl/"):
            # A payload link, reachable on any host so a crawling bot picks it up.
            got = app.control.payload_bytes(path[len("/_hn/dl/"):])
            if not got:
                return self._send(404, b"not found", "text/plain", kind="payload")
            body, ctype = got
            fname = path.rsplit("/", 1)[-1]
            app.metrics.payload(fname)
            return self._send(200, body, ctype,
                              {"Content-Disposition": f'attachment; filename="{fname}"',
                               "Cache-Control": "no-store"}, "payload")
        if app.control_router is not None and host == app.control_host:
            # The control panel owns this host. Serve it over HTTP or HTTPS alike.
            result = app.control_router.handle_get(path, {k: v[0] for k, v in parse_qs(parts.query).items()},
                                                   self.headers.get("Cookie", ""), self.client_address[0])
            if result is not None:
                status, body, ctype, extra = result
                return self._send(status, body, ctype, extra, "control")
            return self._send(303, b"", "text/html", {"Location": "/"}, "control")
        probe = connectivity_check(host, path)
        if probe:
            # OS and browser connectivity checks, mostly plain HTTP: answer before any redirect.
            return self._send(probe[0], probe[2], probe[1], {"Cache-Control": "no-store"}, "connectivity")
        if not self.server.tls and not self.server.trusted and app.redirect_http:
            port = "" if app.public_https_port == 443 else f":{app.public_https_port}"
            return self._send(301, b"", "text/html", {"Location": f"https://{host}{port}{self.path}"}, "redirect")
        if not path.startswith("/_hn/") and path != "/favicon.ico":
            # A page view on a site, as opposed to an asset or a utility endpoint.
            app.metrics.site(host)
        cache = {"Cache-Control": "public, max-age=3600"}
        if path == "/_hn/site.css":
            query = parse_qs(parts.query)
            hue = _small_int(query.get("h", ["200"])[0], 200) % 360
            category = query.get("c", ["news"])[0]
            return self._send(200, css(hue, category).encode(), "text/css; charset=utf-8", cache, "css")
        if path == "/_hn/site.js":
            return self._send(200, JS.encode(), "application/javascript", cache, "js")
        if path.startswith("/_hn/img/") or (path == "/favicon.ico" and not app.packs.find(host, self.path)):
            query = parse_qs(parts.query)
            size = [_small_int(query.get(k, ["64"])[0], 64) for k in ("w", "h")]
            name = host if path == "/favicon.ico" else path
            return self._send(200, svg(app.catalog.seed, name, *size).encode(), "image/svg+xml", cache, "img")
        if path == "/robots.txt":
            return self._send(200, b"User-agent: *\nAllow: /\n", "text/plain", kind="robots")
        self._latency(host)
        # Operator overlay first: exact bytes the operator placed, served as given.
        custom = app.custom.find(host, self.path)
        if custom:
            body, ctype, status, extra = custom
            return self._send(status, body, ctype, {**MIRROR_HEADERS, **extra}, "custom")
        # Mirrored content next: exact URL, then a redirect the real site issued.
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
                                  {**cache, **MIRROR_HEADERS, "Accept-Ranges": "bytes",
                                   "Content-Range": f"bytes {first}-{last}/{size}"}, "mirror-asset")
            body = pack.blob(entry)
            if entry.get("page"):
                body = app.packs.finish_html(pack, key_of(f"//{host}{self.path}"), body,
                                             app.renderer.cross_links(pack.site, self.path))
            return self._send(200, body, entry["type"],
                              dict(MIRROR_HEADERS) if entry.get("page") else {**cache, **MIRROR_HEADERS, "Accept-Ranges": "bytes"},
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
        if app.random_hosts.match(host):
            # A configured bot host: a brand-new random page every request, never cached.
            body = app.renderer.random_page(host, self.path).encode()
            return self._send(200, body, "text/html; charset=utf-8", {"Cache-Control": "no-store"}, "random")
        page, kind = app.renderer.page(host, self.path)
        self._send(200, page.encode(), "text/html; charset=utf-8", kind=kind)


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128

    def __init__(self, address, app, tls: bool, trusted: bool = False):
        self.app, self.tls, self.trusted = app, tls, trusted
        self._slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        if ":" in address[0]:
            self.address_family = socket.AF_INET6
        super().__init__(address, Handler)

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)  # too many open connections
            return
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()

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
                 packs_dir: Path | None = None, proxy_port: int | None = None,
                 custom_dir: Path | None = None, random_hosts: list[str] | None = None,
                 min_latency_ms: int = 0, max_latency_ms: int = 0,
                 latency_jitter_ms: int = 0, latency_vary: bool = False,
                 control_host: str | None = None, control_dir: Path | None = None,
                 control_token: str | None = None):
        pki_dir = Path(pki_dir)
        self.catalog = Catalog(seed)
        self.metrics = Metrics()
        self.default_host = "localhost"
        self.leaves = LeafStore(Issuer(pki_dir), self.default_host)
        self.root_pem = (pki_dir / "root" / "root.crt").read_bytes()
        self.redirect_http = redirect_http
        self.access_log = access_log
        self.min_latency_ms = max(0, min_latency_ms)
        self.max_latency_ms = max(self.min_latency_ms, max_latency_ms)
        self.latency_jitter_ms = max(0, latency_jitter_ms)
        self.latency_vary = latency_vary
        self.http = _Server((bind, http_port), self, tls=False)
        self.https = _Server((bind, https_port), self, tls=True)
        # Plain listener for a TLS-terminating reverse proxy in front. Serves pages, never redirects.
        self.proxy = _Server((bind, proxy_port), self, tls=False, trusted=True) if proxy_port is not None else None
        self.http_port = self.http.server_address[1]
        self.https_port = self.https.server_address[1]
        self.public_https_port = public_https_port or self.https_port
        self.packs = PackStore(packs_dir, seed, self.public_https_port)
        self.custom = CustomStore(custom_dir)
        # Hosts that serve a fresh random page on every request. Editable without a restart
        # via <custom>/random-hosts.txt, plus any names passed on the command line.
        self.random_hosts = RandomHosts(random_hosts, (custom_dir / "random-hosts.txt") if custom_dir else None)
        self.renderer = Renderer(self.catalog, self.public_https_port, self.packs)
        # The in-environment control panel. Off unless a control host is set.
        self.control_host = control_host.strip(".").lower() if control_host else None
        self.control = None
        self.control_router = None
        if self.control_host and control_dir is not None:
            self.control = ControlStore(Path(control_dir), self.leaves.issuer, self.default_host)
            self.control_router = ControlRouter(self.control, self.control_host, self.renderer.port,
                                                token=control_token)
            self.renderer.control = self.control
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
