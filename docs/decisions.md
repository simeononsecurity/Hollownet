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

## Open decision points

| ID | Question | Options | Recommendation |
| --- | --- | --- | --- |
| P-001 | HTTP/2. The Python standard library serves HTTP/1.1 only. Real browsers use HTTP/2 on most sites, so flows look older on the wire | (a) stay on HTTP/1.1, (b) add the `h2` or an ASGI server dependency, (c) put a reverse proxy in front for HTTP/2 and HTTP/3 together | (c) at the container milestone, since one step covers both protocols |
| P-002 | Generated text reads as word salad at a close look | (a) keep, (b) larger phrase banks per category, (c) pre-generate text with a language model into a shipped data file | (b) first |
| P-003 | License | Apache-2.0, MIT | Apache-2.0, assumed for now |

## Assumptions

| ID | Assumption | Risk when wrong | Validate by |
| --- | --- | --- | --- |
| A-001 | One threaded Python process handles a lab's bot traffic | Slow pages under many clients | Load test at the lab milestone |
| A-002 | Grouping hosts by the last two labels, plus a short list of two-label suffixes, is close enough for certificate grouping offline | Two unrelated sites under an unlisted suffix share one certificate | Add suffixes as the merged domain list shows them |
| A-003 | Browsers accept leaf certificates valid for 397 days from a private root | Certificate warnings | Browser tests at the lab milestone |
