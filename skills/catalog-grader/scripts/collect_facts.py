#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["duckdb==2.0.0", "pillow>=10", "pyyaml>=6", "rapidfuzz>=3.10"]
# ///
"""Collect catalog facts and save source documents and images.

Because this collector runs SQL and Python from catalog documents, use a
disposable environment, such as a CI runner. Add --run-shell to run shell
blocks too.
"""

from __future__ import annotations

import argparse
import ast
import concurrent.futures
import difflib
import hashlib
import io
import itertools
import json
import os
import random
import re
import shutil
import signal
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

# Set by --base-url: the address the local catalog will have.
BASE_URL = ""
LOCAL_ROOT = ""
RASHID = "rashid==0.5.2"
USER_AGENT = "portolan-catalog-grader/1"
REGISTRY_EXPORT = "https://raw.githubusercontent.com/portolan-sdi/portolan-registry/main/exports/catalogs.json"
STRUCTURAL_RELS = {"root", "parent", "child", "item", "self", "collection"}
MD_LINK_RE = re.compile(r"(?<!!)\[([^\]]*)\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
MD_IMAGE_RE = re.compile(r"!\[[^\]]*\]\(\s*<?([^)\s>]+)>?")
BARE_URL_RE = re.compile(r"(?<![(<\[\"'=])\bhttps?://[^\s)<>\]\"'`]+")
FENCE_RE = re.compile(r"^(\s*)(```+|~~~+)\s*([A-Za-z0-9_+-]*)[^\n]*$")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")
NUMBER_RE = re.compile(r"(?<![\w.#/-])(\d{1,3}(?:[,  ]\d{3})+|\d+(?:\.\d+)?)(\s?%|\s+[A-Za-z][A-Za-z-]*)?")
# data.source.coop serves raw bytes. For a document or a folder, a reader needs the source.coop page.
RAW_PAGE_RE = re.compile(r"https://data\.source\.coop/(?:[^\s?#]*/)?(?:[^\s?#/.]*|[^\s?#/]*\.md)(?:[?#].*)?$", re.IGNORECASE)
READ_FUNCTIONS = r"read_parquet|parquet_scan|read_csv|read_csv_auto|read_json|read_json_auto|st_read|parquet_metadata|parquet_file_metadata"
READ_FN_RE = re.compile(rf"\b({READ_FUNCTIONS})\s*\(\s*'([^']+)'", re.IGNORECASE)
READ_LIST_RE = re.compile(
    rf"\b(?:{READ_FUNCTIONS})\s*\(\s*\[\s*(?P<paths>'[^']+'(?:\s*,\s*'[^']+')*\s*,?)\s*\]",
    re.IGNORECASE,
)
LIST_PATH_RE = re.compile(r"(')([^']+)'")
# DuckDB also accepts quoted paths in FROM and JOIN. `IS DISTINCT FROM 'x'`
# matches without groups, because it compares a value.
SCAN_RE = re.compile(r"\bDISTINCT\s+FROM\s+'[^']*'|\b(FROM|JOIN)\s+'([^']+\.[A-Za-z0-9]+)'", re.IGNORECASE)
SQL_LANGS = {"sql", "duckdb"}
SQL_BASE_GAP = r"(?:[ \t]+|[ \t]*\n[ \t]*)"
SQL_BASE_RE = re.compile(
    rf"(?:bare{SQL_BASE_GAP}relative{SQL_BASE_GAP}paths(?:(?!\n\s*\n).)*?Prefix{SQL_BASE_GAP}them{SQL_BASE_GAP}with"
    rf"|Prefix{SQL_BASE_GAP}bare{SQL_BASE_GAP}relative{SQL_BASE_GAP}SQL{SQL_BASE_GAP}paths{SQL_BASE_GAP}with){SQL_BASE_GAP}"
    r"(?:\[`(?P<link>[^`]+)`\]\([^)]*\)|`(?P<literal>[^`]+)`)",
    re.IGNORECASE | re.DOTALL,
)
# Claim queries return rows that disprove the claim.
QUERY_START = r"(?:SELECT\b|WITH\s+(?:RECURSIVE\s+)?\"?\w+\"?\s*(?:\([^)]*\)\s*)?AS\b)"
CLAIM_START_RE = re.compile(rf"(?<![\w-]){QUERY_START}", re.IGNORECASE)
SET_OPERATOR_RE = re.compile(r"\b(UNION|INTERSECT|EXCEPT)(\s+ALL)?(\s+BY\s+NAME)?\s*$", re.IGNORECASE)
SPATIAL_RE = re.compile(r"\bST_\w+\s*\(", re.IGNORECASE)


# ------------------------------------------------------------------ fetching


@dataclass
class Fetched:
    ok: bool
    status: int | None
    data: bytes = b""
    error: str | None = None
    final: str | None = None


def is_url(ref: str) -> bool:
    return ref.startswith(("http://", "https://"))


def to_local(url: str) -> str:
    """Map a URL under --base-url to the local file that will be published there."""
    if not BASE_URL or not (url + "/").startswith(BASE_URL):
        return url
    path = urllib.parse.unquote(url[len(BASE_URL) :].split("#", 1)[0].split("?", 1)[0])
    local = os.path.normpath(os.path.join(LOCAL_ROOT, path))
    return local if local == LOCAL_ROOT or local.startswith(LOCAL_ROOT + os.sep) else url


def localize(code: str, root: str, paths_only: bool = False) -> str:
    """Point code at a copy of the local catalog in place of its address or its path."""
    places = [re.escape(place) for place in ("" if paths_only else BASE_URL.rstrip("/"), LOCAL_ROOT) if place]
    # Leave a longer address that starts with the same text.
    return re.sub(rf"(?<![\w./-])(?:{'|'.join(places)})(?![\w.~%-])", lambda _: root, code) if places else code


def published(path: str) -> str:
    """Return the address that a local file will have, when --base-url gives it."""
    if BASE_URL and path.startswith(LOCAL_ROOT + os.sep):
        return BASE_URL + os.path.relpath(path, LOCAL_ROOT)
    return path


def resolve(base: str, href: str) -> str:
    href = to_local(href)
    if is_url(href) or href.startswith(("s3://", "gs://", "mailto:")):
        return href
    if is_url(base):
        return urllib.parse.urljoin(base, href)
    path = href.split("#", 1)[0].split("?", 1)[0]
    return os.path.normpath(os.path.join(os.path.dirname(base), urllib.parse.unquote(path)))


def fetch(ref: str, timeout: float = 30, limit: int | None = None) -> Fetched:
    if not is_url(ref):
        try:
            data = Path(ref).read_bytes()
            return Fetched(True, 200, data if limit is None else data[:limit], final=ref)
        except OSError as exc:
            return Fetched(False, 404 if isinstance(exc, FileNotFoundError) else None, error=str(exc))
    req = urllib.request.Request(ref, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read() if limit is None else resp.read(limit)
            return Fetched(True, resp.status, data, final=resp.geturl())
    except urllib.error.HTTPError as exc:
        return Fetched(False, exc.code, error=f"HTTP {exc.code}")
    except Exception as exc:  # network errors take many forms
        return Fetched(False, None, error=f"{type(exc).__name__}: {exc}")


def fetch_range(ref: str, start: int, n: int, timeout: float = 30) -> Fetched:
    """Fetch n bytes from an offset; use a range request for URLs."""
    if not is_url(ref):
        try:
            with open(ref, "rb") as f:
                f.seek(start)
                return Fetched(True, 200, f.read(n), final=ref)
        except (OSError, ValueError, OverflowError) as exc:
            return Fetched(False, 404 if isinstance(exc, FileNotFoundError) else None, error=str(exc))
    req = urllib.request.Request(ref, headers={"User-Agent": USER_AGENT, "Range": f"bytes={start}-{start + n - 1}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if start and resp.status != 206:
                return Fetched(False, resp.status, error="the server ignored the range request")
            return Fetched(True, resp.status, resp.read(n), final=resp.geturl())
    except urllib.error.HTTPError as exc:
        return Fetched(False, exc.code, error=f"HTTP {exc.code}")
    except Exception as exc:
        return Fetched(False, None, error=f"{type(exc).__name__}: {exc}")


def pmtiles_header(data: bytes) -> dict | None:
    """Parse the fixed 127-byte PMTiles v3 header."""
    import struct

    if len(data) < 127 or data[:7] != b"PMTiles" or data[7] != 3:
        return None
    tile_type = {0: "unknown", 1: "mvt", 2: "png", 3: "jpeg", 4: "webp", 5: "avif"}.get(data[99], str(data[99]))
    min_lon, min_lat, max_lon, max_lat = (v / 1e7 for v in struct.unpack("<iiii", data[102:118]))
    return {
        "tile_type": tile_type,
        "min_zoom": data[100],
        "max_zoom": data[101],
        "bounds": [min_lon, min_lat, max_lon, max_lat],
        "center_zoom": data[118],
        "addressed_tiles": struct.unpack("<Q", data[72:80])[0],
    }


MAX_TILE_METADATA = 20_000_000


def pmtiles_layers(ref: str, header: bytes, timeout: float) -> dict:
    """Read the vector layers and their fields from the archive's metadata block."""
    import struct
    import zlib

    offset, length = struct.unpack("<QQ", header[24:40])
    compression = header[97]
    if compression not in (1, 2):
        return {"error": f"metadata compression {compression} is not supported"}
    if length > MAX_TILE_METADATA:
        return {"error": f"metadata block of {length} bytes is over the limit"}
    got = fetch_range(ref, offset, length, timeout)
    if not got.ok:
        return {"error": got.error}
    try:
        raw = got.data
        if compression == 2:
            raw = zlib.decompressobj(31).decompress(raw, MAX_TILE_METADATA)
        layers = json.loads(raw).get("vector_layers") or []
        return {"layers": {layer["id"]: sorted(layer.get("fields") or {}) for layer in layers}}
    except (ValueError, zlib.error, KeyError, TypeError, AttributeError) as exc:
        return {"error": f"unreadable metadata: {exc}"}


def full_extent_zoom(bbox: list[float], width: int = 1024, height: int = 768) -> int | None:
    """Find the highest zoom that fits bbox, using 512-pixel tiles."""
    import math

    if len(bbox) < 4:
        return None
    west, south, east, north = bbox[0], bbox[1], bbox[-2], bbox[-1]
    span_x = ((east - west) % 360 or 360) / 360 if east < west else (east - west) / 360

    def merc(lat: float) -> float:
        lat = max(min(lat, 85.0511), -85.0511)
        return (1 - math.log(math.tan(math.radians(lat)) + 1 / math.cos(math.radians(lat))) / math.pi) / 2

    span_y = abs(merc(south) - merc(north))
    fits = [d / (512 * s) for d, s in ((width, span_x), (height, span_y)) if s > 0]
    if not fits:
        return 22
    return max(0, min(22, math.floor(math.log2(min(fits)))))


def probe(ref: str, timeout: float = 20) -> dict:
    """Check that a link resolves without downloading the target."""
    if ref.startswith("mailto:"):
        return {"target": ref, "ok": None, "status": None, "note": "mailto, not checked"}
    if ref.startswith(("s3://", "gs://")):
        return {"target": ref, "ok": None, "status": None, "note": "bucket URL, not checked"}
    if BASE_URL and (ref + "/").startswith(BASE_URL.replace("//data.source.coop/", "//source.coop/")):
        return {"target": ref, "ok": None, "status": None, "note": "page of the unpublished catalog, not checked"}
    if not is_url(ref):
        exists = Path(ref).exists()
        return {"target": ref, "ok": exists, "status": 200 if exists else 404}
    result: dict = {"target": ref}
    for method, headers in (("HEAD", {}), ("GET", {"Range": "bytes=0-0"})):
        req = urllib.request.Request(ref, method=method, headers={"User-Agent": USER_AGENT, **headers})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                result.update(ok=True, status=resp.status, final=resp.geturl())
                return result
        except urllib.error.HTTPError as exc:
            result.update(ok=False, status=exc.code)
            if exc.code not in (403, 405, 501):
                return result
        except Exception as exc:
            result.update(ok=False, status=None, error=f"{type(exc).__name__}: {exc}")
            return result
    return result


def load_json(ref: str) -> tuple[dict | None, str | None]:
    got = fetch(ref)
    if not got.ok:
        return None, got.error
    try:
        obj = json.loads(got.data)
    except (ValueError, RecursionError) as exc:
        return None, f"invalid JSON: {exc}"
    return (obj, None) if isinstance(obj, dict) else (None, "the document is not a JSON object")


def well_formed(obj: dict) -> tuple[dict, list[str]]:
    """Return a copy without the malformed values, and say what was left out.

    One malformed value then costs one fact, not the whole run.
    """
    obj, errors = dict(obj), []

    def is_numbers(value) -> bool:
        return isinstance(value, list) and all(isinstance(v, (int, float)) for v in value)

    def drop(holder: dict, key: str, where: str, wanted: str) -> None:
        errors.append(f"{where} is not {wanted}")
        del holder[key]

    def text(holder: dict, keys: tuple[str, ...], where: str = "") -> None:
        for key in keys:
            if holder.get(key) is not None and not isinstance(holder[key], str):
                drop(holder, key, where + key, "a string")

    def listed(holder: dict, key: str, good, wanted: str, where: str = "") -> None:
        value = holder.get(key)
        if value is None:
            return
        if not isinstance(value, list):
            return drop(holder, key, where + key, "a list")
        holder[key] = [v for v in value if good(v)]
        if len(holder[key]) < len(value):
            errors.append(f"{where}{key} has an entry that is not {wanted}")

    def objects(holder: dict, key: str, strings: tuple[str, ...], where: str = "") -> None:
        listed(holder, key, lambda v: isinstance(v, dict), "an object", where)
        holder.update({key: [dict(v) for v in holder[key]]} if holder.get(key) else {})
        for entry in holder.get(key) or []:
            text(entry, strings, f"{where}{key}/")

    text(obj, ("type", "id", "title", "description", "license", "updated", "partition:glob"))
    for key in ("stac_extensions", "keywords"):
        listed(obj, key, lambda v: isinstance(v, str), "a string")
    objects(obj, "providers", ("name", "url", "email"))
    objects(obj, "table:columns", ("name", "description", "unit"))
    objects(obj, "links", ("rel", "href", "type", "title"))
    listed(obj, "links", lambda link: link.get("href"), "a link with an href")
    for key in ("bands", "raster:bands"):
        objects(obj, key, ("name",))
    for key in ("assets", "item_assets"):
        if obj.get(key) is not None and not isinstance(obj[key], dict):
            drop(obj, key, key, "an object")
        for name, asset in list((obj.get(key) or {}).items()):
            obj[key] = dict(obj[key])
            if not isinstance(asset, dict):
                drop(obj[key], name, f"{key}/{name}", "an object")
                continue
            asset = obj[key][name] = dict(asset)
            text(asset, ("href", "type", "title"), f"{key}/{name}/")
            listed(asset, "roles", lambda v: isinstance(v, str), "a string", f"{key}/{name}/")
            for bands in ("bands", "raster:bands"):
                objects(asset, bands, ("name",), f"{key}/{name}/")
            if key == "assets" and not asset.get("href"):
                errors.append(f"assets/{name} has no href")
                del obj[key][name]
    for key in ("summaries", "extent"):
        if obj.get(key) is not None and not isinstance(obj[key], dict):
            drop(obj, key, key, "an object")
    extent = obj["extent"] = dict(obj.get("extent") or {})
    for part, key, good, wanted in (
        ("spatial", "bbox", lambda v: is_numbers(v) and len(v) in (4, 6), "a list of 4 or 6 numbers"),
        ("temporal", "interval", lambda v: isinstance(v, list) and len(v) == 2, "a list of 2 times"),
    ):
        if extent.get(part) is not None and not isinstance(extent[part], dict):
            drop(extent, part, f"extent/{part}", "an object")
        extent[part] = dict(extent.get(part) or {})
        listed(extent[part], key, good, wanted, f"extent/{part}/")
    return obj, errors


# ------------------------------------------------------------------ markdown


@dataclass
class CodeBlock:
    lang: str
    line: int
    code: str
    after: str  # First prose line after the fence.


def parse_markdown(text: str) -> dict:
    lines = text.splitlines()
    blocks: list[CodeBlock] = []
    headings: list[str] = []
    prose: list[tuple[int, str]] = []
    comments: list[dict] = []
    i = 0
    while i < len(lines):
        m = FENCE_RE.match(lines[i])
        if m:
            fence, lang, start = m.group(2), m.group(3).lower(), i + 1
            body: list[str] = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith(fence[:3]):
                body.append(lines[i])
                i += 1
            after = next((ln.strip() for ln in lines[i + 1 : i + 4] if ln.strip()), "")
            blocks.append(CodeBlock(lang, start, "\n".join(body), after))
            i += 1
            continue
        if "<!--" in lines[i]:
            # Keep claim queries separate from prose.
            start, joined = i + 1, lines[i]
            while "-->" not in joined[joined.index("<!--") :] and i + 1 < len(lines):
                i += 1
                joined += "\n" + lines[i]
            for body in re.findall(r"<!--(.*?)-->", joined, re.S):
                comments.append({"line": start, "text": body.strip()})
            rest = re.sub(r"<!--.*?-->", " ", joined, flags=re.S)
            if rest.strip():
                prose.append((start, rest.replace("\n", " ")))
            i += 1
            continue
        h = HEADING_RE.match(lines[i])
        if h:
            headings.append(f"{h.group(1)} {h.group(2)}")
        prose.append((i + 1, lines[i]))
        i += 1
    prose_text = "\n".join(t for _, t in prose)
    links = [{"text": t, "href": h} for t, h in MD_LINK_RE.findall(prose_text)]
    images = MD_IMAGE_RE.findall(prose_text)
    stripped = MD_LINK_RE.sub(r"\1", prose_text)
    stripped = re.sub(r"`[^`]*`", " ", stripped)
    bare = BARE_URL_RE.findall(stripped)
    return {
        "headings": headings,
        "blocks": blocks,
        "prose": prose,
        "comments": comments,
        "links": links,
        "images": images,
        "bare_urls": bare,
        "words": len(re.findall(r"\b\w+\b", stripped)),
    }


def documented_sql_base(prose: list[tuple[int, str]]) -> tuple[str, int] | None:
    """Use a single explicit URL prefix for bare relative SQL paths below it."""
    lines = dict(prose)
    text = "\n".join(lines.get(n, "") for n in range(1, max(lines, default=0) + 1))
    matches = list(SQL_BASE_RE.finditer(text))
    bases = {m.group("link") or m.group("literal") for m in matches}
    if len(bases) != 1:
        return None
    base = bases.pop()
    try:
        parts = urllib.parse.urlsplit(base)
        if (
            is_url(base) and parts.hostname and parts.username is None and parts.password is None
            and (parts.port is None or parts.port > 0) and not parts.query and not parts.fragment
            and parts.path.endswith("/") and "'" not in base and not any(c.isspace() for c in base)
        ):
            return base, text.count("\n", 0, matches[0].end()) + 1
    except ValueError:
        pass
    return None


def claim_sql(comment: str) -> str | None:
    """Return the query in a claim check comment, without its label."""
    import duckdb

    # A label can contain "select" or "with", so a start on the first line
    # counts only when DuckDB can parse the text that follows it.
    first_line = len(comment.split("\n", 1)[0])
    starts = [m.start() for m in CLAIM_START_RE.finditer(comment)]
    for start in starts:
        before = comment[:start]
        if before.count("(") != before.count(")") or SET_OPERATOR_RE.search(before):
            continue
        if start > first_line:
            return comment[start:]
        try:
            duckdb.extract_statements(comment[start:])
            return comment[start:]
        except duckdb.Error:
            continue
    return comment[starts[0] :] if starts else None


def numeric_claims(prose: list[tuple[int, str]], limit: int = 60) -> list[dict]:
    """Extract prose numbers, excluding years and list markers."""
    out: list[dict] = []
    for line_no, text in prose:
        if HEADING_RE.match(text):
            continue
        clean = MD_LINK_RE.sub(r"\1", re.sub(r"`[^`]*`", " ", text))
        for m in NUMBER_RE.finditer(clean):
            raw = m.group(1)
            value = float(re.sub(r"[,  ]", "", raw))
            if re.fullmatch(r"\d{4}", raw) and 1800 <= value <= 2100:
                continue
            if value < 10 and not m.group(2):
                continue
            if clean[: m.start()].strip() == "" and clean[m.end() : m.end() + 1] in (".", ")"):
                continue  # ordered-list marker
            out.append({"line": line_no, "value": raw, "unit": (m.group(2) or "").strip(), "text": text.strip()[:300]})
            if len(out) >= limit:
                return out
    return out


# --------------------------------------------------------------- thumbnails


def image_facts(data: bytes) -> dict:
    from PIL import Image, ImageStat

    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except Exception as exc:
        return {"decodes": False, "error": str(exc)}
    width, height = img.size
    rgb = img.convert("RGBA")
    # Composite transparency over white.
    flat = Image.new("RGB", rgb.size, (255, 255, 255))
    flat.paste(rgb, mask=rgb.split()[3])
    small = flat.resize((64, 64))
    colors = small.getcolors(64 * 64) or []
    dominant = max(colors)[0] / (64 * 64) if colors else 1.0
    stddev = sum(ImageStat.Stat(small.convert("L")).stddev)
    alpha = rgb.split()[3]
    transparent = sum(alpha.resize((64, 64)).histogram()[:16]) / (64 * 64)
    return {
        "decodes": True,
        "format": img.format,
        "width": width,
        "height": height,
        "aspect": round(width / height, 3) if height else None,
        "bytes": len(data),
        "unique_colors_64px": len(colors),
        "dominant_color_share": round(dominant, 3),
        "luminance_stddev": round(stddev, 2),
        "transparent_share": round(transparent, 3),
        "likely_blank": dominant > 0.97 or stddev < 2.0,
    }


# ------------------------------------------------------------------- styles


def walk_expressions(node, found: list) -> None:
    if isinstance(node, list) and node and isinstance(node[0], str):
        op = node[0]
        if op in ("match", "step", "interpolate", "case"):
            found.append(node)
    if isinstance(node, list):
        for child in node:
            walk_expressions(child, found)
    elif isinstance(node, dict):
        for child in node.values():
            walk_expressions(child, found)


def get_column(expr) -> str | None:
    """Find a column reference in a nested style expression."""
    if isinstance(expr, list) and expr:
        if expr[0] == "get" and len(expr) >= 2 and isinstance(expr[1], str):
            return expr[1]
        for child in expr[1:]:
            col = get_column(child)
            if col:
                return col
    return None


def has_geometry_type_test(flt) -> bool:
    """True when a filter, or a direct child of its `all`, tests the geometry type."""
    subs = flt[1:] if isinstance(flt, list) and flt and flt[0] == "all" else [flt]
    return any(isinstance(s, list) and len(s) > 1 and (s[1] == ["geometry-type"] or s[1] == "$type") for s in subs)


def unfiltered_vertex_circles(layers: list) -> list[str]:
    """Circle layers that share a source with a fill or line layer and have no geometry-type filter.

    MapLibre draws a circle layer at every vertex of a polygon or line feature,
    so such a layer rings each shape in dots.
    """
    shaped = {(l.get("source"), l.get("source-layer")) for l in layers if l.get("type") in ("fill", "line")}
    return [
        l.get("id")
        for l in layers
        if l.get("type") == "circle"
        and (l.get("source"), l.get("source-layer")) in shaped
        and not has_geometry_type_test(l.get("filter"))
    ]


def legend_input(expr, labels: list) -> tuple[str, object] | None:
    """Return the column that an expression reads and the value that stands for NULL.

    Return None for a form that changes the value in another way.
    """
    if not isinstance(expr, list) or len(expr) < 2:
        return None
    if expr[0] == "get":
        return (expr[1], None) if len(expr) == 2 and isinstance(expr[1], str) else None
    if expr[0] not in ("to-number", "number", "to-string", "string", "coalesce"):
        return None
    inner = legend_input(expr[1], labels)
    if inner is None or len(expr) > 3 or any(isinstance(arg, (list, dict)) for arg in expr[2:]):
        return None
    column, default = inner
    if default is None and len(expr) == 3:
        default = expr[2]
    # MapLibre turns NULL into "" and 0 here. Without such a label, NULL is a missing value.
    implied = {"to-string": "", "to-number": 0}.get(expr[0])
    if default is None and implied in labels:
        default = implied
    return column, default


def style_legends(layers: list) -> list[dict]:
    """List the classes that the colors of a style give to a column."""
    found: list = []
    for layer in layers:
        for group in ("paint", "layout"):
            for key, value in (layer.get(group) or {}).items():
                if key.endswith("-color"):
                    walk_expressions(value, found)
    out: list[dict] = []
    for e in found:
        column = get_column(["", *e[1:-1:2]] if e[0] == "case" else e[:2])
        entry: dict = {"op": e[0], "column": column}
        if e[0] == "match" and len(e) > 4:
            stops = [lab for part in e[2:-1:2] for lab in (part if isinstance(part, list) else [part])]
            source = legend_input(e[1], stops)
        elif e[0] == "step" and len(e) > 4:
            stops = e[3::2]
            source = legend_input(e[1], [0]) if all(isinstance(b, (int, float)) for b in stops) else None
        elif e[0] == "case":
            stops, source = [], None
        else:
            continue
        if source is None:
            # A match on the geometry type or the zoom is not about the data.
            if column is None:
                continue
            entry["not_checked"] = f"the collector cannot evaluate this {e[0]} expression"
        else:
            entry.update(column=source[0], default=source[1], stops=stops)
        same = next((o for o in out if e[0] == "match" and source and "stops" in o and (o["op"], o["column"], o["default"]) == ("match", *source)), None)
        if same:
            same["stops"] += [lab for lab in stops if lab not in same["stops"]]
        elif entry not in out:
            out.append(entry)
    return out


def style_facts(style: dict) -> dict:
    layers = style.get("layers") or []
    exprs: list = []
    walk_expressions([[layer.get("paint"), layer.get("layout")] for layer in layers], exprs)
    driven = [{"op": e[0], "column": get_column(e[1]) if e[0] == "match" else get_column(e)} for e in exprs]
    legends = style_legends(layers)
    colors: list[str] = []
    for layer in layers:
        for key, val in (layer.get("paint") or {}).items():
            if key.endswith("-color") and isinstance(val, str):
                colors.append(val.lower())
    return {
        "name": style.get("name"),
        "has_description": bool((style.get("metadata") or {}).get("description") or style.get("description")),
        "layer_count": len(layers),
        "layer_types": sorted({layer.get("type") for layer in layers if layer.get("type")}),
        "data_driven": driven,
        "match_labels": {o["column"]: o["stops"] for o in legends if o["op"] == "match" and "stops" in o},
        "legends": legends,
        "literal_colors": sorted(set(colors)),
        "unfiltered_vertex_circles": unfiltered_vertex_circles(layers),
    }


# --------------------------------------------------------------------- SQL

QUERY_RUNNER = r"""
import json, sys, time, duckdb
job = json.loads(sys.stdin.read())
out = {"ok": False}
t0 = time.time()

def show(v):
    if isinstance(v, (bytes, bytearray)):
        return f"<binary {len(v)} bytes>"
    s = str(v)
    return s if len(s) <= 200 else s[:200] + "..."

try:
    con = duckdb.connect()
    # The progress bar goes to stdout, where it hides the result.
    con.execute("SET enable_progress_bar = false")
    if job["spatial"]:
        con.execute("INSTALL spatial; LOAD spatial")
    if job["search_path"]:
        con.execute("SET file_search_path = '" + job["search_path"].replace("'", "''") + "'")
    res = None
    for stmt in con.extract_statements(job["sql"]):
        res = con.execute(stmt.query)
    if res is not None and res.description:
        out["columns"] = [d[0] for d in res.description]
        out["rows"] = [[show(v) for v in row] for row in res.fetchmany(job["max_rows"])]
    out["ok"] = True
except Exception as exc:
    out["error"] = f"{type(exc).__name__}: {exc}"[:600]
out["seconds"] = round(time.time() - t0, 2)
print(json.dumps(out))
"""

# Dependency failures belong to the grader's environment.
ENV_ERROR_RE = re.compile(
    r"Failed to (download|install)[^\n]*extension|extension[^\n]*could not be (downloaded|installed)"
    r"|No solution found when resolving|Failed to (fetch|download)[^\n]*(pypi|files\.pythonhosted)"
    r"|uv: command not found"
    # Include dependencies used without explicit imports.
    r"|ModuleNotFoundError: No module named|Use pip or conda to install",
    re.IGNORECASE,
)
MISSING_FILE_RE = re.compile(r"FileNotFoundError|No such file or directory|No files found that match the pattern", re.IGNORECASE)

# Import names whose PyPI package has another name.
IMPORT_PACKAGES = {
    "odc": "odc-stac", "pystac_client": "pystac-client", "rioxarray": "rioxarray", "sklearn": "scikit-learn",
    "PIL": "pillow", "yaml": "pyyaml", "osgeo": "gdal", "cv2": "opencv-python-headless", "stac_geoparquet": "stac-geoparquet",
    "geoarrow": "geoarrow-pyarrow", "lonboard": "lonboard", "planetary_computer": "planetary-computer", "dateutil": "python-dateutil",
}


# Documented code gets real copies of the catalog's files up to this many bytes.
COPY_LIMIT = 2_000_000_000


def clone(source: str, target: str) -> bool:
    """Copy a file without using disk space, where the file system can do that."""
    try:
        import fcntl

        with open(source, "rb") as src, open(target, "wb") as dst:
            fcntl.ioctl(dst.fileno(), 0x40049409, src.fileno())  # FICLONE on Linux
        return True
    except (ImportError, OSError):
        return False


def file_state(path: str, copy: bool = False) -> tuple | None:
    try:
        info = os.lstat(path) if copy else os.stat(path)
    except OSError:
        return None
    return (info.st_size, info.st_mtime_ns, *((info.st_mode, info.st_ino, info.st_ctime_ns) if copy else ()))


class CatalogCopyError(Exception):
    """There is no complete independent copy for documentation code to use."""


class CatalogCopy:
    """An independent copy of the local catalog, which documented code can change."""

    def __init__(self, source: str, work: Path, skip: set[str]):
        self.source, self.work = source, work
        self.changed: list[dict] = []
        self.folders: list[str] = []
        self.originals: dict[str, tuple | None] = {}
        self.find(source, skip, {os.path.realpath(source)})
        self.build()

    def build(self) -> None:
        self.target = tempfile.mkdtemp(prefix="catalog-", dir=self.work)
        self.copies: dict[str, tuple | None] = {}
        self.cloned: set[str] = set()
        for folder in self.folders:
            os.makedirs(os.path.join(self.target, folder), exist_ok=True)
        room = min(COPY_LIMIT, shutil.disk_usage(self.work).free // 2)
        ordinary = []
        required = 0
        try:
            for name, state in self.originals.items():
                if state is None:
                    raise CatalogCopyError(f"cannot read {name} for the local catalog copy")
                if clone(os.path.join(self.source, name), os.path.join(self.target, name)):
                    self.cloned.add(name)
                    self.copies[name] = file_state(os.path.join(self.target, name), copy=True)
                else:
                    ordinary.append(name)
                    required += state[0]
            if required > room:
                raise CatalogCopyError("the local catalog exceeds the copy limit or available disk space")
            for name in ordinary:
                self.place(name)
        except (CatalogCopyError, OSError):
            shutil.rmtree(self.target, ignore_errors=True)
            raise

    def find(self, folder: str, skip: set[str], parents: set[str]) -> None:
        self.folders.append(os.path.relpath(folder, self.source))
        try:
            entries = list(os.scandir(folder))
        except OSError as exc:
            raise CatalogCopyError(f"cannot read {folder}: {exc}") from exc
        for entry in entries:
            real = os.path.realpath(entry.path)
            if entry.is_dir():
                if entry.name != ".git" and real not in skip | parents:
                    self.find(entry.path, skip, parents | {real})
            elif entry.is_file():
                self.originals[os.path.relpath(entry.path, self.source)] = file_state(entry.path)

    def place(self, name: str) -> None:
        source, target = os.path.join(self.source, name), os.path.join(self.target, name)
        if os.path.lexists(target):
            os.unlink(target)
        if not (name in self.cloned and clone(source, target)):
            try:
                shutil.copyfile(source, target)
            except OSError as exc:
                raise CatalogCopyError(f"cannot copy {name}: {exc}") from exc
        self.copies[name] = file_state(target, copy=True)

    def restore(self) -> None:
        """Undo what the last block did to the copy, and look for changes in the catalog."""
        for name, state in self.originals.items():
            if (now := file_state(os.path.join(self.source, name))) != state:
                self.originals[name] = now
                self.changed.append({"file": name, "after": PLACE})
                print(f"WARNING: {name} changed in the catalog while {PLACE} ran", file=sys.stderr)
        try:
            self.undo()
        except (CatalogCopyError, OSError):  # For example, a block removed access to a folder.
            self.build()

    def undo(self) -> None:
        known = {os.path.normpath(os.path.join(self.target, f)) for f in self.folders}
        for folder, folders, names in os.walk(self.target):
            for name in [*names, *folders]:
                path = os.path.join(folder, name)
                expected = path in known if name in folders and not os.path.islink(path) else os.path.relpath(path, self.target) in self.copies
                if not expected:
                    shutil.rmtree(path) if os.path.isdir(path) and not os.path.islink(path) else os.unlink(path)
            folders[:] = [f for f in folders if os.path.join(folder, f) in known and not os.path.islink(os.path.join(folder, f))]
        for folder in self.folders:
            path = os.path.join(self.target, folder)
            if os.path.islink(path) or os.path.isfile(path):
                os.unlink(path)
            os.makedirs(path, exist_ok=True)
        for name, state in self.copies.items():
            if file_state(os.path.join(self.target, name), copy=True) != state:
                self.place(name)


CATALOG_COPY: CatalogCopy | None = None
CATALOG_COPY_ERROR: str | None = None
PLACE = ""


def note_place(place: str) -> None:
    """Remember which block runs, for a report of changed files."""
    global PLACE
    PLACE = place


def work_dir(doc_ref: str, local_root: str | None) -> tuple[str, str]:
    """Return the directory to run a document's code in, and the copy of the catalog."""
    global CATALOG_COPY, CATALOG_COPY_ERROR
    work = OUT_DIR / "work"
    work.mkdir(parents=True, exist_ok=True)
    if not local_root:
        return tempfile.mkdtemp(dir=work), ""
    if CATALOG_COPY_ERROR:
        raise CatalogCopyError(CATALOG_COPY_ERROR)
    if CATALOG_COPY is None:
        try:
            CATALOG_COPY = CatalogCopy(local_root, work, {str(OUT_DIR), str(work)})
        except (CatalogCopyError, OSError) as exc:
            CATALOG_COPY_ERROR = str(exc)
            raise CatalogCopyError(CATALOG_COPY_ERROR) from exc
    folder = os.path.relpath(os.path.dirname(doc_ref), local_root)
    if is_url(doc_ref) or folder.split(os.sep)[0] == "..":
        return tempfile.mkdtemp(dir=work), CATALOG_COPY.target
    path = os.path.normpath(os.path.join(CATALOG_COPY.target, folder))
    os.makedirs(path, exist_ok=True)
    return path, CATALOG_COPY.target


def restore_copy() -> None:
    global CATALOG_COPY_ERROR
    if CATALOG_COPY:
        try:
            CATALOG_COPY.restore()
        except (CatalogCopyError, OSError) as exc:
            CATALOG_COPY_ERROR = f"cannot restore the catalog copy: {exc}"
            print(CATALOG_COPY_ERROR, file=sys.stderr)


def classify(out: dict, text: str) -> dict:
    out["environment_error"] = bool(not out.get("ok") and ENV_ERROR_RE.search(text or ""))
    out["missing_file"] = bool(not out.get("ok") and not out["environment_error"] and MISSING_FILE_RE.search(text or ""))
    return out


def relative_scans(code: str, doc_ref: str) -> list[tuple[re.Match, str, str]]:
    """Find the relative paths that a query reads, with the address of each file."""
    out = []
    matches = [*READ_FN_RE.finditer(code), *SCAN_RE.finditer(code)]
    for match in READ_LIST_RE.finditer(code):
        matches.extend(LIST_PATH_RE.finditer(code, match.start("paths"), match.end("paths")))
    for m in matches:
        path = m.group(2)
        if path is None or is_url(path) or path.startswith(("s3://", "gs://", "/")):
            continue
        if is_url(doc_ref):
            out.append((m, path, urllib.parse.urljoin(doc_ref, path)))
        else:
            out.append((m, path, published(os.path.normpath(os.path.join(os.path.dirname(doc_ref), path)))))
    return out


def prepare_sql(code: str, doc_ref: str, sql_base: str | None = None, absolute_local: bool = False) -> tuple[str, list[str]]:
    """Record relative SQL paths and resolve them against their documented base."""
    base = sql_base or doc_ref
    scans = relative_scans(code, base)
    if is_url(base) or absolute_local:
        for m, _, address in sorted(scans, key=lambda scan: -scan[0].start(2)):
            code = code[: m.start(2)] + address + code[m.end(2) :]
    return code, list(dict.fromkeys(f"{path} -> {address}" for _, path, address in scans))


def python_paths(code: str, doc_ref: str) -> list[str]:
    """List the relative paths of catalog files that a local document's Python code reads."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return []
    folder = os.path.dirname(doc_ref)
    nodes = list(ast.walk(tree))
    is_text = lambda node: isinstance(node, ast.Constant) and isinstance(node.value, str)
    named = {t.id: n.value.value for n in nodes if isinstance(n, ast.Assign) and is_text(n.value) for t in n.targets if isinstance(t, ast.Name)}
    out = [f"{path} -> {address}" for n in nodes if is_text(n) for _, path, address in relative_scans(n.value, doc_ref)]
    for call in (n for n in nodes if isinstance(n, ast.Call)):
        name = getattr(call.func, "attr", getattr(call.func, "id", ""))
        if name.endswith("join"):  # The code builds the full address itself.
            continue
        for arg in [*call.args, *(k.value for k in call.keywords)]:
            path = arg.value if is_text(arg) else named.get(arg.id) if isinstance(arg, ast.Name) else None
            if not path or "\n" in path or "\0" in path or is_url(path) or os.path.isabs(path):
                continue
            target = os.path.normpath(os.path.join(folder, path))
            if os.path.isfile(target):
                out.append(f"{path} -> {published(target)}")
    return list(dict.fromkeys(out))


def query(sql: str, timeout: int, max_rows: int = 200, spatial: bool = False, cwd: str | None = None) -> dict:
    """Run SQL in a separate process. The collector's own queries need no copy of the catalog."""
    job = {"sql": sql, "search_path": cwd or "", "max_rows": max_rows, "spatial": spatial}
    out = run_program([sys.executable, "-I", "-c", QUERY_RUNNER], cwd, timeout, stdin=json.dumps(job), keep=None)
    stdout, stderr = out.pop("stdout", ""), out.pop("stderr", "")
    if "error" not in out:
        try:
            out = next(json.loads(line) for line in reversed(stdout.splitlines()) if line.startswith('{"ok"'))
        except (StopIteration, ValueError):
            out = {"ok": False, "error": stderr.strip()[-600:] or "query runner returned no result"}
    return classify(out, out.get("error", ""))


def run_sql(code: str, doc_ref: str, local_root: str | None, timeout: int, max_rows: int = 5, spatial: bool = False, sql_base: str | None = None) -> dict:
    """Run SQL from a document."""
    sql, relative = prepare_sql(code, doc_ref, sql_base)
    try:
        cwd, copy = work_dir(doc_ref, local_root)
    except CatalogCopyError as exc:
        return {"ok": None, "environment_error": True, "error": str(exc)}
    try:
        out = query(localize(sql, copy) if copy else sql, timeout, max_rows, spatial, cwd)
    finally:
        restore_copy()
    if relative:
        out["relative_paths_resolved"] = relative
    return out


def python_packages(code: str) -> list[str]:
    """Infer PyPI packages from imports."""
    names: set[str] = set()
    try:
        for node in ast.walk(ast.parse(code)):
            if isinstance(node, ast.Import):
                names.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                names.add(node.module.split(".")[0])
    except SyntaxError:
        names.update(re.findall(r"^\s*(?:from|import)\s+([A-Za-z_]\w*)", code, re.M))
    std = set(sys.stdlib_module_names)
    packages = {IMPORT_PACKAGES.get(n, n.replace("_", "-")) for n in names if n not in std}
    # Include Parquet and HTTP dependencies that pandas loads indirectly.
    if packages & {"pandas", "geopandas"}:
        packages |= {"pyarrow", "fsspec", "aiohttp"}
    return sorted(packages)


def strip_magics(code: str) -> tuple[str, list[str]]:
    """Remove notebook commands that Python rejects."""
    kept, dropped = [], []
    for line in code.splitlines():
        (dropped if line.lstrip().startswith(("!", "%")) else kept).append(line)
    return "\n".join(kept), dropped


def run_program(
    argv: list[str], cwd: str | None, timeout: int, extra_env: dict | None = None, stdin: str | None = None, keep: int | None = 1500
) -> dict:
    env = dict(os.environ, MPLBACKEND="Agg", PYTHONDONTWRITEBYTECODE="1", **(extra_env or {}))
    t0 = time.time()
    try:
        proc = subprocess.Popen(
            argv, stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", cwd=cwd, env=env, start_new_session=True,
        )
    except OSError as exc:
        return classify({"ok": False, "error": str(exc), "seconds": 0.0}, str(exc))

    def stop() -> None:
        # The program can have children of its own, such as Python under uv.
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass

    try:
        stdout, stderr = proc.communicate(stdin, timeout=timeout)
        out = {"ok": proc.returncode == 0, "exit_code": proc.returncode, "stdout": stdout[-keep:] if keep else stdout, "stderr": stderr[-1500:]}
    except subprocess.TimeoutExpired:
        out = {"ok": False, "error": f"timed out after {timeout}s"}
    finally:
        stop()
        proc.wait()
        for pipe in (proc.stdin, proc.stdout, proc.stderr):
            try:
                if pipe:
                    pipe.close()
            except OSError:
                pass
    out["seconds"] = round(time.time() - t0, 2)
    return classify(out, (out.get("stderr") or "") + (out.get("error") or ""))


def run_python(code: str, doc_ref: str, local_root: str | None, timeout: int) -> dict:
    code, dropped = strip_magics(code)
    relative = [] if is_url(doc_ref) else python_paths(code, doc_ref)
    packages = python_packages(code)
    try:
        cwd, copy = work_dir(doc_ref, local_root)
    except CatalogCopyError as exc:
        return {"ok": None, "environment_error": True, "error": str(exc)}
    script = os.path.join(cwd, "_block.py")
    if shutil.which("uv"):
        argv = ["uv", "run", "--no-project", "--quiet", "--python", "3.12"]
        for pkg in packages:
            argv += ["--with", pkg]
        argv += ["python", script]
    else:
        argv = [sys.executable, script]
    try:
        Path(script).write_text(localize(code, copy) if copy else code, encoding="utf-8")
        out = run_program(argv, cwd, timeout)
    finally:
        restore_copy()
    out["packages"] = packages
    if relative:
        out["relative_paths_resolved"] = relative
    if dropped:
        out["notebook_lines_dropped"] = dropped
    return out


def run_shell(code: str, doc_ref: str, local_root: str | None, timeout: int) -> dict:
    try:
        cwd, copy = work_dir(doc_ref, local_root)
    except CatalogCopyError as exc:
        return {"ok": None, "environment_error": True, "error": str(exc)}
    script = os.path.join(cwd, "_block.sh")
    try:
        Path(script).write_text(localize(code, copy, paths_only=True) if copy else code, encoding="utf-8")
        return run_program(["bash", "-e", script], cwd, timeout)
    finally:
        restore_copy()


# -------------------------------------------------------------------- crawl


@dataclass
class Crawl:
    root: str
    out: Path
    local_root: str | None
    timeout: int
    max_nodes: int
    nodes: list[dict] = field(default_factory=list)
    errors: list[dict] = field(default_factory=list)
    link_targets: dict[str, list[str]] = field(default_factory=dict)
    saved: set[str] = field(default_factory=set)
    collections: list[tuple[dict, dict, str]] = field(default_factory=list)

    def note_link(self, target: str, where: str) -> None:
        self.link_targets.setdefault(target, [])
        if where not in self.link_targets[target]:
            self.link_targets[target].append(where)

    def save(self, rel_name: str, data: bytes) -> str:
        path = self.out / rel_name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return str(path.relative_to(self.out))


def slug(node_path: str) -> str:
    return node_path.replace("/", "__") or "root"


def node_rel_path(root: str, ref: str) -> str:
    base = os.path.dirname(root)
    if is_url(ref):
        rel = ref[len(base) :].lstrip("/") if ref.startswith(base) else ref
    else:
        rel = os.path.relpath(ref, base)
    return os.path.dirname(rel)


UNIT_RE = re.compile(r"\bunits?\b|\bno[- ]?data\b", re.IGNORECASE)
COUNT_NAME_RE = re.compile(r"\b(n|rows?|counts?|features|records)\b|count|(^|_)(n|rows)($|_)", re.IGNORECASE)


def identical_totals(result: dict) -> list[str]:
    """Name the numeric columns that repeat one value while a count changes."""
    rows = result.get("rows") or []
    if len(rows) < 3:
        return []
    columns = {name: [number(v) for v in values] for name, values in zip(result.get("columns") or [], zip(*rows))}
    counted = {name for name, values in columns.items() if COUNT_NAME_RE.search(name) and None not in values and len(set(values)) > 1}
    if not counted:
        return []
    return [name for name, values in columns.items() if name not in counted and None not in values and values[0] and len(set(values)) == 1]


def thin_docs(nodes: list[dict]) -> list[dict]:
    """Find collection docs under a third of the median length of their siblings."""
    groups: dict[tuple[str, str], list[tuple[str, int]]] = {}
    for n in nodes:
        for kind in ("README.md", "AGENTS.md"):
            if n.get("type") == "Collection" and (n.get(kind) or {}).get("saved"):
                groups.setdefault((n["path"].rpartition("/")[0], kind), []).append((n["path"], n[kind]["words"]))
    out = []
    for (_, kind), docs in groups.items():
        median = statistics.median(words for _, words in docs)
        if len(docs) >= 3:
            out += [{"node": path, "doc": kind, "words": words, "sibling_median": median} for path, words in docs if words * 3 < median]
    return out


def collect_doc(crawl: Crawl, node: dict, ref: str, kind: str, key: str) -> dict:
    got = fetch(ref, crawl.timeout)
    doc: dict = {"href": ref, "fetched": got.ok, "status": got.status}
    if not got.ok:
        doc["error"] = got.error
        return doc
    text = got.data.decode("utf-8", "replace")
    doc["saved"] = crawl.save(f"docs/{slug(node['path'])}/{kind}", got.data)
    doc["sha256"] = hashlib.sha256(got.data).hexdigest()
    md = parse_markdown(text)
    doc["words"] = md["words"]
    doc["headings"] = md["headings"]
    doc["bare_urls"] = md["bare_urls"][:30]
    doc["numeric_claims"] = numeric_claims(md["prose"])
    doc["code_blocks"] = [
        {"lang": b.lang or "(none)", "line": b.line, "lines": b.code.count("\n") + 1, "followed_by": b.after[:200]}
        for b in md["blocks"]
    ]
    doc["unit_lines"] = [{"line": n, "text": line.strip()[:300]} for n, line in md["prose"] if UNIT_RE.search(line)][:30]
    doc["_blocks"] = md["blocks"]
    if sql_base := documented_sql_base(md["prose"]):
        doc["sql_base"], doc["sql_base_line"] = sql_base
    doc["_claim_checks"] = [{"line": c["line"], "sql": sql} for c in md["comments"] if (sql := claim_sql(c["text"]))]
    doc["links"] = []
    for link in md["links"] + [{"text": "(image)", "href": h} for h in md["images"]]:
        href = link["href"]
        if href.startswith("#"):
            continue
        target = resolve(ref, href)
        doc["links"].append({"text": link["text"][:80], "href": href, "target": target})
        crawl.note_link(target, f"{node['path'] or '.'}/{kind}")
    return doc


def crawl_node(crawl: Crawl, ref: str, depth: int = 0) -> None:
    if len(crawl.nodes) >= crawl.max_nodes:
        crawl.errors.append({"href": ref, "error": f"node limit {crawl.max_nodes} reached, not crawled"})
        return
    obj, err = load_json(ref)
    if obj is None:
        crawl.errors.append({"href": ref, "error": err})
        return
    obj, malformed = well_formed(obj)
    path = node_rel_path(crawl.root, ref)
    node: dict = {
        "path": path,
        "href": ref,
        "type": obj.get("type"),
        "id": obj.get("id"),
        "title": obj.get("title"),
        "description": obj.get("description"),
        "description_words": len(re.findall(r"\b\w+\b", obj.get("description") or "")),
        "description_bare_urls": BARE_URL_RE.findall(MD_LINK_RE.sub(r"\1", obj.get("description") or ""))[:20],
        "license": obj.get("license"),
        "updated": obj.get("updated"),
        "stac_extensions": obj.get("stac_extensions") or [],
        "keywords": obj.get("keywords") or [],
        **({"facts_errors": malformed} if malformed else {}),
        "providers": [{"name": p.get("name"), "roles": p.get("roles"), "url": p.get("url"), "email": p.get("email")} for p in obj.get("providers") or []],
    }
    links = obj.get("links") or []
    node["links"] = [
        {k: l.get(k) for k in ("rel", "href", "type", "title", "hreflang") if l.get(k) is not None}
        for l in links
        if l.get("rel") not in ("child", "item")
    ]
    node["child_count"] = sum(1 for l in links if l.get("rel") == "child")
    node["item_link_count"] = sum(1 for l in links if l.get("rel") == "item")
    for l in links:
        href = l.get("href")
        if not href or l.get("rel") in ("child", "item", "root", "parent", "self", "collection"):
            continue
        crawl.note_link(resolve(ref, href), f"{path or '.'}/links[{l.get('rel')}]")
    if obj.get("description"):
        for t, h in MD_LINK_RE.findall(obj["description"]):
            crawl.note_link(resolve(ref, h), f"{path or '.'}/description")

    for rel, kind in (("describedby", "README.md"), ("agents", "AGENTS.md")):
        link = next((l for l in links if l.get("rel") == rel and str(l.get("type", "")).startswith("text/markdown")), None)
        link = link or next((l for l in links if l.get("rel") == rel), None)
        node[kind] = collect_doc(crawl, node, resolve(ref, link["href"]), kind, rel) if link else None

    present = {l.get("rel") for l in links if l.get("rel") != "alternate" or l.get("type") == "text/html"}
    node["navigation_links_missing"] = [rel for rel in ("alternate", "vcs", "issues", "about") if rel not in present]
    prose = [h for _, h in MD_LINK_RE.findall(obj.get("description") or "")]
    prose += [l["href"] for l in (node["README.md"] or {}).get("links", [])]
    node["raw_host_links"] = sorted({h for h in prose if RAW_PAGE_RE.match(h)})[:20]
    if obj.get("type") == "Collection":
        crawl.collections.append((node, obj, ref))
    crawl.nodes.append(node)

    for l in links:
        if l.get("rel") == "child" and l.get("href"):
            crawl_node(crawl, resolve(ref, l["href"]), depth + 1)


def read_archive(target: str, timeout: float) -> dict:
    got = fetch_range(target, 0, 127, timeout)
    header = pmtiles_header(got.data) if got.ok else None
    entry = {"fetched": got.ok, "status": got.status, "error": got.error if not got.ok else (None if header else "not a PMTiles v3 header"), "header": header}
    if header and header["tile_type"] == "mvt":
        entry["vector"] = pmtiles_layers(target, got.data, timeout)
    return entry


def collection_facts(crawl: Crawl, node: dict, obj: dict, ref: str) -> None:
    """Add the facts of one collection. An error costs the facts of this collection only."""
    try:
        read_collection(crawl, node, obj, ref)
    except Exception as exc:
        node.setdefault("facts_errors", []).append(f"the collector stopped with {type(exc).__name__}: {exc}"[:300])


def read_collection(crawl: Crawl, node: dict, obj: dict, ref: str) -> None:
    assets = obj.get("assets") or {}
    node["assets"] = [
        {"key": k, "roles": a.get("roles") or [], "type": a.get("type"), "href": a.get("href"), "title": a.get("title"), "file:size": a.get("file:size")}
        for k, a in assets.items()
    ]
    for a in assets.values():
        if a.get("href"):
            crawl.note_link(resolve(ref, a["href"]), f"{node['path']}/assets")
    cols = obj.get("table:columns") or []
    node["table_columns"] = {
        "count": len(cols),
        "described": sum(1 for c in cols if (c.get("description") or "").strip()),
        "undescribed": [c.get("name") for c in cols if not (c.get("description") or "").strip()],
    }
    node["table_row_count"] = obj.get("table:row_count")
    node["partition_glob"] = obj.get("partition:glob")

    thumb_key = next((k for k, a in assets.items() if "thumbnail" in (a.get("roles") or [])), None)
    if thumb_key:
        target = resolve(ref, assets[thumb_key]["href"])
        got = fetch(target, crawl.timeout)
        thumb: dict = {"key": thumb_key, "href": target, "fetched": got.ok, "status": got.status}
        if got.ok:
            ext = os.path.splitext(urllib.parse.urlparse(target).path)[1] or ".img"
            thumb["saved"] = crawl.save(f"thumbnails/{slug(node['path'])}{ext}", got.data)
            thumb["sha256"] = hashlib.sha256(got.data).hexdigest()
            thumb.update(image_facts(got.data))
        else:
            thumb["error"] = got.error
        node["thumbnail"] = thumb
    else:
        node["thumbnail"] = None

    styles = []
    parsed_styles: list[tuple[str, str, dict]] = []
    for k, a in assets.items():
        roles = a.get("roles") or []
        if "style" not in roles:
            continue
        target = resolve(ref, a["href"])
        style_obj, err = load_json(target)
        entry: dict = {"key": k, "title": a.get("title"), "default": "default" in roles, "href": target}
        if style_obj is None:
            entry["error"] = err
        else:
            try:
                entry.update(style_facts(style_obj))
                parsed_styles.append((k, target, style_obj))
            except (TypeError, AttributeError, ValueError, KeyError, IndexError) as exc:
                entry["error"] = f"malformed style: {type(exc).__name__}: {exc}"
        styles.append(entry)
    node["styles"] = styles

    seen_tiles: dict[str, dict] = {}

    def archive(target: str) -> dict:
        if target not in seen_tiles:
            seen_tiles[target] = read_archive(target, crawl.timeout)
        return seen_tiles[target]

    # Check tile availability at full extent.
    pm = next((l for l in obj.get("links") or [] if l.get("rel") == "pmtiles" and l.get("href")), None)
    if pm:
        target = resolve(ref, pm["href"])
        tiles = archive(target)
        header = tiles["header"]
        bbox = ((obj.get("extent") or {}).get("spatial") or {}).get("bbox") or [[]]
        fit = full_extent_zoom(bbox[0])
        node["pmtiles"] = {
            "href": target,
            **tiles,
            "full_extent_zoom": fit,
            "starts_above_full_extent": bool(header and fit is not None and header["min_zoom"] > fit),
        }
    else:
        node["pmtiles"] = None

    sources = data_sources(obj, ref)
    data = sources[0] if sources else None
    node["data_source"] = data
    columns = {source: source_columns(crawl, source, ref) for source in sources}
    geo = {source: geometry_facts(crawl, source, ref) for source in sources}
    if data:
        node.update(parquet_rows(crawl, data, ref))
        node["legend_checks"] = legend_checks(crawl, styles, columns, ref)
    geometry_types = [t for g in geo.values() for t in g.get("geometry_types", [])]
    known = {c["name"] for c in cols if c.get("name")}.union(*(c.get("columns", {}) for c in columns.values()))
    node["style_checks"] = [
        {"style": key, **found} for key, target, style in parsed_styles for found in style_checks(style, target, archive, known, geometry_types)
    ]
    main = next((source for source, g in geo.items() if g.get("column")), None)
    node["robust_extent"] = robust_extent(crawl, obj, main, columns[main].get("columns", {}), geo[main], ref) if main else None
    if not main and (unread := next((g["error"] for g in geo.values() if g.get("error")), None)):
        node["robust_extent"] = {"not_checked": f"a data file could not be read: {unread}"}
    mirror = next((resolve(ref, a["href"]) for a in assets.values() if "collection-mirror" in (a.get("roles") or []) and a.get("href")), None)
    node["items"] = item_facts(crawl, node, mirror, ref)
    node["plausibility"] = plausibility(crawl, obj, mirror, ref)
    node["declared_units"] = declared_units(obj)


def parquet_rows(crawl: Crawl, source: str, ref: str) -> dict:
    res = query(f"SELECT sum(num_rows) AS n FROM parquet_file_metadata({sql_str(source)})", crawl.timeout)
    count = res["rows"][0][0] if res.get("ok") and res.get("rows") else None
    out: dict = {"parquet_row_count": int(count) if count not in (None, "None") else None}
    if not res.get("ok"):
        out["parquet_row_count_error"] = res.get("error")
    return out


def geometry_facts(crawl: Crawl, source: str, ref: str) -> dict:
    """Read the main geometry column, its types, and its CRS from GeoParquet metadata."""
    q = f"""
        WITH g AS (SELECT decode(value)::JSON AS j FROM parquet_kv_metadata({sql_str(source)}) WHERE decode(key) = 'geo' LIMIT 1),
             c AS (SELECT j->>'primary_column' AS name, json_extract(j->'columns', j->>'primary_column') AS col FROM g)
        SELECT name, col->>'$.geometry_types', coalesce(json_type(col, '$.crs'), 'ABSENT'), (col->>'$.crs.id.authority') || ':' || (col->>'$.crs.id.code') FROM c
    """
    res = query(q, crawl.timeout)
    if not res.get("ok"):
        return {"error": res.get("error")}
    if not res.get("rows") or res["rows"][0][0] == "None":
        return {}
    name, types, crs_kind, crs = res["rows"][0]
    try:
        kinds = json.loads(types)
    except ValueError:
        kinds = None
    # GeoParquet reads a missing `crs` as longitude and latitude.
    return {"column": name, "geometry_types": kinds or [], "crs": "OGC:CRS84" if crs_kind == "ABSENT" else (None if crs == "None" else crs)}


# What each layer type can draw. Symbol, circle, and heatmap layers accept any geometry.
DRAWABLE = {"fill": ("Polygon",), "fill-extrusion": ("Polygon",), "line": ("LineString", "Polygon")}


def read_properties(node, found: set[str]) -> None:
    """Collect the properties that `get` and `has` read from the feature."""
    if isinstance(node, dict):
        node = list(node.values())
    elif isinstance(node, list) and node[:1] == ["literal"]:
        return
    elif isinstance(node, list) and len(node) == 2 and node[0] in ("get", "has") and isinstance(node[1], str):
        found.add(node[1])
        return
    if isinstance(node, list):
        for child in node:
            read_properties(child, found)


def style_checks(style: dict, style_ref: str, archive, columns: set[str], geometry_types: list[str]) -> list[dict]:
    """Find style layers that the tiles cannot serve."""
    out: list[dict] = []
    layers = style.get("layers") or []
    for name, source in (style.get("sources") or {}).items():
        url = str(source.get("url") or "") if isinstance(source, dict) else ""
        if not url.startswith("pmtiles://"):
            continue
        used = [layer for layer in layers if layer.get("source") == name]
        ids = [layer.get("id") for layer in used]
        target = resolve(style_ref, url.removeprefix("pmtiles://"))
        tiles = archive(target)
        if not tiles["header"]:
            # Only a missing file, or a file of another kind, is a fault of the catalog.
            kind = {"check": "tiles-unreadable"} if tiles["fetched"] or tiles["status"] in (404, 410, 416) else {"not_checked": "the server did not give the tiles"}
            out.append({**kind, "layers": ids, "detail": f"{target}: {tiles['error']}"})
            continue
        top = tiles["header"]["max_zoom"]
        if isinstance(source.get("maxzoom"), (int, float)) and source["maxzoom"] > top:
            out.append({"check": "maxzoom-above-archive", "layers": ids, "detail": f"source {name} declares maxzoom {source['maxzoom']}, the archive stops at {top}"})
        fields = (tiles.get("vector") or {}).get("layers")
        if fields is None:
            if "vector" in tiles:
                out.append({"not_checked": "the layer list of the tiles cannot be read", "layers": ids, "detail": f"{target}: {tiles['vector']['error']}"})
            continue
        for layer in used:
            wanted = layer.get("source-layer")
            if wanted not in fields:
                out.append({"check": "source-layer-missing", "layers": [layer.get("id")], "detail": f"{wanted!r} is not one of {sorted(fields)[:20]}"})
                continue
            read: set[str] = set()
            read_properties([layer.get("filter"), layer.get("paint"), layer.get("layout")], read)
            # Some tools leave the field list empty. Then only the data can answer.
            for prop in sorted(read - set(fields[wanted] or columns or read)):
                out.append({"check": "field-missing", "layers": [layer.get("id")], "field": prop, "in_table_columns": prop in columns, "detail": f"the tiles have no field {prop!r}"})
            can_draw = DRAWABLE.get(layer.get("type"))
            if can_draw and geometry_types and not any(kind in t or "Collection" in t for t in geometry_types for kind in can_draw):
                out.append({"check": "geometry-not-drawable", "layers": [layer.get("id")], "detail": f"a {layer['type']} layer cannot draw {sorted(set(geometry_types))}"})
    return out


def plausibility(crawl: Crawl, obj: dict, mirror: str | None, ref: str) -> dict:
    """Report metadata values that are valid but unlikely."""
    extent = obj.get("extent") or {}
    box = ((extent.get("spatial") or {}).get("bbox") or [[]])[0]
    half = len(box) // 2
    starts = [str(i[0]) for i in (extent.get("temporal") or {}).get("interval") or [] if i and i[0]]
    early = [d for d in starts if (year := re.match(r"-?\d{4,}", d)) and int(year.group(0)) < 1800]
    out: dict = {"world_bbox": [*box[:2], *box[half : half + 2]] == [-180, -90, 180, 90], "temporal_start_before_1800": early[0] if early else None}
    if early and mirror:
        names = source_columns(crawl, mirror, ref).get("columns", {})
        dates = [f"TRY_CAST({c} AS TIMESTAMP)" for c in ("start_datetime", "datetime") if c in names]
        if dates and "id" in names:
            q = f"SELECT id FROM read_parquet({sql_str(mirror)}) WHERE coalesce({', '.join(dates)}) < TIMESTAMP '1800-01-01' ORDER BY id LIMIT 20"
            res = query(q, crawl.timeout)
            out["items_before_1800"] = [row[0] for row in res["rows"]] if res.get("ok") else {"error": res.get("error")}
    gsd = (obj.get("summaries") or {}).get("gsd")
    values = [gsd.get("minimum"), gsd.get("maximum")] if isinstance(gsd, dict) else gsd if isinstance(gsd, list) else []
    values = [v for v in values if isinstance(v, (int, float)) and v > 0]
    out["gsd_span"] = round(max(values) / min(values), 1) if values else None
    return out


SAMPLE_ABOVE = 5_000_000


def robust_extent(crawl: Crawl, obj: dict, source: str, columns: dict, geo: dict, ref: str) -> dict:
    """Compare the declared bbox with the box that holds most feature centers, in degrees."""
    if not geo.get("crs"):
        return {"not_checked": "the data does not name its CRS"}
    bbox_type = columns.get("bbox", "")
    if all(f"{k} " in bbox_type for k in ("xmin", "ymin", "xmax", "ymax")):
        x, y = "(bbox.xmin + bbox.xmax) / 2", "(bbox.ymin + bbox.ymax) / 2"
    else:
        x, y = (f"{f}(ST_Centroid({sql_name(geo['column'])}))" for f in ("ST_X", "ST_Y"))
    rows = parquet_rows(crawl, source, ref)["parquet_row_count"]
    percent = min(100.0, 100 * SAMPLE_ABOVE / rows) if rows else 100.0
    sample = f" TABLESAMPLE system({percent:.4f}%)" if percent < 100 else ""
    q = f"""
        WITH c AS (SELECT * FROM (SELECT {x} AS x, {y} AS y FROM read_parquet({sql_str(source)}){sample}) WHERE isfinite(x) AND isfinite(y)),
             q AS (SELECT quantile_cont(x, [0.01, 0.99]) AS qx, quantile_cont(y, [0.01, 0.99]) AS qy FROM c),
             b AS (SELECT qx[1] AS x1, qy[1] AS y1, qx[2] AS x2, qy[2] AS y2 FROM q)
        SELECT count(*), any_value(x1), any_value(y1), any_value(x2), any_value(y2),
               count(*) FILTER (far),
               array_to_string(list(printf('%.6f %.6f', x, y) ORDER BY x, y) FILTER (far)[:4], ';')
        FROM (SELECT *, (x < 2 * x1 - x2 OR x > 2 * x2 - x1 OR y < 2 * y1 - y2 OR y > 2 * y2 - y1) AS far FROM c, b)
    """
    res = query(q, crawl.timeout, spatial=True)
    if not res.get("ok"):
        return {"error": res.get("error")}
    count, *corners, far, examples = res["rows"][0]
    out: dict = {"source": source, "features": int(count), "sampled": bool(sample)}
    if int(count) < 20:
        return {**out, "not_checked": "fewer than 20 features"}
    box = [float(c) for c in corners]
    points = [[float(v) for v in pair.split()] for pair in examples.split(";")] if int(far) else []
    if geo["crs"] not in ("OGC:CRS84", "EPSG:4326"):
        # A side of the box can be a curve in degrees, and a pole can be inside the box.
        steps = f"SELECT {box[0]} + ({box[2]} - {box[0]}) * i / 20 AS x, {box[1]} + ({box[3]} - {box[1]}) * j / 20 AS y FROM range(21) a(i), range(21) b(j)"
        transform = lambda x, y: f"ST_Transform(ST_Point({x}, {y}), {sql_str(geo['crs'])}, 'OGC:CRS84', always_xy := true)"
        res = query(
            f"SELECT min(ST_X(p)), min(ST_Y(p)), max(ST_X(p)), max(ST_Y(p)) FROM (SELECT {transform('x', 'y')} AS p FROM ({steps})) WHERE isfinite(ST_X(p)) AND isfinite(ST_Y(p))",
            crawl.timeout, spatial=True,
        )
        if not res.get("ok") or "None" in res["rows"][0]:
            return {**out, "error": res.get("error") or "the box has no place in degrees"}
        box = [float(c) for c in res["rows"][0]]
        if points:
            res = query(" UNION ALL ".join(f"SELECT ST_X(p), ST_Y(p) FROM (SELECT {transform(*p)} AS p)" for p in points), crawl.timeout, spatial=True)
            points = [[float(v) for v in row] for row in res["rows"]] if res.get("ok") else []
    out["box"] = [round(c, 6) for c in box]
    out["far_examples"] = [[round(v, 6) for v in p] for p in points]
    out["features_far_outside"] = int(far)
    stated = (((obj.get("extent") or {}).get("spatial") or {}).get("bbox") or [[]])[0]
    half = len(stated) // 2
    area = (box[2] - box[0]) * (box[3] - box[1])
    if half >= 2 and area > 0:
        width = stated[half] - stated[0]
        out["declared_to_robust_area"] = round((width if width >= 0 else width + 360) * (stated[half + 1] - stated[1]) / area, 1)
    return out


def item_facts(crawl: Crawl, node: dict, mirror: str | None, ref: str) -> dict | None:
    """Compare the item links with the rows of items.parquet."""
    links = node["item_link_count"]
    if not links and not mirror:
        return None
    out: dict = {"item_links": links, "mirror": mirror, "mirror_rows": None, "agree": None}
    if mirror:
        rows = parquet_rows(crawl, mirror, ref)
        out["mirror_rows"] = rows["parquet_row_count"]
        if rows.get("parquet_row_count_error"):
            out["error"] = rows["parquet_row_count_error"]
        elif node["child_count"]:
            out["not_checked"] = "the items are in child catalogs"
        else:
            out["agree"] = rows["parquet_row_count"] == links
    return out


def declared_units(obj: dict) -> list[dict]:
    """List the units and nodata values that columns and bands declare."""
    out = [{"name": c.get("name"), "unit": c["unit"]} for c in obj.get("table:columns") or [] if c.get("unit")]
    for holder in [obj, *(obj.get("assets") or {}).values(), *(obj.get("item_assets") or {}).values()]:
        for n, band in [*enumerate(holder.get("bands") or []), *enumerate(holder.get("raster:bands") or [])]:
            entry = {"name": band.get("name") or f"band {n + 1}", **{k: band[k] for k in ("unit", "nodata") if band.get(k) is not None}}
            if len(entry) > 1 and entry not in out:
                out.append(entry)
    return out[:50]


def sql_str(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def data_sources(obj: dict, ref: str) -> list[str]:
    """Return the partition glob and every Parquet data asset, main source first."""
    out: list[str] = []
    glob = obj.get("partition:glob")
    if glob and (is_url(glob) or not is_url(ref)):
        out.append(resolve(ref, glob))
    for a in (obj.get("assets") or {}).values():
        if "data" in (a.get("roles") or []) and "parquet" in str(a.get("type", "")) and a.get("href"):
            out.append(resolve(ref, a["href"]))
    return list(dict.fromkeys(out))


def source_columns(crawl: Crawl, source: str, ref: str) -> dict:
    """Return {"columns": {name: type}} or {"error": ...} for one Parquet source."""
    q = f"SELECT column_name, column_type FROM (DESCRIBE SELECT * FROM read_parquet({sql_str(source)}))"
    res = query(q, crawl.timeout, max_rows=20000)
    return {"columns": dict(res["rows"])} if res.get("ok") else {"error": res.get("error")}


def legend_checks(crawl: Crawl, styles: list[dict], sources: dict[str, dict], ref: str) -> list[dict]:
    """Compare the values that styles color with the values in the data."""
    out: list[dict] = []
    for style in styles:
        for legend in style.get("legends") or []:
            op, col, stops = legend["op"], legend["column"], legend.get("stops")
            entry: dict = {"style": style["key"], "op": op, "column": col}
            if stops is None:
                out.append({**entry, "not_checked": legend["not_checked"]})
                continue
            entry["labels" if op == "match" else "breaks"] = stops[:100]
            source = next((s for s, got in sources.items() if col in got.get("columns", {})), None)
            if source is None:
                errors = [got["error"] for got in sources.values() if got.get("error")]
                entry["not_checked"] = f"a data file could not be read: {errors[0]}" if errors else "no Parquet data asset has this column"
            else:
                entry["data"] = source
                check = match_check if op == "match" else step_check
                entry.update(check(crawl, col, stops, source, ref, legend["default"]))
            out.append(entry)
    return out


def sql_name(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def legend_value(col: str, default) -> str:
    """Write a column as the text that a style compares. Styles write 1.0 as "1"."""
    name = sql_name(col)
    text = f"CASE WHEN typeof({name}) IN ('DOUBLE', 'FLOAT') OR typeof({name}) LIKE 'DECIMAL%' THEN regexp_replace(CAST({name} AS VARCHAR), '\\.0+$', '') ELSE CAST({name} AS VARCHAR) END"
    return f"({text})" if default is None else f"coalesce({text}, {sql_str(str(default))})"


def match_check(crawl: Crawl, col: str, labels: list, source: str, ref: str, default=None) -> dict:
    """Find labels with no rows, and rows with no label."""
    texts = [lab for lab in labels if isinstance(lab, str)]
    numbers = [lab for lab in labels if isinstance(lab, (int, float)) and not isinstance(lab, bool)]
    tests = []
    if texts:
        tests.append(f"value IN ({', '.join(map(sql_str, texts))})")
    if numbers:
        tests.append(f"TRY_CAST(value AS DOUBLE) IN ({', '.join(map(str, numbers))})")
    q = (
        f"SELECT value, coalesce({' OR '.join(tests) or 'false'}, false) AS labelled, count(*) AS n, "
        f"sum(CASE WHEN labelled THEN 0 ELSE count(*) END) OVER (), sum(count(*)) OVER () "
        f"FROM (SELECT {legend_value(col, default)} AS value FROM read_parquet({sql_str(source)})) WHERE value IS NOT NULL GROUP BY 1, 2 ORDER BY labelled DESC, n DESC LIMIT 200"
    )
    res = query(q, crawl.timeout)
    if not res.get("ok"):
        return {"error": res.get("error")}
    rows = res.get("rows", [])
    labelled = {r[0] for r in rows if r[1] == "True"}
    numeric = {number(v) for v in labelled}
    fallback, total = (int(rows[0][3]), int(rows[0][4])) if rows else (0, 0)
    return {
        "labels_absent_from_data": [lab for lab in labels if (lab[:200] not in {v[:200] for v in labelled} if isinstance(lab, str) else float(lab) not in numeric)][:50],
        "values_on_fallback": [{"value": r[0], "rows": int(r[2])} for r in rows if r[1] != "True"][:20],
        "fallback_rows": fallback,
        "rows_with_value": total,
    }


def number(text: str) -> float | None:
    try:
        return float(text)
    except ValueError:
        return None


def step_check(crawl: Crawl, col: str, breaks: list, source: str, ref: str, default=None) -> dict:
    """Count the rows in each class of a step expression."""
    value = f"TRY_CAST({legend_value(col, default)} AS DOUBLE)"
    bounds = [None, *breaks, None]
    tests = [
        " AND ".join([f"{value} >= {low}"] * (low is not None) + [f"{value} < {high}"] * (high is not None))
        for low, high in zip(bounds, bounds[1:])
    ]
    counts = ", ".join(f"count(*) FILTER ({t})" for t in tests)
    res = query(f"SELECT {counts} FROM read_parquet({sql_str(source)})", crawl.timeout)
    if not res.get("ok"):
        return {"error": res.get("error")}
    classes = [{"from": low, "below": high, "rows": int(n)} for low, high, n in zip(bounds, bounds[1:], res["rows"][0])]
    return {"classes": classes, "empty_step_classes": [c for c in classes if not c["rows"]]}


# ------------------------------------------------------------- repo facts


def repo_facts(repo: Path, root_vcs: str | None) -> dict:
    import yaml

    facts: dict = {"path": str(repo), "exists": repo.is_dir()}
    if not repo.is_dir():
        return facts

    def git(*args: str) -> str | None:
        try:
            proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            return None
        return proc.stdout.strip() if proc.returncode == 0 else None

    facts["is_git"] = git("rev-parse", "--is-inside-work-tree") == "true"
    if facts["is_git"]:
        facts["head"] = git("rev-parse", "HEAD")
        facts["last_commit_date"] = git("log", "-1", "--format=%cI")
        facts["commit_count"] = int(git("rev-list", "--count", "HEAD") or 0)
        remotes = (git("remote", "-v") or "").splitlines()
        facts["remotes"] = sorted({r.split()[1] for r in remotes if len(r.split()) >= 2})
        if root_vcs:
            norm = lambda u: re.sub(r"(\.git)?/?$", "", re.sub(r"^git@([^:]+):", r"https://\1/", u)).lower()
            facts["vcs_link_matches_remote"] = any(norm(r) == norm(root_vcs) for r in facts["remotes"])
        tracked = (git("ls-files") or "").splitlines()
        facts["tracked_file_count"] = len(tracked)
        heavy = [f for f in tracked if f.lower().endswith((".parquet", ".pmtiles", ".tif", ".tiff", ".zip", ".gpkg", ".shp", ".laz", ".copc.laz"))]
        facts["tracked_data_files"] = heavy[:30]
        facts["tracked_data_file_count"] = len(heavy)
        facts["top_level"] = sorted({f.split("/", 1)[0] + ("/" if "/" in f else "") for f in tracked})

    workflows = []
    wf_dir = repo / ".github" / "workflows"
    for wf in sorted(list(wf_dir.glob("*.yml")) + list(wf_dir.glob("*.yaml"))) if wf_dir.is_dir() else []:
        text = wf.read_text(encoding="utf-8", errors="replace")
        entry: dict = {"file": str(wf.relative_to(repo))}
        try:
            data = yaml.safe_load(text) or {}
            on = data.get(True, data.get("on"))  # PyYAML reads the key `on` as True
            entry["triggers"] = sorted(on) if isinstance(on, dict) else ([on] if isinstance(on, str) else list(on or []))
        except yaml.YAMLError as exc:
            entry["parse_error"] = str(exc)[:200]
        entry["runs_rashid"] = bool(re.search(r"\brashid\b", text))
        entry["runs_portolan_check"] = bool(re.search(r"portolan\s+check", text))
        entry["runs_stac_check"] = bool(re.search(r"stac[-_]check|stac-validator|stac-node-validator", text))
        entry["calls_test_runner"] = bool(re.search(r"\b(pytest|run_all\.py|npm test|make test)\b", text))
        entry["scheduled"] = "schedule" in (entry.get("triggers") or [])
        entry["text"] = text[:4000]
        workflows.append(entry)
    facts["workflows"] = workflows
    facts["other_ci"] = [p for p in (".gitlab-ci.yml", ".circleci/config.yml", "azure-pipelines.yml", ".woodpecker.yml") if (repo / p).exists()]
    tests_dir = repo / "tests"
    facts["tests"] = sorted(str(p.relative_to(repo)) for p in tests_dir.rglob("*") if p.is_file())[:50] if tests_dir.is_dir() else []
    facts["tests_mention_rashid"] = any(
        "rashid" in (repo / t).read_text(encoding="utf-8", errors="replace") for t in facts["tests"] if t.endswith(".py")
    )
    # Find candidate docs tests for the grader to inspect.
    facts["tests_run_doc_queries"] = sorted(
        t for t in facts["tests"]
        if t.endswith(".py")
        and re.search(r"\.md\b|README|AGENTS", (text := (repo / t).read_text(encoding="utf-8", errors="replace")))
        and re.search(r"duckdb|```sql|read_parquet", text, re.I)
    )
    facts["ci_checks_docs_on_schedule"] = any(
        w["scheduled"] and (any(Path(t).name in w["text"] for t in facts["tests_run_doc_queries"]) or (w["calls_test_runner"] and facts["tests_run_doc_queries"]))
        for w in workflows
    )
    facts["ci_validates_on_pull_request"] = any(
        "pull_request" in (w.get("triggers") or []) and (w["runs_rashid"] or w["runs_portolan_check"] or (w["calls_test_runner"] and facts["tests_mention_rashid"]))
        for w in workflows
    )
    for w in workflows:
        w.pop("text", None)
    facts["publish_config"] = [p for p in ("catalog.publish.yaml", "catalog.publish.yml") if (repo / p).exists()]
    return facts


# --------------------------------------------------------------- the rest


class OutOfTime(Exception):
    pass


def equal_characters(a: str, b: str, deadline: float, shortest: int = 40) -> int:
    """Count the characters that difflib would match between two texts.

    difflib alone needs minutes for two long tables. So find long runs of equal
    words first, and give only the short text between them to difflib.
    """
    from rapidfuzz.distance import LCSseq

    if time.time() > deadline:
        raise OutOfTime
    if len(a) * len(b) <= 1_000_000:
        return sum(block.size for block in difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks())
    words_a, words_b = a.split(" "), b.split(" ")
    numbers: dict[str, int] = {}
    ids_a, ids_b = ([numbers.setdefault(w, len(numbers)) for w in words] for words in (words_a, words_b))
    runs = []
    for op in LCSseq.opcodes(ids_a, ids_b):
        size = sum(len(w) + 1 for w in words_a[op.src_start : op.src_end]) - 1
        if op.tag == "equal" and size >= shortest:
            runs.append((op.src_start, op.src_end, op.dest_start, op.dest_end, size))
    if not runs:
        return equal_characters(a, b, deadline, shortest // 2) if shortest > 8 else 0
    total = at_a = at_b = 0
    for start_a, end_a, start_b, end_b, size in [*runs, (len(words_a), len(words_a), len(words_b), len(words_b), 0)]:
        gap_a, gap_b = " ".join(words_a[at_a:start_a]), " ".join(words_b[at_b:start_b])
        # Count the spaces next to the runs too.
        inside, before_run = at_a > 0 and at_b > 0, size > 0
        if gap_a and gap_b:
            total += equal_characters(gap_a, gap_b, deadline, shortest) + inside + before_run
        else:
            total += inside and before_run
        total += size
        at_a, at_b = end_a, end_b
    return total


# Above these sizes one step takes too much time or memory.
MAX_WORD_PAIRS = 2_000_000_000
MAX_CHARACTER_PAIRS = 60_000_000_000


def similarity(nodes: list[dict], kind: str, budget: float = 60) -> tuple[list[dict], dict]:
    """Find collections with similar docs, and say how much was compared.

    The ratio is the share of equal characters. Compare in a fixed random order,
    and stop after `budget` seconds. A large catalog then gives a spread sample
    instead of its first collections.
    """
    from rapidfuzz.distance import Indel

    texts: dict[str, str] = {}
    for n in nodes:
        doc = n.get(kind)
        if n.get("type") != "Collection" or not doc or not doc.get("saved"):
            continue
        text = (OUT_DIR / doc["saved"]).read_text(encoding="utf-8", errors="replace")
        for token in filter(None, [n.get("title"), n.get("id"), (n.get("id") or "").split("/")[-1]]):
            text = text.replace(token, "<NAME>")
        texts[n["path"]] = " ".join(text.split())
    order = list(itertools.combinations(texts, 2))
    random.Random(0).shuffle(order)
    found: list[dict] = []
    compared = too_large = 0
    deadline = time.time() + budget
    for a, b in order:
        if time.time() > deadline:
            break
        one, two = texts[a], texts[b]
        if len(one) * len(two) > MAX_CHARACTER_PAIRS or (one.count(" ") + 1) * (two.count(" ") + 1) > MAX_WORD_PAIRS:
            too_large += 1
            continue
        # The longest common subsequence gives an upper bound for the ratio.
        if one != two and Indel.normalized_similarity(one, two, score_cutoff=0.6) < 0.6:
            compared += 1
            continue
        try:
            ratio = 1.0 if one == two else 2 * equal_characters(one, two, deadline) / (len(one) + len(two))
        except OutOfTime:
            break
        compared += 1
        if ratio >= 0.6:
            found.append({"a": a, "b": b, "ratio": round(min(ratio, 1.0), 3)})
    found.sort(key=lambda p: (-p["ratio"], p["a"], p["b"]))
    return found[:40], {"documents": len(texts), "pairs": len(order), "pairs_compared": compared, "pairs_similar": len(found), **({"pairs_too_large": too_large} if too_large else {})}


def registry_urls(data: bytes) -> set[str]:
    """Read catalog URLs from current and legacy registry exports."""
    doc = json.loads(data)
    links = [link for link in doc.get("links", []) if link.get("rel") == "child" and link.get("href")]
    urls = {link["href"] for link in links if link.get("portolan_registry:status") != "removed"}
    if not links:
        urls = set(re.findall(r'"url"\s*:\s*"([^"]+)"', data.decode("utf-8", "replace")))
    return {u.rstrip("/") for u in urls}


def run_rashid(rashid_cmd: list[str], catalog: str, data: bool, timeout: int) -> dict:
    cmd = [*rashid_cmd, "check", "--json", "--all"]
    if not data:
        cmd.append("--no-data")
    cmd.append(catalog)
    out: dict = {"command": " ".join(cmd)}
    try:
        version = subprocess.run([*rashid_cmd, "--version"], capture_output=True, text=True, timeout=300)
        out["version"] = version.stdout.strip() or version.stderr.strip()[-200:]
        found = re.search(r"\d+\.\d+\.\d+", out["version"])
        pinned = RASHID.split("==")[1]
        out["version_differs"] = found.group(0) != pinned if found else None
        if out["version_differs"]:
            print(f"WARNING: this run uses rashid {found.group(0)}. The skill describes {pinned}, so the rules can differ.", file=sys.stderr)
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as exc:
        out["error"] = f"rashid not found: {exc}"
        return out
    except subprocess.TimeoutExpired:
        out["error"] = f"rashid timed out after {timeout}s"
        return out
    try:
        report = json.loads(proc.stdout)
    except ValueError:
        out["error"] = (proc.stderr or proc.stdout).strip()[-1000:]
        return out
    out.update(
        passed=report.get("passed"),
        files_checked=report.get("files_checked"),
        error_count=report.get("error_count"),
        warning_count=report.get("warning_count"),
        info_count=report.get("info_count"),
        by_rule=(report.get("summary") or {}).get("by_rule", []),
        findings=report.get("findings", [])[:300],
    )
    return out


def default_rashid() -> list[str]:
    if not shutil.which("rashid") and shutil.which("uvx"):
        return ["uvx", "--quiet", RASHID]
    return ["rashid"]


PYTHON_LANGS = {"python", "py", "python3", "ipython", "pycon"}
SHELL_LANGS = {"bash", "sh", "shell", "zsh", "console"}


SQL_SETUP_RE = re.compile(r"^\s*(INSTALL|LOAD|SET|CREATE\s+(OR\s+REPLACE\s+)?(PERSISTENT\s+)?SECRET)\b", re.IGNORECASE)


def sql_setup_statements(code: str) -> list[str]:
    """Extract SQL setup statements."""
    text = "\n".join(re.sub(r"--.*$", "", line) for line in code.splitlines())
    return [stmt.strip() + ";" for stmt in text.split(";") if SQL_SETUP_RE.match(stmt)]


def run_doc_code(crawl: Crawl, max_blocks: int, timeout: int, shell: bool) -> list[dict]:
    """Run SQL and Python blocks, plus shell blocks when enabled.

    Retry failed blocks with earlier Python blocks or SQL setup statements.
    """
    results: list[dict] = []
    for n in crawl.nodes:
        for kind in ("README.md", "AGENTS.md"):
            doc = n.get(kind)
            if not doc or not doc.get("_blocks"):
                continue
            earlier: list[str] = []
            sql_setup: list[tuple[str, str | None]] = []
            for b in doc["_blocks"]:
                lang = b.lang or "(none)"
                if lang in SQL_LANGS:
                    runner = "sql"
                elif lang in PYTHON_LANGS:
                    runner = "python"
                elif lang in SHELL_LANGS and shell:
                    runner = "shell"
                else:
                    continue
                base = {"node": n["path"] or ".", "doc": kind, "line": b.line, "lang": lang,
                        "code": b.code[:2000], "followed_by": b.after[:200]}
                note_place(f"{base['node']}/{kind}:{b.line}")
                if len(results) >= max_blocks:
                    results.append({**base, "ok": None, "error": f"not run, over the {max_blocks}-block limit"})
                    continue
                if runner == "sql":
                    sql_base = doc.get("sql_base") if b.line >= doc.get("sql_base_line", 0) else None
                    res = run_sql(b.code, doc["href"], crawl.local_root, timeout, sql_base=sql_base)
                    if not res.get("ok") and sql_setup:
                        setup = []
                        earlier_paths = []
                        for stmt, stmt_base in sql_setup:
                            # A setup statement above the URL instruction keeps its own base.
                            if stmt_base != sql_base:
                                stmt, paths = prepare_sql(stmt, doc["href"], stmt_base, absolute_local=True)
                                earlier_paths.extend(paths)
                            setup.append(stmt)
                        again = run_sql("\n".join([*setup, b.code]), doc["href"], crawl.local_root, timeout, sql_base=sql_base)
                        if again.get("ok"):
                            again["ran_after_earlier_blocks"] = len(sql_setup)
                            if earlier_paths:
                                again["relative_paths_resolved"] = list(dict.fromkeys([*earlier_paths, *again.get("relative_paths_resolved", [])]))
                            res = again
                    sql_setup.extend((stmt, sql_base) for stmt in sql_setup_statements(b.code))
                    if same := identical_totals(res):
                        res["identical_totals"] = same
                elif runner == "python":
                    res = run_python(b.code, doc["href"], crawl.local_root, timeout)
                    if not res["ok"] and earlier and "NameError" in (res.get("stderr") or ""):
                        again = run_python("\n\n".join([*earlier, b.code]), doc["href"], crawl.local_root, timeout)
                        again["ran_after_earlier_blocks"] = len(earlier)
                        res = again
                    earlier.append(b.code)
                else:
                    res = run_shell(b.code, doc["href"], crawl.local_root, timeout)
                results.append({**base, **res})
    return results


def run_claim_checks(crawl: Crawl, max_blocks: int, timeout: int) -> list[dict]:
    """Run claim queries; returned rows disprove the claim."""
    results = []
    for n in crawl.nodes:
        for kind in ("README.md", "AGENTS.md"):
            doc = n.get(kind) or {}
            for c in doc.get("_claim_checks") or []:
                if len(results) >= max_blocks:
                    results.append({"node": n["path"] or ".", "doc": kind, "line": c["line"], "ok": None, "error": "not run, over the limit"})
                    continue
                note_place(f"{n['path'] or '.'}/{kind}:{c['line']}")
                sql_base = doc.get("sql_base") if c["line"] >= doc.get("sql_base_line", 0) else None
                res = run_sql(c["sql"], doc["href"], crawl.local_root, timeout, spatial=bool(SPATIAL_RE.search(c["sql"])), sql_base=sql_base)
                res["claim_holds"] = (not res.get("rows")) if res.get("ok") else None
                results.append({"node": n["path"] or ".", "doc": kind, "line": c["line"], "sql": c["sql"][:2000], **res})
    return results


def tool_versions() -> dict:
    import duckdb

    return {"python": sys.version.split()[0], "duckdb": duckdb.__version__}


OUT_DIR = Path(".")


def main(argv: list[str] | None = None) -> int:
    global OUT_DIR, BASE_URL, LOCAL_ROOT, CATALOG_COPY, CATALOG_COPY_ERROR
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("catalog", help="root catalog.json URL or local catalog directory")
    ap.add_argument("--out", required=True, type=Path, help="directory for facts.json and source files")
    ap.add_argument("--repo", type=Path, help="catalog source checkout")
    ap.add_argument("--base-url", help="address a local catalog will have; URLs under it are read from the local files")
    ap.add_argument("--rashid", default=None, help="command that runs rashid (default: rashid on PATH, else the version that the skill describes, with uvx)")
    ap.add_argument("--no-rashid", action="store_true", help="skip rashid")
    ap.add_argument("--rashid-data", action="store_true", help="let rashid read every asset (slow on large catalogs)")
    ap.add_argument("--no-code", action="store_true", help="skip documentation code")
    ap.add_argument("--run-shell", action="store_true", help="also run shell blocks")
    ap.add_argument("--registry-submission", action="store_true", help="mark as a registry submission and skip registration lookup")
    ap.add_argument("--no-links", action="store_true", help="skip link checks")
    ap.add_argument("--no-registry", action="store_true", help="skip registration lookup")
    ap.add_argument("--max-blocks", type=int, default=80, help="limit for code blocks and for claim checks")
    ap.add_argument("--max-links", type=int, default=600)
    ap.add_argument("--max-nodes", type=int, default=400)
    ap.add_argument("--timeout", type=int, default=120, help="seconds per query or fetch")
    ap.add_argument("--rashid-timeout", type=int, default=None, help="seconds for the rashid run (default: 10 times --timeout)")
    args = ap.parse_args(argv)

    started = time.time()
    OUT_DIR = args.out.resolve()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    catalog = args.catalog
    local_root = None
    if not is_url(catalog):
        p = Path(catalog).resolve()
        root_file = p if p.name == "catalog.json" else p / "catalog.json"
        local_root = str(root_file.parent)
        catalog = str(root_file)
    if args.base_url and not local_root:
        ap.error("--base-url needs a local catalog directory")
    LOCAL_ROOT = local_root or ""
    CATALOG_COPY = None
    CATALOG_COPY_ERROR = None
    BASE_URL = args.base_url.removesuffix("catalog.json").rstrip("/") + "/" if args.base_url else ""

    crawl = Crawl(catalog, OUT_DIR, local_root, args.timeout, args.max_nodes)
    crawl_node(crawl, catalog)
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda found: collection_facts(crawl, *found), crawl.collections))
    root = crawl.nodes[0] if crawl.nodes and crawl.nodes[0]["href"] == catalog else None

    facts: dict = {
        "schema": "catalog-grader-facts/1",
        "catalog": args.catalog,
        "local": local_root is not None,
        "base_url": BASE_URL or None,
        "tools": tool_versions(),
        "collected_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "crawl_errors": crawl.errors,
    }

    if root:
        icon = next((l for l in root["links"] if l.get("rel") == "icon"), None)
        if icon:
            target = resolve(catalog, icon["href"])
            got = fetch(target, args.timeout)
            facts["icon"] = {"href": target, "fetched": got.ok, "status": got.status}
            if got.ok:
                ext = os.path.splitext(urllib.parse.urlparse(target).path)[1] or ".img"
                facts["icon"]["saved"] = crawl.save(f"icon{ext}", got.data)
                facts["icon"].update(image_facts(got.data))
        else:
            facts["icon"] = None
        rel = lambda r: next((l.get("href") for l in root["links"] if l.get("rel") == r), None)
        facts["root_links"] = {r: rel(r) for r in ("self", "vcs", "issues", "license", "via", "canonical")}

    facts["rashid"] = (
        {"skipped": True}
        if args.no_rashid
        else run_rashid(args.rashid.split() if args.rashid else default_rashid(), args.catalog if is_url(args.catalog) else local_root, args.rashid_data, args.rashid_timeout or args.timeout * 10)
    )

    if args.no_links:
        facts["links"] = {"skipped": True}
    else:
        targets = sorted(crawl.link_targets)
        checked = targets[: args.max_links]
        with concurrent.futures.ThreadPoolExecutor(16) as pool:
            results = list(pool.map(probe, checked))
            # Retry connection and server errors once.
            retry = [i for i, r in enumerate(results) if r.get("ok") is False and (r.get("status") is None or r["status"] >= 500)]
            for i, r in zip(retry, pool.map(probe, [results[i]["target"] for i in retry])):
                results[i] = r
        for r in results:
            r["cited_in"] = sorted(crawl.link_targets[r["target"]])[:10]
        refused_codes = {401, 403, 407, 429, 451}
        broken = [r for r in results if r.get("ok") is False and r.get("status") is not None and r["status"] not in refused_codes]
        refused = [r for r in results if r.get("ok") is False and r.get("status") in refused_codes]
        unreachable = [r for r in results if r.get("ok") is False and r.get("status") is None]
        external = [r for r in results if is_url(r["target"])]
        facts["links"] = {
            "total": len(targets),
            "checked": len(checked),
            "ok_count": sum(1 for r in results if r.get("ok")),
            "broken": broken,
            # A host refusal leaves the link unverified.
            "refused": refused,
            "unreachable": unreachable,
            # Widespread failures suggest a grader network problem.
            "network_suspect": bool(external) and len(unreachable) + len(refused) > 0.5 * len(external),
            "not_checked": [r for r in results if r.get("ok") is None],
        }

    facts["queries"] = [] if args.no_code else run_doc_code(crawl, args.max_blocks, args.timeout, args.run_shell)
    facts["claim_checks"] = [] if args.no_code else run_claim_checks(crawl, args.max_blocks, args.timeout)
    facts["catalog_files_changed"] = CATALOG_COPY.changed if CATALOG_COPY else []
    ran = {(q["node"], q["doc"], q["line"]) for q in facts["queries"] if q.get("ok") is not None}
    facts["code_blocks_not_run"] = [
        {"node": n["path"] or ".", "doc": kind, "lang": b.lang or "(none)", "line": b.line}
        for n in crawl.nodes
        for kind in ("README.md", "AGENTS.md")
        if n.get(kind) and n[kind].get("_blocks")
        for b in n[kind]["_blocks"]
        if (n["path"] or ".", kind, b.line) not in ran
    ]
    facts["agents_similarity"], agents_compared = similarity(crawl.nodes, "AGENTS.md")
    facts["readme_similarity"], readme_compared = similarity(crawl.nodes, "README.md")
    facts["thin_docs"] = thin_docs(crawl.nodes)
    facts["similarity_coverage"] = {"AGENTS.md": agents_compared, "README.md": readme_compared}

    if args.registry_submission:
        facts["registry"] = {"submission": True}
    elif args.no_registry or local_root:
        facts["registry"] = {"skipped": True}
    else:
        got = fetch(REGISTRY_EXPORT, args.timeout)
        if got.ok:
            try:
                urls = registry_urls(got.data)
                facts["registry"] = {"registered": args.catalog.rstrip("/") in urls, "entries": len(urls)}
            except Exception as exc:
                facts["registry"] = {"error": str(exc)}
        else:
            facts["registry"] = {"error": got.error}

    facts["repo"] = repo_facts(args.repo.resolve(), (facts.get("root_links") or {}).get("vcs")) if args.repo else None

    for n in crawl.nodes:
        for kind in ("README.md", "AGENTS.md"):
            if n.get(kind):
                n[kind].pop("_blocks", None)
                n[kind]["claim_check_count"] = len(n[kind].pop("_claim_checks", []) or [])
    facts["nodes"] = crawl.nodes
    by_image: dict[str, list[str]] = {}
    for n in crawl.nodes:
        if digest := (n.get("thumbnail") or {}).get("sha256"):
            by_image.setdefault(digest, []).append(n["path"])
    facts["shared_thumbnails"] = [{"sha256": digest, "nodes": paths} for digest, paths in by_image.items() if len(paths) > 1]
    facts["summary"] = {
        "catalogs": sum(1 for n in crawl.nodes if n["type"] == "Catalog"),
        "collections": sum(1 for n in crawl.nodes if n["type"] == "Collection"),
        "code_blocks_run": sum(1 for q in facts["queries"] if q.get("ok") is not None),
        "code_blocks_failed": sum(1 for q in facts["queries"] if q.get("ok") is False and not q.get("environment_error")),
        "code_blocks_environment_errors": sum(1 for q in facts["queries"] if q.get("environment_error")),
        "claim_checks_failed": sum(1 for q in facts["claim_checks"] if q.get("claim_holds") is False),
        "claim_checks_errored": sum(1 for q in facts["claim_checks"] if q.get("claim_holds") is None),
        "nodes_with_facts_errors": [n["path"] or "." for n in crawl.nodes if n.get("facts_errors")],
        "links_broken": len(facts["links"].get("broken", [])),
        "links_unverified": len(facts["links"].get("unreachable", [])) + len(facts["links"].get("refused", [])),
        "thumbnails_likely_blank": [n["path"] for n in crawl.nodes if (n.get("thumbnail") or {}).get("likely_blank")],
        "seconds": round(time.time() - started, 1),
    }
    (OUT_DIR / "facts.json").write_text(json.dumps(facts, indent=2, ensure_ascii=False))
    shutil.rmtree(OUT_DIR / "work", ignore_errors=True)
    print(f"wrote {OUT_DIR / 'facts.json'}")
    print(json.dumps(facts["summary"], indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
