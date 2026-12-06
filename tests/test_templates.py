"""The new site archetypes render, carry links, and stay deterministic."""
import re
import unittest

from hollownet.catalog import CATEGORIES, Catalog
from hollownet.render import Renderer

HREF = re.compile(r'href="([^"#][^"]*)"')


def host_for_category(cat: str, catalog: Catalog) -> str:
    for i in range(5000):
        name = f"site{i}.example"
        if catalog.lookup(name).category == cat:
            return name
    raise AssertionError(f"no host mapped to {cat}")


class Archetypes(unittest.TestCase):
    def setUp(self):
        self.catalog = Catalog()
        self.renderer = Renderer(self.catalog)

    def test_new_categories_registered(self):
        for cat in ("blog", "wiki", "gov", "education"):
            self.assertIn(cat, CATEGORIES)

    def test_each_archetype_renders_with_links(self):
        for cat in ("blog", "wiki", "gov", "education"):
            host = host_for_category(cat, self.catalog)
            for path in ("/", "/a/a-topic-000123", "/s/archive"):
                page, _ = self.renderer.page(host, path)
                self.assertIn("<main>", page, f"{cat} {path}")
                self.assertGreaterEqual(len(HREF.findall(page)), 5, f"{cat} {path} had too few links")

    def test_wiki_item_has_infobox_toc_and_references(self):
        host = host_for_category("wiki", self.catalog)
        page, _ = self.renderer.page(host, "/a/some-subject-000777")
        for marker in ('class="infobox"', 'class="toc"', 'id="references"'):
            self.assertIn(marker, page)

    def test_blog_home_has_bylines_and_post_has_comments(self):
        host = host_for_category("blog", self.catalog)
        home, _ = self.renderer.page(host, "/")
        self.assertIn('class="byline"', home)
        post, _ = self.renderer.page(host, "/a/a-post-000001")
        self.assertIn('class="comments"', post)

    def test_gov_home_has_notice_and_services(self):
        host = host_for_category("gov", self.catalog)
        home, _ = self.renderer.page(host, "/")
        self.assertIn('class="notice"', home)
        self.assertIn('class="services"', home)

    def test_same_url_same_page(self):
        host = host_for_category("wiki", self.catalog)
        a, _ = self.renderer.page(host, "/a/x-000900")
        b, _ = self.renderer.page(host, "/a/x-000900")
        self.assertEqual(a, b)


if __name__ == "__main__":
    unittest.main()
