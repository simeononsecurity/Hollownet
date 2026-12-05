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


def _serve(args) -> int:
    from .dns import DnsServer, Resolver
    from .server import App

    pki_dir = Path(args.state) / "pki"
    if not (pki_dir / "issuing" / "issuing.key").exists():
        print(f"No PKI under {pki_dir}. Run: python -m hollownet pki init --state {args.state}", file=sys.stderr)
        return 2
    app = App(pki_dir, seed=args.seed, bind=args.bind, http_port=args.http_port,
              https_port=args.https_port, redirect_http=not args.no_redirect,
              public_https_port=args.public_https_port,
              access_log=None if args.quiet else sys.stdout)
    app.start()
    dns = None
    if args.dns_port >= 0:
        dns = DnsServer(Resolver(args.answer_ip, args.address_plan, args.seed), args.bind, args.dns_port)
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
        info = pki.init(pki_dir, org=args.org, force=args.force)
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


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="hollownet", description="An offline internet for bots.")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="run the web front and the DNS responder")
    serve.add_argument("--state", default="state", help="folder with pki/ (default: state)")
    serve.add_argument("--seed", default="hollownet", help="changes every generated page")
    serve.add_argument("--bind", default="0.0.0.0")
    serve.add_argument("--http-port", type=int, default=80)
    serve.add_argument("--https-port", type=int, default=443)
    serve.add_argument("--public-https-port", type=int, help="port clients see, when a port map sits in front")
    serve.add_argument("--dns-port", type=int, default=53, help="-1 turns the DNS responder off")
    serve.add_argument("--answer-ip", default="127.0.0.1", help="address every name resolves to")
    serve.add_argument("--address-plan", help="JSON file with pools and pinned hosts")
    serve.add_argument("--no-redirect", action="store_true", help="serve pages on plain HTTP too")
    serve.add_argument("--quiet", action="store_true", help="no access log")
    serve.set_defaults(func=_serve)

    p = sub.add_parser("pki", help="create the lab CA or issue site certificates")
    p.add_argument("action", choices=["init", "issue"])
    p.add_argument("hosts", nargs="*", help="issue: host names (default: the whole catalog)")
    p.add_argument("--state", default="state")
    p.add_argument("--org", default="Hollownet Lab")
    p.add_argument("--force", action="store_true")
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

    c = sub.add_parser("catalog", help="print start URLs as JSON")
    c.set_defaults(func=lambda _a: print(json.dumps(Catalog().export(), indent=1)) or 0)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
