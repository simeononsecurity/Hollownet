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
- [Custom pages](#custom-pages)
- [Control panel](#control-panel)
- [Random pages for bots](#random-pages-for-bots)
- [Address plan](#address-plan)
- [Routed topology](#routed-topology)
- [Lab build](#lab-build)
- [Use with a bot driver](#use-with-a-bot-driver)
- [Commands](#commands)
- [Tests and CI](#tests-and-ci)
- [Documentation](#documentation)
- [Roadmap](#roadmap)
- [Names and trademarks](#names-and-trademarks)

## Features

- **Every name resolves.** A built-in DNS responder answers any name with the service address, or with a stable per-site address from an address plan.
- **Every site has its own certificate.** One key pair and certificate per site, issued on first use from a certificate authority unique to your deployment. No shared wildcard.
- **Generated sites.** 70 real-world names and 40 invented ones ship in the catalog, each with a site type: news, shop, search, video, social, reference, docs, corporate, forum, blog, wiki, gov, and education. Each type has its own layout, from a wiki article with an infobox and references to a blog with bylines and comments. Any other name gets a generated site too.
- **Mirrored sites.** The crawler follows every same-site link a set number of clicks deep in a headless browser and saves a pack: static page snapshots plus images, styles, fonts, and optional video at their original URLs.
- **No dead ends.** Every page links onward. An unmirrored URL of a mirrored site lands on a mirrored page of the same site. A page with too few links gains a related-links block.
- **Stable.** The same URL always shows the same page. Change `--seed` for a different web.
- **HTTP/2 and HTTP/3** through an optional Caddy front that issues per-host certificates under the same lab authority.
- **Connectivity checks.** Windows NCSI, Chrome/Android, Firefox, Apple, and Ubuntu probes answer the way the real endpoints do, so lab clients report a normal connection and show no captive-portal popup.
- **Per-site latency.** An optional stable delay per host (`--min-latency-ms`/`--max-latency-ms`, or a named `--latency-profile` such as broadband, mobile, or satellite) so flows differ on the wire. Add `--latency-jitter-ms` to vary each response, or `--latency-vary` to give each site its own profile.
- **Custom pages and files.** Drop an operator-supplied page, download, or red-team payload at any URL. Served verbatim at the highest priority. See [custom pages](#custom-pages).
- **In-environment control panel.** A page at `hollownet.net` lets anyone inside the simulation issue a certificate for any name, set a DNS record, and upload a payload with a download likelihood that seeds links into generated pages. See [control panel](#control-panel).
- **Routed topology.** Generate FRR routers with eBGP and simulated public address space from an address plan, so a bot's traffic crosses several hops and autonomous systems.
- **Lab build.** OpenTofu, Packer, and Ansible stand up an isolated lab on Proxmox VE.
- **Checks itself.** `audit` crawls the service and fails on any dead end, bad asset, or certificate error.

A tour across the site types, each a generated page with its own layout and working in-site links:

![A browser touring generated wiki, blog, gov, education, news, shop, video, and social sites](docs/media/internet.gif)

![Quick start in a terminal: create the authority, start the service, fetch two sites, compare certificates, audit](docs/media/quickstart.gif)

One operator-placed page, a host that serves a new random page every request, and a certificate for any name you ask for:

![Custom page served verbatim, a random host returning two different hashes, and a per-site certificate](docs/media/features.gif)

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
git clone https://github.com/simeononsecurity/Hollownet.git && cd Hollownet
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

The image builds locally. Nothing is pushed to a registry. The container runs as an unprivileged user with a read-only file system. The first start creates the certificate authority in the `hollownet_state` volume. Packs are read from `packs/` and custom pages from `custom/`, both beside the repository (mounted read-only). Fetch the root certificate with `curl -o root.crt http://127.0.0.1/_hn/root.crt`.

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

Clients report a normal internet connection automatically: Hollownet answers the Windows, Chrome, Android, Firefox, Apple, and Ubuntu connectivity probes (including the Windows NCSI DNS answer `131.107.255.255`), so no "no internet" warning or captive-portal popup appears.

![Connectivity probes answered like the real endpoints, and per-site latency](docs/media/connectivity.gif)

## Mirror real sites

Run on a machine with internet access. Packs hold other people's content: keep them out of public repositories and use them only inside your lab.

```sh
python3 -m pip install ".[scrape]" && python3 -m playwright install --with-deps chromium
hollownet lists fetch                 # Tranco and Majestic into state/lists/
hollownet lists merge --top 1000      # writes merged.csv and merged.diff.json
hollownet crawl --sites 40
```

Any extra ranking saved as `state/lists/<name>.csv` (rows of `rank,domain`) joins the merge. Cloudflare Radar needs an API token, so download that list yourself and save it as `state/lists/radar.csv`.

### Internalize a specific website

To mirror one company's site, name it directly instead of pulling from the ranked list. A target is a bare domain, a host with a path, or a full URL; a path sets where the crawl starts:

```sh
hollownet crawl acme.com                              # the whole site
hollownet crawl https://acme.com/products             # start at a specific page, follow its links
hollownet crawl acme.com shop.acme.com docs.acme.com  # several sites at once
hollownet crawl --url-file sites.txt                  # a file of sites or URLs, one per line (# for comments)
```

`--url-file` reads one target per line, so a company can list exactly the sites and pages it wants in the simulation. The same depth, page, storage, and time caps apply. When you name sites or a URL file, the ranked `--list` is not used.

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

## Random pages for bots

Give your bots a host that serves a brand-new random page on every request, so repeated fetches of the same URL never return the same page. Name the host on the command line, or list it in a file you can edit without a restart:

```sh
hollownet serve --state state --random-host bot.lab --random-host .fuzz.lab
```

- `--random-host NAME` is repeatable.
- A leading dot matches a whole subtree: `.fuzz.lab` matches `a.fuzz.lab`, `b.fuzz.lab`, and so on, so a bot can use an endless set of names.
- Names also come from `<custom>/random-hosts.txt`, one per line (`#` for comments). Edit that file and the change takes effect within five seconds, no restart.

Each request to a random host gets a fresh page with its own certificate and a `no-store` cache header. Exact names appear in `/_hn/catalog.json` under the `custom`-adjacent `random` category; subtree patterns do not, since they stand for many names.

## Routed topology

Turn an address plan into FRR routers with eBGP, so a bot's traffic crosses several networks before it reaches a site:

```sh
hollownet plan --mode reserved --out state/address-plan.json
hollownet router --plan state/address-plan.json --out lab/router/generated --transit 3 --content 4
docker compose -f lab/router/compose.yaml up -d
```

The generator builds an edge router, transit routers, and content routers in the private AS range from 64512. Content routers advertise the site prefixes they own and route them to the service. A traceroute from a client then shows several hops across distinct autonomous systems. Details: [lab/README.md](lab/README.md).

![Generating the FRR topology, then two autonomous systems establishing eBGP and exchanging routes](docs/media/routing.gif)

## Lab build

`lab/` holds OpenTofu, Packer, and Ansible to stand up an isolated lab on Proxmox VE: a base template, two isolated bridges, guests for the service, an edge router, and clients, and the configuration that makes clients trust the lab root and resolve through the service. See [lab/README.md](lab/README.md).

## Address plan

Each crawled pack records the public addresses its hosts had. `plan` turns those into an address plan for the DNS responder and for routing:

```sh
hollownet plan --mode real --print-routes      # crawled hosts keep their real addresses
hollownet plan --mode reserved --print-routes  # benchmark ranges only, safe on any network
hollownet serve --state state --address-plan state/address-plan.json
```

Use `real` mode only on a network with no path to the internet. Run the printed `ip route` commands on the service host so it answers for every planned address, and route those ranges from your clients to the service host. Status: the plan and the DNS answers have tests. Routed traffic has not been tested end to end yet.

## Custom pages

Place exact content in the simulation at a URL you choose: a scenario landing page, a file a bot should download, an antivirus test file, or a red-team payload for a controlled exercise. Hollownet serves the bytes you put there and generates nothing. The overlay wins over mirrored and generated pages, so it overrides any name.

Default folder: `custom/` beside the service, or `--custom <dir>`.

```
custom/<host>/<path>        served at https://<host>/<path>
custom/<host>/index.html    served at https://<host>/
custom/routes.json          optional per-URL settings
```

A plain file is enough:

```sh
mkdir -p custom/files.example.com
cp stage1.bin custom/files.example.com/update.bin
# https://files.example.com/update.bin now serves that file
```

`routes.json` sets content type, status, a download prompt, and extra headers:

```json
{
  "files.example.com/update.bin": {
    "file": "payloads/stage1.bin",
    "type": "application/octet-stream",
    "download": "update.bin",
    "headers": {"X-Scenario": "phish-01"}
  },
  "mal.example/eicar.com": { "file": "eicar/eicar.com" }
}
```

`file` is resolved under the custom folder and cannot escape it. The overlay reloads within five seconds, no restart. Use this only inside your own isolated lab.

## Control panel

Custom pages need shell access to the service host. The control panel moves the same jobs inside the environment. A page at `hollownet.net` lets anyone operating in the simulation do three things from a browser, no host access:

- **Issue a certificate for any name.** The panel signs it with this deployment's authority and returns the certificate and key to put on your own service in the lab.
- **Set a DNS record.** Point a name at any address in the environment. The responder answers control records before anything else, and reads them live, no restart.
- **Upload a payload with a download likelihood.** Set a weight from 0 to 100. Links to the payload then appear on generated pages at that rate, so a bot crawling the simulation picks it up at random. The payload downloads from `/_hn/dl/<name>` on any host.

![The control panel issuing a certificate, adding a DNS record, and uploading a payload, then the payload link appearing on a generated news site](docs/media/control.gif)

The panel is on by default. Change the host with `--control-host NAME`, or turn it off with `--no-control`. State lives under `<state>/control`: `dns.json` and `payloads/`.

```sh
hollownet serve --state state --control-host hollownet.net
# panel at https://hollownet.net/ ; alt name for a second deployment: --control-host hollownet.example
```

The panel accepts input and stores it, unlike the rest of the service. Run it only on isolated lab networks. Anyone who reaches the page can issue certificates, set DNS, and host payloads.

Set `--control-token TOKEN` to require a token for the panel, certificate downloads, and every change. Enter it once on the prompt page and a cookie carries it after that. Reading a payload from `/_hn/dl/<name>` stays open, so a token does not stop a crawling bot from picking payloads up. Every control action, and every denied attempt, is written to `<state>/control/audit.log` as one JSON line with a UTC timestamp, the action, the target, and the client address. The panel shows the most recent actions.

```sh
hollownet serve --state state --control-host hollownet.net --control-token "$(openssl rand -hex 16)"
```

`GET /_hn/metrics` on the control host returns JSON counts for a run: total requests served, page views per site, and downloads per payload.

```json
{"requests": 1842, "sites": {"harborline-news.com": 320}, "payloads": {"beacon.bin": 7}}
```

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
| `crawl` (alias `scrape`) | Crawl specific sites or URLs (or a ranked list) into `packs/`, with depth, page, storage, and time caps |
| `plan` | Write an address plan from crawled packs |
| `router` | Generate an FRR routed topology with BGP from an address plan |
| `audit` | Crawl a running service over HTTPS and report dead ends, bad assets, and certificate errors |
| `catalog` | Print start URLs as JSON |

Every command takes `--help`.

`serve` options: `--state`, `--packs`, `--custom`, `--random-host`, `--min-latency-ms`, `--max-latency-ms`, `--seed`, `--bind`, `--http-port`, `--https-port`, `--dns-port` (-1 turns DNS off), `--answer-ip`, `--address-plan`, `--proxy-port` (plain listener for a TLS proxy in front), `--public-https-port`, `--no-redirect` (serve pages on plain HTTP too), `--control-host` (control panel host, default hollownet.net), `--no-control` (turn the control panel off), `--control-token` (require a token for the panel, certificate downloads, and changes), `--config` (read serve options from a JSON file; command-line flags win), `--quiet`.

A config file keeps a long `serve` command short. Key each option by its long flag name with dashes as underscores:

```json
{"control_host": "hollownet.net", "control_token": "lab-secret", "dns_port": 53, "min_latency_ms": 20, "max_latency_ms": 90}
```

```sh
hollownet serve --state state --config lab.json
```

Service paths:

| Path | Purpose |
| --- | --- |
| `/_hn/root.crt` | Root certificate download, served on plain HTTP too |
| `/_hn/catalog.json` | Start URLs, served on plain HTTP too |
| `/_hn/ask` | Host-name check for a TLS proxy in front (`?domain=`) |
| `/_hn/health` | Health check |

The access log is one JSON object per request on standard output: time, client, host, target, status, bytes, and the kind of answer (`home`, `item`, `mirror-page`, `mirror-asset`, `mirror-remap`, `custom`, `random`, `connectivity`, `stub`, and so on).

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
| [lab/README.md](lab/README.md) | Lab build with OpenTofu, Packer, Ansible, and the routed topology |
| [docs/design.md](docs/design.md) | Design note: parts, request flow, failure modes, test plan |
| [docs/decisions.md](docs/decisions.md) | Decisions, open decision points, assumptions |
| [SECURITY.md](SECURITY.md) | Safe use and vulnerability reports |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Development setup, tests, golden files, demo recordings |

## Roadmap

The routed topology now runs end to end on hardware: the lab IaC under `lab/` stands up the client, edge router, and service across subnets, and a client reaches generated sites over the edge with per-site certificates. No open items.

## Names and trademarks

The catalog includes names of real websites so a lab looks like the real internet. Pages under those names are generated placeholders. Hollownet is not affiliated with, endorsed by, or sponsored by any of those organizations, and ships none of their content. Mirrored packs you crawl yourself hold their owners' content: use them only inside your own isolated lab and never publish them.

## License

Apache-2.0. See [LICENSE](LICENSE), [NOTICE](NOTICE), and [THIRD_PARTY.md](THIRD_PARTY.md). Changes: [CHANGELOG.md](CHANGELOG.md).
