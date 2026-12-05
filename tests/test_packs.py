import hashlib
import http.client
import json
import socket
import ssl
import tempfile
import unittest
from pathlib import Path

from hollownet import lists, pki
from hollownet.packs import PackStore, stub_for
from hollownet.scrape import _pick_pages, domains_from
from hollownet.server import App


def make_pack(root: Path, site: str, pages: dict, assets: dict, redirects=None):
    folder = root / site
    (folder / "blobs").mkdir(parents=True)
    entries = {}
    for key, (body, ctype, is_page) in {**{k: (v, "text/html; charset=utf-8", True) for k, v in pages.items()},
                                        **{k: (v[0], v[1], False) for k, v in assets.items()}}.items():
        digest = hashlib.sha256(body).hexdigest()
        (folder / "blobs" / digest).write_bytes(body)
        entries[key] = {"blob": digest, "type": ctype, **({"page": True} if is_page else {})}
    manifest = {"site": site, "start": "https://" + next(iter(pages)), "entries": entries, "redirects": redirects or {}}
    (folder / "manifest.json").write_text(json.dumps(manifest))


RICH = b"<html><body>" + b"".join(b'<a href="/p%d">x</a>' % i for i in range(8)) + b"</body></html>"
POOR = b"<html><body><p>alone</p></body></html>"


class Mirror(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        pki.init(root / "pki")
        cls.packs = root / "packs"
        make_pack(cls.packs, "mirrored.test",
                  {"www.mirrored.test/": RICH, "www.mirrored.test/about": POOR},
                  {"static.cdn-host.test/app.css?v=3": (b"body{color:red}", "text/css"),
                   "www.mirrored.test/logo.png": (b"\x89PNG-bytes", "image/png")},
                  {"mirrored.test/": "https://www.mirrored.test/"})
        cls.app = App(root / "pki", bind="127.0.0.1", http_port=0, https_port=0, access_log=None, packs_dir=cls.packs)
        cls.app.start()
        cls.ctx = ssl.create_default_context(cafile=str(root / "pki" / "root" / "root.crt"))

    @classmethod
    def tearDownClass(cls):
        cls.app.stop()
        cls.tmp.cleanup()

    def get(self, host, target, headers=None):
        sock = self.ctx.wrap_socket(socket.create_connection(("127.0.0.1", self.app.https_port)), server_hostname=host)
        conn = http.client.HTTPConnection("127.0.0.1", self.app.https_port)
        conn.sock = sock
        conn.request("GET", target, headers={"Host": host, **(headers or {})})
        response = conn.getresponse()
        body = response.read()
        conn.close()
        return response.status, response.getheader("Content-Type"), response.getheader("Location"), body

    def test_page_and_assets_replay_at_original_urls(self):
        status, ctype, _, body = self.get("www.mirrored.test", "/")
        self.assertEqual((status, body), (200, RICH))
        self.assertEqual(self.get("static.cdn-host.test", "/app.css?v=3")[3], b"body{color:red}")
        self.assertEqual(self.get("static.cdn-host.test", "/app.css?v=99")[3], b"body{color:red}")
        self.assertEqual(self.get("www.mirrored.test", "/logo.png")[1], "image/png")

    def test_recorded_redirect_and_remap(self):
        status, _, location, _ = self.get("mirrored.test", "/")
        self.assertEqual(status, 302)
        self.assertIn("www.mirrored.test", location)
        status, _, location, _ = self.get("www.mirrored.test", "/never/scraped", {"Sec-Fetch-Dest": "document"})
        self.assertEqual(status, 302)
        self.assertRegex(location, r"^https://www\.mirrored\.test(:\d+)?/(about)?$")
        again = self.get("www.mirrored.test", "/never/scraped")[2]
        self.assertEqual(location, again)

    def test_dead_end_page_gains_links(self):
        body = self.get("www.mirrored.test", "/about")[3].decode()
        self.assertIn("More to explore", body)
        self.assertGreaterEqual(body.count("<a "), 5)
        self.assertNotIn("More to explore", self.get("www.mirrored.test", "/")[3].decode())

    def test_uncaptured_subresources_get_stubs(self):
        self.assertEqual(self.get("www.mirrored.test", "/x.js", {"Sec-Fetch-Dest": "script"})[:2], (200, "application/javascript"))
        self.assertEqual(self.get("www.mirrored.test", "/api/beacon", {"Sec-Fetch-Dest": "empty"})[0], 204)
        self.assertEqual(self.get("any-host.test", "/pic.jpg")[1], "image/gif")
        self.assertIsNone(stub_for("/story", "document"))

    def test_new_pack_appears_without_restart(self):
        make_pack(self.packs, "late.test", {"late.test/": RICH}, {})
        self.app.packs.refresh(force=True)
        self.assertEqual(self.get("late.test", "/")[3], RICH)
        urls = [row["url"] for row in json.loads(self.get("any.test", "/_hn/catalog.json")[3])]
        self.assertTrue(any("late.test" in u for u in urls))


class Lists(unittest.TestCase):
    def test_merge_and_diff(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "a.csv").write_text("1,alpha.com\n2,www.beta.com\n3,gamma.co.uk\n")
            (tmp / "b.csv").write_text("GlobalRank,TldRank,Domain\n1,1,beta.com\n2,2,alpha.com\n3,3,delta.org\n")
            rows, report = lists.merge({"a": tmp / "a.csv", "b": tmp / "b.csv"}, top=3)
            self.assertEqual({r["domain"] for r in rows[:2]}, {"alpha.com", "beta.com"})
            self.assertEqual(report["in_every_list"], 2)
            self.assertEqual(report["only_in"], {"a": ["gamma.co.uk"], "b": ["delta.org"]})
            lists.write(rows, report, tmp / "merged.csv")
            self.assertEqual(domains_from(tmp / "merged.csv", 2), [rows[0]["domain"], rows[1]["domain"]])
            (tmp / "x.csv").write_text("domain\nnews.com\nfreeporn.example\n")
            self.assertEqual(domains_from(tmp / "x.csv", 5), ["news.com"])


class PagePicking(unittest.TestCase):
    def test_same_site_only_and_no_account_pages(self):
        links = ["https://shopcart.test/deals", "https://shopcart.test/login", "https://other.test/x",
                 "http://shopcart.test/plain", "https://www.shopcart.test/a/b#frag", "https://shopcart.test/"]
        picked = _pick_pages("https://shopcart.test/", links, "shopcart.test", 5, None)
        self.assertEqual(sorted(picked), ["https://shopcart.test/deals", "https://www.shopcart.test/a/b"])


if __name__ == "__main__":
    unittest.main()
