# Troubleshooting

| Symptom | Likely cause | Fix |
| --- | --- | --- |
| `serve` exits with "No PKI under ..." | The certificate authority does not exist yet | `hollownet pki init --state <state>` |
| `OSError: [Errno 98] Address already in use` | Another process holds 80, 443, or 53. On many Linux hosts a local DNS stub holds port 53 | Stop the other process, or pass `--bind <service address>` so Hollownet binds only its lab address, or move DNS with `--dns-port` |
| `PermissionError` on start | Low ports need privilege | Run as root, use the systemd unit, or grant `CAP_NET_BIND_SERVICE` |
| Browser shows a certificate warning | The client does not trust the lab root, or trusts an old one | Install the current `root.crt`. See [browser-trust.md](browser-trust.md) |
| Warning says the certificate is not yet valid or expired | Client clock is wrong, or the site certificate is older than 397 days | Fix the clock. For age, delete `pki/leaves/` and restart |
| Firefox still warns after installing the root in the OS | Firefox uses its own store | Apply the Firefox policy in [browser-trust.md](browser-trust.md) |
| Sites do not resolve | The client uses another DNS server, or secure DNS in the browser | Point the client at the service address. Turn secure DNS off by policy |
| Real sites load from the real internet | The lab has a path to the internet | Fix isolation first. Hollownet must be the only resolver the clients can reach |
| A mirrored page has gaps where images belong | The crawler never loaded those images: below the scroll cap, in a hidden carousel slide, or over the size cap | Crawl again with a higher `--max-scroll-px` or `--max-asset-mb` and `--refresh` |
| A mirrored video does not play | Media was off, the file was over the cap, or the site streams in segments | Crawl with `--media`. Segment streams are not saved |
| A custom page returns nothing | The file is at the overlay root, the route points outside the custom folder, or the host name is invalid | Put files under `custom/<host>/`. `file` in routes.json must stay inside the custom folder |
| A BGP session never reaches Established | The router configs were not regenerated after the plan changed, or a container lacks NET_ADMIN | Rerun `hollownet router`, and give the FRR containers the capabilities in `lab/router/compose.yaml` |
| A site has no pack after a crawl | The site served a block page, refused the connection, or failed the size check | The log line for the site has an `error` field. The site still gets a generated page |
| The crawl stops early | A cap was reached | The log line has `stopped`: `max_pages`, `site_storage`, `total_storage`, or `time`. Raise that cap |
| `crawl` skips every site | Each already has a pack | Add `--refresh` |
| Chrome never uses HTTP/3 with the Caddy front | Chrome does not accept locally added roots on QUIC | Expected. Chrome uses HTTP/2. Set `QuicAllowed` off to remove the failed attempts |
| Caddy logs "private key does not match issuer public key" | The Caddyfile points the root block at a certificate without its key | Use the shipped `deploy/Caddyfile`, which gives the issuing pair in both blocks |
| Links in generated pages point at port 443 while the service runs elsewhere | A port map sits in front | Pass `--public-https-port` with the port clients see |
| `audit` reports `dead end` | A mirrored page with almost no links slipped through | Report it with the URL. As a workaround remove that page from the pack manifest |

## Read the access log

Each request is one JSON line. Useful fields: `host`, `target`, `status`, and `kind`.

- `mirror-page`, `mirror-asset`: served from a pack.
- `mirror-remap`: an unmirrored URL of a mirrored site, redirected to a mirrored page.
- `stub`: a subresource nobody captured, answered with an empty file.
- `custom`: an operator file from the overlay.
- `random`: a fresh random page for a configured bot host.
- `home`, `section`, `item`, `search`: generated pages.

Many `stub` lines for one site mean the crawl missed assets. Crawl that site again with `--refresh`.
