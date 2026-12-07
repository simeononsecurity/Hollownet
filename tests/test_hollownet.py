import json
import ssl
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlsplit

from hollownet import pki
from hollownet.audit import audit, fetch
from hollownet.catalog import Catalog
from hollownet.dns import DnsServer, Resolver, answer, query
from hollownet.render import Renderer
from hollownet.server import App


class SiteNames(unittest.TestCase):
    def test_grouping(self):
        self.assertEqual(pki.site_of("www.example.com"), "example.com")
        self.assertEqual(pki.site_of("a.b.bbc.co.uk"), "bbc.co.uk")
        self.assertEqual(pki.site_of("localhost"), "localhost")
        self.assertEqual(pki.site_of("10.0.0.1"), "10.0.0.1")

    def test_catalog_lookup(self):
        catalog = Catalog()
        self.assertEqual(catalog.lookup("www.wikipedia.org").category, "reference")
        self.assertEqual(catalog.lookup("news.ycombinator.com").title, "Hacker News")
        unknown = catalog.lookup("never-seen-before.example")
        self.assertFalse(unknown.known)
        self.assertEqual(unknown.category, catalog.lookup("never-seen-before.example").category)


class Pages(unittest.TestCase):
    def setUp(self):
        self.renderer = Renderer(Catalog())

    def test_same_url_same_page(self):
        a, _ = self.renderer.page("cnn.com", "/a/some-story-000123")
        b, _ = self.renderer.page("cnn.com", "/a/some-story-000123")
        self.assertEqual(a, b)
        c, _ = Renderer(Catalog(seed="other")).page("cnn.com", "/a/some-story-000123")
        self.assertNotEqual(a, c)

    def test_every_path_has_links(self):
        for host in ("google.com", "unknown-site.test", "amazon.com", "calder-bank.com"):
            for path in ("/", "/s/world", "/a/x", "/wp-login.php", "/search?q=<script>", "/deep/er/path.html"):
                page, _ = self.renderer.page(host, path)
                self.assertGreaterEqual(page.count("<a "), 10, (host, path))
                self.assertNotIn("<script>alert", page)
                self.assertNotIn('q=<script>"', page)

    def test_query_is_escaped(self):
        page, kind = self.renderer.page("google.com", '/search?q="><script>alert(1)</script>')
        self.assertEqual(kind, "search")
        self.assertNotIn("<script>alert(1)", page)


class Dns(unittest.TestCase):
    def test_single_and_plan(self):
        self.assertEqual(str(Resolver("10.9.0.2").address("a.example.com")), "10.9.0.2")
        with tempfile.TemporaryDirectory() as tmp:
            plan = Path(tmp) / "plan.json"
            plan.write_text(json.dumps({"pools": ["198.18.0.0/16", "203.0.113.0/24"], "hosts": {"pin.test": "192.0.2.7"}}))
            resolver = Resolver("10.9.0.2", plan)
            first = resolver.address("www.example.com")
            self.assertEqual(first, resolver.address("cdn.example.com"))
            self.assertNotEqual(first, resolver.address("other.org"))
            self.assertEqual(str(resolver.address("pin.test")), "192.0.2.7")

    def test_junk_and_live(self):
        self.assertIsNone(answer(Resolver("10.9.0.2"), b"\x00"))
        server = DnsServer(Resolver("10.9.0.2"), "127.0.0.1", 0)
        server.start()
        try:
            self.assertEqual(query("127.0.0.1", server.port, "anything.at.all"), ["10.9.0.2"])
            self.assertEqual(query("127.0.0.1", server.port, "anything.at.all", qtype=28), [])
        finally:
            server.stop()


class Service(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.pki_dir = Path(cls.tmp.name) / "pki"
        pki.init(cls.pki_dir)
        cls.app = App(cls.pki_dir, bind="127.0.0.1", http_port=0, https_port=0, access_log=None)
        cls.app.start()
        cls.root = str(cls.pki_dir / "root" / "root.crt")
        cls.ctx = ssl.create_default_context(cafile=cls.root)
        cls.ctx.minimum_version = ssl.TLSVersion.TLSv1_2

    @classmethod
    def tearDownClass(cls):
        cls.app.stop()
        cls.tmp.cleanup()

    def test_private_keys_are_owner_only(self):
        for key in self.pki_dir.rglob("*.key"):
            self.assertEqual(key.stat().st_mode & 0o077, 0, key)

    def test_twenty_sites_twenty_certificates(self):
        hosts = Catalog().hosts[:18] + ["brand-new-name.example", "www.second-new-name.net"]
        serials = set()
        for host in hosts:
            status, ctype, body, serial = fetch("127.0.0.1", self.app.https_port, self.ctx, f"https://{host}/")
            self.assertEqual(status, 200, host)
            self.assertIn("text/html", ctype)
            serials.add(serial)
        self.assertEqual(len(serials), 20)

    def test_untrusted_client_rejects(self):
        with self.assertRaises(ssl.SSLError):
            untrusted = ssl.create_default_context()
            untrusted.minimum_version = ssl.TLSVersion.TLSv1_2
            fetch("127.0.0.1", self.app.https_port, untrusted, "https://google.com/")

    def test_new_subdomain_joins_site_certificate(self):
        fetch("127.0.0.1", self.app.https_port, self.ctx, "https://shop.example.org/")
        fetch("127.0.0.1", self.app.https_port, self.ctx, "https://mail.example.org/")
        names = json.loads((self.pki_dir / "leaves" / "example.org" / "sans.json").read_text())
        self.assertEqual(names, ["example.org", "mail.example.org", "shop.example.org", "www.example.org"])

    def test_no_dead_ends(self):
        start = [f"https://{h}/" for h in Catalog().hosts]
        result = audit("127.0.0.1", self.app.https_port, self.root, start, max_pages=250)
        self.assertEqual(result["problems"], [])
        self.assertEqual(result["pages"], 250)

    def test_http_redirects_and_root_download(self):
        import http.client
        conn = http.client.HTTPConnection("127.0.0.1", self.app.http_port, timeout=5)
        conn.request("GET", "/story", headers={"Host": "cnn.com"})
        response = conn.getresponse()
        response.read()
        self.assertEqual(response.status, 301)
        _loc = urlsplit(response.getheader("Location"))
        self.assertEqual((_loc.scheme, _loc.hostname, _loc.path), ("https", "cnn.com", "/story"))
        conn.request("GET", "/_hn/root.crt", headers={"Host": "cnn.com"})
        response = conn.getresponse()
        self.assertEqual(response.status, 200)
        self.assertIn(b"BEGIN CERTIFICATE", response.read())
        conn.close()

    def test_post_stores_nothing(self):
        import http.client
        import socket
        sock = self.ctx.wrap_socket(socket.create_connection(("127.0.0.1", self.app.https_port)), server_hostname="facebook.com")
        conn = http.client.HTTPConnection("127.0.0.1", self.app.https_port)
        conn.sock = sock
        conn.request("POST", "/login", body="user=a&password=b", headers={"Host": "facebook.com"})
        response = conn.getresponse()
        self.assertEqual(response.status, 303)
        conn.close()
        leaked = [p for p in Path(self.tmp.name).rglob("*") if p.is_file() and b"password=b" in p.read_bytes()]
        self.assertEqual(leaked, [])


if __name__ == "__main__":
    unittest.main()
