# Setup

This page takes you from an empty lab host to clients browsing the simulated internet. Run Hollownet only on an isolated lab network. See [SECURITY.md](../SECURITY.md).

## What you need

| Item | Requirement |
| --- | --- |
| Service host | Linux or macOS, Python 3.10 or newer, or Docker with the compose plugin |
| Ports | 80 and 443 TCP, 53 UDP and TCP, free on the service host |
| Address | One fixed address on the lab network, for example 10.9.0.2 |
| Disk | 100 MB for the service. Packs need what you crawl: budget 0.5 to 2 MB per mirrored page |
| Crawl machine | Only for mirroring: a machine with internet access, 4 GB of memory, and Chromium through Playwright |
| Clients | Any OS with a browser. Each needs the lab DNS server and the lab root certificate |

## Option A: standalone service

```sh
sudo useradd --system --home /var/lib/hollownet --create-home hollownet
sudo python3 -m venv /opt/hollownet/venv
sudo /opt/hollownet/venv/bin/pip install /path/to/hollownet-repository
sudo -u hollownet /opt/hollownet/venv/bin/hollownet pki init --state /var/lib/hollownet
sudo -u hollownet mkdir -p /var/lib/hollownet/packs
```

Edit the address in `deploy/hollownet.service`, then install the unit:

```sh
sudo cp deploy/hollownet.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now hollownet
curl http://127.0.0.1/_hn/health
```

The unit runs as an unprivileged user with only the capability to bind low ports, and can write only under `/var/lib/hollownet`.

After `pki init`, move `/var/lib/hollownet/pki/root/root.key` to offline storage. The service needs the issuing key, not the root key. Keep `root.crt` in place: clients download it from the service.

## Option B: Docker

```sh
HOLLOWNET_ANSWER_IP=10.9.0.2 docker compose -f deploy/compose.yaml up -d --build
curl http://127.0.0.1/_hn/health
```

- The first start creates the certificate authority in the `hollownet_state` volume.
- Fetch the root certificate for clients and for `audit`: `curl -o root.crt http://127.0.0.1/_hn/root.crt`
- Mirrored packs go in `packs/` and custom pages in `custom/`, both beside the repository and mounted read-only. The container reads them as user 10001, so keep them world-readable.
- The container runs unprivileged, with a read-only file system and no extra capabilities.
- `HOLLOWNET_SEED` changes every generated page.
- The image is built on your machine and never pushed.

For HTTP/2 and HTTP/3, use `deploy/compose.caddy.yaml` in place of `deploy/compose.yaml`. Both compose files share the `hollownet_state` volume, so the authority stays the same when you switch.

## Check the service

```sh
hollownet audit --server 10.9.0.2 --ca state/pki/root/root.crt
```

A passing audit prints one JSON line and no `PROBLEM` lines. The exit code is 0.

## Set up clients

1. Set the client's DNS server to the Hollownet address. With DHCP, hand out that address as the DNS server.
2. Install the root certificate and browser policies: [browser-trust.md](browser-trust.md).
3. Open any site name in the browser. Expect a padlock and no warning.

For a walk through the whole service in a real browser:

```sh
python3 -m pip install playwright && python3 -m playwright install --with-deps chromium
python3 tools/browser_walk.py --service 10.9.0.2 --clicks 60
```

The machine running the walk must trust the lab root.

## Mirror real sites

On a machine with internet access:

```sh
python3 -m pip install ".[scrape]"
python3 -m playwright install --with-deps chromium
hollownet lists fetch
hollownet lists merge --top 1000
hollownet crawl --sites 100 --depth 3 --max-total-gb 50
```

Then copy the packs to the service host:

```sh
rsync -a packs/ service-host:/var/lib/hollownet/packs/
```

The service picks up new packs within five seconds. A rerun of `crawl` skips sites that already have a pack, so a stopped crawl resumes where it left off.

Planning numbers from test runs, to be replaced by your own: about 7 seconds and 0.3 to 1.3 MB per page with media off. Use `--max-total-gb` to hold the total.

## Custom pages and payloads

Place operator-supplied content under the `custom/` folder beside the service (or `--custom <dir>`). A file at `custom/<host>/<path>` serves at that URL. `custom/routes.json` sets content type, status, a download prompt, and headers. The overlay reloads within five seconds. See the README for the format. Use it only inside the isolated lab.

## Random pages for bots

Serve a fresh random page on every request to a chosen host with `--random-host NAME`, or by listing names in `<custom>/random-hosts.txt`. A leading dot matches a subtree. See the README. Useful when a bot must keep seeing new pages.

## Routed topology and full lab

For the routed topology with BGP, and the OpenTofu, Packer, and Ansible lab build, see [../lab/README.md](../lab/README.md).

## Address plan (optional)

See the address plan section of the [README](../README.md#address-plan). In `real` mode the service host and every router must have no route to the real internet for the planned ranges.

## Upgrade

```sh
sudo /opt/hollownet/venv/bin/pip install --upgrade /path/to/hollownet-repository
sudo systemctl restart hollownet
```

With Docker: `docker compose -f deploy/compose.yaml up -d --build`. State and packs stay in place across upgrades. `docker compose -f deploy/compose.yaml down -v` deletes the authority.

## Rotate or replace the certificate authority

- Site certificates last 397 days. Delete `pki/leaves/` under the state folder and restart: each site gets a new certificate on first use.
- To replace the whole authority: `hollownet pki init --state <state> --force`, restart, and install the new root on every client. Remove the old root from clients.

## Remove

```sh
sudo systemctl disable --now hollownet
sudo rm /etc/systemd/system/hollownet.service
sudo rm -rf /opt/hollownet /var/lib/hollownet
sudo userdel hollownet
```

Then remove the lab root certificate from every client trust store and browser policy.
