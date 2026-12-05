# Hollownet

An offline internet for bots. Point a lab network's DNS at Hollownet and every domain name resolves, every site answers over HTTPS with its own valid certificate, and every page links to more pages.

Hollownet runs standalone or in a container. It pairs with desktop activity simulators and any other bot driver, and depends on none of them.

**Run it only on an isolated lab network.** See [SECURITY.md](SECURITY.md).

## What works today (0.1)

- Web front on ports 80 and 443. One certificate per site, picked by TLS server name, issued on first use from a certificate authority unique to your deployment.
- DNS responder. Every name resolves to the service, or to a stable per-site address from an address plan.
- Generated sites. 70 real-world names and 40 invented ones ship in the catalog, each with a category (news, shop, search, video, social, reference, docs, corporate, forum). Any other name gets a generated site too.
- No dead ends. Every page carries navigation, in-site links, and links to other sites. The `audit` command crawls the service and fails on any page with too few links.
- The same URL always shows the same page. Change `--seed` for a different web.

## Planned

- Scraper and mirrored site packs with offline CSS, JS, and images, plus serve-time link rewriting.
- Container image and compose file.
- Lab build with OpenTofu, Packer, and Ansible.
- Browser policy and root certificate trust guides.
- Routers, BGP, and simulated public address space.

See [docs/design.md](docs/design.md) and [docs/decisions.md](docs/decisions.md).

## Quick start

```sh
python3 -m pip install cryptography
python3 -m hollownet pki init --state state
python3 -m hollownet serve --state state --answer-ip 10.9.0.2
```

Ports 80, 443, and 53 need root or `CAP_NET_BIND_SERVICE`. For a trial without privileges:

```sh
python3 -m hollownet serve --state state --http-port 8080 --https-port 8443 --dns-port 5353
curl --cacert state/pki/root/root.crt --resolve wikipedia.org:8443:127.0.0.1 https://wikipedia.org:8443/
python3 -m hollownet audit --port 8443
```

Clients need two things: the service address as their DNS server, and the root certificate in their trust store. Any client fetches the root certificate from `http://<any name>/_hn/root.crt`.

## Commands

| Command | Purpose |
| --- | --- |
| `pki init` | Create the root and issuing certificate authorities under `state/pki/` |
| `pki issue [host ...]` | Issue site certificates ahead of time (default: the whole catalog) |
| `serve` | Run the web front and the DNS responder |
| `audit` | Crawl a running service over HTTPS and report dead ends, bad assets, and certificate errors |
| `catalog` | Print start URLs as JSON for a bot driver |

## Service paths

| Path | Purpose |
| --- | --- |
| `/_hn/root.crt` | Root certificate download, served on plain HTTP too |
| `/_hn/catalog.json` | Start URLs |
| `/_hn/health` | Health check |

## Tests

```sh
python3 -m unittest discover -s tests
python3 tools/release_check.py
```

## License

Apache-2.0. See [LICENSE](LICENSE).
