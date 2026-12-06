# Hollownet

An offline internet for bots. Point a lab network's DNS at Hollownet and every domain name resolves, every site answers over HTTPS with its own valid certificate, and every page links to more pages.

Hollownet runs standalone or in a container. It pairs with desktop activity simulators and any other bot driver, and depends on none of them.

**Run it only on an isolated lab network.** See [SECURITY.md](SECURITY.md).

## What works today (0.2)

- Web front on ports 80 and 443. One certificate per site, picked by TLS server name, issued on first use from a certificate authority unique to your deployment.
- DNS responder. Every name resolves to the service, or to a stable per-site address from an address plan.
- Generated sites. 70 real-world names and 40 invented ones ship in the catalog, each with a category (news, shop, search, video, social, reference, docs, corporate, forum). Any other name gets a generated site too.
- Mirrored sites. The crawler follows every same-site link a set number of clicks deep in a headless browser and saves a pack: static page snapshots plus styles, images, and fonts at their original URLs. The service replays packs, including assets on third-party hosts, and picks up new packs without a restart.
- No dead ends. An unmirrored URL of a mirrored site lands on a mirrored page of the same site. Every other URL gets a generated page. A page with too few links gains a related-links block. The `audit` command crawls the service and fails on any dead end.
- Domain list tool. Fetches public rankings, merges them, and reports where they differ.
- Container files: a Dockerfile, a compose file, and a second compose file with Caddy in front for HTTP/2 and HTTP/3.
- The same URL always shows the same page. Change `--seed` for a different web.

## Planned

- Lab build with OpenTofu, Packer, and Ansible.
- Richer generated text.
- Routers, BGP, and simulated public address space.

See [docs/design.md](docs/design.md), [docs/decisions.md](docs/decisions.md), and [docs/browser-trust.md](docs/browser-trust.md).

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

## Mirroring real sites

Run on a machine with internet access. Packs hold other people's content: keep them out of public repositories and use them only inside your lab.

```sh
python3 -m pip install playwright && python3 -m playwright install --with-deps chromium
python3 -m hollownet lists fetch          # Tranco and Majestic into state/lists/
python3 -m hollownet lists merge --top 1000   # writes merged.csv and merged.diff.json
python3 -m hollownet crawl --sites 40
```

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

What a pack holds: the rendered page, every image type the browser loaded (PNG, JPEG, GIF, WebP, AVIF, SVG, icons), stylesheets, and fonts. With `--media`, plain video and audio files too, up to six per page. Segment streams (HLS, DASH) have no single file and are skipped; the poster image still shows. The service answers byte-range requests, so players seek inside saved media.

The whole top 1000, five clicks deep, inside 200 GB:

```sh
python3 -m hollownet crawl --sites 1000 --depth 5 --max-pages 400 --max-total-gb 200
```

Depth multiplies fast: a site with 50 links per page has about 125,000 pages three clicks in. The page, storage, and time caps decide how much of that you keep.

## Address plan

Each crawled pack records the public addresses its hosts had. `plan` turns those into an address plan for the DNS responder and for routing:

```sh
python3 -m hollownet plan --mode real --print-routes      # crawled hosts keep their real addresses
python3 -m hollownet plan --mode reserved --print-routes  # benchmark ranges only, safe on any network
python3 -m hollownet serve --state state --address-plan state/address-plan.json
```

Use `real` mode only on a network with no path to the internet. Run the printed `ip route` commands on the service host so it answers for every planned address.

Any extra ranking saved as `state/lists/<name>.csv` (rows of `rank,domain`) joins the merge. Cloudflare Radar needs an API token, so download that list yourself and save it as `state/lists/radar.csv`.

Copy the `packs/` folder next to the service. The service loads new packs within five seconds.

## Containers

```sh
HOLLOWNET_ANSWER_IP=10.9.0.2 docker compose -f deploy/compose.yaml up -d --build         # direct, HTTP/1.1
HOLLOWNET_ANSWER_IP=10.9.0.2 docker compose -f deploy/compose.caddy.yaml up -d --build   # Caddy in front, HTTP/2 and HTTP/3
```

Both build a local image. Nothing is pushed to a registry. State and packs mount from the repository folder.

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
