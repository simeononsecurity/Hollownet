# Third-party software

Hollownet vendors no third-party code. It depends on the packages and images below at install or run time. Each keeps its own license.

| Item | Used for | Required | License |
| --- | --- | --- | --- |
| [cryptography](https://github.com/pyca/cryptography) | Certificate authority and site certificates | Yes | Apache-2.0 or BSD-3-Clause |
| [Playwright for Python](https://github.com/microsoft/playwright-python) with Chromium | Crawler, browser tests, demo recorder | Only for those | Apache-2.0 (Playwright); Chromium has its own licenses |
| [Pillow](https://github.com/python-pillow/Pillow) | Demo recorder tools | Only for those | MIT-CMU |
| `python:3.13-slim` container image | Base image in `deploy/Dockerfile` | Only for containers | Python Software Foundation License and Debian package licenses |
| [Caddy](https://github.com/caddyserver/caddy) `caddy:2` image | Optional HTTP/2 and HTTP/3 front | Only for `deploy/compose.caddy.yaml` | Apache-2.0 |
| ruff, coverage, bandit, pip-audit | Development checks | Only for development | MIT, Apache-2.0, Apache-2.0, Apache-2.0 |

## Data you fetch yourself

- **Domain rankings.** `hollownet lists fetch` downloads the Tranco list and the Majestic Million from their publishers. Each has its own terms. The repository ships neither.
- **Mirrored packs.** `hollownet crawl` saves copies of public web pages for use inside your own isolated lab. That content belongs to its owners. Do not publish or redistribute packs.
