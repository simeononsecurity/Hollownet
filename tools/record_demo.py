#!/usr/bin/env python3
"""Record a browsing demo GIF against a running Hollownet.

Opens pages in headless Chromium, scrolls, follows links, and writes an
animated GIF with a simple address bar drawn on top. Needs playwright and
pillow: pip install playwright pillow, then `playwright install chromium`.

    python3 tools/record_demo.py --service 127.0.0.1 --port 8443 --insecure \
        --start https://findarrow.com/ --hosts findarrow.com,harborline-news.com --out docs/media/browse.gif

Publish only recordings of generated sites with invented names. Recordings of
mirrored packs show third-party content and belong in your lab, not in a repository.
"""
from __future__ import annotations

import argparse
import io
import random
import sys
from pathlib import Path
from urllib.parse import urlsplit

FONTS = ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
         "/System/Library/Fonts/Supplemental/Arial.ttf", "C:/Windows/Fonts/arial.ttf"]
BAR = 44


def load_font(size: int):
    from PIL import ImageFont

    for path in FONTS:
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def frame(png: bytes, url: str, width: int, height: int, font, secure: bool = True):
    """Compose one frame: an address bar above the page screenshot."""
    from PIL import Image, ImageDraw

    shot = Image.open(io.BytesIO(png)).convert("RGB").resize((width, height))
    canvas = Image.new("RGB", (width, height + BAR), "#dfe3e8")
    canvas.paste(shot, (0, BAR))
    draw = ImageDraw.Draw(canvas)
    for index, color in enumerate(("#ff5f57", "#febc2e", "#28c840")):
        draw.ellipse((14 + index * 20, 16, 26 + index * 20, 28), fill=color)
    draw.rounded_rectangle((84, 8, width - 14, BAR - 8), radius=13, fill="white")
    # A small padlock: the connection verified against the lab root.
    lock = "#1a7f37" if secure else "#b42318"
    draw.rounded_rectangle((98, 20, 110, 30), radius=2, fill=lock)
    draw.arc((100, 13, 108, 25), 180, 360, fill=lock, width=2)
    draw.text((120, 13), url[:110], fill="#1c1d21", font=font)
    return canvas


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--service", default="127.0.0.1", help="Hollownet address every name maps to")
    parser.add_argument("--port", type=int, default=443, help="HTTPS port of the service")
    parser.add_argument("--start", action="append", required=True, help="page to open (repeatable, visited in order)")
    parser.add_argument("--hosts", default="", help="comma list: only follow links to these hosts (default: any)")
    parser.add_argument("--clicks", type=int, default=2, help="links to follow after each start page")
    parser.add_argument("--out", required=True)
    parser.add_argument("--width", type=int, default=880)
    parser.add_argument("--height", type=int, default=540)
    parser.add_argument("--colors", type=int, default=96)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--insecure", action="store_true", help="skip certificate checks (browser lacks the lab root)")
    parser.add_argument("--chrome", help="path to a Chrome or Chromium binary")
    args = parser.parse_args()
    from playwright.sync_api import sync_playwright

    rng = random.Random(args.seed)
    allowed = {h.strip() for h in args.hosts.split(",") if h.strip()}
    font = load_font(15)
    frames, durations = [], []

    def host_of(url: str) -> str:
        return url.split("/")[2].split(":")[0]

    def with_port(url: str) -> str:
        parts = urlsplit(url)
        if args.port == 443 or parts.port:
            return url
        return f"https://{parts.hostname}:{args.port}{parts.path or '/'}" + (f"?{parts.query}" if parts.query else "")

    def shown(url: str) -> str:
        return url.replace(f":{args.port}/", "/")

    with sync_playwright() as play:
        browser = play.chromium.launch(executable_path=args.chrome,
                                       args=[f"--host-resolver-rules=MAP * {args.service}", "--no-proxy-server",
                                             "--no-sandbox"])
        page = browser.new_context(viewport={"width": 1320, "height": 810},
                                   ignore_https_errors=args.insecure).new_page()

        def snap(hold: int):
            frames.append(frame(page.screenshot(), shown(page.url), args.width, args.height, font, not args.insecure))
            durations.append(hold)

        def tour():
            snap(1100)
            height = page.evaluate("document.documentElement.scrollHeight")
            for step in range(1, 4):
                page.evaluate(f"window.scrollTo({{top: {min(step * 420, max(height - 810, 0))}, behavior: 'instant'}})")
                page.wait_for_timeout(150)
                snap(420)

        def follow() -> bool:
            links = page.eval_on_selector_all(
                "main a[href], article a[href], a[href]",
                "els => els.filter(a => { const r = a.getBoundingClientRect(); return r.width > 40 && r.top > 80 && "
                "r.bottom < innerHeight - 20 && a.href.startsWith('https://'); }).map(a => a.href)")
            links = [u for u in dict.fromkeys(links) if u.split("#")[0] != page.url.split("#")[0]
                     and (not allowed or host_of(u) in allowed)]
            if not links:
                return False
            target = rng.choice(links[:12])
            page.evaluate("""href => { const a = Array.from(document.querySelectorAll('a[href]')).find(x => x.href === href);
                if (a) { a.style.outline = '3px solid #ff3b7f'; a.style.outlineOffset = '3px'; a.style.borderRadius = '6px'; } }""", target)
            snap(700)
            page.goto(target, wait_until="load", timeout=20000)
            page.wait_for_timeout(400)
            return True

        for start in args.start:
            page.goto(with_port(start), wait_until="load", timeout=20000)
            page.wait_for_timeout(500)
            tour()
            for _ in range(args.clicks):
                if not follow():
                    break
                tour()
        browser.close()

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    palette = [f.quantize(colors=args.colors, method=2, dither=0) for f in frames]
    palette[0].save(out, save_all=True, append_images=palette[1:], duration=durations, loop=0, optimize=True)
    print(f"{out}: {len(frames)} frames, {out.stat().st_size / 1e6:.1f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
