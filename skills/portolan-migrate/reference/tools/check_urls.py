#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# ///
"""Record every address of a published catalog, and test them after a change.

  inventory CATALOG_URL OUT.json   run this before you change anything
  check OUT.json                   run this after you publish

`inventory` follows the child and item links from the root. It records the
address and id of each JSON file, the address of each asset on the same host,
and each partition:glob. It lists links that are broken already. `check` asks for each address again. It exits with 1 when an
address is gone, when a JSON file has another id, when a data file has lost
range requests, or when an address now redirects. It cannot test a glob, so
it prints them for you to query.
"""

from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urljoin, urlsplit

FOLLOW = {"child", "item"}
DATA_LINKS = {"pmtiles", "icon"}
WORKERS = 8
TRIES = 3
PAUSE = 2


def get(url: str, first_byte: bool = False) -> tuple[int, str, bytes]:
    """Return the status, the final address, and the body or its first byte."""
    headers = {"User-Agent": "portolan-check-urls"}
    if first_byte:
        headers["Range"] = "bytes=0-0"
    request = urllib.request.Request(url, headers=headers)
    for attempt in range(1, TRIES + 1):
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return response.status, response.url, response.read(1 if first_byte else None)
        except urllib.error.HTTPError as error:
            return error.code, url, b""
        except OSError:
            if attempt == TRIES:
                raise
            time.sleep(PAUSE * attempt)
    raise AssertionError("unreachable")


def inventory(root: str, out: Path) -> int:
    if out.exists():
        print(f"{out} exists. An inventory from before the change must not be replaced.")
        return 1
    metadata: dict[str, str | None] = {}
    data: set[str] = set()
    globs: set[str] = set()
    broken: list[str] = []
    queue = [root]
    seen = {root}
    while queue:
        url = queue.pop()
        status, _, body = get(url)
        if status in {403, 404, 410} and url != root:
            print(f"{url}: answers {status}, broken already")
            broken.append(url)
            continue
        if status != 200:
            print(f"{url} answers {status}. Wrote nothing. Run this again later.")
            return 1
        node = json.loads(body)
        metadata[url] = node.get("id")
        if node.get("partition:glob"):
            globs.add(node["partition:glob"])
        for asset in node.get("assets", {}).values():
            data.add(urljoin(url, asset["href"]))
        for link in node.get("links", []):
            target = urljoin(url, link["href"])
            if link.get("rel") in DATA_LINKS:
                data.add(target)
            elif link.get("rel") in FOLLOW and target not in seen:
                seen.add(target)
                queue.append(target)
    globs |= {url for url in data if "*" in url or urlsplit(url).scheme not in {"http", "https"}}
    host = urlsplit(root).netloc
    elsewhere = {url for url in data - globs if urlsplit(url).netloc != host}
    data -= elsewhere
    result = {"metadata": metadata, "data": sorted(data - globs), "globs": sorted(globs)}
    result["broken"] = sorted(broken)
    out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    print(f"{len(metadata)} JSON files, {len(result['data'])} data files, {len(globs)} globs.")
    print(f"Left out {len(elsewhere)} files on other hosts, which your change cannot move.")
    return 0


def problem(url: str, wanted_id: str | None, is_data: bool) -> str | None:
    try:
        status, final, body = get(url, first_byte=is_data)
    except OSError as error:
        return f"no answer, {error}"
    if status not in {200, 206}:
        return f"answers {status}"
    if final != url:
        return f"redirects to {final}"
    if is_data:
        return None if status == 206 else "ignores range requests"
    try:
        found = json.loads(body).get("id")
    except ValueError:
        return "is not JSON"
    return None if found == wanted_id else f"had the id {wanted_id} and now has {found}"


def check(path: Path) -> int:
    saved = json.loads(path.read_text())
    jobs = [(url, wanted, False) for url, wanted in saved["metadata"].items()]
    jobs += [(url, None, True) for url in saved["data"]]
    with ThreadPoolExecutor(WORKERS) as pool:
        results = list(pool.map(lambda job: problem(*job), jobs))
    bad = [(job[0], result) for job, result in zip(jobs, results, strict=True) if result]
    for url, result in bad:
        print(f"{url}: {result}")
    print(f"{len(jobs) - len(bad)} of {len(jobs)} addresses work as before.")
    for glob in saved["globs"]:
        print(f"Run a query over this address by hand: {glob}")
    return 1 if bad else 0


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) == 3 and args[0] == "inventory":
        return inventory(args[1], Path(args[2]))
    if len(args) == 2 and args[0] == "check":
        return check(Path(args[1]))
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
