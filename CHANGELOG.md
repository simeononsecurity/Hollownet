# Changelog

## 1.0.3

- Dependency updates: cryptography 51.0.1 at runtime, and the development and CI tooling refreshed to ruff 0.17.7, playwright 1.66.0, and current coverage, bandit, and pip-audit pins. The github/codeql-action steps move to 4.39.7.
- Removed an internal lab change-plan document that held private test-cluster details and did not belong in the public repository.
- This is the first tagged release to carry the 1.0.2 control panel work (shared token and audit log, config file, metrics endpoint), which was committed but never released. See the 1.0.2 notes below.

## 1.0.2

- Control panel access control: `--control-token TOKEN` requires the token to view the panel, download a certificate, or make any change. The token travels as a `?token=` query, an `hn_control` cookie set on first entry, or a hidden form field, and is checked in constant time. Reading a payload from `/_hn/dl/<name>` stays open so crawling bots still pick payloads up.
- Control panel audit log: every control action (certificate issue and download, DNS add and remove, payload add and remove, and denied attempts) is written to `<state>/control/audit.log` as one JSON line each, with a UTC timestamp, the action, the target, the client address, and the result. The panel shows the most recent actions.
- Config file: `--config FILE` reads serve options from a JSON file keyed by the long flag name with dashes as underscores (for example `control_host`, `dns_port`). Flags on the command line override the file.
- Metrics endpoint: `GET /_hn/metrics` on the control host returns JSON with the total requests served, per-site page-view counts, and per-payload download counts, for watching a bot run.
- Container base image now tracks the latest `python:3.15-slim` tag instead of pinning a digest, so OS and interpreter patches arrive automatically. The runtime image still drops pip and patches OS packages, keeping the image free of known vulnerabilities.
- CI frees host port 53 before the container smoke test, so the DNS responder binds on GitHub runners that run systemd-resolved.

## 1.0.1

- Container image hardened to zero known vulnerabilities: the base image is pinned by digest and its OS packages are patched, and pip is dropped from the runtime image, which clears the openssl, zstd, shadow, urllib3, msgpack, and setuptools alerts.
- Response headers derived from request input have CR and LF stripped, closing the HTTP response-splitting findings.
- TLS client and test contexts set a minimum version of TLS 1.2, and a redirect test checks the parsed host, clearing the remaining code-scanning findings.
- Supply-chain posture: the image publish workflow uses least-privilege job permissions, and the repository ships a SECURITY.md.

## 1.0.0

- First stable release. Hollownet serves a self-contained fake internet for isolated bot and malware labs: generated HTTPS sites with per-site certificates from a built-in authority, DNS for every name, operating-system connectivity checks, mirrored site packs, a routed lab under `lab/`, and an in-environment control panel for self-service certificates, DNS records, and payloads.
- Container images publish to the GitHub Container Registry: `dev-latest` on every merge to main, a version tag on every release, and `latest` for the highest release.

## 0.8.0

- In-environment control panel: a page at `hollownet.net` (set with `--control-host`, off with `--no-control`) lets anyone inside the simulation issue a certificate for any name, set a DNS record honored live by the responder, and upload a payload with a 0 to 100 download likelihood. Payload links then appear on generated pages at that rate and download from `/_hn/dl/<name>` on any host, so a crawling bot picks them up at random. The panel accepts and stores input, unlike the rest of the service; run it only on isolated lab networks.
- Crawler start-page gate: the crawler now discards a start page only when it is both too short and nearly linkless, so compact but link-rich generated homes (government and search categories) are kept instead of rejected as block pages.
- Image publishing workflow: every merge to main pushes `ghcr.io/<owner>/hollownet:dev-latest`, every published release pushes its version tag, and the highest release also moves `latest`.

## 0.7.0

- Richer site templates: four new archetypes with their own layouts, phrase banks, and styling. `blog` (post list with bylines, a post page with tags and comments), `wiki` (infobox, table of contents, section anchors, and a references list), `gov` (notice banner and a services list), and `education`. Fabricated sites now spread across thirteen categories instead of nine.
- More connectivity-check endpoints: the alternate Apple captive hosts (`itools.info`, `ibook.info`, `airport.us`, `thinkdifferent.us`), more Google `generate_204` hosts, and a KDE check, so more client types report a normal connection.
- Named latency profiles: `--latency-profile` picks a link class (`lan`, `broadband`, `dsl`, `mobile`, `dialup`, `satellite`). `--latency-jitter-ms` varies each response, and `--latency-vary` gives each site its own profile for a mix of fast and slow sites.

## 0.6.0

- Connectivity checks: Windows NCSI, Chrome/Android `generate_204`, Firefox `detectportal`, Apple `captive.apple.com`, and Ubuntu probes answer like the real endpoints (plus the NCSI DNS pin), so lab clients report a normal connection and show no captive-portal popup.
- Per-site latency: `--min-latency-ms` and `--max-latency-ms` give each host a stable delay, so flows differ on the wire.


## 0.5.0

- Random-page hosts: `--random-host NAME` (repeatable, subtree match with a leading dot, or a live-editable `random-hosts.txt`) serves a fresh random page on every request, for bots that must never see the same page twice.

- Custom overlay: operator-supplied pages and files served verbatim at a chosen URL, highest priority, with per-URL content type, status, download, and headers.
- Routed topology generator: FRR routers with eBGP and simulated public address space from an address plan (`hollownet router`).
- Lab build under `lab/`: OpenTofu, Packer, and Ansible for an isolated Proxmox lab; a Docker FRR compose for a standalone routed topology.
- Richer generated text from per-category phrase banks in place of word salad.
- Security hardening from an independent review: host-name validation before any certificate or pack path, bounded request bodies, per-site SAN cap with a wildcard fallback, a site-count cap, LRU of TLS contexts, a connection cap, CSP and nosniff on mirrored content, manifest entry validation, crawler SSRF guard against private addresses, pack-folder path checks, an `/_hn/ask` endpoint for proxies, and an option to keep the root key off the service host.


## 0.3.0

First public release.

- Web front with one certificate per site, chosen by TLS server name and issued on first use from a per-deployment certificate authority.
- DNS responder answering every name, with single-address and address-plan modes.
- Generated sites for 110 catalog names and any other host, stable for a given seed.
- Crawler: breadth-first to a set depth, with page, site storage, total storage, and time caps, scroll-to-bottom, optional video and audio capture, and resume.
- Pack replay at original URLs, remap of unmirrored URLs, byte-range requests, cross-origin headers on assets.
- Domain ranking fetch and merge with a difference report.
- Address plan command with real and reserved modes.
- Container files: unprivileged image, compose file, and an optional Caddy front for HTTP/2 and HTTP/3.
- `audit` command, browser walk tool, demo recorder tools.
- Unit, regression, golden, and browser tests. CI, CodeQL, dependency, secret, and container scanning workflows.

Known limits

- The built-in web front serves HTTP/1.1. Use the Caddy front for HTTP/2 and HTTP/3.
- Routed traffic for address plans has not been tested end to end.
- Generated text is built from small phrase banks and reads as filler up close.
- Segment video streams (HLS, DASH) are not mirrored.
