#!/usr/bin/env python3
"""Fail when the tree holds anything unfit for a public repository.

Checks every file git would commit (tracked plus untracked, minus ignored):
private keys, certificates, tokens, tailnet names, carrier-grade NAT
addresses, AI attribution lines, and any term in .local/denylist.txt
(one case-insensitive term per line; the file itself is git-ignored).
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PATTERNS = {
    "private key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "certificate": re.compile(r"-----BEGIN CERTIFICATE-----"),
    "tailnet name": re.compile(r"\b[a-z0-9-]+\.ts\.net\b"),
    "tailnet address": re.compile(r"\b100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3}\b"),
    "token": re.compile(r"\b(ghp_[A-Za-z0-9]{30,}|xox[baprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}|ATATT[A-Za-z0-9_\-=]{20,})"),
    "AI attribution": re.compile(r"(Co-Authored-By:|Generated with \[|/code/session_)", re.IGNORECASE),
    "home path": re.compile(r"/Users/[a-z][a-z0-9_-]+/|/home/(?!user/)[a-z][a-z0-9_-]+/"),
}
SELF = Path(__file__).resolve()


def files() -> list[Path]:
    out = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=ROOT,
                         capture_output=True, text=True, check=True).stdout
    return [ROOT / line for line in out.splitlines() if line]


def main() -> int:
    deny_file = ROOT / ".local" / "denylist.txt"
    deny = [t.strip().lower() for t in deny_file.read_text().splitlines() if t.strip()] if deny_file.exists() else []
    problems = []
    for path in files():
        if not path.is_file():
            continue
        rel = path.relative_to(ROOT)
        if rel.parts[0] in ("state", "packs", "custom") and rel.name != "README.md":
            problems.append(f"{rel}: deployment state, mirrored, or custom content is tracked")
            continue
        try:
            text = path.read_text()
        except UnicodeDecodeError:
            continue
        for number, line in enumerate(text.splitlines(), 1):
            if path.resolve() != SELF:
                for label, pattern in PATTERNS.items():
                    if pattern.search(line):
                        problems.append(f"{rel}:{number}: {label}")
            low = line.lower()
            for term in deny:
                if term in low:
                    problems.append(f"{rel}:{number}: denied term")
    for line in problems:
        print("PROBLEM", line)
    print(f"release check: {len(files())} files, {len(problems)} problems, {len(deny)} deny terms")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
