# Contributing

## Development setup

```sh
python3 -m venv .venv && . .venv/bin/activate
python3 -m pip install -r requirements-dev.txt
python3 -m playwright install --with-deps chromium   # only for browser tests and recordings
```

## Checks to run before a commit

```sh
python3 -m ruff check .
python3 -m coverage run -m unittest discover -s tests -t . && python3 -m coverage report
python3 -m bandit -r hollownet tools -c pyproject.toml -ll
python3 tools/release_check.py
HOLLOWNET_BROWSER_TESTS=1 python3 -m unittest tests.test_browser
```

CI runs the same commands. Coverage must stay at or above 80 percent.

## Rules for this repository

- **No third-party content.** Never commit mirrored packs, crawl output, or recordings of mirrored sites. `packs/` is git-ignored.
- **No keys or certificates.** Never commit anything under `state/`. `tools/release_check.py` blocks keys, certificates, tokens, and private network names.
- **Private deny list.** Put terms that must never appear in the tree in `.local/denylist.txt`, one per line. The file is git-ignored and the release check reads it.
- **A fix comes with a regression test.** Add a test to `tests/test_regressions.py` that fails without the fix. Say in a comment what broke.
- **Generated pages are stable on purpose.** `tests/golden.json` pins page output for the default seed. When a change to generated pages is intended, update the file and say so in the commit message:

  ```sh
  python3 -m tests.test_regressions --update-golden
  ```

- **Decisions go in [docs/decisions.md](docs/decisions.md).** Record the question, the options, and who chose.
- **Dependencies.** The service depends on `cryptography` only. A new runtime dependency needs an entry in the decisions file.

## Recording the demos

The README GIFs come from real runs.

```sh
# Quick start (terminal): runs the commands and renders their real output
python3 tools/record_terminal.py docs/media/quickstart.demo docs/media/quickstart.gif

# Features (terminal): custom page, random host, per-site certificate; no browser needed
python3 tools/record_terminal.py docs/media/features.demo docs/media/features.gif

# Connectivity (terminal): OS/browser probes and per-site latency
python3 tools/record_terminal.py docs/media/connectivity.demo docs/media/connectivity.gif

# Routing (terminal): router generation plus a live two-AS eBGP session; needs Docker and the FRR image
python3 tools/record_terminal.py docs/media/routing.demo docs/media/routing.gif

# Browser: needs a running service on 443 and the lab root trusted by the browser
python3 tools/record_demo.py --out docs/media/browse.gif --clicks 1 \
  --hosts findarrow.com,harborline-news.com,brightcart-market.com,reelnest.tv,stonebridge-university.edu \
  --start "https://findarrow.com/search?q=harbor+weather" --start https://harborline-news.com/ \
  --start https://brightcart-market.com/ --start https://reelnest.tv/ --start https://stonebridge-university.edu/

# Control panel: needs a running service with the panel on (default). Issues a cert, adds a DNS record,
# uploads a payload, then shows the payload link on a generated site.
python3 tools/record_control_demo.py --port 443 --out docs/media/control.gif
```

Record only generated sites with invented names for anything published. All need `pillow`; the browser demo needs a browser and the routing demo needs Docker.

## Workflows

Actions are pinned to commit hashes with the version in a comment. Dependabot proposes updates. Keep `permissions` minimal in every workflow.
