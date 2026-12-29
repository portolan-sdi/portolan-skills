#!/usr/bin/env python3
"""List email addresses in the text files of a catalog.

usage: scan_emails.py PATH... [--allow ADDRESS_OR_@DOMAIN]...

Reads .json, .geojson, .md, .txt, .yaml, .yml, .xml, .html, and .csv files.
Prints one line for each address: path, line number, and address. Allow the
addresses that the catalog publishes on purpose, such as a team's contact.

exit: 0 no address left, 1 addresses found, 2 no file to read
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

SUFFIXES = {".json", ".geojson", ".md", ".txt", ".yaml", ".yml", ".xml", ".html", ".csv"}
SKIP_DIRS = {".git", ".venv", "node_modules"}
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")


def files(paths: list[Path]):
    for path in paths:
        if path.is_file():
            yield path
            continue
        for child in sorted(path.rglob("*")):
            if child.suffix.lower() in SUFFIXES and child.is_file():
                if not SKIP_DIRS & set(child.parts):
                    yield child


def is_allowed(address: str, allowed: set[str]) -> bool:
    address = address.lower()
    # git@github.com is a clone URL, not a person.
    return address.startswith("git@") or address in allowed or "@" + address.split("@")[1] in allowed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("paths", nargs="+", type=Path)
    parser.add_argument("--allow", action="append", default=[])
    args = parser.parse_args(argv)
    allowed = {a.lower() for a in args.allow}

    read = found = 0
    for path in files(args.paths):
        read += 1
        with path.open(encoding="utf-8", errors="replace") as lines:
            for number, line in enumerate(lines, 1):
                for address in EMAIL_RE.findall(line):
                    if not is_allowed(address, allowed):
                        print(f"{path}:{number}: {address}")
                        found += 1
    if not read:
        print("no text file found", file=sys.stderr)
        return 2
    print(f"{found} addresses in {read} files", file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
