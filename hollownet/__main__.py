"""Command line entry: python -m hollownet <command>."""
from __future__ import annotations

import argparse
import json
import signal
import sys
import threading
from pathlib import Path

from . import __version__, pki
from .catalog import Catalog
from .latency import PROFILES as LATENCY_PROFILES


def _serve(args) -> int:
    from .dns import DnsServer, Resolver
    from .server import App

    pki_dir = Path(args.state) / "pki"
    if not (pki_dir / "issuing" / "issuing.key").exists():
        print(f"No PKI under {pki_dir}. Run: python -m hollownet pki init --state {args.state}", file=sys.stderr)
        return 2
    # A named profile sets the band; explicit --min/--max-latency-ms win over it.
    min_latency, max_latency = args.min_latency_ms, args.max_latency_ms
    if args.latency_profile and max_latency <= 0 and min_latency <= 0:
        min_latency, max_latency = LATENCY_PROFILES[args.latency_profile]
    if (pki_dir / "root" / "root.key").exists():
        print("Warning: the root CA key is on this host. Move it to offline storage, or create the "
              "authority with --discard-root-key.", file=sys.stderr)
    control_host = None if args.no_control else args.control_host
    control_dir = (Path(args.state) / "control") if control_host else None
    app = App(pki_dir, seed=args.seed, bind=args.bind, http_port=args.http_port,
              https_port=args.https_port, redirect_http=not args.no_redirect,
              public_https_port=args.public_https_port,
              access_log=None if args.quiet else sys.stdout,
              packs_dir=Path(args.packs), proxy_port=args.proxy_port,
              custom_dir=Path(args.custom), random_hosts=args.random_host,
              min_latency_ms=min_latency, max_latency_ms=max_latency,
              latency_jitter_ms=args.latency_jitter_ms, latency_vary=args.latency_vary,
              control_host=control_host, control_dir=control_dir,
              control_token=args.control_token)
    app.start()
    dns = None
    if args.dns_port >= 0:
        control_dns = (control_dir / "dns.json") if control_dir else None
        dns = DnsServer(Resolver(args.answer_ip, args.address_plan, args.seed, control_dns),
                        args.bind, args.dns_port)
        dns.start()
    print(json.dumps({"event": "listening", "http": app.http_port, "https": app.https_port,
                      "dns": dns.port if dns else None, "sites": len(app.catalog.hosts)}),
          file=sys.stderr, flush=True)
    done = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: done.set())
    done.wait()
    app.stop()
    if dns:
        dns.stop()
    return 0


def _pki(args) -> int:
    pki_dir = Path(args.state) / "pki"
    if args.action == "init":
        info = pki.init(pki_dir, org=args.org, force=args.force, keep_root_key=not args.discard_root_key)
        print(json.dumps(info))
        return 0
    issuer = pki.Issuer(pki_dir)
    hosts = args.hosts or Catalog().hosts
    for host in hosts:
        chain, _ = issuer.ensure(host)
        print(chain)
    return 0


def _audit(args) -> int:
    from .audit import audit

    start = args.start or [f"https://{h}/" for h in Catalog(args.seed).hosts]
    result = audit(args.server, args.port, args.ca, start, args.pages, args.min_links)
    problems = result.pop("problems")
    print(json.dumps(result))
    for line in problems[:50]:
        print("PROBLEM", line)
    return 1 if problems else 0


def _lists(args) -> int:
    from . import lists

    folder = Path(args.dir)
    if args.action == "fetch":
        for name in lists.SOURCES:
            try:
                print(lists.fetch(name, folder))
            except Exception as error:
                print(f"{name}: fetch failed: {error}", file=sys.stderr)
        return 0
    files = {p.stem: p for p in sorted(folder.glob("*.csv")) if p.stem != "merged"}
    if not files:
        print(f"No ranking files in {folder}. Run: python -m hollownet lists fetch", file=sys.stderr)
        return 2
    rows, report = lists.merge(files, args.top)
    lists.write(rows, report, folder / "merged.csv")
    print(json.dumps({k: report[k] for k in ("sizes", "in_every_list", "only_in_counts", "pair_overlap")}))
    return 0


def _scrape(args) -> int:
    import asyncio

    from . import scrape

    targets = list(args.domains)
    if args.url_file:
        targets += scrape.targets_from_file(Path(args.url_file), args.exclude)
    if not targets:
        targets = scrape.domains_from(Path(args.list), args.sites, args.exclude, args.skip)
    results = asyncio.run(scrape.scrape(
        targets, Path(args.packs), depth=args.depth, max_pages=args.max_pages, parallel=args.parallel,
        respect_robots=not args.ignore_robots, max_site_bytes=int(args.max_site_mb * 1e6),
        max_total_bytes=int(args.max_total_gb * 1e9), site_seconds=int(args.site_minutes * 60),
        delay=args.delay, refresh=args.refresh, media=args.media,
        max_asset_bytes=int((args.max_asset_mb or (50 if args.media else 12)) * 1e6),
        max_scroll=args.max_scroll_px))
    good = sum(1 for r in results if r.get("pages"))
    summary = {"sites": len(results), "with_pages": good, "pages": sum(r.get("pages", 0) for r in results),
               "skipped": sum(1 for r in results if r.get("skipped")),
               "total_gb": round(scrape.folder_bytes(Path(args.packs)) / 1e9, 2)}
    print(json.dumps(summary), file=sys.stderr)
    return 0 if good or summary["skipped"] else 1


def _router(args) -> int:
    from . import router

    plan_data = json.loads(Path(args.plan).read_text())
    topology = router.build(plan_data, args.service_ip, args.transit, args.content)
    written = router.write(topology, Path(args.out))
    print(json.dumps({"routers": len(topology["routers"]), "client_network": topology["client_network"],
                      "client_gateway": topology["client_gateway"], "out": args.out, "files": len(written)}))
    return 0


def _plan(args) -> int:
    from . import plan

    result = plan.build(Path(args.packs), args.mode, args.pool or None)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=1))
    print(json.dumps({"mode": result["mode"], "pinned_hosts": len(result["hosts"]), "routes": len(result["routes"]),
                      "out": str(out)}))
    if args.print_routes:
        print("\n".join(plan.route_commands(result)))
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="hollownet", description="An offline internet for bots.")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="run the web front and the DNS responder")
    serve.add_argument("--state", default="state", help="folder with pki/ (default: state)")
    serve.add_argument("--packs", default="packs", help="folder with mirrored site packs (default: packs)")
    serve.add_argument("--custom", default="custom",
                       help="folder with operator-supplied pages and files, served verbatim (default: custom)")
    serve.add_argument("--random-host", action="append", default=[], metavar="NAME",
                       help="a host that serves a fresh random page on every request (repeatable). "
                            "A leading dot matches a subtree, e.g. .bots.lab. Also read from <custom>/random-hosts.txt")
    serve.add_argument("--min-latency-ms", type=int, default=0, help="minimum per-response delay (wire realism)")
    serve.add_argument("--max-latency-ms", type=int, default=0,
                       help="maximum per-response delay; each host gets a stable delay in [min, max]")
    serve.add_argument("--latency-profile", choices=sorted(LATENCY_PROFILES),
                       help="set min and max from a named link profile (lan, broadband, dsl, mobile, "
                            "dialup, satellite); overridden by explicit --min/--max-latency-ms")
    serve.add_argument("--latency-jitter-ms", type=int, default=0,
                       help="random +/- jitter added to each response, so repeated requests vary")
    serve.add_argument("--latency-vary", action="store_true",
                       help="give each site its own link profile, for a mix of fast and slow sites")
    serve.add_argument("--seed", default="hollownet", help="changes every generated page")
    serve.add_argument("--bind", default="0.0.0.0")
    serve.add_argument("--http-port", type=int, default=80)
    serve.add_argument("--https-port", type=int, default=443)
    serve.add_argument("--public-https-port", type=int, help="port clients see, when a port map sits in front")
    serve.add_argument("--proxy-port", type=int, help="extra plain HTTP listener for a TLS reverse proxy in front")
    serve.add_argument("--dns-port", type=int, default=53, help="-1 turns the DNS responder off")
    serve.add_argument("--answer-ip", default="127.0.0.1", help="address every name resolves to")
    serve.add_argument("--address-plan", help="JSON file with pools and pinned hosts")
    serve.add_argument("--no-redirect", action="store_true", help="serve pages on plain HTTP too")
    serve.add_argument("--control-host", default="hollownet.net", metavar="NAME",
                       help="host that serves the in-environment control panel: self-service "
                            "certificates, DNS records, and payload hosting (default: hollownet.net)")
    serve.add_argument("--no-control", action="store_true",
                       help="turn the control panel off")
    serve.add_argument("--control-token", metavar="TOKEN",
                       help="require this token to view the control panel, download a certificate, "
                            "or make any change. Reading a payload stays open for bots")
    serve.add_argument("--config", metavar="FILE",
                       help="JSON file of serve options, keyed by the long flag name with dashes as "
                            "underscores (for example control_host, dns_port). Flags on the command line win")
    serve.add_argument("--quiet", action="store_true", help="no access log")
    serve.set_defaults(func=_serve)

    p = sub.add_parser("pki", help="create the lab CA or issue site certificates")
    p.add_argument("action", choices=["init", "issue"])
    p.add_argument("hosts", nargs="*", help="issue: host names (default: the whole catalog)")
    p.add_argument("--state", default="state")
    p.add_argument("--org", default="Hollownet Lab")
    p.add_argument("--force", action="store_true")
    p.add_argument("--discard-root-key", action="store_true",
                   help="init: never write the root key to disk. Safest for a service host")
    p.set_defaults(func=_pki)

    a = sub.add_parser("audit", help="crawl a running service and report dead ends")
    a.add_argument("--server", default="127.0.0.1")
    a.add_argument("--port", type=int, default=443)
    a.add_argument("--ca", default="state/pki/root/root.crt")
    a.add_argument("--seed", default="hollownet")
    a.add_argument("--pages", type=int, default=300)
    a.add_argument("--min-links", type=int, default=5)
    a.add_argument("start", nargs="*", help="start URLs (default: every catalog site)")
    a.set_defaults(func=_audit)

    li = sub.add_parser("lists", help="fetch public domain rankings, merge them, report differences")
    li.add_argument("action", choices=["fetch", "merge"])
    li.add_argument("--dir", default="state/lists", help="folder with one rank,domain CSV per ranking")
    li.add_argument("--top", type=int, default=1000)
    li.set_defaults(func=_lists)

    sc = sub.add_parser("scrape", aliases=["crawl"],
                        help="crawl sites into packs: every same-site link, a set number of clicks deep")
    sc.add_argument("domains", nargs="*",
                    help="specific sites or URLs to crawl: a domain (example.com), a host with a "
                         "path (example.com/help), or a full URL. A path sets where the crawl starts")
    sc.add_argument("--url-file", help="file of specific sites or URLs to crawl, one per line (# for comments)")
    sc.add_argument("--list", default="state/lists/merged.csv",
                    help="ranked domain list, used only when no sites or URLs are given")
    sc.add_argument("--sites", "--count", type=int, default=25, help="number of sites to take from the list")
    sc.add_argument("--skip", type=int, default=0, help="list entries to skip first")
    sc.add_argument("--depth", type=int, default=3, help="clicks from the start page to follow (default 3)")
    sc.add_argument("--max-total-gb", type=float, default=20, help="stop when packs/ reaches this size (0: no cap)")
    sc.add_argument("--max-pages", "--pages", type=int, default=150, help="page cap per site")
    sc.add_argument("--max-site-mb", type=float, default=300, help="storage cap per site")
    sc.add_argument("--site-minutes", type=float, default=20, help="time cap per site")
    sc.add_argument("--delay", type=float, default=0.5, help="seconds between pages of one site")
    sc.add_argument("--parallel", type=int, default=4, help="sites crawled at once")
    sc.add_argument("--media", action="store_true", help="also save video and audio files (large)")
    sc.add_argument("--max-asset-mb", type=float, help="largest single file kept (default 12, or 50 with --media)")
    sc.add_argument("--max-scroll-px", type=int, default=30000,
                    help="scroll each page to the bottom, up to this height in pixels")
    sc.add_argument("--refresh", action="store_true", help="crawl again sites that already have a pack")
    sc.add_argument("--packs", default="packs")
    sc.add_argument("--exclude", default=None, help="regex of domains to skip (default: adult and gambling terms)")
    sc.add_argument("--ignore-robots", action="store_true")
    sc.set_defaults(func=_scrape)

    pl = sub.add_parser("plan", help="write an address plan from crawled packs")
    pl.add_argument("--packs", default="packs")
    pl.add_argument("--mode", choices=["real", "reserved"], default="real",
                    help="real: crawled hosts keep their public addresses. reserved: test ranges only")
    pl.add_argument("--pool", action="append", help="pool for hosts without a pinned address (repeatable)")
    pl.add_argument("--out", default="state/address-plan.json")
    pl.add_argument("--print-routes", action="store_true", help="print the local route commands for the service host")
    pl.set_defaults(func=_plan)

    rt = sub.add_parser("router", help="generate an FRR routed topology with BGP from an address plan")
    rt.add_argument("--plan", default="state/address-plan.json")
    rt.add_argument("--service-ip", default="10.9.0.2", help="address the Hollownet service answers on")
    rt.add_argument("--transit", type=int, default=3, help="transit routers")
    rt.add_argument("--content", type=int, default=4, help="content routers")
    rt.add_argument("--out", default="lab/router/generated")
    rt.set_defaults(func=_router)

    c = sub.add_parser("catalog", help="print start URLs as JSON")
    c.set_defaults(func=lambda _a: print(json.dumps(Catalog().export(), indent=1)) or 0)

    # A config file supplies serve defaults; command-line flags still win over them.
    pre, _ = parser.parse_known_args(argv)
    if getattr(pre, "command", None) == "serve" and getattr(pre, "config", None):
        try:
            cfg = json.loads(Path(pre.config).read_text())
        except (OSError, ValueError) as error:
            parser.error(f"--config {pre.config}: {error}")
        reserved = {"func", "help", "command", "config"}
        known = {a.dest for a in serve._actions} - reserved
        unknown = set(cfg) - known
        if unknown:
            parser.error(f"--config has unknown keys: {', '.join(sorted(unknown))}")
        serve.set_defaults(**{k: v for k, v in cfg.items() if k in known})
    args = parser.parse_args(argv)
    if getattr(args, "exclude", 0) is None:
        from .scrape import DEFAULT_EXCLUDE
        args.exclude = DEFAULT_EXCLUDE
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
