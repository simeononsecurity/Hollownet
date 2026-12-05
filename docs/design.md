# Design: Hollownet

Status: Draft. Sources: the owner's requirements of 2026-12-05 and the code in this repository.

## Context

Bots that simulate desktop users need somewhere to browse. A lab network without internet access gives them nothing to click. Hollownet stands in for the internet: names resolve, sites answer over HTTPS, pages link onward, and traffic on the wire looks like web browsing.

## Goals and non-goals

- Goal: every DNS name resolves and every URL returns a page with at least five outbound links.
- Goal: every site presents its own certificate, valid in a browser that trusts the deployment's root. No shared wildcard.
- Goal: real-world names show a page representative of the real site's kind. Invented names work the same way.
- Goal: runs as one Python process and as a container. No published image.
- Goal: the repository is fit for public release at every commit.
- Goal: mirrored copies of real sites, with assets stored offline and links rewritten at serve time (milestone 2).
- Non-goal: accounts, logins, or any stored user input.
- Non-goal: use on a network with a path to the real internet.
- Later: routers, BGP, and simulated public address space.

## Constraints

| Constraint | Source | Stated or inferred |
| --- | --- | --- |
| Python, matching the companion simulator | Owner, D-002 | Stated |
| No third-party page content or keys in the repository | Owner, D-004 | Stated |
| Lab environments built with Ansible, Packer, and OpenTofu | Owner | Stated |
| Standalone, no dependency on any bot driver | Owner | Stated |
| Unit tests run without root and without network | Inferred from the companion simulator's test style | Inferred |

## Proposed design

```mermaid
flowchart LR
  bot[Bot browser] -- DNS query --> dns[DNS responder]
  bot -- TLS with server name --> web[Web front]
  web --> leaves[Leaf store]
  leaves -- first use --> issuer[Issuing CA]
  web --> packs[Mirrored packs, milestone 2]
  web --> render[Page renderer]
  render --> catalog[Site catalog]
  packs --> rewrite[Rewrite engine, milestone 2]
  root[Root CA key, kept off host] -. signs .-> issuer
```

| Part | File | Role |
| --- | --- | --- |
| Web front | `hollownet/server.py` | Listeners on 80 and 443. Handshake runs in the worker thread. The TLS server name picks the certificate. The Host header picks the site |
| Leaf store and PKI | `hollownet/pki.py` | Root and issuing CA per deployment. One key pair and certificate per site, covering the apex, `www`, and each subdomain seen. Reissues when a new subdomain appears |
| DNS responder | `hollownet/dns.py` | UDP and TCP. A records for every name. Single-address mode or address plan mode |
| Catalog | `hollownet/catalog.py`, `hollownet/data/sites.json` | Known sites with title and category. Unknown names get a stable category from a hash |
| Renderer | `hollownet/render.py` | Pages as a pure function of seed, host, path, and query. Layout varies by category. Images are generated SVG |
| Audit | `hollownet/audit.py` | Crawls over HTTPS with the root as the only trust anchor. Fails on dead ends, bad assets, plain HTTP links, and certificate errors |

Request flow: a path under `/_hn/` serves a built-in asset. Milestone 2 adds a pack lookup next. Everything else goes to the renderer, so no URL returns an error page.

### Site types

| Type | Source | In the repository |
| --- | --- | --- |
| Generated, real name | Catalog entry with a category | Yes |
| Generated, invented name | Catalog entry | Yes |
| Catch-all | Any other name, category from a hash | Yes |
| Mirrored | Scraper output under `packs/` | No, git-ignored |

### Address plan

An address plan is a JSON file: `{"pools": ["198.18.0.0/15"], "hosts": {"name": "address"}}`. With a plan, each site resolves to a stable address inside a pool. The service host needs a local route for each pool, for example `ip route add local 198.18.0.0/15 dev lo`, and clients need a route to the pools through the service host. The same file will feed the router and BGP phase. Status: resolver logic has unit tests. The routed setup is untested until the lab milestone.

### Link rewriting, milestone 2

- Asset URLs point at the pack's local store.
- A link to a simulated page stays. A link to anything else maps to a simulated page chosen by a seeded hash, so the mapping is stable.
- A page with fewer than five outbound links gets a related-links block.
- Integrity attributes, content security policy headers, service workers, and analytics calls are removed.

## Failure modes and recovery

| Failure | Detection | Impact | Recovery |
| --- | --- | --- | --- |
| Issuing key missing or unreadable | `serve` exits with a message | No service | Run `pki init`, or restore the key |
| Root key lost | None at run time | No new issuing CA after expiry | Run `pki init --force`, reinstall the root on clients |
| Issuing key exposed | Operator notices | Any holder impersonates sites to lab clients | New PKI, reinstall the root. Lab clients must have no internet path |
| Client clock far behind | Browser certificate warning | Pages blocked | Certificates are backdated two days. Fix the client clock beyond that |
| Certificate past 397 days | Browser warning, audit failure | Pages blocked | Delete `state/pki/leaves/`. Leaves reissue on next use |
| Malformed DNS packet | Ignored or FORMERR | None | None needed |
| Bad TLS server name | Logged as `sni_error` | One connection fails | None needed |
| Disk full under `state/` | Issue fails, logged | New sites fail the handshake | Free space |

## Security and data handling

- Private keys are written with owner-only permissions. A test enforces this.
- The root key is needed only at `pki init`. Guidance: move the key off the service host.
- POST bodies are read and discarded. A test checks no request data reaches the disk.
- Query text is HTML-escaped. A test covers script injection through the search box.
- `tools/release_check.py` blocks keys, certificates, tokens, private network names, and attribution lines from the tree.

## Test plan

| Acceptance criterion | Test | Runs where |
| --- | --- | --- |
| 20 names return 200 with 20 distinct certificates under the lab root | `test_twenty_sites_twenty_certificates` | Unit, loopback |
| A client without the root rejects the service | `test_untrusted_client_rejects` | Unit, loopback |
| Zero dead ends across 250 pages | `test_no_dead_ends` | Unit, loopback |
| Every name resolves | `test_junk_and_live`, `test_single_and_plan` | Unit, loopback |
| A real browser loads pages with no failed requests | Headless browser walk | Manual today, lab milestone later |
| Browser shows a valid padlock with the root installed | Client VM check | Lab milestone |

## Rollout and rollback

Milestones: (1) service core, done. (2) scraper, packs, rewriting. (3) richer generated pages. (4) container. (5) lab build and browser guides. (6) routing. Each milestone lands on its own branch and merges after its verifier passes. Rollback is a git revert. The service keeps no state besides `state/pki/`.

## Open questions

- P-001, P-002, P-003 in [decisions.md](decisions.md).
- Prior simulators to study before milestone 2. Names and features need a source check before this note cites them.
