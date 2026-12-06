"""Browser tests: the crawler against a local Hollownet instance in headless Chromium.

Opt in with HOLLOWNET_BROWSER_TESTS=1. Needs: pip install playwright, then
`playwright install chromium`. The CI browser job runs these.
"""
import asyncio
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path

from hollownet import pki, scrape
from hollownet.server import App

ENABLED = os.environ.get("HOLLOWNET_BROWSER_TESTS") == "1"
_FILLER = "The lab page carries enough real text to pass the quality gate. " * 12
_SECTIONS = "".join(
    f'<section style="min-height:1100px"><h2>Block {i}</h2><p>{_FILLER}</p>'
    f'<img src="/lazy{i}.png" loading="lazy" width="120" height="120" alt="block {i}"></section>'
    for i in range(1, 7))
TALL_PAGE = (
    '<html><head><title>Tall Test</title></head><body><h1>Tall Test</h1>'
    '<nav><a href="/a">a</a> <a href="/b">b</a> <a href="/c">c</a> <a href="/d">d</a></nav>'
    '<div style="position:fixed;top:0;left:0;width:100%;height:100%" id="cookie-consent">Accept cookies</div>'
    '<video src="/clip.mp4" muted></video>' + _SECTIONS + "</body></html>").encode()


@unittest.skipUnless(ENABLED, "set HOLLOWNET_BROWSER_TESTS=1 to run browser tests")
class Crawl(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        pki.init(root / "pki")
        # The source site is itself a pack served for the name "localhost",
        # so the browser and the media downloader both reach it without DNS.
        folder = root / "source" / "localhost"
        (folder / "blobs").mkdir(parents=True)
        entries = {}

        def add(key, body, ctype, page=False):
            digest = hashlib.sha256(body).hexdigest()
            (folder / "blobs" / digest).write_bytes(body)
            entries[key] = {"blob": digest, "type": ctype, **({"page": True} if page else {})}

        add("localhost/", TALL_PAGE, "text/html", True)
        add("localhost/clip.mp4", os.urandom(300_000), "video/mp4")
        for index in range(1, 7):
            add(f"localhost/lazy{index}.png", b"\x89PNG" + bytes([index]) * 200, "image/png")
        (folder / "manifest.json").write_text(json.dumps(
            {"site": "localhost", "start": "https://localhost/", "entries": entries, "redirects": {}}))
        cls.app = App(root / "pki", bind="127.0.0.1", http_port=0, https_port=0, access_log=None,
                      packs_dir=root / "source")
        cls.app.start()
        cls.root = root

    @classmethod
    def tearDownClass(cls):
        cls.app.stop()
        cls.tmp.cleanup()

    def crawl(self, name, domains=("localhost",), **options):
        out = self.root / name
        results = asyncio.run(scrape.scrape(
            list(domains), out, respect_robots=False, insecure=True, port=self.app.https_port, delay=0,
            log=lambda *a, **k: None, executable=os.environ.get("HOLLOWNET_CHROME") or None,
            browser_args=["--no-proxy-server"], allow_private=True, **options))
        manifest = out / "localhost" / "manifest.json"
        return results[0], (json.loads(manifest.read_text()) if manifest.exists() else None), out

    def test_scroll_cap_is_honored_and_full_scroll_captures_lazy_images(self):
        # The crawler must not scroll past the cap, and a full scroll loads every lazy image.
        capped = self.crawl("capped", depth=0, max_scroll=1500)[0]
        self.assertLessEqual(capped["scrolled"], 1500)
        full_result, full_manifest, _ = self.crawl("uncapped", depth=0, max_scroll=30000)
        self.assertGreater(full_result["scrolled"], 1500)          # it really scrolled down the tall page
        self.assertEqual(len([k for k in full_manifest["entries"] if "lazy" in k]), 6)

    def test_full_scroll_snapshot_and_media(self):
        result, manifest, out = self.crawl("full", depth=0, media=True, max_asset_bytes=50_000_000)
        self.assertEqual(len([k for k in manifest["entries"] if "lazy" in k]), 6)
        self.assertEqual(result["media"], 1)
        self.assertEqual(manifest["entries"]["localhost/clip.mp4"]["type"], "video/mp4")
        page = (out / "localhost" / "blobs" / manifest["entries"]["localhost/"]["blob"]).read_text()
        self.assertNotIn("<script", page)
        self.assertNotIn("cookie-consent", page)
        self.assertIn("controls", page)
        self.assertNotIn("autoplay", page)

    def test_media_is_off_by_default_and_asset_cap_applies(self):
        result, manifest, _ = self.crawl("default", depth=0)
        self.assertNotIn("localhost/clip.mp4", manifest["entries"])
        result, manifest, _ = self.crawl("small", depth=0, media=True, max_asset_bytes=100_000)
        self.assertEqual(result["media"], 0)

    def test_private_addresses_are_refused_by_default(self):
        # The local test site is on loopback. Without the test switch the crawler must not touch it.
        out = self.root / "guarded"
        result = asyncio.run(scrape.scrape(
            ["localhost"], out, respect_robots=False, insecure=True, port=self.app.https_port, delay=0, depth=0,
            log=lambda *a, **k: None, executable=os.environ.get("HOLLOWNET_CHROME") or None,
            browser_args=["--no-proxy-server"]))[0]
        self.assertEqual(result["pages"], 0)
        self.assertFalse((out / "localhost").exists())

    def test_rerun_skips_and_refresh_recrawls(self):
        self.crawl("resume", depth=0)
        again, _, _ = self.crawl("resume", depth=0)
        self.assertEqual(again.get("skipped"), "have_pack")
        fresh, _, _ = self.crawl("resume", depth=0, refresh=True)
        self.assertEqual(fresh["pages"], 1)


@unittest.skipUnless(ENABLED, "set HOLLOWNET_BROWSER_TESTS=1 to run browser tests")
class DepthAndCaps(unittest.TestCase):
    """Crawls the generated site for "localhost": endless pages, so every cap gets hit."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        pki.init(Path(cls.tmp.name) / "pki")
        cls.app = App(Path(cls.tmp.name) / "pki", bind="127.0.0.1", http_port=0, https_port=0, access_log=None)
        cls.app.start()

    @classmethod
    def tearDownClass(cls):
        cls.app.stop()
        cls.tmp.cleanup()

    def crawl(self, name, **options):
        out = Path(self.tmp.name) / name
        return asyncio.run(scrape.scrape(
            ["localhost"], out, respect_robots=False, insecure=True, port=self.app.https_port, delay=0,
            log=lambda *a, **k: None, executable=os.environ.get("HOLLOWNET_CHROME") or None,
            browser_args=["--no-proxy-server"], allow_private=True, **options))[0], out

    def test_page_cap(self):
        result, _ = self.crawl("pages", depth=3, max_pages=6)
        self.assertEqual((result["pages"], result["stopped"]), (6, "max_pages"))
        self.assertGreater(result["queued_left"], 0)

    def test_depth_zero_takes_one_page(self):
        result, _ = self.crawl("depth0", depth=0, max_pages=50)
        self.assertEqual((result["pages"], result["stopped"], result["queued_left"]), (1, "done", 0))

    def test_total_storage_cap_stops_the_crawl(self):
        result, out = self.crawl("total", depth=3, max_pages=200, max_total_bytes=60_000)
        self.assertEqual(result["stopped"], "total_storage")
        self.assertLess(scrape.folder_bytes(out), 600_000)


if __name__ == "__main__":
    unittest.main()
