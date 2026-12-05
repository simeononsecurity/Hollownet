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
| D-007 | How mirrored pages are stored | (a) original HTML with scripts replayed, (b) static snapshot of the rendered page with scripts removed | (b). A snapshot looks the same offline and never calls home. Cost: no script traffic from mirrored pages | Proposed by build, owner to confirm | 2026-12-05 |
| D-008 | How mirrored assets are addressed | (a) rewrite asset URLs to one local store, (b) replay every asset at its original host and path | (b). Every name resolves inside the simulation, so no rewriting is needed and flows go to many hosts as on the real web | Proposed by build, owner to confirm | 2026-12-05 |
| D-009 | HTTP/2 and HTTP/3 | Python dependency, or a reverse proxy | Optional Caddy front in `deploy/compose.caddy.yaml`. Caddy issues per-host certificates on demand under the same lab issuing CA | Owner asked for a proxy option | 2026-12-05 |

## Open decision points

| ID | Question | Options | Recommendation |
| --- | --- | --- | --- |
| P-001 | Chrome rejects locally added roots on QUIC connections, so HTTP/3 against a lab CA works only in clients without that rule | (a) keep HTTP/3 on for other clients and set `QuicAllowed` off in Chrome, (b) turn HTTP/3 off in Caddy | (a) |
| P-004 | Third ranking. Cloudflare Radar needs an API token | (a) owner supplies a token or a downloaded file, (b) use another public list as the third source | (a) |
| P-002 | Generated text reads as word salad at a close look | (a) keep, (b) larger phrase banks per category, (c) pre-generate text with a language model into a shipped data file | (b) first |
| P-003 | License | Apache-2.0, MIT | Apache-2.0, assumed for now |

## Assumptions

| ID | Assumption | Risk when wrong | Validate by |
| --- | --- | --- | --- |
| A-001 | One threaded Python process handles a lab's bot traffic | Slow pages under many clients | Load test at the lab milestone |
| A-002 | Grouping hosts by the last two labels, plus a short list of two-label suffixes, is close enough for certificate grouping offline | Two unrelated sites under an unlisted suffix share one certificate | Add suffixes as the merged domain list shows them |
| A-003 | Browsers accept leaf certificates valid for 397 days from a private root | Certificate warnings | Browser tests at the lab milestone |
