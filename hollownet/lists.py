"""Ranked domain lists: fetch, merge, and compare.

Three public rankings disagree about what the top sites are. `merge` folds
them into one list and writes a report of where they differ, so the scrape
set is a choice you can inspect.
"""
from __future__ import annotations

import csv
import io
import json
import urllib.request
import zipfile
from pathlib import Path

from .pki import site_of

SOURCES = {
    "tranco": "https://tranco-list.eu/top-1m.csv.zip",
    "majestic": "https://downloads.majestic.com/majestic_million.csv",
}


def fetch(name: str, out_dir: Path, limit: int = 20000) -> Path:
    """Download one ranking and keep its first `limit` rows as rank,domain."""
    out_dir.mkdir(parents=True, exist_ok=True)
    url = SOURCES[name]
    if not url.startswith("https://"):
        raise ValueError("ranking sources must be https URLs")
    request = urllib.request.Request(url, headers={"User-Agent": "hollownet-lists"})  # noqa: S310
    with urllib.request.urlopen(request, timeout=120) as response:  # noqa: S310  # nosec B310
        raw = response.read()
    if raw[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            raw = archive.read(archive.namelist()[0])
    rows = read_ranking(raw.decode("utf-8", "replace"), limit)
    target = out_dir / f"{name}.csv"
    target.write_text("".join(f"{rank},{domain}\n" for rank, domain in rows))
    return target


def read_ranking(text: str, limit: int | None = None) -> list[tuple[int, str]]:
    """Parse rank,domain rows. Accepts a header with a domain column, or none."""
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        return []
    header = [c.strip().lower() for c in rows[0]]
    domain_col, rank_col = 1 if len(header) > 1 else 0, 0 if len(header) > 1 else None
    if "domain" in header:
        domain_col = header.index("domain")
        rank_col = next((header.index(c) for c in ("rank", "globalrank") if c in header), None)
        rows = rows[1:]
    out = []
    for position, row in enumerate(rows, 1):
        if len(row) <= domain_col or not row[domain_col].strip():
            continue
        rank = position
        if rank_col is not None and row[rank_col].strip().isdigit():
            rank = int(row[rank_col])
        out.append((rank, row[domain_col].strip().lower()))
        if limit and len(out) >= limit:
            break
    return out


def merge(files: dict[str, Path], top: int = 1000) -> tuple[list[dict], dict]:
    """Merge rankings by registrable domain. Returns (rows, difference report)."""
    ranks: dict[str, dict[str, int]] = {}
    tops: dict[str, set[str]] = {}
    for name, path in files.items():
        seen: dict[str, int] = {}
        for _rank, domain in read_ranking(Path(path).read_text()):
            site = site_of(domain)
            if site not in seen:
                seen[site] = len(seen) + 1  # rank among registrable domains
            if len(seen) >= top * 3:
                break
        for site, rank in seen.items():
            ranks.setdefault(site, {})[name] = rank
        tops[name] = {s for s, r in seen.items() if r <= top}
    names = list(files)
    penalty = top * 3 + 1
    rows = []
    for site, by_list in ranks.items():
        score = sum(by_list.get(n, penalty) for n in names) / len(names)
        rows.append({"domain": site, **{n: by_list.get(n, "") for n in names},
                     "lists": len(by_list), "score": round(score, 1)})
    rows.sort(key=lambda r: (r["score"], r["domain"]))
    rows = rows[:top]
    everywhere = set.intersection(*tops.values()) if tops else set()
    report = {
        "top": top,
        "sizes": {n: len(s) for n, s in tops.items()},
        "in_every_list": len(everywhere),
        "only_in": {n: sorted(s - set.union(set(), *(o for m, o in tops.items() if m != n)),
                              key=lambda d: ranks[d][n])[:25] for n, s in tops.items()},
        "only_in_counts": {n: len(s - set.union(set(), *(o for m, o in tops.items() if m != n)))
                           for n, s in tops.items()},
        "pair_overlap": {f"{a}+{b}": len(tops[a] & tops[b]) for i, a in enumerate(names) for b in names[i + 1:]},
    }
    return rows, report


def write(rows: list[dict], report: dict, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]) if rows else ["domain"])
        writer.writeheader()
        writer.writerows(rows)
    out.with_suffix(".diff.json").write_text(json.dumps(report, indent=1))
