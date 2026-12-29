#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# ///
"""Find text that two skills share word for word.

    uv run scripts/check_copies.py          exit 1 when two skills share a run of
                                            12 or more words
    uv run scripts/check_copies.py --ids    list each spec rule id that several
                                            skills cite, and exit 0

Keep the text in the skill that owns the fact, and link to it from the other.
To keep a copied line on purpose, put this comment on that line in either
file, or on the line before it:

    <!-- copy-ok: <reason of 8 or more characters> -->

The exemption covers only the lines occupied by the comment and the next line.
Mark each additional copied line if the copy spans several lines.

The check finds copies, not reworded repeats. The --ids list shows where to look
for those.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MIN_WORDS = 12
WORD_RE = re.compile(r"[A-Za-z0-9_./:$-]+")
COMMENT_RE = re.compile(r"<!--(.*?)--!?>", re.DOTALL)
COPY_OK_RE = re.compile(r"\s*copy-ok:\s*\S.{6,}\S\s*", re.DOTALL)
ID_RE = re.compile(r"\b(?:PORTO-(?:CORE|FMT)|PTL-[A-Z]{3})-\d{3}\b")


@dataclass
class Page:
    path: Path
    skill: str
    words: list[tuple[str, int]]
    exempt: set[int]


def read_page(path: Path, skills_dir: Path) -> Page:
    words: list[tuple[str, int]] = []
    exempt: set[int] = set()

    def blank(comment: re.Match[str]) -> str:
        """Remove a comment, keep its line breaks, and note an exemption."""
        if COPY_OK_RE.fullmatch(comment.group(1)):
            first = text.count("\n", 0, comment.start()) + 1
            exempt.update(range(first, first + comment.group(0).count("\n") + 2))
        return " " + "\n" * comment.group(0).count("\n")

    text = path.read_text(encoding="utf-8")
    for number, line in enumerate(COMMENT_RE.sub(blank, text).split("\n"), start=1):
        for word in WORD_RE.findall(line):
            word = word.lower().strip(".:")
            if any(c.isalnum() for c in word):
                words.append((word, number))
    return Page(path, path.relative_to(skills_dir).parts[0], words, exempt)


def shared_runs(a: Page, b: Page, minimum: int) -> list[tuple[int, int, int]]:
    """Return (length, start in a, start in b) for each longest shared run."""
    index = defaultdict(list)
    for j in range(len(b.words) - minimum + 1):
        index[tuple(w for w, _ in b.words[j : j + minimum])].append(j)
    seen: set[tuple[int, int]] = set()
    runs = []
    for i in range(len(a.words) - minimum + 1):
        for j in index.get(tuple(w for w, _ in a.words[i : i + minimum]), []):
            if (i, j) in seen:
                continue
            length = 0
            while i + length < len(a.words) and j + length < len(b.words) and a.words[i + length][0] == b.words[j + length][0]:
                seen.add((i + length, j + length))
                length += 1
            runs.append((length, i, j))
    return runs


def unexempt_runs(a: Page, b: Page, i: int, j: int, length: int, minimum: int):
    """Split a shared run at words on explicitly exempt lines."""
    start = 0
    for offset in range(length):
        if a.words[i + offset][1] in a.exempt or b.words[j + offset][1] in b.exempt:
            if offset - start >= minimum:
                yield offset - start, i + start, j + start
            start = offset + 1
    if length - start >= minimum:
        yield length - start, i + start, j + start


def find_copies(skills_dir: Path, minimum: int = MIN_WORDS) -> list[str]:
    pages = [read_page(p, skills_dir) for p in sorted(skills_dir.rglob("*.md"))]
    out = []
    for n, a in enumerate(pages):
        for b in pages[n + 1 :]:
            if a.skill == b.skill:
                continue
            for length, i, j in shared_runs(a, b, minimum):
                for count, left_start, right_start in unexempt_runs(a, b, i, j, length, minimum):
                    text = " ".join(w for w, _ in a.words[left_start : left_start + count])
                    left = f"{a.path.relative_to(skills_dir)}:{a.words[left_start][1]}"
                    right = f"{b.path.relative_to(skills_dir)}:{b.words[right_start][1]}"
                    out.append(f"{left} = {right}: {count} words: {text[:160]}")
    return out


def cited_ids(skills_dir: Path) -> dict[str, set[str]]:
    found: dict[str, set[str]] = defaultdict(set)
    for path in sorted(skills_dir.rglob("*.md")):
        for rule in ID_RE.findall(path.read_text(encoding="utf-8")):
            found[rule].add(path.relative_to(skills_dir).parts[0])
    return {rule: skills for rule, skills in found.items() if len(skills) > 1}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--ids", action="store_true", help="list the rule ids that several skills cite")
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    skills_dir = args.root / "skills"
    if args.ids:
        for rule, skills in sorted(cited_ids(skills_dir).items(), key=lambda kv: (-len(kv[1]), kv[0])):
            print(f"{len(skills)} {rule} {', '.join(sorted(skills))}")
        return 0
    copies = find_copies(skills_dir)
    for line in copies:
        print(line)
    print(f"check_copies: {len(copies)} copies of {MIN_WORDS} or more words")
    return 1 if copies else 0


if __name__ == "__main__":
    sys.exit(main())
