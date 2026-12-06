#!/usr/bin/env python3
"""Drive a real headless browser through a running Hollownet and report failures.

Certificate checks stay on: the browser must already trust the lab root
(see docs/browser-trust.md). Every host name is pinned to the service address,
so a request that would leave the simulation fails and is counted.

    python3 tools/browser_walk.py --service 10.9.0.2 --clicks 40 --shots /tmp/shots
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import urllib.request
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--service", default="127.0.0.1", help="Hollownet address")
    parser.add_argument("--clicks", type=int, default=40)
    parser.add_argument("--starts", type=int, default=0, help="how many start URLs to open (0: all)")
    parser.add_argument("--only", default="", help="open only start URLs of this category, for example mirrored")
    parser.add_argument("--shots", help="folder for screenshots of start pages")
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    from playwright.sync_api import sync_playwright

    with urllib.request.urlopen(f"http://{args.service}/_hn/catalog.json", timeout=10) as response:  # nosec B310
        catalog = json.load(response)
    starts = [row["url"] for row in catalog if not args.only or row["category"] == args.only]
    rng = random.Random(args.seed)
    if args.starts:
        starts = rng.sample(starts, min(args.starts, len(starts)))
    failed, bad_status, hosts, pages = [], [], set(), 0
    with sync_playwright() as play:
        browser = play.chromium.launch(args=[f"--host-resolver-rules=MAP * {args.service}", "--no-proxy-server"])
        context = browser.new_context(viewport={"width": 1366, "height": 900})
        page = context.new_page()
        page.on("requestfailed", lambda r: failed.append(f"{r.url[:120]} {r.failure}"))
        page.on("response", lambda r: bad_status.append(f"{r.status} {r.url[:120]}") if r.status >= 400 else None)
        for index, url in enumerate(starts):
            try:
                page.goto(url, wait_until="load", timeout=20000)
                pages += 1
                hosts.add(page.url.split("/")[2])
                if args.shots:
                    Path(args.shots).mkdir(parents=True, exist_ok=True)
                    name = page.url.split("/")[2].replace(":", "_")
                    page.screenshot(path=str(Path(args.shots) / f"{index:03d}-{name}.png"))
            except Exception as error:
                failed.append(f"{url} goto: {str(error).splitlines()[0][:150]}")
        stuck = 0
        for _ in range(args.clicks):
            links = page.eval_on_selector_all(
                "a[href]", "els => els.map(a => a.href).filter(h => h.startsWith('https://'))")
            links = [link for link in links if link.split('#')[0] != page.url.split('#')[0]]
            if not links:
                stuck += 1
                failed.append(f"dead end at {page.url}")
                page.goto(rng.choice(starts))
                continue
            try:
                page.goto(rng.choice(links), wait_until="load", timeout=20000)
                pages += 1
                hosts.add(page.url.split("/")[2])
            except Exception as error:
                failed.append(f"click: {str(error).splitlines()[0][:150]}")
        browser.close()
    print(json.dumps({"pages": pages, "hosts": len(hosts), "failed_requests": len(failed),
                      "http_errors": len(bad_status), "dead_ends": stuck}))
    for line in (failed + bad_status)[:40]:
        print("PROBLEM", line)
    return 1 if failed or stuck else 0


if __name__ == "__main__":
    sys.exit(main())
