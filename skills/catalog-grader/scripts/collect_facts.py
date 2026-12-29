#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["duckdb==2.0.0", "pillow>=10", "pyyaml>=6"]
# ///
"""Collect catalog facts and save source documents and images.

Because this collector runs SQL and Python from catalog documents, use a
disposable environment, such as a CI runner. Add --run-shell to run shell
blocks too.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import difflib
import hashlib
import io
import itertools
import json
import os
import random
import re
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

# Set by --base-url: the address the local catalog will have.
BASE_URL = ""
LOCAL_ROOT = ""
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
READ_FN_RE = re.compile(
    r"\b(read_parquet|parquet_scan|read_csv|read_csv_auto|read_json|read_json_auto|st_read|parquet_metadata|parquet_file_metadata)\s*\(\s*'([^']+)'",
    re.IGNORECASE,
)
# DuckDB also accepts quoted paths in FROM and JOIN. `IS DISTINCT FROM 'x'`
# matches without groups, because it compares a value.
SCAN_RE = re.compile(r"\bDISTINCT\s+FROM\s+'[^']*'|\b(FROM|JOIN)\s+'([^']+\.[A-Za-z0-9]+)'", re.IGNORECASE)
SQL_LANGS = {"sql", "duckdb"}
# Claim queries return rows that disprove the claim.
QUERY_START = r"(?:SELECT\b|WITH\s+(?:RECURSIVE\s+)?\"?\w+\"?\s*(?:\([^)]*\)\s*)?AS\b)"
# A label can contain "select" or "with", so look first at the start of a line
# and after a colon.
CLAIM_SQL_RES = [re.compile(rf"{before}({QUERY_START}.*)", re.I | re.S | re.M) for before in (r"(?:^|:)\s*", r"(?<![\w-])")]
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


def localize(code: str) -> str:
    """Point code at the local files behind --base-url."""
    return code.replace(BASE_URL, LOCAL_ROOT + "/") if BASE_URL else code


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
            return Fetched(False, None, error=str(exc))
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
            return Fetched(False, None, error=str(exc))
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
        return json.loads(got.data), None
    except ValueError as exc:
        return None, f"invalid JSON: {exc}"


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


def claim_sql(comment: str) -> str | None:
    """Return the query in a claim check comment, without its label."""
    for pattern in CLAIM_SQL_RES:
        if m := pattern.search(comment):
            return m.group(1)
    return None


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


def plain_column(expr) -> str | None:
    """Return the column when an expression only reads it, and does not change its value."""
    while isinstance(expr, list) and len(expr) >= 2 and expr[0] in ("to-number", "number", "to-string", "string", "coalesce"):
        expr = expr[1]
    return expr[1] if isinstance(expr, list) and len(expr) == 2 and expr[0] == "get" and isinstance(expr[1], str) else None


def style_facts(style: dict) -> dict:
    layers = style.get("layers") or []
    exprs: list = []
    walk_expressions(layers, exprs)
    driven: list[dict] = []
    match_labels: dict[str, list] = {}
    for e in exprs:
        col = get_column(e[1]) if e[0] == "match" else get_column(e)
        driven.append({"op": e[0], "column": col})
        col = plain_column(e[1]) if e[0] == "match" else None
        if col and len(e) > 3:
            labels: list = []
            for lab in e[2:-1:2]:
                labels.extend(lab if isinstance(lab, list) else [lab])
            match_labels.setdefault(col, [])
            for lab in labels:
                if lab not in match_labels[col]:
                    match_labels[col].append(lab)
    steps: list[dict] = []
    for e in exprs:
        col = plain_column(e[1]) if e[0] == "step" and len(e) > 4 else None
        breaks = e[3::2]
        if col and all(isinstance(b, (int, float)) for b in breaks) and {"column": col, "breaks": breaks} not in steps:
            steps.append({"column": col, "breaks": breaks})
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
        "match_labels": match_labels,
        "steps": steps,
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


def work_dir(doc_ref: str, local_root: str | None) -> str:
    """Create a scratch directory with links to local catalog files.

    The directories above it are copied as links too, so `../` works.
    """
    import tempfile

    base = OUT_DIR / "work"
    base.mkdir(parents=True, exist_ok=True)
    path = tempfile.mkdtemp(dir=base)
    if not local_root:
        return path
    source = local_root
    steps = Path(os.path.relpath(os.path.dirname(doc_ref), local_root)).parts
    for step in [*steps, None]:
        for name in os.listdir(source):
            if name == step:
                continue
            try:
                os.symlink(os.path.join(source, name), os.path.join(path, name))
            except OSError:
                pass
        if step:
            source, path = os.path.join(source, step), os.path.join(path, step)
            os.mkdir(path)
    return path


def classify(out: dict, text: str) -> dict:
    out["environment_error"] = bool(not out.get("ok") and ENV_ERROR_RE.search(text or ""))
    out["missing_file"] = bool(not out.get("ok") and not out["environment_error"] and MISSING_FILE_RE.search(text or ""))
    return out


def prepare_sql(code: str, doc_ref: str) -> tuple[str, list[str]]:
    """Resolve and record relative SQL paths against a published document URL."""
    rewritten: list[str] = []
    if not is_url(doc_ref):
        return localize(code), rewritten

    def fix(m: re.Match) -> str:
        path = m.group(2)
        if path is None:
            return m.group(0)
        if is_url(path) or path.startswith(("s3://", "gs://", "/")):
            return m.group(0)
        absolute = urllib.parse.urljoin(doc_ref, path)
        rewritten.append(f"{path} -> {absolute}")
        return m.group(0).replace(f"'{path}'", f"'{absolute}'")

    return SCAN_RE.sub(fix, READ_FN_RE.sub(fix, code)), rewritten


def run_sql(code: str, doc_ref: str, local_root: str | None, timeout: int, max_rows: int = 5, spatial: bool = False) -> dict:
    sql, rewritten = prepare_sql(code, doc_ref)
    cwd = work_dir(doc_ref, local_root)
    job = {"sql": sql, "search_path": cwd if local_root else "", "max_rows": max_rows, "spatial": spatial}
    try:
        proc = subprocess.run(
            [sys.executable, "-I", "-c", QUERY_RUNNER],
            input=json.dumps(job), capture_output=True, text=True, timeout=timeout, cwd=cwd,
        )
        out = next((json.loads(line) for line in reversed(proc.stdout.splitlines()) if line.startswith('{"ok"')), None)
        out = out or {"ok": False, "error": proc.stderr.strip()[-600:] or "query runner returned no result"}
    except subprocess.TimeoutExpired:
        out = {"ok": False, "error": f"timed out after {timeout}s"}
    except ValueError:
        out = {"ok": False, "error": "query runner returned no result"}
    if rewritten:
        out["relative_paths_resolved"] = rewritten
    return classify(out, out.get("error", ""))


def python_packages(code: str) -> list[str]:
    """Infer PyPI packages from imports."""
    import ast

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


def run_program(argv: list[str], cwd: str, timeout: int, extra_env: dict | None = None) -> dict:
    env = dict(os.environ, MPLBACKEND="Agg", PYTHONDONTWRITEBYTECODE="1", **(extra_env or {}))
    t0 = time.time()
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, cwd=cwd, env=env)
        out = {"ok": proc.returncode == 0, "exit_code": proc.returncode,
               "stdout": proc.stdout[-1500:], "stderr": proc.stderr[-1500:]}
    except subprocess.TimeoutExpired:
        out = {"ok": False, "error": f"timed out after {timeout}s"}
    except FileNotFoundError as exc:
        out = {"ok": False, "error": str(exc)}
    out["seconds"] = round(time.time() - t0, 2)
    return classify(out, (out.get("stderr") or "") + (out.get("error") or ""))


def run_python(code: str, doc_ref: str, local_root: str | None, timeout: int) -> dict:
    from shutil import which

    code, dropped = strip_magics(localize(code))
    packages = python_packages(code)
    cwd = work_dir(doc_ref, local_root)
    script = os.path.join(cwd, "_block.py")
    Path(script).write_text(code, encoding="utf-8")
    if which("uv"):
        argv = ["uv", "run", "--no-project", "--quiet", "--python", "3.12"]
        for pkg in packages:
            argv += ["--with", pkg]
        argv += ["python", script]
    else:
        argv = [sys.executable, script]
    out = run_program(argv, cwd, timeout)
    out["packages"] = packages
    if dropped:
        out["notebook_lines_dropped"] = dropped
    return out


def run_shell(code: str, doc_ref: str, local_root: str | None, timeout: int) -> dict:
    cwd = work_dir(doc_ref, local_root)
    script = os.path.join(cwd, "_block.sh")
    Path(script).write_text(code, encoding="utf-8")
    return run_program(["bash", "-e", script], cwd, timeout)


def query_value(sql: str, local_root: str | None, timeout: int, doc_ref: str) -> dict:
    return run_sql(sql, doc_ref, local_root, timeout, max_rows=200)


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


def collection_facts(crawl: Crawl, node: dict, obj: dict, ref: str) -> None:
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
            entry.update(style_facts(style_obj))
            parsed_styles.append((k, target, style_obj))
        styles.append(entry)
    node["styles"] = styles

    seen_tiles: dict[str, dict] = {}

    def archive(target: str) -> dict:
        if target not in seen_tiles:
            got = fetch_range(target, 0, 127, crawl.timeout)
            header = pmtiles_header(got.data) if got.ok else None
            entry = {"fetched": got.ok, "error": got.error if not got.ok else (None if header else "not a PMTiles v3 header"), "header": header}
            if header and header["tile_type"] == "mvt":
                entry["vector"] = pmtiles_layers(target, got.data, crawl.timeout)
            seen_tiles[target] = entry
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
    res = query_value(f"SELECT sum(num_rows) AS n FROM parquet_file_metadata({sql_str(source)})", crawl.local_root, crawl.timeout, ref)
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
    res = query_value(q, crawl.local_root, crawl.timeout, ref)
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
            out.append({"check": "tiles-unreadable", "layers": ids, "detail": f"{target}: {tiles['error']}"})
            continue
        top = tiles["header"]["max_zoom"]
        if isinstance(source.get("maxzoom"), (int, float)) and source["maxzoom"] > top:
            out.append({"check": "maxzoom-above-archive", "layers": ids, "detail": f"source {name} declares maxzoom {source['maxzoom']}, the archive stops at {top}"})
        fields = (tiles.get("vector") or {}).get("layers")
        if fields is None:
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
            res = query_value(q, crawl.local_root, crawl.timeout, ref)
            out["items_before_1800"] = [row[0] for row in res["rows"]] if res.get("ok") else {"error": res.get("error")}
    gsd = (obj.get("summaries") or {}).get("gsd")
    values = [gsd.get("minimum"), gsd.get("maximum")] if isinstance(gsd, dict) else gsd if isinstance(gsd, list) else []
    values = [v for v in values if isinstance(v, (int, float)) and v > 0]
    out["gsd_span"] = round(max(values) / min(values), 1) if values else None
    return out


SAMPLE_ABOVE = 5_000_000


def robust_extent(crawl: Crawl, obj: dict, source: str, columns: dict, geo: dict, ref: str) -> dict:
    """Compare the declared bbox with the box that holds most feature centers."""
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
               count(*) FILTER (x < 2 * x1 - x2 OR x > 2 * x2 - x1 OR y < 2 * y1 - y2 OR y > 2 * y2 - y1)
        FROM c, b
    """
    res = run_sql(q, ref, crawl.local_root, crawl.timeout, spatial=True)
    if not res.get("ok"):
        return {"error": res.get("error")}
    count, *corners, far = res["rows"][0]
    out: dict = {"source": source, "features": int(count), "sampled": bool(sample)}
    if int(count) < 20:
        return {**out, "not_checked": "fewer than 20 features"}
    box = [float(c) for c in corners]
    if geo["crs"] not in ("OGC:CRS84", "EPSG:4326"):
        points = " UNION ALL ".join(
            f"SELECT ST_Transform(ST_Point({cx}, {cy}), {sql_str(geo['crs'])}, 'OGC:CRS84', always_xy := true) AS p" for cx in box[::2] for cy in box[1::2]
        )
        res = run_sql(f"SELECT min(ST_X(p)), min(ST_Y(p)), max(ST_X(p)), max(ST_Y(p)) FROM ({points})", ref, crawl.local_root, crawl.timeout, spatial=True)
        if not res.get("ok"):
            return {**out, "error": res.get("error")}
        box = [float(c) for c in res["rows"][0]]
    out["box"] = [round(c, 6) for c in box]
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
    res = run_sql(q, ref, crawl.local_root, crawl.timeout, max_rows=20000)
    return {"columns": dict(res["rows"])} if res.get("ok") else {"error": res.get("error")}


def legend_checks(crawl: Crawl, styles: list[dict], sources: dict[str, dict], ref: str) -> list[dict]:
    """Compare the values that styles color with the values in the data."""
    out: list[dict] = []
    for style in styles:
        wanted = [("match", col, labels) for col, labels in (style.get("match_labels") or {}).items()]
        wanted += [("step", s["column"], s["breaks"]) for s in style.get("steps") or []]
        for op, col, stops in wanted:
            entry: dict = {"style": style["key"], "op": op, "column": col}
            entry["labels" if op == "match" else "breaks"] = stops[:100]
            source = next((s for s, got in sources.items() if col in got.get("columns", {})), None)
            if source is None:
                errors = [got["error"] for got in sources.values() if got.get("error")]
                entry["not_checked"] = f"a data file could not be read: {errors[0]}" if errors else "no Parquet data asset has this column"
            else:
                entry["data"] = source
                check = match_check if op == "match" else step_check
                entry.update(check(crawl, col, stops, source, ref))
            out.append(entry)
    return out


def sql_name(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def match_check(crawl: Crawl, col: str, labels: list, source: str, ref: str) -> dict:
    """Find labels with no rows, and rows with no label."""
    texts = [lab for lab in labels if isinstance(lab, str)]
    numbers = [lab for lab in labels if isinstance(lab, (int, float)) and not isinstance(lab, bool)]
    tests = []
    if texts:
        tests.append(f"CAST({sql_name(col)} AS VARCHAR) IN ({', '.join(map(sql_str, texts))})")
    if numbers:
        tests.append(f"TRY_CAST({sql_name(col)} AS DOUBLE) IN ({', '.join(map(str, numbers))})")
    q = (
        f"SELECT CAST({sql_name(col)} AS VARCHAR), coalesce({' OR '.join(tests) or 'false'}, false) AS labelled, count(*) AS n, "
        f"sum(CASE WHEN labelled THEN 0 ELSE count(*) END) OVER (), sum(count(*)) OVER () "
        f"FROM read_parquet({sql_str(source)}) WHERE {sql_name(col)} IS NOT NULL GROUP BY 1, 2 ORDER BY labelled DESC, n DESC LIMIT 200"
    )
    res = query_value(q, crawl.local_root, crawl.timeout, ref)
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


def step_check(crawl: Crawl, col: str, breaks: list, source: str, ref: str) -> dict:
    """Count the rows in each class of a step expression."""
    value = f"TRY_CAST({sql_name(col)} AS DOUBLE)"
    bounds = [None, *breaks, None]
    tests = [
        " AND ".join([f"{value} >= {low}"] * (low is not None) + [f"{value} < {high}"] * (high is not None))
        for low, high in zip(bounds, bounds[1:])
    ]
    counts = ", ".join(f"count(*) FILTER ({t})" for t in tests)
    res = query_value(f"SELECT {counts} FROM read_parquet({sql_str(source)})", crawl.local_root, crawl.timeout, ref)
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


def similarity(nodes: list[dict], kind: str, budget: float = 60) -> tuple[list[dict], dict]:
    """Find collections with similar docs, and say how much was compared.

    Compare words, in a fixed random order, and stop after `budget` seconds. A
    large catalog then gives a spread sample instead of its first collections.
    """
    words: dict[str, list[str]] = {}
    for n in nodes:
        doc = n.get(kind)
        if n.get("type") != "Collection" or not doc or not doc.get("saved"):
            continue
        text = (OUT_DIR / doc["saved"]).read_text(encoding="utf-8", errors="replace")
        for token in filter(None, [n.get("title"), n.get("id"), (n.get("id") or "").split("/")[-1]]):
            text = text.replace(token, "<NAME>")
        words[n["path"]] = text.split()
    counts = {path: Counter(w) for path, w in words.items()}
    order = list(itertools.combinations(words, 2))
    random.Random(0).shuffle(order)
    found: list[dict] = []
    compared = 0
    started = time.time()
    for a, b in order:
        if time.time() - started > budget:
            break
        compared += 1
        # The shared words give an upper bound for the ratio.
        if 2 * (counts[a] & counts[b]).total() < 0.6 * (len(words[a]) + len(words[b])):
            continue
        ratio = difflib.SequenceMatcher(None, words[a], words[b], autojunk=False).ratio()
        if ratio >= 0.6:
            found.append({"a": a, "b": b, "ratio": round(ratio, 3)})
    found.sort(key=lambda p: (-p["ratio"], p["a"], p["b"]))
    return found[:40], {"documents": len(words), "pairs": len(order), "pairs_compared": compared, "pairs_similar": len(found)}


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
    from shutil import which

    if which("rashid"):
        return ["rashid"]
    if which("uvx"):
        return ["uvx", "--quiet", "rashid"]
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
            sql_setup: list[str] = []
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
                if len(results) >= max_blocks:
                    results.append({**base, "ok": None, "error": f"not run, over the {max_blocks}-block limit"})
                    continue
                if runner == "sql":
                    res = run_sql(b.code, doc["href"], crawl.local_root, timeout)
                    if not res.get("ok") and sql_setup:
                        again = run_sql("\n".join([*sql_setup, b.code]), doc["href"], crawl.local_root, timeout)
                        if again.get("ok"):
                            again["ran_after_earlier_blocks"] = len(sql_setup)
                            res = again
                    sql_setup.extend(sql_setup_statements(b.code))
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
                res = run_sql(c["sql"], doc["href"], crawl.local_root, timeout, spatial=bool(SPATIAL_RE.search(c["sql"])))
                res["claim_holds"] = (not res.get("rows")) if res.get("ok") else None
                results.append({"node": n["path"] or ".", "doc": kind, "line": c["line"], "sql": c["sql"][:2000], **res})
    return results


def tool_versions() -> dict:
    import duckdb

    return {"python": sys.version.split()[0], "duckdb": duckdb.__version__}


OUT_DIR = Path(".")


def main(argv: list[str] | None = None) -> int:
    global OUT_DIR, BASE_URL, LOCAL_ROOT
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("catalog", help="root catalog.json URL or local catalog directory")
    ap.add_argument("--out", required=True, type=Path, help="directory for facts.json and source files")
    ap.add_argument("--repo", type=Path, help="catalog source checkout")
    ap.add_argument("--base-url", help="address a local catalog will have; URLs under it are read from the local files")
    ap.add_argument("--rashid", default=None, help="command that runs rashid (default: rashid on PATH, else uvx rashid)")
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
    ran = {(q["node"], q["doc"], q["line"]) for q in facts["queries"]}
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
        "links_broken": len(facts["links"].get("broken", [])),
        "links_unverified": len(facts["links"].get("unreachable", [])) + len(facts["links"].get("refused", [])),
        "thumbnails_likely_blank": [n["path"] for n in crawl.nodes if (n.get("thumbnail") or {}).get("likely_blank")],
        "seconds": round(time.time() - started, 1),
    }
    (OUT_DIR / "facts.json").write_text(json.dumps(facts, indent=2, ensure_ascii=False))
    import shutil

    shutil.rmtree(OUT_DIR / "work", ignore_errors=True)  # Leaves symlink targets intact.
    print(f"wrote {OUT_DIR / 'facts.json'}")
    print(json.dumps(facts["summary"], indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
