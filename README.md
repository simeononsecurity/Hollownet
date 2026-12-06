# Hollownet

An offline internet for bots. Point a lab network's DNS at Hollownet and every domain name resolves, every site answers over HTTPS with its own valid certificate, and every page links to more pages.

Hollownet runs standalone or in a container. It pairs with desktop activity simulators and any other bot driver, and depends on none of them.

![A browser walking through simulated sites, each with a valid padlock](docs/media/browse.gif)

> **Run it only on an isolated lab network.** Hollownet answers for every domain and issues a trusted certificate for each one. See [SECURITY.md](SECURITY.md).

## Contents

- [Features](#features)
- [How it works](#how-it-works)
- [Quick start](#quick-start)
- [Install](#install)
- [Connect clients](#connect-clients)
- [Mirror real sites](#mirror-real-sites)
- [Address plan](#address-plan)
- [Use with a bot driver](#use-with-a-bot-driver)
- [Commands](#commands)
- [Tests and CI](#tests-and-ci)
- [Documentation](#documentation)
- [Roadmap](#roadmap)

## Features

- **Every name resolves.** A built-in DNS responder answers any name with the service address, or with a stable per-site address from an address plan.
- **Every site has its own certificate.** One key pair and certificate per site, issued on first use from a certificate authority unique to your deployment. No shared wildcard.
- **Generated sites.** 70 real-world names and 40 invented ones ship in the catalog, each with a site type: news, shop, search, video, social, reference, docs, corporate, forum. Any other name gets a generated site too.
- **Mirrored sites.** The crawler follows every same-site link a set number of clicks deep in a headless browser and saves a pack: static page snapshots plus images, styles, fonts, and optional video at their original URLs.
- **No dead ends.** Every page links onward. An unmirrored URL of a mirrored site lands on a mirrored page of the same site. A page with too few links gains a related-links block.
- **Stable.** The same URL always shows the same page. Change `--seed` for a different web.
- **HTTP/2 and HTTP/3** through an optional Caddy front that issues per-host certificates under the same lab authority.
- **Checks itself.** `audit` crawls the service and fails on any dead end, bad asset, or certificate error.

![Quick start in a terminal: create the authority, start the service, fetch two sites, compare certificates, audit](docs/media/quickstart.gif)

## How it works

```mermaid
flowchart LR
  bot[Bot browser] -- "DNS: any name" --> dns[DNS responder]
  bot -- "HTTPS with server name" --> web[Web front]
  web --> leaves[One certificate per site]
  web --> packs[Mirrored packs]
  web --> render[Generated pages]
  crawl[Crawler, online machine] -. "packs/ folder" .-> packs
```

A request is answered by the first match: a built-in path under `/_hn/`, a mirrored file at that exact URL, a redirect the real site issued, a mirrored page of the same site, or a generated page. No URL returns an error page.

## Quick start

Needs Python 3.10 or newer on Linux or macOS.

```sh
git clone <this repository> hollownet && cd hollownet
python3 -m pip install .
hollownet pki init --state state
hollownet serve --state state --http-port 8080 --https-port 8443 --dns-port 5353
```

In a second terminal:

```sh
curl --cacert state/pki/root/root.crt --resolve wikipedia.org:8443:127.0.0.1 https://wikipedia.org:8443/
hollownet audit --port 8443
```

Without installing, run `python3 -m hollownet` from the repository folder. The only dependency is `cryptography`.

## Install

Full steps, a systemd unit, and upgrade notes: [docs/setup.md](docs/setup.md).

### Standalone on a lab host

Ports 80, 443, and 53 need root or `CAP_NET_BIND_SERVICE`.

```sh
sudo hollownet pki init --state /var/lib/hollownet
sudo hollownet serve --state /var/lib/hollownet --packs /var/lib/hollownet/packs --answer-ip 10.9.0.2
```

`--answer-ip` is the address clients reach the service on. Every DNS answer carries it.

### Docker

```sh
HOLLOWNET_ANSWER_IP=10.9.0.2 docker compose -f deploy/compose.yaml up -d --build
```

The image builds locally. Nothing is pushed to a registry. The container runs as an unprivileged user with a read-only file system. The first start creates the certificate authority in the `hollownet_state` volume. Packs are read from `packs/` beside the repository. Fetch the root certificate with `curl -o root.crt http://127.0.0.1/_hn/root.crt`.

### Docker with Caddy, for HTTP/2 and HTTP/3

```sh
HOLLOWNET_ANSWER_IP=10.9.0.2 docker compose -f deploy/compose.caddy.yaml up -d --build
```

Caddy terminates TLS and issues one certificate per host name on demand, signed by the same lab issuing authority. Chrome does not accept locally added roots on QUIC, so Chrome uses HTTP/2 here. Other clients reach HTTP/3.

## Connect clients

Each lab client needs two settings:

1. **DNS server:** the Hollownet address.
2. **Root certificate:** download `http://<any name>/_hn/root.crt` from the service, or copy `state/pki/root/root.crt`, and add it to the trust store.

[docs/browser-trust.md](docs/browser-trust.md) has the commands for Windows, Debian and Ubuntu, Firefox, Chrome, and Edge, the browser policies to set (secure DNS off, QUIC off in Chrome, update pings off), and how certificate pinning behaves with a lab root.

## Mirror real sites

Run on a machine with internet access. Packs hold other people's content: keep them out of public repositories and use them only inside your lab.

```sh
python3 -m pip install ".[scrape]" && python3 -m playwright install --with-deps chromium
hollownet lists fetch                 # Tranco and Majestic into state/lists/
hollownet lists merge --top 1000      # writes merged.csv and merged.diff.json
hollownet crawl --sites 40
```

Any extra ranking saved as `state/lists/<name>.csv` (rows of `rank,domain`) joins the merge. Cloudflare Radar needs an API token, so download that list yourself and save it as `state/lists/radar.csv`.

The crawler follows every same-site link, breadth-first, a set number of clicks from the start page. It stops at whichever cap comes first, and a rerun skips sites that already have a pack.

| Flag | Default | Meaning |
| --- | --- | --- |
| `--sites` | 25 | Number of sites taken from the merged list |
| `--depth` | 3 | Clicks from the start page to follow |
| `--max-total-gb` | 20 | Stop when `packs/` reaches this size. 0 removes the cap |
| `--max-pages` | 150 | Page cap per site |
| `--max-site-mb` | 300 | Storage cap per site |
| `--site-minutes` | 20 | Time cap per site |
| `--parallel` | 4 | Sites crawled at once |
| `--delay` | 0.5 | Seconds between pages of one site |
| `--max-scroll-px` | 30000 | Scroll each page to the bottom, up to this height, so lazy content loads. Pages that grow while scrolling are followed until they stop growing or reach the cap |
| `--media` | off | Also save video and audio files. Large |
| `--max-asset-mb` | 12, or 50 with `--media` | Largest single file kept |
| `--refresh` | off | Crawl again sites that already have a pack |
| `--exclude` | adult and gambling terms | Regular expression of domains to skip |
| `--ignore-robots` | off | Skip the robots.txt check |

The whole top 1000, five clicks deep, inside 200 GB:

```sh
hollownet crawl --sites 1000 --depth 5 --max-pages 400 --max-total-gb 200
```

Depth multiplies fast: a site with 50 links per page has about 125,000 pages three clicks in. The page, storage, and time caps decide how much of that you keep.

**What a pack holds:** the rendered page as a static snapshot, every image type the browser loaded (PNG, JPEG, GIF, WebP, AVIF, SVG, icons), stylesheets, and fonts. With `--media`, plain video and audio files too, up to six per page. Scripts are removed, so a page looks the same offline and never calls home. Segment streams (HLS, DASH) have no single file and are skipped; the poster image still shows. Login, account, cart, and checkout paths are not crawled.

Copy the `packs/` folder next to the service. The service loads new packs within five seconds, no restart.

## Address plan

Each crawled pack records the public addresses its hosts had. `plan` turns those into an address plan for the DNS responder and for routing:

```sh
hollownet plan --mode real --print-routes      # crawled hosts keep their real addresses
hollownet plan --mode reserved --print-routes  # benchmark ranges only, safe on any network
hollownet serve --state state --address-plan state/address-plan.json
```

Use `real` mode only on a network with no path to the internet. Run the printed `ip route` commands on the service host so it answers for every planned address, and route those ranges from your clients to the service host. Status: the plan and the DNS answers have tests. Routed traffic has not been tested end to end yet.

## Use with a bot driver

`GET http://<service>/_hn/catalog.json` returns every start URL with its title and site type, mirrored sites included:

```json
[{"url": "https://harborline-news.com/", "title": "Harborline News", "category": "news", "real": false}]
```

Feed those URLs to the driver. From any page, a bot that clicks links keeps finding pages. Forms accept nothing and store nothing: a POST returns a redirect to a page.

## Commands

| Command | Purpose |
| --- | --- |
| `pki init` | Create the root and issuing certificate authorities under `state/pki/` |
| `pki issue [host ...]` | Issue site certificates ahead of time (default: the whole catalog) |
| `serve` | Run the web front and the DNS responder |
| `lists fetch`, `lists merge` | Download public domain rankings, merge them, write a difference report |
| `crawl` (alias `scrape`) | Crawl sites into `packs/`, with depth, page, storage, and time caps |
| `plan` | Write an address plan from crawled packs |
| `audit` | Crawl a running service over HTTPS and report dead ends, bad assets, and certificate errors |
| `catalog` | Print start URLs as JSON |

Every command takes `--help`.

`serve` options: `--state`, `--packs`, `--seed`, `--bind`, `--http-port`, `--https-port`, `--dns-port` (-1 turns DNS off), `--answer-ip`, `--address-plan`, `--proxy-port` (plain listener for a TLS proxy in front), `--public-https-port`, `--no-redirect` (serve pages on plain HTTP too), `--quiet`.

Service paths:

| Path | Purpose |
| --- | --- |
| `/_hn/root.crt` | Root certificate download, served on plain HTTP too |
| `/_hn/catalog.json` | Start URLs, served on plain HTTP too |
| `/_hn/health` | Health check |

The access log is one JSON object per request on standard output: time, client, host, target, status, bytes, and the kind of answer (`home`, `item`, `mirror-page`, `mirror-asset`, `mirror-remap`, `stub`, and so on).

## Tests and CI

```sh
python3 -m pip install -r requirements-dev.txt
python3 -m ruff check .
python3 -m coverage run -m unittest discover -s tests -t . && python3 -m coverage report
python3 tools/release_check.py
HOLLOWNET_BROWSER_TESTS=1 python3 -m unittest tests.test_browser   # needs playwright and Chromium
```

- `tests/test_hollownet.py`, `tests/test_packs.py`, `tests/test_units.py`: unit and service tests on loopback.
- `tests/test_regressions.py`: one test per defect fixed, plus golden checks that generated pages do not change by accident.
- `tests/test_browser.py`: the crawler in headless Chromium against a local instance.

GitHub Actions in `.github/workflows/`:

| Workflow | What it runs |
| --- | --- |
| `ci.yml` | Lint, unit and regression tests with coverage on Python 3.10 to 3.14, browser tests, and an end-to-end audit on real ports |
| `security.yml` | Bandit, pip-audit, gitleaks, and the release check. Also weekly |
| `codeql.yml` | CodeQL for Python and for the workflows. Also weekly |
| `dependency-review.yml` | Blocks pull requests that add vulnerable dependencies |
| `container.yml` | Hadolint, image build, Trivy image and config scans, smoke tests of both compose files. Never pushes |
| `scorecard.yml` | OpenSSF Scorecard |

Dependabot updates Python packages, actions, and container images weekly. Actions are pinned to commit hashes. See [CONTRIBUTING.md](CONTRIBUTING.md).

## Documentation

| Page | Covers |
| --- | --- |
| [docs/setup.md](docs/setup.md) | Install on a host or in containers, service unit, client setup, crawl host, upgrades, removal |
| [docs/browser-trust.md](docs/browser-trust.md) | Root certificate trust and browser policies per platform |
| [docs/troubleshooting.md](docs/troubleshooting.md) | Symptoms, causes, fixes |
| [docs/design.md](docs/design.md) | Design note: parts, request flow, failure modes, test plan |
| [docs/decisions.md](docs/decisions.md) | Decisions, open decision points, assumptions |
| [SECURITY.md](SECURITY.md) | Safe use and vulnerability reports |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Development setup, tests, golden files, demo recordings |

## Roadmap

- Lab build with OpenTofu, Packer, and Ansible.
- Routers: an edge gateway, then FRR with BGP between simulated networks.
- Richer generated text, connectivity-check endpoints, per-site latency profiles.

## License

Apache-2.0. See [LICENSE](LICENSE).
