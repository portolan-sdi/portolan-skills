#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["pyyaml>=6"]
# ///
"""Stop a publish when a collection has no settled redistribution decision.

usage: check_rights.py CATALOG_DIR [--public-base URL]... [--no-storage SCHEME]...

Reads the `rights` block in .portolan/metadata.yaml beside each
collection.json. Reports a problem when the block is missing or incomplete, when
its status is unresolved, or when its decision does not allow the files that
the collection hosts. The fields are described in reference/rights.md.

A file counts as hosted when its href is relative or starts with a public
URL of the catalog. The script reads that URL from the root `self` link.
Pass --public-base when the catalog has no `self` link, and once more for
each other address of your storage. A collection that may only link to data
needs a base for every scheme used by its data links. HTTP and HTTPS count as
one scheme. If you have no storage of that scheme, declare it with
--no-storage SCHEME (for example, --no-storage s3).

A data file counts whatever its role says, and so do tiles behind a
`rel: pmtiles` link and files named by `partition:glob`. Styles, thumbnails, documents, and the
`collection-mirror` index of items do not count.

exit: 0 every collection is settled, 1 problems found, 2 no collection found
"""

from __future__ import annotations

import argparse
import datetime
import json
import posixpath
import re
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit

import yaml

STATUSES = ("explicit", "inferred", "unresolved", "publisher-confirmed")
DECISIONS = ("allowed", "conditional", "not-allowed", "linked-only")
SCOPES = ("portal", "dataset", "service")
LINK_ONLY = ("not-allowed", "linked-only")
# Files that the catalog's own authors make. Hosting them republishes no data.
OWN_ROLES = {"thumbnail", "style", "metadata"}
DATA_SUFFIXES = (
    ".parquet", ".geoparquet", ".pmtiles", ".mbtiles", ".tif", ".tiff", ".vrt", ".nc", ".zarr",
    ".gpkg", ".geojson", ".geojsonl", ".fgb", ".shp", ".dbf", ".gdb", ".kml", ".kmz", ".gml",
    ".csv", ".tsv", ".xlsx", ".xls", ".las", ".laz", ".zip", ".gz", ".7z", ".tar",
)
DATA_TYPES = re.compile(r"parquet|pmtiles|tiff|geopackage|geo\+json|flatgeobuf|zip|csv|netcdf|zarr")
PLACEHOLDER = re.compile(r"(todo|tbd|fixme|xxx)(\W.*)?|unknown|none|n/a|\W+", re.IGNORECASE | re.DOTALL)


def filled(value: object) -> bool:
    if not isinstance(value, str):
        return False
    text = value.strip()
    return bool(text) and not PLACEHOLDER.fullmatch(text)


def is_date(value: object) -> bool:
    try:
        datetime.datetime.fromisoformat(str(value).strip())
    except ValueError:
        return False
    return True


def is_data(entry: dict) -> bool:
    path = urlsplit(entry.get("href") or "").path.rstrip("/").lower()
    return path.endswith(DATA_SUFFIXES) or bool(DATA_TYPES.search((entry.get("type") or "").lower()))


def data_hrefs(doc: dict) -> list[str]:
    """Addresses of the data files that one collection or item names."""
    found = []
    mirrors = set()
    for asset in (doc.get("assets") or {}).values():
        roles = set(asset.get("roles") or [])
        # A collection index is exempt only for that asset. Another asset
        # that names the same address as data still counts.
        entries = [asset, *(a for a in (asset.get("alternate") or {}).values() if isinstance(a, dict))]
        if doc.get("type") == "Collection" and "collection-mirror" in roles and "data" not in roles:
            mirrors.update(entry.get("href") for entry in entries)
            continue
        for entry in entries:
            if is_data(asset) or is_data(entry) or not roles & OWN_ROLES:
                found.append(entry.get("href") or "")
    for link in doc.get("links") or []:
        if link.get("rel") == "items" and link.get("href") in mirrors:
            continue
        if link.get("rel") == "pmtiles" or is_data(link):
            found.append(link.get("href") or "")
    if doc.get("partition:glob"):
        found.append(doc["partition:glob"])
    return [h for h in dict.fromkeys(found) if h]


def is_absolute(href: str) -> bool:
    return bool(urlsplit(href).scheme or urlsplit(href).netloc)


def address_parts(href: str) -> tuple[str, str, str]:
    url = urlsplit(href)
    scheme = "https" if url.scheme in ("http", "https") or (not url.scheme and url.netloc) else url.scheme
    return scheme, url.netloc.lower(), posixpath.normpath(unquote(url.path or "/"))


def same_storage(href: str, bases: tuple[str, ...]) -> bool:
    scheme, host, path = address_parts(href)
    if not is_absolute(href) or scheme == "file":
        return True
    for base in bases:
        base_scheme, base_host, prefix = address_parts(base)
        if (scheme, host) == (base_scheme, base_host) and (path == prefix or path.startswith(prefix.rstrip("/") + "/")):
            return True
    return False


def collection_files(collection_file: Path) -> list[str]:
    """Addresses of the data files that this collection and its items name."""
    folder = collection_file.parent
    nested = {p.parent for p in folder.rglob("collection.json")} - {folder}
    found = []
    for path in sorted(folder.rglob("*.json")):
        if any(n in path.parents for n in nested) or ".portolan" in path.parts:
            continue
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ValueError(f"cannot read {path}: {exc}") from exc
        if not isinstance(doc, dict) or doc.get("type") not in ("Collection", "Feature"):
            continue
        found += data_hrefs(doc)
    return found


def check(rights: object, files: list[str], bases: tuple[str, ...] = (), no_storage: tuple[str, ...] = ()) -> list[str]:
    if not rights:
        return ["no `rights` block in .portolan/metadata.yaml"]
    if not isinstance(rights, dict):
        return ["`rights` must be a mapping"]
    problems = []
    status = rights.get("status")
    if status == "unresolved":
        problems.append("status is unresolved")
    elif status not in STATUSES:
        problems.append(f"status must be one of {', '.join(STATUSES)}, not {status!r}")

    recorded = rights.get("statements")
    if not isinstance(recorded, list) or not all(isinstance(s, dict) for s in recorded):
        problems.append("statements must be a list of mappings")
        recorded = []
    statements = recorded
    if not statements:
        problems.append("no statement is recorded")
    for i, s in enumerate(statements, 1):
        missing = [k for k in ("url", "text", "said_by", "seen") if not filled(s.get(k)) and not (k == "seen" and isinstance(s.get(k), datetime.date))]
        if missing:
            problems.append(f"statement {i} has no {', '.join(missing)}")
        if "seen" not in missing and not is_date(s["seen"]):
            problems.append(f"statement {i}: seen is not a date: {s['seen']!r}")
        if s.get("covers") not in SCOPES:
            problems.append(f"statement {i}: covers must be one of {', '.join(SCOPES)}")
    if status == "explicit" and not any(s.get("covers") == "dataset" for s in statements):
        problems.append("status is explicit, but no statement covers the dataset")

    decision = rights.get("redistribution") or {}
    if not isinstance(decision, dict) or not decision.get("decision"):
        return [*problems, "the redistribution decision is missing"]
    value = decision["decision"]
    if value not in DECISIONS:
        problems.append(f"decision must be one of {', '.join(DECISIONS)}, not {value!r}")
    hosted = [f for f in files if same_storage(f, bases)]
    known_schemes = {address_parts(base)[0] for base in bases}
    unknown_schemes = {address_parts(f)[0] for f in files if is_absolute(f) and not same_storage(f, bases)} - known_schemes - set(no_storage)
    if value in LINK_ONLY and unknown_schemes:
        problems.append(
            f"decision is {value}, but the catalog has no public base for {', '.join(sorted(unknown_schemes))} addresses. "
            "Pass --public-base for each address scheme, or use --no-storage for a scheme where you have no storage"
        )
    if value in LINK_ONLY and hosted:
        shown = ", ".join(hosted[:3]) + (f" and {len(hosted) - 3} more" if len(hosted) > 3 else "")
        problems.append(f"decision is {value}, but the collection hosts {shown}")
    if value == "conditional" and not filled(decision.get("conditions")):
        problems.append("decision is conditional, but no conditions are recorded")
    missing = [k for k in ("basis", "decided_by", "decided_on") if not filled(decision.get(k)) and not (k == "decided_on" and isinstance(decision.get(k), datetime.date))]
    if missing:
        problems.append(f"the decision has no {', '.join(missing)}")
    if "decided_on" not in missing and not is_date(decision["decided_on"]):
        problems.append(f"decided_on is not a date: {decision['decided_on']!r}")
    return problems


def public_base(catalog: Path) -> str | None:
    try:
        root = json.loads((catalog / "catalog.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    for link in root.get("links") or []:
        if link.get("rel") == "self" and urlsplit(link.get("href", "")).scheme:
            return link["href"].rsplit("/", 1)[0] + "/"
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("catalog", type=Path)
    parser.add_argument("--public-base", action="append", default=[], metavar="URL")
    parser.add_argument("--no-storage", action="append", default=[], metavar="SCHEME",
                        help="declare that the catalog has no storage using this URL scheme")
    args = parser.parse_args(argv)
    named = [b.strip().rstrip("/") + "/" for b in args.public_base if b.strip()]
    bases = tuple(dict.fromkeys([*named, *filter(None, [public_base(args.catalog)])]))
    no_storage = tuple("https" if scheme.lower() in ("http", "https") else scheme.lower() for scheme in args.no_storage)
    if any(not re.fullmatch(r"[a-z][a-z0-9+.-]*", scheme) or scheme == "file" for scheme in no_storage):
        parser.error("--no-storage needs a remote URL scheme")
    if set(no_storage) & {address_parts(base)[0] for base in bases}:
        parser.error("--no-storage conflicts with a public base of the same scheme")

    collections = sorted(args.catalog.rglob("collection.json"))
    if not collections:
        print(f"no collection.json under {args.catalog}", file=sys.stderr)
        return 2
    failed = 0
    for path in collections:
        meta = path.parent / ".portolan" / "metadata.yaml"
        rights = None
        problems = []
        if meta.is_file():
            try:
                rights = (yaml.safe_load(meta.read_text(encoding="utf-8")) or {}).get("rights")
            except (yaml.YAMLError, AttributeError, ValueError) as exc:
                problems = [f"cannot read {meta.name}: {exc}"]
        if not problems:
            try:
                problems = check(rights, collection_files(path), bases, no_storage)
            except (TypeError, ValueError, AttributeError) as exc:
                problems = [f"cannot check collection data: {exc}"]
        for problem in problems:
            print(f"{path.parent.relative_to(args.catalog)}: {problem}")
        failed += bool(problems)
    print(f"{len(collections) - failed} of {len(collections)} collections are settled")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
