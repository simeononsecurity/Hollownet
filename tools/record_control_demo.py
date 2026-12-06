"""Record a control-panel demo GIF against a running Hollownet.

Drives the in-environment control page: issue a certificate, add a DNS record,
upload a payload with a download likelihood, then browse a generated page where
the payload link now appears. Needs playwright and Pillow.

    python tools/record_control_demo.py --port 8443 --out docs/media/control.gif
"""
from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from record_demo import frame, load_font  # noqa: E402

CONTROL = "hollownet.net"
BROWSE = "harborline-news.com"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--service", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8443)
    parser.add_argument("--out", required=True)
    parser.add_argument("--width", type=int, default=880)
    parser.add_argument("--height", type=int, default=560)
    parser.add_argument("--colors", type=int, default=96)
    parser.add_argument("--chrome", help="path to a Chrome or Chromium binary")
    args = parser.parse_args()
    from playwright.sync_api import sync_playwright

    font = load_font(15)
    frames, durations = [], []
    port = "" if args.port == 443 else f":{args.port}"

    payload = Path(tempfile.gettempdir()) / "lab-update.bin"
    payload.write_bytes(b"MZ\x90\x00" + b"simulated-payload-for-the-lab" * 8)

    def url(host: str, path: str = "/") -> str:
        return f"https://{host}{port}{path}"

    with sync_playwright() as play:
        browser = play.chromium.launch(executable_path=args.chrome,
                                       args=[f"--host-resolver-rules=MAP * {args.service}",
                                             "--no-proxy-server", "--no-sandbox"])
        page = browser.new_context(viewport={"width": 1320, "height": 860},
                                   ignore_https_errors=True).new_page()

        def snap(host: str, hold: int):
            frames.append(frame(page.screenshot(), f"https://{host}/", args.width, args.height, font))
            durations.append(hold)

        def glow(selector: str):
            page.eval_on_selector(selector, "el => { el.style.outline='3px solid #ff3b7f';"
                                            "el.style.outlineOffset='3px'; el.style.borderRadius='6px'; }")

        page.goto(url(CONTROL), wait_until="load", timeout=20000)
        page.wait_for_timeout(400)
        snap(CONTROL, 1300)

        # Issue a certificate for any name.
        page.fill('form[action="/cert"] input[name="host"]', "shop.internal.example")
        glow('form[action="/cert"] button')
        snap(CONTROL, 1100)
        page.click('form[action="/cert"] button')
        page.wait_for_timeout(500)
        snap(CONTROL, 1100)

        # Point a name at an address in the environment.
        page.fill('form[action="/dns"] input[name="name"]', "intranet.example")
        page.fill('form[action="/dns"] input[name="address"]', "10.9.1.50")
        glow('form[action="/dns"] button')
        snap(CONTROL, 1100)
        page.click('form[action="/dns"] button')
        page.wait_for_timeout(500)
        snap(CONTROL, 1300)

        # Upload a payload and set how often its links appear.
        page.set_input_files('form[action="/payload"] input[type="file"]', str(payload))
        page.fill('form[action="/payload"] input[name="name"]', "lab-update.bin")
        page.fill('form[action="/payload"] input[name="weight"]', "80")
        glow('form[action="/payload"] button')
        snap(CONTROL, 1200)
        page.click('form[action="/payload"] button')
        page.wait_for_timeout(500)
        snap(CONTROL, 1500)

        # Browse a generated site: the payload link now rides along.
        page.goto(url(BROWSE), wait_until="load", timeout=20000)
        page.wait_for_timeout(400)
        link = page.query_selector('a[href^="/_hn/dl/"]')
        if link:
            page.eval_on_selector('a[href^="/_hn/dl/"]',
                                  "el => { el.scrollIntoView({block:'center'});"
                                  "el.style.outline='3px solid #ff3b7f'; el.style.outlineOffset='3px'; }")
        page.wait_for_timeout(200)
        snap(BROWSE, 1800)
        browser.close()

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    palette = [f.quantize(colors=args.colors, method=2, dither=0) for f in frames]
    palette[0].save(out, save_all=True, append_images=palette[1:], duration=durations, loop=0, optimize=True)
    print(f"{out}: {len(frames)} frames, {out.stat().st_size / 1e6:.1f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
