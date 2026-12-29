#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# ///
"""Write the versions in pins.toml into the skills.

    uv run scripts/fill_versions.py           rewrite the files in place
    uv run scripts/fill_versions.py --check   change nothing, exit 1 on a mismatch

A version counts when it follows a tool name, as in `rashid 0.5.2` or
`chiitiler@2.1.1`, or when it has one of the forms in `rules`.

A version that is history stays as written when a comment on the same line, or
on the line before it, names it and gives a reason:

    <!-- keep-version: 0.9.0, v0.2.0 - the last release with the old default -->

A Python or shell file uses `# keep-version: ...`.
"""

from __future__ import annotations

import argparse
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SUFFIXES = {".md", ".py", ".sh", ".mjs", ".js", ".html", ".json"}
EXTRA_FILES = ("README.md", "evals/catalog-grader/freeze/Dockerfile")

# The names that text and commands use for each pin. `Portolan` with a capital
# is the specification, so the portolan-cli pattern is case-sensitive.
NAMES = {
    "portolan-cli": r"(?-i:portolan(?:-cli)?)",
    "rashid": r"rashid",
    "source-coop-cli": r"source-coop(?:-cli)?",
    "gpio": r"(?:gpio|geoparquet-io)",
    "tylertoo": r"tylertoo",
    "tippecanoe": r"tippecanoe",
    "duckdb": r"duckdb",
    "chiitiler": r"chiitiler",
    "node": r"node(?:\.js)?",
}
KEEP_RE = re.compile(r"(?:<!--|#)\s*keep-version:\s*(.+?)\s+-\s+(\S.{7,}?)\s*(?:-->|$)")


def pin_value(entry: dict) -> str:
    return entry.get("version") or entry.get("tag") or entry["sha"]


def rules(pins: dict) -> list[tuple[re.Pattern[str], str]]:
    """Return (pattern, value) pairs. Group 1 of a pattern is the version."""
    out: list[tuple[re.Pattern[str], str]] = []
    for pin, name in NAMES.items():
        if pin not in pins:
            continue
        value = pin_value(pins[pin]).removeprefix("v")
        out.append((re.compile(rf"(?i)(?<![\w/-]){name}`?(?:==|@| v?)(\d+\.\d+\.\d+)(?![\w.]*\d)"), value))
        constant = pin.removesuffix("-cli").replace("-", "_").upper()
        out.append((re.compile(rf"\b{constant}_VERSION=[\"']?(?:\$\{{{constant}_VERSION:-)?(\d+\.\d+\.\d+)"), value))
    if "rashid" in pins:
        low = pin_value(pins["rashid"])
        major, minor, _ = low.split(".")
        high = f"{major}.{int(minor) + 1}.0"
        out.append((re.compile(r"(?:rashid|`)>=(\d+\.\d+\.\d+,<\d+\.\d+\.\d+)"), f"{low},<{high}"))
        for constant, version in (("MIN", low), ("MAX", high)):
            out.append((re.compile(rf"{constant}_VERSION = \((\d+, \d+, \d+)\)"), version.replace(".", ", ")))
    if "portolan-spec" in pins:
        tag = pin_value(pins["portolan-spec"])
        out.append((re.compile(r"portolan/(v\d+\.\d+\.\d+)/schema"), tag))
        # A bare `v0.3.0` is a spec version. A tool version follows the tool's name.
        out.append((re.compile(r"(?<![\w/.@-])(v\d+\.\d+\.\d+)\b"), tag))
    if "portolan-browser" in pins:
        out.append((re.compile(r"portolan-browser/blob/([0-9a-f]{7,40})/"), pin_value(pins["portolan-browser"])))
    return out


def kept_versions(lines: list[str], index: int) -> set[str]:
    """Return the versions that a comment protects on this line."""
    kept: set[str] = set()
    for i in (index - 1, index):
        match = KEEP_RE.search(lines[i]) if i >= 0 else None
        if match:
            kept |= {v.strip() for v in match.group(1).split(",")}
    return kept


def fill_text(text: str, table: list[tuple[re.Pattern[str], str]]) -> tuple[str, list[tuple[int, str, str]]]:
    """Return the filled text and one (line, old, new) for each change."""
    lines = text.splitlines(keepends=True)
    changes: list[tuple[int, str, str]] = []
    for index, original in enumerate(lines):
        if "keep-version:" in original and original.lstrip().startswith(("<!--", "#")) and KEEP_RE.fullmatch(original.strip()):
            continue
        kept = kept_versions(lines, index)
        line = original
        for pattern, value in table:

            def replace(match: re.Match[str], value: str = value) -> str:
                old = match.group(1)
                if old == value or old in kept or any(part in kept for part in old.split(",<")):
                    return match.group(0)
                changes.append((index + 1, old, value))
                start = match.start(1) - match.start(0)
                return match.group(0)[:start] + value + match.group(0)[start + len(old) :]

            line = pattern.sub(replace, line)
        lines[index] = line
    return "".join(lines), changes


def target_files(root: Path) -> list[Path]:
    files = [p for p in sorted((root / "skills").rglob("*")) if p.suffix in SUFFIXES and p.is_file()]
    return files + [root / name for name in EXTRA_FILES if (root / name).exists()]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="report mismatches and write nothing")
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    table = rules(tomllib.loads((args.root / "pins.toml").read_text()))
    total = 0
    for path in target_files(args.root):
        text = path.read_text(encoding="utf-8")
        filled, changes = fill_text(text, table)
        for line, old, new in changes:
            print(f"{path.relative_to(args.root)}:{line}: {old} -> {new}")
        total += len(changes)
        if changes and not args.check:
            path.write_text(filled, encoding="utf-8")
    if args.check and total:
        print(f"fill_versions: {total} versions differ from pins.toml.")
        print("Run `uv run scripts/fill_versions.py`, or keep a historical version with a keep-version comment.")
        return 1
    print(f"fill_versions: {total} versions {'differ' if args.check else 'changed'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
