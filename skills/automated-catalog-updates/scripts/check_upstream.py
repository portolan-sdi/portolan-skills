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

A page such as "back tomorrow" that answers every address with status 200 looks
like a change of every file. Open one file when all of them changed at once.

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
import http.client
import json
import posixpath
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import NamedTuple
from urllib.parse import quote, unquote, urljoin, urlsplit

SAME, CHANGED, FAILED = 0, 3, 4
MIB = 1024 * 1024
PART_SIZES = [n * MIB for n in (5, 8, 10, 15, 16, 25, 32, 50, 64, 100, 128)]
TRIES = 3
PAUSE = 2  # seconds before the first retry
TIMEOUT = 30
AGENT = "Mozilla/5.0 (compatible; check_upstream)"  # some hosts refuse urllib's own name


class CheckError(Exception):
    """The source gave no answer that says whether a file changed."""


class Answer(NamedTuple):
    status: int
    headers: dict
    body: bytes
    url: str


def fetch(url: str, method: str = "GET", first_byte: bool = False) -> Answer:
    """Return the answer. Retry a passing error. Raise CheckError on failure."""
    headers = {"User-Agent": AGENT}
    if first_byte:
        headers["Range"] = "bytes=0-0"
    reason = ""
    for attempt in range(TRIES):
        if attempt:
            time.sleep(PAUSE * 2 ** (attempt - 1))
        try:
            # Encode spaces and accents, and leave what is encoded already.
            address = quote(url, safe="%/:=&?~#+!$,;'@()*[]")
            request = urllib.request.Request(address, method=method, headers=headers)
            with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
                # A server can ignore the range and send the whole file, so do not read it.
                body = b"" if method == "HEAD" or first_byte else response.read()
                return Answer(response.status, response.headers, body, response.url)
        except urllib.error.HTTPError as error:
            if error.code not in (429, 500, 502, 503, 504):
                return Answer(error.code, error.headers, b"", url)
            reason = f"HTTP {error.code}"
        except ValueError as error:  # also http.client.InvalidURL
            raise CheckError(f"the address is not valid: {error}") from error
        except (OSError, http.client.HTTPException) as error:
            reason = str(getattr(error, "reason", error)) or type(error).__name__
    raise CheckError(reason)


def probe(url: str) -> dict | None:
    """Return the size, ETag and date of a file, or None when it is gone."""
    status, headers, _, _ = fetch(url, "HEAD")
    size = headers.get("Content-Length")
    if status not in (200, 404, 410):  # some hosts refuse HEAD
        status, headers, _, _ = fetch(url, first_byte=True)
        size = headers.get("Content-Length")
        if status == 206:
            match = re.fullmatch(r"bytes 0-0/([1-9]\d*|\*)", headers.get("Content-Range", ""))
            if not match:
                raise CheckError("the range response has no valid Content-Range")
            size = match.group(1)
    if status in (404, 410):
        return None
    if status not in (200, 206):
        raise CheckError(f"HTTP {status}")
    found = {
        "size": int(size) if size and size.isdigit() else None,
        "etag": (headers.get("ETag") or "").removeprefix("W/").strip('"') or None,
        "last_modified": headers.get("Last-Modified"),
    }
    if not any(value is not None for value in found.values()):
        raise CheckError("the server gives no size, ETag, or date")
    return found


def is_md5(etag: str | None) -> bool:
    return bool(re.fullmatch(r"[0-9a-f]{32}", etag or ""))


def difference(old: dict, new: dict | None) -> str | None:
    """Say how a file differs from its entry in the manifest. None means that it does not.

    Raise CheckError when the answer is too thin to tell.
    """
    if new is None:
        return "the file is no longer there"
    if None not in (old.get("size"), new["size"]) and old["size"] != new["size"]:
        return f"the size went from {old['size']} to {new['size']} bytes"
    if old.get("etag"):
        if not new["etag"]:
            raise CheckError("the server no longer sends the ETag that the manifest holds")
        if old["etag"] == new["etag"]:
            return None
        if is_md5(old["etag"]) and is_md5(new["etag"]):
            return "the checksum changed and the size did not"
        return "the ETag changed and the size did not, so the bytes may be the same. Compare the sha256"
    if old.get("last_modified"):
        if not new["last_modified"]:
            raise CheckError("the server no longer sends the date that the manifest holds")
        if old["last_modified"] == new["last_modified"]:
            return None
        return "the date changed and the size did not, so the bytes may be the same. Compare the sha256"
    if old.get("size") is None:
        raise CheckError("the manifest holds nothing to compare. Run `record` first")
    if new["size"] is None:
        raise CheckError("the server no longer sends the size that the manifest holds")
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
    files = manifest.get("files") if isinstance(manifest, dict) else None
    if not isinstance(files, list) or not files:
        raise CheckError(f"{path} lists no files")
    for entry in files:
        if not isinstance(entry, dict) or not isinstance(entry.get("url"), str):
            raise CheckError(f"{path}: each entry in `files` must be an object with a `url`")
        if not isinstance(entry.get("collections", []), list):
            raise CheckError(f"{path}: `collections` of {entry['url']} must be a list")
    if listing := manifest.get("listing"):
        if not isinstance(listing, dict) or not {"url", "pattern"} <= listing.keys():
            raise CheckError(f"{path}: `listing` must be an object with a `url` and a `pattern`")
        try:
            re.compile(listing["pattern"])
        except (re.error, TypeError) as error:
            raise CheckError(f"{path}: the `pattern` of `listing` is not valid: {error}") from error
    return manifest


def is_other_file(old: dict, new: dict) -> bool:
    """Say whether the bytes can differ from those that the manifest describes."""
    names = ["size", "etag"] if old.get("etag") else ["size", "last_modified"]
    return any(old.get(name) is not None and old[name] != new[name] for name in names)


def record(path: Path, downloads: Path | None) -> int:
    manifest = load(path)
    problems, unverified = [], []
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
        if is_other_file(entry, found):
            entry.pop("sha256", None)
        entry.update(found)
        if downloads:
            local = downloads / unquote(urlsplit(url).path).rpartition("/")[2]
            if not local.is_file():
                problems.append(f"{url}: {local} is missing")
                continue
            verified = etag_matches(local, found["etag"])
            if found["size"] not in (None, local.stat().st_size) or verified is False:
                problems.append(f"{url}: {local} does not match the source. Download it again")
                continue
            if verified is None:
                unverified.append(url)
            with local.open("rb") as file:
                entry["sha256"] = hashlib.file_digest(file, "sha256").hexdigest()
    if problems:
        print("The manifest was not written.\n")
        print("\n".join(f"- {p}" for p in problems))
        return FAILED
    manifest["files"].sort(key=lambda entry: entry["url"])
    path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Recorded {len(manifest['files'])} files in {path}.")
    if unverified:
        print(
            "\nThe content of these downloads could not be verified, because the source gives no "
            "checksum that the script can compute. Compare the sha256 with the one that the "
            "publisher gives, or download the file twice.\n"
        )
        print("\n".join(f"- {url}" for url in unverified))
    return SAME


def listing_match(url: str, page: str, pattern: str) -> bool:
    """Match an absolute URL or the relative forms a page can use for it."""
    try:
        target, origin = urlsplit(url), urlsplit(page)
    except ValueError:
        return False
    candidates = [url]
    if (target.scheme, target.netloc) == (origin.scheme, origin.netloc):
        query = "?" + target.query if target.query else ""
        path = target.path or "/"
        candidates.append(path + query)
        directory = origin.path if origin.path.endswith("/") else posixpath.dirname(origin.path)
        candidates.append(posixpath.relpath(path, directory or "/") + query)
    return any(re.search(pattern, candidate) for candidate in candidates)


def listed(listing: dict) -> tuple[set[str], set[str], str]:
    """Return the links on the listing page that match the pattern."""
    status, _, body, address = fetch(listing["url"])
    if status != 200:
        raise CheckError(f"HTTP {status}")
    text = html.unescape(body.decode("utf-8", "replace")).replace("\\/", "/")
    links = re.findall(r"""["'>]([^"'<>\s]+)["'<]""", text)
    matched, present = set(), set()
    for link in links:
        try:
            resolved = urljoin(address, link)
        except ValueError:
            continue
        present.add(unquote(resolved))
        if re.search(listing["pattern"], link):
            matched.add(resolved)
    return matched, present, address


def section(title: str, lines: list[str]) -> None:
    if lines:
        print(f"## {title}\n")
        print("\n".join(f"- {line}" for line in lines) + "\n")


def check(path: Path) -> int:
    manifest = load(path)
    files = manifest["files"]
    changed, failed, new, gone, size_only = [], [], [], 0, 0
    available = set()

    for entry in files:
        try:
            found = probe(entry["url"])
            text = difference(entry, found)
        except CheckError as error:
            failed.append(f"{entry['url']}: {error}")
            continue
        gone += found is None
        if found is not None:
            available.add(unquote(entry["url"]))
        size_only += not entry.get("etag") and not entry.get("last_modified")
        if text:
            used_by = ", ".join(map(str, entry.get("collections", [])))
            changed.append(f"{entry['url']}: {text}." + (f" Used by: {used_by}." if used_by else ""))

    if listing := manifest.get("listing"):
        try:
            links, present, page = listed(listing)
        except CheckError as error:
            failed.append(f"{listing['url']}: {error}")
        else:
            known = {unquote(entry["url"]) for entry in files}
            new = sorted(url for url in links if unquote(url) not in known)
            listed_urls = {unquote(url) for url in links}
            expected = {unquote(entry["url"]) for entry in files
                        if any(listing_match(url, page, listing["pattern"]) for url in (entry["url"], unquote(entry["url"])))}
            # Links present but excluded by the raw pattern belong to another dataset.
            expected -= present - listed_urls
            if not links or len(links) * 2 < len(expected):
                failed.append(
                    f"{listing['url']}: the page lists {len(links)} file(s) and the manifest has "
                    f"{len(expected)} matching files. The page or the pattern is probably broken"
                )
            elif missing := (available & expected) - listed_urls:
                failed.append(f"{listing['url']}: the listing omits {len(missing)} known file(s) that are still available: {', '.join(sorted(missing))}")

    if gone * 2 > len(files) and not new:
        print(f"## The source could not be checked\n\n{gone} of {len(files)} files are missing. ")
        print("The source has probably moved or is down. Check it by hand before you change anything.")
        return FAILED
    changed = [f"{url}: this file is new." for url in new] + changed
    section("The source changed", changed)
    section("Some checks failed" if changed else "The source could not be checked", failed)
    if changed:
        return CHANGED
    if failed:
        return FAILED
    print(f"All {len(files)} files match release {manifest.get('release', 'in the manifest')}.")
    if size_only:
        print(f"For {size_only} of them, only the size could be compared.")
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
    except CheckError as error:
        print(f"## The source could not be checked\n\n- {error}")
        return FAILED


if __name__ == "__main__":
    sys.exit(main())
