#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# ///
"""Record the files of an upstream release, and check later whether they changed.

  record MANIFEST [--downloads DIR]   write the size, ETag and date of every file
  check MANIFEST                      compare the source with the manifest

`check` changes nothing. It prints a Markdown report and exits with one of:

  0  every file matches the manifest
  3  the source changed
  4  the source could not be checked, or its answer cannot be trusted

The manifest is a JSON file that you start by hand:

  {
    "release": "2026-07",
    "doi": "10.5281/zenodo.123",
    "listing": {"url": "https://example.org/downloads/", "pattern": "roads_.*[.]zip"},
    "files": [{"url": "https://example.org/roads_a.zip", "collections": ["roads"]}]
  }

`listing` is optional. It is a page or an API response that links to the files.
`pattern` is a regular expression for the links that belong to this dataset.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

SAME, CHANGED, FAILED = 0, 3, 4
MIB = 1024 * 1024
PART_SIZES = [n * MIB for n in (5, 8, 10, 15, 16, 25, 32, 50, 64, 100, 128)]
TRIES = 3
PAUSE = 2  # seconds before the first retry
AGENT = "Mozilla/5.0 (compatible; check_upstream)"  # some hosts refuse urllib's own name


class CheckError(Exception):
    """The source gave no answer that says whether a file changed."""


def fetch(url: str, method: str = "GET", headers: dict[str, str] | None = None):
    """Return (status, headers, body). Retry a server error. Raise CheckError on failure."""
    reason = ""
    for attempt in range(TRIES):
        if attempt:
            time.sleep(PAUSE * 2 ** (attempt - 1))
        request = urllib.request.Request(
            url, method=method, headers={"User-Agent": AGENT, **(headers or {})}
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                body = b"" if method == "HEAD" else response.read()
                return response.status, response.headers, body
        except urllib.error.HTTPError as error:
            if error.code < 500 and error.code != 429:
                return error.code, error.headers, b""
            reason = f"HTTP {error.code}"
        except OSError as error:
            reason = str(getattr(error, "reason", error))
    raise CheckError(reason)


def probe(url: str) -> dict | None:
    """Return the size, ETag and date of a file, or None when it is gone."""
    status, headers, _ = fetch(url, "HEAD")
    size = headers.get("Content-Length")
    if status not in (200, 404, 410):  # some hosts refuse HEAD
        status, headers, _ = fetch(url, headers={"Range": "bytes=0-0"})
        size = headers.get("Content-Range", "").rpartition("/")[2] or headers.get("Content-Length")
    if status in (404, 410):
        return None
    if status not in (200, 206):
        raise CheckError(f"HTTP {status}")
    found = {
        "size": int(size) if size and size.isdigit() else None,
        "etag": (headers.get("ETag") or "").removeprefix("W/").strip('"') or None,
        "last_modified": headers.get("Last-Modified"),
    }
    if not any(found.values()):
        raise CheckError("the server gives no size, ETag, or date")
    return found


def is_md5(etag: str | None) -> bool:
    return bool(re.fullmatch(r"[0-9a-f]{32}", etag or ""))


def difference(old: dict, new: dict | None) -> str | None:
    """Say how a file differs from its entry in the manifest."""
    if new is None:
        return "the file is no longer there"
    if None not in (old.get("size"), new["size"]) and old["size"] != new["size"]:
        return f"the size went from {old['size']} to {new['size']} bytes"
    if old.get("etag") and new["etag"]:
        if old["etag"] == new["etag"]:
            return None
        if is_md5(old["etag"]) and is_md5(new["etag"]):
            return "the checksum changed and the size did not"
        return "the ETag changed and the size did not, so the bytes may be the same. Compare the sha256"
    if old.get("last_modified") != new["last_modified"]:
        return "the date changed and the size did not, so the bytes may be the same. Compare the sha256"
    return None


def etag_matches(path: Path, etag: str | None) -> bool | None:
    """Compare a download with an S3 ETag. None means that the ETag cannot tell."""
    if is_md5(etag):
        with path.open("rb") as file:
            return hashlib.file_digest(file, "md5").hexdigest() == etag
    multipart = re.fullmatch(r"[0-9a-f]{32}-(\d+)", etag or "")
    if multipart:
        size, parts = path.stat().st_size, int(multipart[1])
        for part_size in PART_SIZES:
            if max(1, -(-size // part_size)) != parts:
                continue
            digests = b""
            with path.open("rb") as file:
                while part := file.read(part_size):
                    digests += hashlib.md5(part).digest()
            if f"{hashlib.md5(digests).hexdigest()}-{parts}" == etag:
                return True
    return None


def load(path: Path) -> dict:
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise CheckError(f"cannot read {path}: {error}") from error
    if not isinstance(manifest, dict) or not manifest.get("files"):
        raise CheckError(f"{path} lists no files")
    return manifest


def record(path: Path, downloads: Path | None) -> int:
    manifest = load(path)
    problems = []
    for entry in manifest["files"]:
        url = entry["url"]
        try:
            found = probe(url)
        except CheckError as error:
            problems.append(f"{url}: {error}")
            continue
        if found is None:
            problems.append(f"{url}: the file is not there")
            continue
        entry.update(found)
        if downloads:
            local = downloads / unquote(urlsplit(url).path).rpartition("/")[2]
            if not local.is_file():
                problems.append(f"{url}: {local} is missing")
                continue
            if found["size"] not in (None, local.stat().st_size) or (
                etag_matches(local, found["etag"]) is False
            ):
                problems.append(f"{url}: {local} does not match the source. Download it again")
                continue
            with local.open("rb") as file:
                entry["sha256"] = hashlib.file_digest(file, "sha256").hexdigest()
    if problems:
        print("The manifest was not written.\n")
        print("\n".join(f"- {p}" for p in problems))
        return FAILED
    manifest["files"].sort(key=lambda entry: entry["url"])
    path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Recorded {len(manifest['files'])} files in {path}.")
    return SAME


def listed(listing: dict) -> set[str]:
    """Return the links on the listing page that match the pattern."""
    status, _, body = fetch(listing["url"])
    if status != 200:
        raise CheckError(f"HTTP {status}")
    text = html.unescape(body.decode("utf-8", "replace"))
    links = re.findall(r"""["'>]([^"'<>\s]+)["'<]""", text)
    return {
        urljoin(listing["url"], link) for link in links if re.search(listing["pattern"], link)
    }


def check(path: Path) -> int:
    manifest = load(path)
    files = manifest["files"]
    changed, failed, gone = [], [], 0

    for entry in files:
        try:
            found = probe(entry["url"])
        except CheckError as error:
            failed.append(f"{entry['url']}: {error}")
            continue
        gone += found is None
        if text := difference(entry, found):
            used_by = ", ".join(entry.get("collections", []))
            changed.append(f"{entry['url']}: {text}." + (f" Used by: {used_by}." if used_by else ""))

    if listing := manifest.get("listing"):
        try:
            links = listed(listing)
        except CheckError as error:
            failed.append(f"{listing['url']}: {error}")
        else:
            if len(links) * 2 < len(files):
                failed.append(
                    f"{listing['url']}: the page lists {len(links)} file(s) and the manifest has "
                    f"{len(files)}. The page or the pattern is probably broken"
                )
            else:
                new = sorted(links - {entry["url"] for entry in files})
                changed += [f"{url}: this file is new." for url in new]

    if gone * 2 > len(files):
        print(f"## The source could not be checked\n\n{gone} of {len(files)} files are missing. ")
        print("The source has probably moved or is down. Check it by hand before you change anything.")
        return FAILED
    if changed:
        print("## The source changed\n")
        print("\n".join(f"- {line}" for line in changed))
    if failed:
        print("\n## Some checks failed\n" if changed else "## The source could not be checked\n")
        print("\n".join(f"- {line}" for line in failed))
    if changed:
        return CHANGED
    if failed:
        return FAILED
    print(f"All {len(files)} files match release {manifest.get('release', 'in the manifest')}.")
    return SAME


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True)
    recorder = commands.add_parser("record", help="write the state of the source to the manifest")
    recorder.add_argument("manifest", type=Path)
    recorder.add_argument(
        "--downloads", type=Path, help="also check these downloaded files and record their sha256"
    )
    checker = commands.add_parser("check", help="compare the source with the manifest")
    checker.add_argument("manifest", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "record":
            return record(args.manifest, args.downloads)
        return check(args.manifest)
    except (CheckError, KeyError) as error:
        print(f"## The source could not be checked\n\n- {error}")
        return FAILED


if __name__ == "__main__":
    sys.exit(main())
