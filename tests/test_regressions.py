"""Regression tests. Each one pins a defect that was found and fixed, so it stays fixed.

Also holds golden checks: generated pages must not change by accident, because
bots and recorded demos depend on a stable web for a given seed.
"""
import hashlib
import http.client
import json
import socket
import ssl
import tempfile
import unittest
from pathlib import Path

from hollownet import pki, scrape
from hollownet.audit import _Links, audit
from hollownet.catalog import Catalog
from hollownet.render import Renderer
from hollownet.server import App

from .test_packs import POOR, RICH, make_pack

GOLDEN = Path(__file__).with_name("golden.json")
GOLDEN_URLS = [("cnn.com", "/"), ("google.com", "/search?q=flights"), ("brightcart-market.com", "/s/deals"),
               ("wikipedia.org", "/a/history-of-the-harbor"), ("never-listed.example", "/"),
               ("youtube.com", "/"), ("calder-bank.com", "/a/pricing-000042")]


def page_digests() -> dict:
    renderer = Renderer(Catalog(seed="hollownet"))
    return {f"{host}{path}": hashlib.sha256(renderer.page(host, path)[0].encode()).hexdigest()
            for host, path in GOLDEN_URLS}


class GoldenPages(unittest.TestCase):
    def test_generated_pages_match_the_golden_file(self):
        """Regenerate on purpose with: python -m tests.test_regressions --update-golden"""
        self.assertEqual(page_digests(), json.loads(GOLDEN.read_text()),
                         "Generated pages changed. If intended, update tests/golden.json and say so in the commit.")


class RenderRegressions(unittest.TestCase):
    def test_body_class_does_not_collide_with_search_form(self):
        # The body once carried class "search" on search sites, which pulled in the
        # .search form rule and broke the layout.
        page, _ = Renderer(Catalog()).page("google.com", "/")
        self.assertIn('<body class="cat-search">', page)
        self.assertNotIn('<body class="search">', page)

    def test_nonstandard_port_reaches_cross_links_and_asset_hosts(self):
        # Cross-site and asset-host links once dropped the port, so they failed off 443.
        renderer = Renderer(Catalog(), https_port=8443)
        for host in ("amazon.com", "cnn.com", "youtube.com"):
            page, _ = renderer.page(host, "/")
            absolute = [u.split('"')[0] for u in page.split('="https://')[1:]]
            self.assertTrue(absolute)
            self.assertTrue(all(":8443/" in u for u in absolute), [u for u in absolute if ":8443/" not in u][:3])
        default, _ = Renderer(Catalog()).page("amazon.com", "/")
        self.assertNotIn(":443", default)

    def test_subdomain_catalog_entries_resolve(self):
        # news.ycombinator.com once fell through to the registrable domain and lost its entry.
        catalog = Catalog()
        self.assertEqual(catalog.lookup("news.ycombinator.com").category, "forum")
        self.assertEqual(catalog.lookup("developer.mozilla.org").title, "MDN Web Docs")
        self.assertEqual(catalog.lookup("www.mozilla.org").title, "Mozilla")

    def test_search_text_cannot_inject_markup(self):
        page, _ = Renderer(Catalog()).page("google.com", "/search?q=%22%3E%3Cscript%3Ealert(1)%3C/script%3E")
        self.assertNotIn("<script>alert(1)", page)
        self.assertIn("&lt;script&gt;alert(1)", page)
        self.assertEqual(page.count("<script"), 1)  # only the site's own script tag


class CrawlRegressions(unittest.TestCase):
    def test_account_filter_looks_at_the_path_not_the_domain(self):
        # "cart" inside brightcart-market.com once excluded every page of the site.
        links = ["https://brightcart-market.com/s/deals", "https://brightcart-market.com/cart"]
        self.assertEqual(scrape.crawlable(links, "brightcart-market.com"), ["https://brightcart-market.com/s/deals"])

    def test_quality_gate_constants_hold(self):
        # Block pages of 103 to 1682 bytes once became packs.
        self.assertGreaterEqual(scrape.MIN_PAGE_BYTES, 4000)
        self.assertGreaterEqual(scrape.MIN_PAGE_LINKS, 3)

    def test_default_scroll_reaches_past_the_old_fixed_limit(self):
        self.assertGreater(scrape.DEFAULT_SCROLL, 12000)
        self.assertIn("maxScroll", scrape.SNAPSHOT_JS)

    def test_media_types_stay_out_of_the_default_keep_list(self):
        self.assertFalse(any(t.startswith(("video", "audio")) for t in scrape.KEEP_TYPES))


class AuditRegressions(unittest.TestCase):
    def test_only_render_links_count_as_assets(self):
        # Canonical, alternate, and preconnect links were once fetched as assets and failed the audit.
        parser = _Links()
        parser.feed('<link rel="canonical" href="https://a.test/"><link rel="alternate" hreflang="de" href="/de">'
                    '<link rel="preconnect" href="https://cdn.test"><link rel="stylesheet" href="/s.css">'
                    '<link rel="shortcut icon" href="/f.ico"><img src="data:image/gif;base64,AA"><img src="/i.png">'
                    '<script src="/a.js"></script>')
        self.assertEqual(parser.assets, [("/s.css", "style"), ("/f.ico", "image"), ("/i.png", "image"), ("/a.js", "script")])


class ServiceRegressions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        pki.init(root / "pki")
        make_pack(root / "packs", "mirrored.test",
                  {"www.mirrored.test/": RICH, "www.mirrored.test/about": POOR},
                  {"cdn.assets.test/font.woff2?v=1": (b"wOF2-bytes", "font/woff2"),
                   "www.mirrored.test/favicon.ico": (b"ICO-bytes", "image/x-icon")},
                  {"mirrored.test/": "https://www.mirrored.test/"})
        cls.app = App(root / "pki", bind="127.0.0.1", http_port=0, https_port=0, proxy_port=0,
                      access_log=None, packs_dir=root / "packs")
        cls.app.start()
        cls.root = str(root / "pki" / "root" / "root.crt")
        cls.ctx = ssl.create_default_context(cafile=cls.root)
        cls.ctx.minimum_version = ssl.TLSVersion.TLSv1_2

    @classmethod
    def tearDownClass(cls):
        cls.app.stop()
        cls.tmp.cleanup()

    def https(self, host, target, headers=None, method="GET"):
        sock = self.ctx.wrap_socket(socket.create_connection(("127.0.0.1", self.app.https_port)), server_hostname=host)
        conn = http.client.HTTPConnection("127.0.0.1", self.app.https_port)
        conn.sock = sock
        conn.request(method, target, headers={"Host": host, **(headers or {})})
        response = conn.getresponse()
        body = response.read()
        conn.close()
        return response, body

    def plain(self, port, host, target):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", target, headers={"Host": host})
        response = conn.getresponse()
        body = response.read()
        conn.close()
        return response, body

    def test_catalog_is_served_on_plain_http(self):
        # The catalog once sat behind the HTTPS redirect, so tools without the root could not read it.
        response, body = self.plain(self.app.http_port, "any.test", "/_hn/catalog.json")
        self.assertEqual(response.status, 200)
        self.assertTrue(any(row["category"] == "mirrored" for row in json.loads(body)))

    def test_cross_origin_assets_carry_cors_headers(self):
        # Fonts and styles on other hosts once failed in the browser for lack of this header.
        response, _ = self.https("cdn.assets.test", "/font.woff2?v=1", {"Origin": "https://www.mirrored.test"})
        self.assertEqual(response.getheader("Access-Control-Allow-Origin"), "https://www.mirrored.test")
        self.assertEqual(response.getheader("Access-Control-Allow-Credentials"), "true")
        response, _ = self.https("cdn.assets.test", "/font.woff2?v=1")
        self.assertEqual(response.getheader("Access-Control-Allow-Origin"), "*")
        response, _ = self.https("www.mirrored.test", "/")
        self.assertIsNone(response.getheader("Access-Control-Allow-Origin"))

    def test_changed_cache_buster_still_finds_the_asset(self):
        self.assertEqual(self.https("cdn.assets.test", "/font.woff2?v=2")[1], b"wOF2-bytes")
        self.assertEqual(self.https("cdn.assets.test", "/font.woff2")[1], b"wOF2-bytes")

    def test_mirrored_favicon_wins_over_the_generated_one(self):
        self.assertEqual(self.https("www.mirrored.test", "/favicon.ico")[1], b"ICO-bytes")
        response, _ = self.https("generated-only.test", "/favicon.ico")
        self.assertEqual(response.getheader("Content-Type"), "image/svg+xml")

    def test_audit_follows_redirects_and_passes_with_packs(self):
        # The audit once reported every mirrored start URL as a failure because it stopped at the 302.
        result = audit("127.0.0.1", self.app.https_port, self.root,
                       [f"https://mirrored.test:{self.app.https_port}/", f"https://cnn.com:{self.app.https_port}/"],
                       max_pages=40)
        self.assertEqual(result["problems"], [])

    def test_proxy_listener_serves_pages_without_redirect(self):
        response, body = self.plain(self.app.proxy.server_address[1], "cnn.com", "/")
        self.assertEqual(response.status, 200)
        self.assertIn(b"<title>CNN", body)
        response, _ = self.plain(self.app.http_port, "cnn.com", "/")
        self.assertEqual(response.status, 301)

    def test_head_has_no_body_and_host_header_is_sanitized(self):
        response, body = self.https("cnn.com", "/", method="HEAD")
        self.assertEqual((response.status, body), (200, b""))
        self.assertGreater(int(response.getheader("Content-Length")), 1000)
        response, _ = self.plain(self.app.http_port, 'evil.test"><script>', "/x")
        self.assertEqual(response.status, 301)
        self.assertNotIn("<", response.getheader("Location"))
        self.assertNotIn('"', response.getheader("Location"))

    def test_server_header_does_not_leak_python(self):
        response, _ = self.https("cnn.com", "/")
        self.assertNotIn("Python", response.getheader("Server"))


class SecurityReviewRegressions(unittest.TestCase):
    """Findings of the independent pre-release security review. Each stays fixed."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        pki.init(cls.root / "pki")
        make_pack(cls.root / "packs", "mirrored.test", {"www.mirrored.test/": RICH},
                  {"www.mirrored.test/a.css": (b"body{}", "text/css")})
        cls.app = App(cls.root / "pki", bind="127.0.0.1", http_port=0, https_port=0, access_log=None,
                      packs_dir=cls.root / "packs")
        cls.app.start()
        cls.ctx = ssl.create_default_context(cafile=str(cls.root / "pki" / "root" / "root.crt"))
        cls.ctx.minimum_version = ssl.TLSVersion.TLSv1_2

    @classmethod
    def tearDownClass(cls):
        cls.app.stop()
        cls.tmp.cleanup()

    def raw(self, request: bytes) -> bytes:
        with socket.create_connection(("127.0.0.1", self.app.http_port), 5) as sock:
            sock.sendall(request)
            sock.settimeout(5)
            data = b""
            try:
                while chunk := sock.recv(65536):
                    data += chunk
            except TimeoutError:
                pass
            return data

    def https(self, host, target):
        sock = self.ctx.wrap_socket(socket.create_connection(("127.0.0.1", self.app.https_port)), server_hostname=host)
        conn = http.client.HTTPConnection("127.0.0.1", self.app.https_port)
        conn.sock = sock
        conn.request("GET", target, headers={"Host": host})
        response = conn.getresponse()
        body = response.read()
        conn.close()
        return response, body

    def test_server_name_never_becomes_a_path(self):
        # A TLS server name of /tmp/evil once created that folder and wrote a key into it.
        issuer = pki.Issuer(self.root / "pki")
        outside = self.root / "outside"
        for name in (str(outside), "../../escape", "..", "", "a/b", "a\\b", "x" * 300, "bad name", "a..b"):
            with self.assertRaises(ValueError, msg=name):
                issuer.ensure(name)
        self.assertFalse(outside.exists())
        self.assertFalse((self.root / "escape").exists())
        default = self.app.leaves.context(None)
        self.assertIs(self.app.leaves.context(str(outside)), default)
        self.assertTrue(pki.valid_host("_dmarc.example.com") and pki.valid_host("10.1.2.3") and pki.valid_host("xn--bcher-kva.example"))

    def test_bad_content_length_is_refused_not_buffered(self):
        # Content-Length: -1 once made the server read until the client hung up.
        for value in (b"-1", b"abc", b"9" * 40):
            reply = self.raw(b"POST /x HTTP/1.1\r\nHost: a.test\r\nContent-Length: " + value + b"\r\n\r\n")
            self.assertTrue(reply.startswith(b"HTTP/1.1 400"), (value, reply[:40]))
        reply = self.raw(b"POST /x HTTP/1.1\r\nHost: a.test\r\nContent-Length: 3\r\nConnection: close\r\n\r\nabc")
        self.assertTrue(reply.startswith(b"HTTP/1.1 303"))

    def test_names_per_site_are_capped_with_a_site_wildcard(self):
        issuer = pki.Issuer(self.root / "pki")
        for index in range(pki.MAX_SANS + 15):
            issuer.ensure(f"h{index}.flood.test")
        names = json.loads((self.root / "pki" / "leaves" / "flood.test" / "sans.json").read_text())
        self.assertLessEqual(len(names), pki.MAX_SANS)
        self.assertIn("*.flood.test", names)
        before = (self.root / "pki" / "leaves" / "flood.test" / "fullchain.pem").read_bytes()
        issuer.ensure("yet-another.flood.test")
        self.assertEqual(before, (self.root / "pki" / "leaves" / "flood.test" / "fullchain.pem").read_bytes())

    def test_site_limit_falls_back_to_the_default_certificate(self):
        issuer = pki.Issuer(self.root / "pki")
        issuer.ensure("counted.test")
        issuer._count = pki.MAX_SITES
        with self.assertRaises(ValueError):
            issuer.ensure("one-too-many.test")
        issuer.ensure("counted.test")  # known sites keep working

    def test_hostile_manifest_entries_are_dropped(self):
        # A blob of ../../etc/passwd was once served, and a type with CR LF became a response header.
        from hollownet.packs import PackStore
        folder = self.root / "hostile" / "evil.test"
        (folder / "blobs").mkdir(parents=True)
        (self.root / "hostile" / "secret.txt").write_text("secret")
        good = hashlib.sha256(RICH).hexdigest()
        (folder / "blobs" / good).write_bytes(RICH)
        (folder / "manifest.json").write_text(json.dumps({
            "site": "evil.test", "start": "https://evil.test/",
            "entries": {"evil.test/": {"blob": good, "type": "text/html", "page": True},
                        "evil.test/steal": {"blob": "../../secret.txt", "type": "text/plain"},
                        "evil.test/hdr": {"blob": good, "type": "text/html\r\nSet-Cookie: x=1"},
                        "evil.test/num": {"blob": 5, "type": "text/plain"}},
            "redirects": {"evil.test/r1": "https://ok.test/\r\nX-Injected: 1", "evil.test/r2": "javascript:alert(1)",
                          "evil.test/r3": "https://fine.test/"}}))
        store = PackStore(self.root / "hostile")
        self.assertEqual(sorted(store.packs["evil.test"].entries), ["evil.test/"])
        self.assertEqual(store.packs["evil.test"].redirects, {"evil.test/r3": "https://fine.test/"})
        self.assertIsNone(store.find("evil.test", "/steal"))

    def test_mirrored_content_cannot_run_script(self):
        for target in ("/", "/a.css"):
            response, _ = self.https("www.mirrored.test", target)
            self.assertIn("script-src 'none'", response.getheader("Content-Security-Policy"))
            self.assertEqual(response.getheader("X-Content-Type-Options"), "nosniff")
        response, _ = self.https("generated.test", "/")
        self.assertIsNone(response.getheader("Content-Security-Policy"))

    def test_crawler_refuses_names_that_are_paths(self):
        # A domain of ".." once mapped to the packs folder itself, which a failed crawl then deleted.
        import asyncio
        packs = self.root / "crawl-out"
        (packs / "keep.test").mkdir(parents=True)
        for name in ("..", "", str(self.root / "elsewhere"), "a/b"):
            result = asyncio.run(scrape.scrape_site(None, name, packs))
            self.assertEqual(result["pages"], 0)
            self.assertIn("error", result)
        self.assertTrue((packs / "keep.test").exists())
        listing = self.root / "list.csv"
        listing.write_text("domain\ngood.test\n../../etc\n/abs/path\nalso-good.org\n")
        self.assertEqual(scrape.domains_from(listing, 10), ["good.test", "also-good.org"])

    def test_ask_endpoint_and_number_limits(self):
        def plain(target):
            conn = http.client.HTTPConnection("127.0.0.1", self.app.http_port, timeout=5)
            conn.request("GET", target, headers={"Host": "a.test"})
            response = conn.getresponse()
            response.read()
            conn.close()
            return response.status

        self.assertEqual(plain("/_hn/ask?domain=shop.example.com"), 200)
        self.assertEqual(plain("/_hn/ask?domain=../../etc"), 403)
        self.assertEqual(plain("/_hn/ask"), 403)
        response, _ = self.https("a.test", "/_hn/site.css?h=" + "9" * 5000)
        self.assertEqual(response.status, 200)
        response, _ = self.https("a.test", "/_hn/img/1.svg?w=" + "9" * 5000)
        self.assertEqual(response.status, 200)

    def test_root_key_can_stay_off_the_disk(self):
        with tempfile.TemporaryDirectory() as tmp:
            info = pki.init(Path(tmp), keep_root_key=False)
            self.assertFalse((Path(tmp) / "root" / "root.key").exists())
            self.assertRegex(info["sha256"], r"^([0-9A-F]{2}:){31}[0-9A-F]{2}$")
            chain, _ = pki.Issuer(Path(tmp)).ensure("still-works.test")
            self.assertTrue(chain.exists())

    def test_random_host_serves_a_fresh_page_each_request(self):
        from hollownet.server import App
        app = App(self.root / "pki", bind="127.0.0.1", http_port=0, https_port=0, access_log=None,
                  random_hosts=["bot.lab", ".fuzz.lab"])
        app.start()
        try:
            ctx = ssl.create_default_context(cafile=str(self.root / "pki" / "root" / "root.crt"))
            ctx.minimum_version = ssl.TLSVersion.TLSv1_2

            def get(host):
                sock = ctx.wrap_socket(socket.create_connection(("127.0.0.1", app.https_port)), server_hostname=host)
                conn = http.client.HTTPConnection("127.0.0.1", app.https_port)
                conn.sock = sock
                conn.request("GET", "/", headers={"Host": host})
                r = conn.getresponse()
                body, cache = r.read(), r.getheader("Cache-Control")
                conn.close()
                return body, cache

            first, cache = get("bot.lab")
            second, _ = get("bot.lab")
            self.assertNotEqual(first, second)           # a different page every time
            self.assertEqual(cache, "no-store")
            self.assertNotEqual(get("a.fuzz.lab")[0], b"")   # subtree match serves a page
            stable_a, _ = get("cnn.com")
            stable_b, _ = get("cnn.com")
            self.assertEqual(stable_a, stable_b)         # ordinary hosts stay deterministic
        finally:
            app.stop()

    def test_connectivity_probes_answered_on_plain_http_without_redirect(self):
        from hollownet.server import App
        app = App(self.root / "pki", bind="127.0.0.1", http_port=0, https_port=0, access_log=None)
        app.start()
        try:
            import http.client
            def plain(host, path):
                c = http.client.HTTPConnection("127.0.0.1", app.http_port, timeout=5)
                c.request("GET", path, headers={"Host": host})
                r = c.getresponse()
                b = r.read()
                c.close()
                return r.status, b
            # These must NOT be redirected to HTTPS, or the OS marks the network offline.
            self.assertEqual(plain("www.msftconnecttest.com", "/connecttest.txt"), (200, b"Microsoft Connect Test"))
            self.assertEqual(plain("connectivitycheck.gstatic.com", "/generate_204")[0], 204)
            self.assertEqual(plain("detectportal.firefox.com", "/success.txt"), (200, b"success\n"))
            # an ordinary host still redirects to https
            self.assertEqual(plain("cnn.com", "/story")[0], 301)
        finally:
            app.stop()

    def test_connection_slots_are_bounded(self):
        from hollownet import server
        self.assertLessEqual(server.MAX_CONNECTIONS, 1024)
        self.assertLessEqual(server.MAX_CONTEXTS, 4096)


if __name__ == "__main__":
    import sys

    if "--update-golden" in sys.argv:
        GOLDEN.write_text(json.dumps(page_digests(), indent=1) + "\n")
        print("golden file updated")
    else:
        unittest.main()
