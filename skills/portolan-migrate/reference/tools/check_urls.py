#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# ///
"""Record the addresses of a published catalog, and test them after a change.

  inventory CATALOG_URL OUT.json   run this before you change anything
  check OUT.json                   run this after you publish

`inventory` follows the child and item links from the root. It records each
JSON file with its id, each asset and linked file, and each partition:glob. It
tests each address once, so that `check` can tell new damage from a problem
that was there before. It leaves out other hosts and names them. Give
`--host NAME` for each one that also holds files of this catalog, such as
data.source.coop for a catalog that you read from its bucket.

`check` asks for each address again. It exits with 1 when an address is gone,
when a JSON file has another id, when a data file has lost range requests, or
when an address now redirects. It cannot test a glob, so it prints them for
you to query.
"""

from __future__ import annotations

import argparse
import http.client
import json
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote, urljoin, urlsplit

FOLLOW = {"child", "item"}
SKIP = {"self", "root", "parent", "collection"}  # `inventory` reaches these in another way
DATA_LINKS = {"pmtiles", "icon"}
GONE = ("answers 403", "answers 404", "answers 410")
WORKERS = 8
TRIES = 3
PAUSE = 2


def join(base: str, href: str) -> str:
    """Resolve a link, and encode spaces and accents as a browser does."""
    try:
        return quote(urljoin(base, href), safe="%/:=&?~#+!$,;'@()*[]")
    except ValueError:
        return href


def scheme_of(url: str) -> str:
    try:
        return urlsplit(url).scheme
    except ValueError:
        return "http"


def host_of(url: str) -> str:
    try:
        return urlsplit(url).netloc
    except ValueError:
        return ""


def get(url: str, first_byte: bool = False) -> tuple[int, str, bytes]:
    """Return the status, the final address, and the body or its first byte."""
    headers = {"User-Agent": "portolan-check-urls"}
    if first_byte:
        headers["Range"] = "bytes=0-0"
    request = urllib.request.Request(url, headers=headers)
    for attempt in range(1, TRIES + 1):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.status, response.url, response.read(1 if first_byte else None)
        except urllib.error.HTTPError as error:
            return error.code, url, b""
        except (OSError, http.client.IncompleteRead):
            if attempt == TRIES:
                raise
            time.sleep(PAUSE * attempt)
    raise AssertionError("unreachable")


def problem(url: str, kind: str, wanted_id: str | None = None) -> str | None:
    """Say what is wrong with an address. The kind is metadata, data or pages."""
    try:
        status, final, body = get(url, first_byte=kind != "metadata")
    except (OSError, ValueError, http.client.HTTPException) as error:
        return f"no answer, {error}"
    if status not in {200, 206}:
        return f"answers {status}"
    if final != url:
        return f"redirects to {final}"
    if kind == "data" and status != 206:
        return "ignores range requests"
    if kind == "metadata":
        try:
            found = json.loads(body).get("id")
        except (ValueError, AttributeError):
            return "is not JSON"
        if found != wanted_id:
            return f"had the id {wanted_id} and now has {found}"
    return None


def problems(jobs: list[tuple]) -> dict[str, str]:
    with ThreadPoolExecutor(WORKERS) as pool:
        results = list(pool.map(lambda job: problem(*job), jobs))
    return {job[0]: result for job, result in zip(jobs, results, strict=True) if result}


def inventory(root: str, out: Path, hosts: set[str]) -> int:
    if out.exists():
        print(f"{out} exists. An inventory from before the change must not be replaced.")
        return 1
    root = join(root, "")
    hosts = hosts | {host_of(root)}
    metadata: dict[str, str | None] = {}
    before: dict[str, str] = {}
    data, pages, globs = set(), set(), set()
    elsewhere: Counter[str] = Counter()
    queue = [root]
    seen = {root}
    while queue:
        url = queue.pop()
        try:
            status, _, body = get(url)
        except (OSError, ValueError, http.client.HTTPException) as error:
            print(f"{url}: no answer, {error}. Wrote nothing. Run this again later.")
            return 1
        if status != 200 and (url == root or f"answers {status}" not in GONE):
            print(f"{url}: answers {status}. Wrote nothing. Run this again later.")
            return 1
        try:
            node = json.loads(body) if status == 200 else None
        except ValueError:
            node = None
        if not isinstance(node, dict):
            metadata[url] = None
            before[url] = "is not JSON" if status == 200 else f"answers {status}"
            continue
        metadata[url] = node.get("id")
        if node.get("partition:glob"):
            globs.add(node["partition:glob"])
        found = [(asset.get("href"), data) for asset in node.get("assets", {}).values()]
        for link in node.get("links", []):
            rel = link.get("rel")
            if rel not in SKIP:
                kind = queue if rel in FOLLOW else data if rel in DATA_LINKS else pages
                found.append((link.get("href"), kind))
        for href, target in found:
            if not href:
                continue
            address = join(url, href)
            if "*" in address or scheme_of(address) not in {"http", "https"}:
                globs.add(address)
            elif host_of(address) and host_of(address) not in hosts:
                elsewhere[host_of(address)] += address not in seen
                seen.add(address)
            elif target is not queue:
                target.add(address)
            elif address not in seen:
                seen.add(address)
                queue.append(address)
    pages -= data | metadata.keys()
    data -= metadata.keys()
    before |= problems([(url, "data") for url in data] + [(url, "pages") for url in pages])
    for url, result in sorted(before.items()):
        print(f"{url}: {result}. This was so before your change")
    result = {
        "metadata": metadata,
        "data": sorted(data),
        "pages": sorted(pages),
        "globs": sorted(globs),
        "before": before,
    }
    out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(
        f"{len(metadata)} JSON files, {len(data)} data files, {len(pages)} other files, "
        f"{len(globs)} globs, {len(before)} problems."
    )
    if elsewhere:
        names = ", ".join(f"{name} ({count})" for name, count in elsewhere.most_common())
        print(f"Left out, because they are on other hosts: {names}.")
        print("If one of them holds files of this catalog, delete the output and add --host NAME.")
    return 0


def check(path: Path) -> int:
    saved = json.loads(path.read_text(encoding="utf-8"))
    jobs = [(url, "metadata", wanted) for url, wanted in saved["metadata"].items()]
    jobs += [(url, kind) for kind in ("data", "pages") for url in saved[kind]]
    before = saved["before"]
    now = problems(jobs)
    known = {url for url, result in now.items() if before.get(url) in (result, *GONE)}
    # Metadata that was unreadable before has no id to compare with.
    known |= {url for url in now if url in saved["metadata"] and url in before}
    for url, result in now.items():
        if url not in known:
            print(f"{url}: {result}")
    print(f"{len(jobs) - len(now)} of {len(jobs)} addresses work.")
    if known:
        print(f"{len(known)} address{'es' * (len(known) > 1)} had the same problem before.")
    for glob in saved["globs"]:
        print(f"Run a query over this address by hand: {glob}")
    return 1 if now.keys() - known else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True)
    before = commands.add_parser("inventory", help="record every address before a change")
    before.add_argument("catalog", help="the address of the root catalog.json")
    before.add_argument("out", type=Path)
    before.add_argument(
        "--host", action="append", default=[], help="another host that holds files of this catalog"
    )
    after = commands.add_parser("check", help="test every address after a change")
    after.add_argument("inventory", type=Path)
    args = parser.parse_args(argv)
    if args.command == "inventory":
        return inventory(args.catalog, args.out, set(args.host))
    return check(args.inventory)


if __name__ == "__main__":
    sys.exit(main())
