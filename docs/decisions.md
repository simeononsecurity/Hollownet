# Decisions

Each entry: the question, the options, the choice, who chose, and when. Reasoning lives here and nowhere else.

| ID | Question | Options weighed | Choice | Chosen by | Date |
| --- | --- | --- | --- | --- | --- |
| D-001 | Project name | Hollownet, Labweb | Hollownet | Owner | 2026-12-05 |
| D-002 | Implementation language | (a) compiled service plus Python tools, (b) Python throughout, (c) reverse proxy in front of a Python app | (b). A reverse proxy for HTTP/3 stays open for later | Owner | 2026-12-05 |
| D-003 | Ranked domain list for the scraper | Tranco, Cloudflare Radar, Majestic Million | Merge all three and report the differences | Owner | 2026-12-05 |
| D-004 | Mirrored content and the public repository | ship packs, or ship tools only | Tools, templates, and generated sites only. Packs stay git-ignored | Owner | 2026-12-05 |
| D-005 | Build on prior simulators or build fresh | fork an existing simulator, or study and build fresh | Build fresh | Owner | 2026-12-05 |
| D-006 | Where the scraper runs | operator workstation, or a lab VM with internet | Lab VM with internet | Owner | 2026-12-05 |
| D-007 | How mirrored pages are stored | (a) original HTML with scripts replayed, (b) static snapshot of the rendered page with scripts removed | (b). A snapshot looks the same offline and never calls home. Cost: no script traffic from mirrored pages | Build proposal, confirmed under owner delegation | 2026-12-05 |
| D-008 | How mirrored assets are addressed | (a) rewrite asset URLs to one local store, (b) replay every asset at its original host and path | (b). Every name resolves inside the simulation, so no rewriting is needed and flows go to many hosts as on the real web | Build proposal, confirmed under owner delegation | 2026-12-05 |
| D-009 | HTTP/2 and HTTP/3 | Python dependency, or a reverse proxy | Optional Caddy front in `deploy/compose.caddy.yaml`. Caddy issues per-host certificates on demand under the same lab issuing CA | Owner asked for a proxy option | 2026-12-05 |
| D-010 | License | Apache-2.0, MIT | Apache-2.0. Carries a patent grant and matches the companion simulator | Chosen under owner delegation | 2026-12-05 |
| D-011 | Address space for the address plan | real public addresses, reserved test ranges | Real mode as the default, reserved mode as a switch | Owner | 2026-12-05 |
| D-012 | Router form | FRR containers, one VM per router | Build both from one config generator | Owner | 2026-12-05 |
| D-013 | Container user | root, unprivileged | Unprivileged user, read-only file system, state in a named volume | Chosen during the build after a config scan flagged root | 2026-12-05 |
| D-014 | HTTP/3 and Chrome | keep HTTP/3 on for other clients, or turn it off in Caddy | Keep on. The browser guide sets `QuicAllowed` off in Chrome | Chosen under owner delegation | 2026-12-05 |
| D-015 | First full crawl | (a) 1000 sites, depth 3, 150 pages per site, 100 GB cap, media off. (b) depth 5, 400 pages, 200 GB | (a). A later `--refresh` run goes deeper on chosen sites. Media stays off for the first run, since video multiplies storage | Chosen under owner delegation | 2026-12-05 |
| D-016 | Third ranking | wait for a Cloudflare Radar token, or go ahead with two lists | Go ahead with Tranco and Majestic. Radar joins the merge when a file is supplied | Chosen under owner delegation | 2026-12-05 |
| D-017 | Lab Windows client | clone an existing template, or Packer build from ISO | Clone first for speed. Packer build before the lab files are called reproducible | Chosen under owner delegation | 2026-12-05 |
| D-018 | Lab management access | extra management NIC on service and edge guests, or guest agent only | Management NIC on the service and edge guests only, with forwarding to it blocked. Clients stay on the isolated bridge alone | Chosen under owner delegation | 2026-12-05 |
| D-019 | History for the first public push | keep the build history, or publish one squashed commit | Keep the history. A scan of every commit found no keys, private addresses, or private names | Chosen under owner delegation | 2026-12-05 |

| D-020 | Custom one-off pages and payloads | generate from a template, or serve operator files verbatim | Serve operator files verbatim from a custom overlay at the highest priority, with no link rewriting | Owner request | 2026-12-05 |
| D-021 | Pre-release security review | self-check, or an independent reviewer | Independent reviewer in a fresh agent with no write tools. Every high and medium finding fixed with a regression test | Chosen under owner delegation | 2026-12-05 |
| D-022 | Root CA key on the service host | keep it, or discard it after signing the issuing CA | Default keep with a startup warning; `--discard-root-key` for a hardened host; the container always discards it | Chosen during the review | 2026-12-05 |

## Open decision points

| ID | Question | Options | Recommendation |
| --- | --- | --- | --- |
| P-002 | Generated text reads as word salad at a close look | (a) keep, (b) larger phrase banks per category, (c) pre-generate text with a language model into a shipped data file | (b) first |

## Assumptions

| ID | Assumption | Risk when wrong | Validate by |
| --- | --- | --- | --- |
| A-001 | One threaded Python process handles a lab's bot traffic | Slow pages under many clients | Load test at the lab milestone |
| A-002 | Grouping hosts by the last two labels, plus a short list of two-label suffixes, is close enough for certificate grouping offline | Two unrelated sites under an unlisted suffix share one certificate | Add suffixes as the merged domain list shows them |
| A-003 | Browsers accept leaf certificates valid for 397 days from a private root | Certificate warnings | Browser tests at the lab milestone |
