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


if __name__ == "__main__":
    import sys

    if "--update-golden" in sys.argv:
        GOLDEN.write_text(json.dumps(page_digests(), indent=1) + "\n")
        print("golden file updated")
    else:
        unittest.main()
