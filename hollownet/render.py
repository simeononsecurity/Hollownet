"""Generated pages. Every host and every path returns a page with links.

Pages are a pure function of (seed, host, path, query). The same URL always
shows the same page, so a bot sees a stable web. Nothing here reads the
network or the disk.
"""
from __future__ import annotations

import hashlib
import html
import json
import os
import random
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

from .catalog import Catalog, Site

TOPICS = {
    "news": "election council weather transit economy harbor stadium court school hospital storm festival housing energy trade".split(),
    "shop": "jacket kettle backpack headphones lamp desk blender sneakers monitor tent notebook charger sofa watch cookware".split(),
    "search": "recipes flights maps translation images weather definitions hotels tutorials prices schedules scores".split(),
    "video": "documentary tutorial highlights concert trailer interview livestream timelapse walkthrough episode recap vlog".split(),
    "social": "photos stories groups events friends moments threads polls replies mentions profiles trends".split(),
    "reference": "history geography biology astronomy architecture language mathematics chemistry music geology medicine".split(),
    "docs": "installation configuration tutorial reference changelog migration plugins authentication deployment testing packaging".split(),
    "corporate": "solutions careers investors pricing customers partners security compliance support products research".split(),
    "forum": "question advice troubleshooting build setup recommendation comparison upgrade tips showcase feedback".split(),
    "blog": "migration testing performance tooling workflow burnout rewrite launch retro habits debugging".split(),
    "wiki": "history geography biology astronomy architecture language mathematics music geology etymology taxonomy".split(),
    "gov": "permits licensing records assistance inspections elections transit waste taxes zoning benefits".split(),
    "education": "admissions courses research scholarships library seminars faculty campus alumni enrollment advising".split(),
}
SECTIONS = {
    "news": ["World", "Local", "Business", "Technology", "Sports", "Culture", "Opinion"],
    "shop": ["Deals", "Home", "Electronics", "Outdoors", "Clothing", "Kitchen", "Orders"],
    "search": ["Images", "News", "Maps", "Videos", "Shopping", "Settings"],
    "video": ["Trending", "Music", "Gaming", "Learning", "Live", "Channels"],
    "social": ["Feed", "Explore", "Groups", "Events", "Messages", "Profile"],
    "reference": ["Featured", "Science", "History", "Places", "People", "Random"],
    "docs": ["Get started", "Guides", "API", "Examples", "Community", "Releases"],
    "corporate": ["Products", "Solutions", "Customers", "Company", "Careers", "Contact"],
    "forum": ["Hot", "New", "Top", "Help", "Showcase", "Rules"],
    "blog": ["Home", "Archive", "Tags", "About", "Feed"],
    "wiki": ["Article", "Talk", "History", "Random", "Categories", "Help"],
    "gov": ["Services", "Agencies", "News", "Forms", "Contact", "Help"],
    "education": ["Admissions", "Academics", "Research", "Campus", "Library", "News"],
}
# Phrase banks per site type: who, did, what, tail, standalone sentences, headline shapes.
PHRASES = json.loads((Path(__file__).parent / "data" / "phrases.json").read_text())
FOOTER = ["About", "Help", "Privacy", "Terms", "Contact", "Sitemap"]


def _digest(*parts: str) -> int:
    return int.from_bytes(hashlib.sha256("|".join(parts).encode()).digest()[:8], "big")


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:]


def _slug(text: str) -> str:
    return "-".join("".join(ch if ch.isalnum() else " " for ch in text.lower()).split())


class Renderer:
    def __init__(self, catalog: Catalog, https_port: int = 443, packs=None):
        self.catalog = catalog
        self.packs = packs  # mirrored sites join the pool of cross-site link targets
        self.seed = catalog.seed
        # Absolute links carry the port only when clients do not use 443.
        self.port = "" if https_port == 443 else f":{https_port}"
        # Set by the server when the control panel hosts payloads, so links to
        # them appear on generated pages at the rate each payload sets.
        self.control = None

    # ---- text -----------------------------------------------------------
    def _headline(self, rng: random.Random, category: str) -> str:
        bank = PHRASES[category]
        who, did, what = rng.choice(bank["who"]), rng.choice(bank["did"]), rng.choice(bank["what"])
        text = rng.choice(bank["heads"]).format(who=who, did=did, what=what, Who=_cap(who), What=_cap(what))
        return _cap(text)

    def _sentence(self, rng: random.Random, category: str) -> str:
        bank = PHRASES[category]
        if rng.random() < 0.3:
            return rng.choice(bank["more"])
        return f"{_cap(rng.choice(bank['who']))} {rng.choice(bank['did'])} {rng.choice(bank['what'])}{rng.choice(bank['tail'])}."

    def _paragraph(self, rng: random.Random, category: str) -> str:
        return " ".join(self._sentence(rng, category) for _ in range(rng.randint(3, 6)))

    # ---- links ----------------------------------------------------------
    def _item_href(self, rng: random.Random, category: str) -> tuple[str, str]:
        title = self._headline(rng, category)
        return f"/a/{_slug(title)}-{rng.randrange(10**6):06d}", title

    def cross_links(self, host: str, salt: str, count: int = 4) -> list[tuple[str, str]]:
        """Stable links to other sites, for pages the renderer did not build."""
        rng = random.Random(_digest(self.seed, host, salt, "cross"))
        site = self.catalog.lookup(host)
        return [self._cross(rng, site) for _ in range(count)]

    def _cross(self, rng: random.Random, site: Site, deep: bool = True) -> tuple[str, str]:
        mirrored = list(self.packs.packs.values()) if self.packs else []
        if mirrored and rng.random() < 0.35:
            pack = rng.choice(mirrored)
            if pack.site != site.host:
                url = self.packs.page_url(pack, "/" if rng.random() < 0.5 else str(rng.randrange(50)))
                return url, pack.site
        hosts = self.catalog.hosts
        other = self.catalog.lookup(rng.choice(hosts))
        if other.host == site.host:
            other = self.catalog.lookup(hosts[(hosts.index(other.host) + 1) % len(hosts)])
        if deep and rng.random() < 0.6:
            sub = random.Random(_digest(self.seed, other.host, str(rng.randrange(40))))
            path, title = self._item_href(sub, other.category)
            return f"https://{other.host}{self.port}{path}", f"{title} ({other.title})"
        return f"https://{other.host}{self.port}/", other.title

    def _img(self, rng: random.Random, site: Site, w: int, h: int) -> str:
        base = f"https://cdn.{site.host}{self.port}" if _digest(self.seed, site.host, "cdn") % 2 else ""
        return f'<img src="{base}/_hn/img/{rng.randrange(10**8):08d}.svg?w={w}&amp;h={h}" width="{w}" height="{h}" alt="" loading="lazy">'

    # ---- blocks ---------------------------------------------------------
    def _cards(self, rng, site, count, price=False, video=False) -> str:
        out = []
        for _ in range(count):
            href, title = self._item_href(rng, site.category)
            meta = f"${rng.randint(5, 900)}.{rng.randint(0, 99):02d}" if price else (
                f"{rng.randint(1, 59)}:{rng.randint(0, 59):02d} · {rng.randint(1, 900)}K views" if video
                else f"{rng.randint(1, 23)} hours ago · {rng.randint(2, 400)} comments")
            out.append(
                f'<article class="card"><a href="{html.escape(href, True)}">{self._img(rng, site, 320, 180)}'
                f"<h3>{html.escape(title)}</h3></a><p class=\"meta\">{meta}</p></article>"
            )
        return '<div class="grid">' + "".join(out) + "</div>"

    def _list(self, rng, site, count, cross=False) -> str:
        rows = []
        for _ in range(count):
            href, title = self._cross(rng, site) if cross else self._item_href(rng, site.category)
            shown = href.split("//")[-1] if cross else site.host + href
            rows.append(
                f'<li><a href="{html.escape(href, True)}">{html.escape(title)}</a><br><span class="meta">{html.escape(shown[:70])}</span>'
                f"<p>{self._sentence(rng, site.category)}</p></li>"
            )
        return '<ol class="results">' + "".join(rows) + "</ol>"

    def _around(self, rng, site, count=6) -> str:
        links = "".join(f'<li><a href="{html.escape(h, True)}">{html.escape(t)}</a></li>' for h, t in
                        (self._cross(rng, site) for _ in range(count)))
        return f'<aside><h2>Around the web</h2><ul>{links}</ul></aside>'

    def _search_form(self, site: Site, value: str = "") -> str:
        return (f'<form class="search" action="/search" method="get"><input name="q" value="{html.escape(value, True)}" '
                f'placeholder="Search {html.escape(site.title)}"><button>Search</button></form>')

    # ---- pages ----------------------------------------------------------
    def random_page(self, host: str, target: str) -> str:
        """A fresh page every call: a new random seed each time, so a bot that
        requests the same URL never sees the same page twice."""
        token = os.urandom(8).hex()
        site = Site(self.catalog.lookup(host).host,
                    self.catalog.lookup(host).title, self.catalog.lookup(host).category, False, False)
        rng = random.Random(token)
        parts = urlsplit(target)
        heading = self._headline(rng, site.category)
        main = self._home(rng, site) if (parts.path or "/") == "/" else self._item(rng, site)
        return self._shell(site, heading, main + self._around(rng, site), parts.path or "/")

    def page(self, host: str, target: str) -> tuple[str, str]:
        """Return (html, kind) for a request target such as /a/x?y=1."""
        site = self.catalog.lookup(host)
        parts = urlsplit(target)
        path = parts.path or "/"
        query = parse_qs(parts.query).get("q", [""])[0][:200]
        rng = random.Random(_digest(self.seed, site.host, path, query))
        cat = site.category
        if path == "/search" or (cat == "search" and query):
            kind, heading = "search", f"Results for {query or 'everything'}"
            main = self._search_form(site, query) + self._list(rng, site, rng.randint(8, 12), cross=True)
        elif path == "/":
            kind, heading = "home", site.title
            main = self._home(rng, site)
        elif path.startswith("/s/"):
            kind = "section"
            heading = path[3:].replace("-", " ").strip("/").title() or "Section"
            main = (self._cards(rng, site, rng.randint(6, 12), price=cat == "shop", video=cat == "video")
                    if cat in ("shop", "video", "social") else self._list(rng, site, rng.randint(8, 14)))
        else:
            kind = "item"
            heading = path.rstrip("/").split("/")[-1].rsplit(".", 1)[0]
            heading = " ".join(w for w in heading.replace("_", "-").split("-") if not w.isdigit()).capitalize() \
                or self._headline(rng, cat)
            main = self._item(rng, site)
        return self._shell(site, heading, main + self._around(rng, site), path), kind

    def _home(self, rng, site) -> str:
        cat = site.category
        if cat == "search":
            chips = "".join(f'<a class="chip" href="/search?q={quote(t)}">{t}</a>' for t in rng.sample(TOPICS[cat], 6))
            return f'<div class="hero center">{self._search_form(site)}<p>{chips}</p></div>' + self._list(rng, site, 5, cross=True)
        if cat == "corporate":
            href, title = self._item_href(rng, cat)
            return (f'<div class="hero">{self._img(rng, site, 960, 320)}<h2>{html.escape(self._headline(rng, cat))}</h2>'
                    f'<p>{self._paragraph(rng, cat)}</p><a class="button" href="{html.escape(href, True)}">Learn more</a></div>'
                    + self._cards(rng, site, 6))
        if cat == "blog":
            return self._blog_home(rng, site)
        if cat == "gov":
            return self._gov_home(rng, site)
        if cat in ("shop", "video", "social"):
            return self._search_form(site) + self._cards(rng, site, rng.randint(9, 15), price=cat == "shop", video=cat == "video")
        if cat in ("forum", "docs", "reference", "wiki", "education"):
            return self._search_form(site) + f"<p>{self._paragraph(rng, cat)}</p>" + self._list(rng, site, rng.randint(10, 16))
        href, title = self._item_href(rng, cat)
        lead = (f'<div class="hero"><a href="{html.escape(href, True)}">{self._img(rng, site, 960, 400)}<h2>{html.escape(title)}</h2></a>'
                f"<p>{self._paragraph(rng, cat)}</p></div>")
        return lead + self._cards(rng, site, rng.randint(6, 12))

    def _item(self, rng, site) -> str:
        cat = site.category
        if cat == "wiki":
            return self._wiki_article(rng, site)
        if cat == "blog":
            return self._blog_post(rng, site)
        body = []
        if cat == "shop":
            body.append(f'<p class="price">${rng.randint(5, 900)}.{rng.randint(0, 99):02d}</p>'
                        f'<a class="button" href="/s/orders">Add to cart</a>')
        body.append(self._img(rng, site, 960, 420))
        for i in range(rng.randint(3, 9)):
            if cat in ("reference", "docs") and i:
                body.append(f"<h2>{html.escape(self._headline(rng, cat))}</h2>")
            text = self._paragraph(rng, cat)
            if rng.random() < 0.5:
                href, title = self._cross(rng, site) if rng.random() < 0.4 else self._item_href(rng, cat)
                text += f' <a href="{html.escape(href, True)}">{html.escape(title)}</a>.'
            body.append(f"<p>{text}</p>")
        related = "<h2>Related</h2>" + self._cards(rng, site, rng.randint(3, 6), price=cat == "shop", video=cat == "video")
        return '<div class="article">' + "".join(body) + "</div>" + related

    # ---- archetype layouts ---------------------------------------------
    _AUTHORS = ("Alex Rivera", "Sam Okafor", "Jordan Lee", "Priya Nair", "Chris Bauer",
                "Dana Flores", "Mia Chen", "Noah Park")

    def _byline(self, rng, site) -> str:
        return f'<p class="byline">by {rng.choice(self._AUTHORS)} · {rng.randint(1, 900)} days ago</p>'

    def _blog_home(self, rng, site) -> str:
        posts = []
        for _ in range(rng.randint(5, 9)):
            href, title = self._item_href(rng, "blog")
            posts.append(
                f'<article class="post"><h2><a href="{html.escape(href, True)}">{html.escape(title)}</a></h2>'
                f"{self._byline(rng, site)}<p>{self._sentence(rng, 'blog')}</p>"
                f'<a class="more" href="{html.escape(href, True)}">Read more</a></article>')
        return '<div class="posts">' + "".join(posts) + "</div>"

    def _blog_post(self, rng, site) -> str:
        body = [self._byline(rng, site), self._img(rng, site, 900, 360)]
        for _ in range(rng.randint(3, 6)):
            text = self._paragraph(rng, "blog")
            if rng.random() < 0.4:
                href, title = self._cross(rng, site)
                text += f' <a href="{html.escape(href, True)}">{html.escape(title)}</a>.'
            body.append(f"<p>{text}</p>")
        tags = " ".join(f'<a class="tag" href="/s/tags">#{t}</a>' for t in rng.sample(TOPICS["blog"], 3))
        comments = "".join(
            f'<li><span class="meta">{rng.choice(("reader", "visitor", "lurker", "dev"))}</span>'
            f'<p>{self._sentence(rng, "blog")}</p></li>' for _ in range(rng.randint(2, 5)))
        return ('<div class="article">' + "".join(body) + f'<p class="tags">{tags}</p></div>'
                f'<section class="comments"><h2>Comments</h2><ul>{comments}</ul></section>')

    def _wiki_article(self, rng, site) -> str:
        rows = "".join(f"<tr><th>{k}</th><td>{v}</td></tr>" for k, v in (
            ("Type", rng.choice(("Concept", "Place", "Person", "Event", "Organism", "Work"))),
            ("First recorded", str(rng.randint(1200, 1990))),
            ("Region", rng.choice(("Europe", "East Asia", "the Americas", "North Africa", "South Asia"))),
            ("Related", _cap(rng.choice(TOPICS["wiki"])))))
        infobox = f'<aside class="infobox"><h2>{html.escape(site.title)}</h2><table>{rows}</table></aside>'
        sections, toc = [], []
        for _ in range(rng.randint(3, 6)):
            h = self._headline(rng, "wiki")
            sid = _slug(h) or f"s{rng.randrange(1000)}"
            toc.append(f'<li><a href="#{sid}">{html.escape(h)}</a></li>')
            sections.append(f'<h2 id="{sid}">{html.escape(h)}</h2><p>{self._paragraph(rng, "wiki")}</p>')
        refs = "".join(f'<li>{html.escape(t)} — <a href="{html.escape(h, True)}">source</a></li>'
                       for h, t in (self._cross(rng, site) for _ in range(rng.randint(3, 6))))
        return (infobox + '<div class="article wiki">'
                f'<nav class="toc"><h2>Contents</h2><ol>{"".join(toc)}</ol></nav>'
                + "".join(sections)
                + f'<h2 id="references">References</h2><ol class="refs">{refs}</ol></div>')

    def _gov_home(self, rng, site) -> str:
        notice = f'<div class="notice"><strong>Notice:</strong> {self._sentence(rng, "gov")}</div>'
        services = "".join(
            f'<li><a href="{html.escape(h, True)}">{html.escape(t)}</a><p>{self._sentence(rng, "gov")}</p></li>'
            for h, t in (self._item_href(rng, "gov") for _ in range(rng.randint(5, 8))))
        return notice + f'<h2>Services</h2><ul class="services">{services}</ul>'

    def _payloads(self) -> str:
        if self.control is None:
            return ""
        links = self.control.page_links(random.Random())
        if not links:
            return ""
        items = "".join(f'<a class="dl" href="{html.escape(h, True)}">{html.escape(t)}</a>'
                        for h, t in links)
        return f'<aside class="downloads">{items}</aside>'

    def _shell(self, site: Site, heading: str, main: str, path: str) -> str:
        hue = _digest(self.seed, site.host, "hue") % 360
        nav = "".join(f'<a href="/s/{_slug(s)}">{s}</a>' for s in SECTIONS[site.category])
        foot = "".join(f'<a href="/s/{_slug(s)}">{s}</a>' for s in FOOTER)
        title = html.escape(site.title)
        head = html.escape(heading)
        main += self._payloads()
        return (
            "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
            f"<title>{head if head == title else f'{head} | {title}'}</title>"
            f'<link rel="stylesheet" href="/_hn/site.css?h={hue}&amp;c={site.category}">'
            f'<link rel="icon" href="/favicon.ico"><script src="/_hn/site.js" defer></script></head>'
            f'<body class="cat-{site.category}"><header><a class="brand" href="/">{title}</a><nav>{nav}</nav></header>'
            f"<main><h1>{head}</h1>{main}</main>"
            f"<footer><nav>{foot}</nav><p>{title}. Simulated content for an isolated lab network.</p></footer>"
            "</body></html>"
        )


def css(hue: int, category: str) -> str:
    serif = category in ("news", "reference", "wiki", "gov")
    font = "Georgia, 'Times New Roman', serif" if serif else "system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif"
    dark = category == "video"
    bg, fg, panel = ("#101114", "#eceef2", "#1b1d22") if dark else ("#f7f7f5", "#1c1d21", "#ffffff")
    return f"""
:root{{--a:hsl({hue} 70% 42%);--a2:hsl({(hue + 40) % 360} 65% 52%);--bg:{bg};--fg:{fg};--panel:{panel}}}
*{{box-sizing:border-box}}body{{margin:0;font:16px/1.55 {font};background:var(--bg);color:var(--fg)}}
header{{display:flex;gap:24px;align-items:center;flex-wrap:wrap;padding:12px 24px;background:var(--a);color:#fff;position:sticky;top:0}}
header a{{color:#fff;text-decoration:none}}.brand{{font-weight:800;font-size:22px;letter-spacing:-.5px}}
header nav{{display:flex;gap:16px;flex-wrap:wrap;font-size:14px}}
main{{max-width:1100px;margin:0 auto;padding:24px}}h1{{font-size:30px;line-height:1.2}}
a{{color:var(--a)}}img{{max-width:100%;height:auto;border-radius:8px;display:block}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:18px}}
.card{{background:var(--panel);border-radius:10px;padding:10px;box-shadow:0 1px 3px #0002}}
.card a{{text-decoration:none;color:inherit}}.card h3{{font-size:16px;margin:8px 0 4px}}
.meta{{color:#7a7d85;font-size:13px;margin:0}}.price{{font-size:26px;font-weight:700;color:var(--a2)}}
.hero{{background:var(--panel);border-radius:12px;padding:20px;margin-bottom:24px}}.center{{text-align:center;padding:60px 20px}}
.button,button{{display:inline-block;background:var(--a2);color:#fff;border:0;border-radius:6px;padding:10px 18px;text-decoration:none;font:inherit;cursor:pointer}}
.search{{display:flex;gap:8px;margin:0 0 20px}}.search input{{flex:1;padding:10px 14px;border:1px solid #bbb;border-radius:6px;font:inherit}}
.chip{{display:inline-block;margin:4px;padding:4px 12px;border:1px solid var(--a);border-radius:99px;text-decoration:none}}
.results{{padding-left:20px}}.results li{{margin-bottom:16px}}.results p{{margin:4px 0 0}}
.article{{background:var(--panel);border-radius:12px;padding:24px;max-width:780px}}
aside{{margin-top:32px;padding:16px 20px;border-left:4px solid var(--a2);background:var(--panel)}}aside h2{{margin-top:0;font-size:18px}}
.downloads{{display:flex;flex-wrap:wrap;gap:8px 18px}}.downloads .dl{{font-size:14px;text-decoration:none}}.downloads .dl::before{{content:"\\2193 ";color:var(--a2)}}
footer{{padding:24px;text-align:center;font-size:13px;color:#7a7d85}}footer nav a{{margin:0 8px}}
.post{{background:var(--panel);border-radius:10px;padding:18px 20px;margin-bottom:18px}}.post h2{{margin:0 0 4px}}
.byline{{color:#7a7d85;font-size:13px;margin:0 0 10px}}.more{{font-weight:600}}
.tags{{margin-top:18px}}.tag{{display:inline-block;margin-right:8px;font-size:13px;text-decoration:none}}
.comments{{margin-top:28px;background:var(--panel);border-radius:10px;padding:16px 20px}}.comments ul{{list-style:none;padding:0}}.comments li{{border-top:1px solid #0001;padding:10px 0}}
.infobox{{float:right;width:270px;margin:0 0 20px 24px;border:1px solid #0002;border-radius:8px;background:var(--panel);padding:12px}}
.infobox table{{width:100%;border-collapse:collapse;font-size:14px}}.infobox th{{text-align:left;color:#7a7d85;font-weight:600;padding:3px 8px 3px 0;vertical-align:top}}.infobox td{{padding:3px 0}}
.toc{{display:inline-block;border:1px solid #0002;border-radius:8px;background:var(--bg);padding:10px 18px 10px 0;margin:0 0 20px}}.toc h2{{font-size:15px;margin:0 0 6px 18px}}
.refs li{{font-size:14px;margin-bottom:6px}}.wiki h2{{border-bottom:1px solid #0002;padding-bottom:4px;margin-top:28px}}
.notice{{border-left:4px solid var(--a2);background:var(--panel);padding:12px 16px;margin-bottom:20px}}
.services{{list-style:none;padding:0}}.services li{{background:var(--panel);border-radius:8px;padding:12px 16px;margin-bottom:12px}}.services p{{margin:4px 0 0;color:#7a7d85;font-size:14px}}
@media(max-width:640px){{.infobox{{float:none;width:auto;margin:0 0 20px}}}}
"""


JS = "document.documentElement.dataset.ready='1';\n"


def svg(seed: str, name: str, w: int, h: int) -> str:
    rng = random.Random(_digest(seed, name))
    w, h = max(16, min(w, 1920)), max(16, min(h, 1080))
    hue = rng.randrange(360)
    shapes = []
    for _ in range(rng.randint(4, 9)):
        color = f"hsl({(hue + rng.randrange(-60, 60)) % 360} {rng.randint(45, 80)}% {rng.randint(35, 70)}%)"
        if rng.random() < 0.5:
            shapes.append(f'<circle cx="{rng.randrange(w)}" cy="{rng.randrange(h)}" r="{rng.randrange(h // 8 + 1, h // 2 + 2)}" fill="{color}" opacity=".7"/>')
        else:
            x, y = rng.randrange(w), rng.randrange(h)
            shapes.append(f'<rect x="{x}" y="{y}" width="{rng.randrange(w // 6 + 1, w // 2 + 2)}" height="{rng.randrange(h // 6 + 1, h // 2 + 2)}" '
                          f'fill="{color}" opacity=".65" transform="rotate({rng.randrange(-30, 30)} {x} {y})"/>')
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}">'
            f'<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="hsl({hue} 60% 30%)"/>'
            f'<stop offset="1" stop-color="hsl({(hue + 50) % 360} 70% 60%)"/></linearGradient></defs>'
            f'<rect width="{w}" height="{h}" fill="url(#g)"/>{"".join(shapes)}</svg>')
