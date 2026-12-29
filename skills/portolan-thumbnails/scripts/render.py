#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.11"
# dependencies = ["geopandas==1.1.4", "numpy>=2", "pillow>=11", "pyarrow>=18", "rasterio>=1.4.3"]
# ///
"""Render one collection's thumbnail, measure it, and record how it was framed.

    uv run render.py COLL_DIR                    # search for a frame
    uv run render.py COLL_DIR --full             # the whole extent
    uv run render.py COLL_DIR --window           # a dense place at detail zoom
    uv run render.py COLL_DIR --center LON,LAT --zoom 14
    uv run render.py COLL_DIR --bbox W,S,E,N

chiitiler draws PMTiles, so start_server.sh must run first. This script draws
COG and GeoParquet itself. It writes the thumbnail only when data shows in it.
"""
import argparse, io, json, os, sys, urllib.error, urllib.request
from dataclasses import dataclass

import numpy as np
from PIL import Image

import buildstyle, frame as framing, read_collection, render_local

GOOD = 0.05      # the search stops at the first frame with this share of data
MOST = 0.95      # above this share a frame shows no shape and no surroundings
SPARSE = 0.02    # below this share the image needs a careful look
FORMATS = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP"}
COLUMNS = ("collection", "frame", "rank", "center", "bbox", "zoom", "changed", "basemap", "renderer", "review")


class RenderError(Exception):
    pass


def chiitiler(style, frame, size, scale=1):
    """One PNG from the server. The style goes in the request body."""
    bbox = ",".join("%.6f" % v for v in frame)
    port = os.environ.get("PORT", "13579")
    ratio = "" if scale == 1 else "@%dx" % scale
    url = "http://127.0.0.1:%s/clip%s.png?bbox=%s&size=%d" % (port, ratio, bbox, size // scale)
    req = urllib.request.Request(url, json.dumps({"style": style}).encode(),
                                 {"Content-Type": "application/json"})
    try:
        # The server is on this machine, so no proxy may answer for it.
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=300) as r:
            return Image.open(io.BytesIO(r.read())).convert("RGBA")
    except urllib.error.HTTPError as e:
        raise RenderError("HTTP %d: %s" % (e.code, e.read(300).decode("utf-8", "replace").strip())) from e
    except OSError as e:
        raise RenderError("no answer from chiitiler on port %s (%s). Run start_server.sh" % (port, e)) from e


def changed_share(image, background):
    """The share of pixels that the data changes."""
    a = np.asarray(image.convert("RGB")).astype(int)
    b = np.asarray(background.convert("RGB").resize(image.size)).astype(int)
    return float((np.abs(a - b).max(axis=2) > 8).mean())


def opaque(image):
    """The share of pixels that are not clear."""
    return float((np.asarray(image)[..., 3] > 16).mean())


def verdict(share):
    return "FAIL" if share == 0 else "SPARSE" if share < SPARSE else "PASS"


@dataclass
class Job:
    info: dict
    coll: dict
    base: dict | None
    scale: int = 1
    labels: bool = True
    density: tuple | None = None
    note: str = ""
    coverage: float | None = None  # the share of valid pixels of a COG in the last image

    @property
    def tiles(self):
        return self.info["source"] == "pmtiles" and self.density is None

    def style(self):
        if not self.info["style"]:
            raise SystemExit("the collection has PMTiles but no style asset; add one with portolan-styles")
        with open(self.info["style"], encoding="utf-8") as f:
            return json.load(f)

    def attempts(self):
        """(basemap, labels, note), best first. A host that is down removes a part, not the image."""
        yield self.base, self.labels, ""
        if self.labels:
            yield self.base, False, "without labels, because the fonts or sprite did not load"
        if self.base:
            yield None, self.labels, "on white, because the basemap did not load"
            if self.labels:
                yield None, False, "on white and without labels, because neither loaded"

    def draw(self, frame, size):
        """(image, background) at full quality."""
        first = None
        for base, labels, note in self.attempts():
            try:
                out = self._draw(frame, size, base, labels)
            except RenderError as e:
                first = first or e
                if "no answer" not in str(e):
                    continue
                if self.tiles:
                    break
                # Only the basemap of a COG or GeoParquet file needs the server.
                base, note = None, "on white, because chiitiler does not run; start_server.sh starts it"
                out = self._draw(frame, size, base, labels)
            self.base, self.labels = base, labels
            self.add_note(note)
            return out
        raise first

    def add_note(self, text):
        self.note = "; ".join(x for x in (self.note, text) if x)

    def _draw(self, frame, size, base, labels):
        if self.tiles:
            render, background = buildstyle.build(
                self.style(), self.info["style"], self.info["data"], base, labels)
            return chiitiler(render, frame, size, self.scale), chiitiler(background, frame, size, self.scale)
        data = render_local.draw(self.info, self.coll, frame, size, self.density, self.scale)
        if self.info["source"] == "cog" and self.density is None:
            self.coverage = opaque(data)
        under, over = Image.new("RGBA", data.size, "#ffffff"), Image.new("RGBA", data.size)
        if base:
            # chiitiler draws the basemap in two parts, and the data goes between them.
            sources, lower, names = buildstyle.basemap_parts(base)
            top = {"version": 8, "sources": sources}
            under = chiitiler({**top, "layers": [buildstyle.WHITE] + lower}, frame, size, self.scale).resize(data.size)
            if labels and names:
                extra = {k: base[k] for k in ("glyphs", "sprite") if base.get(k)}
                over = chiitiler({**top, **extra, "layers": names}, frame, size, self.scale).resize(data.size)
        background, image = under.copy(), under.copy()
        background.alpha_composite(over)
        image.alpha_composite(data)
        image.alpha_composite(over)
        return image, background

    def score(self, frame, size=512):
        """The share of a small image that the data covers, without a basemap."""
        if self.tiles:
            render, background = buildstyle.build(self.style(), self.info["style"], self.info["data"], None, False)
            image = chiitiler(render, frame, size)
            empty = len(background["layers"]) == 1
            return changed_share(image, Image.new("RGB", image.size, "#ffffff") if empty else chiitiler(background, frame, size))
        data = render_local.draw(self.info, self.coll, frame, size, self.density)
        return opaque(data)


def positions(info):
    """The bounds of the features, or None when no local or remote file gives them."""
    if info["source"] == "cog":
        return framing.cog_boxes(info["data"])
    if info["parquet"]:
        if not info["parquet"].startswith(read_collection.REMOTE) and not os.path.exists(info["parquet"]):
            return None
        return framing.parquet_boxes(info["parquet"])
    return None


def candidates(info, pos, size, mode, rank):
    """(name, frame) pairs in the order the search tries them."""
    if mode != "window":
        yield "full", framing.full(info["bbox"])
    if pos is None:
        return
    middle = framing.trimmed(pos)
    if mode != "window":
        yield "trimmed", middle
    first = int(framing.zoom_of(middle, size)) + 1
    last = 16
    if info["source"] == "pmtiles":
        # MapLibre uses 512-pixel tiles, so its zoom is one lower than this one.
        last = buildstyle.zoom_range(info["data"])[1] + 1
    if mode == "window":
        last = max(last, first) + 2
    zooms = list(range(first, max(last, first) + 1))
    # A window search starts past full detail and moves out. The normal search moves in.
    for z in reversed(zooms) if mode == "window" else zooms:
        frames = framing.dense_windows(pos, z, size, rank + 1)
        if len(frames) > rank:
            yield "z%d-rank%d" % (z, rank), frames[rank][0]
    if mode == "window" and rank == 0:
        yield "trimmed", middle


def search(job, pos, size, mode, rank):
    """The first frame with enough data in it, or the one with the most.

    A frame that is almost all data is the last choice. It is inside one
    feature, or it shows no edge. A window on many features, such as parcels,
    may be full.
    """
    best = over = None
    for name, frame in candidates(job.info, pos, size, mode, rank):
        share = job.score(frame)
        print("  try %-10s %5.1f%% data" % (name, share * 100), file=sys.stderr)
        if share > MOST and not (mode == "window" and framing.touching(pos, frame) > 2):
            if over is None or share < over[2]:
                over = (name, frame, share)
            continue
        if best is None or share > best[2]:
            best = (name, frame, share)
        if share >= GOOD:
            break
    best = best or over
    if best is None:
        raise SystemExit("no frame to try: no feature positions, or no place of rank %d. "
                         "Lower --rank, or pass --bbox or --center with --zoom" % rank)
    return best[:2]


def encode(image, fmt, quality, max_bytes):
    """Image bytes, at the best quality that fits in max_bytes."""
    image = image.convert("RGB")
    for q in range(quality, 29, -10):
        buf = io.BytesIO()
        image.save(buf, fmt, **({"optimize": True} if fmt == "PNG" else {"quality": q}))
        if not max_bytes or buf.tell() <= max_bytes:
            return buf.getvalue()
        if fmt == "PNG":
            break
    raise SystemExit("cannot get the image under %d bytes; use a smaller --size, or WebP" % max_bytes)


def record_path(coll_dir):
    """framing.tsv in the .portolan directory above the collection."""
    d = os.path.abspath(coll_dir)
    while d != os.path.dirname(d):
        if os.path.isdir(os.path.join(d, ".portolan")):
            return os.path.join(d, ".portolan", "framing.tsv")
        d = os.path.dirname(d)
    return None


def record(path, row):
    """Replace this collection's row. The review starts again for a new image."""
    rows = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f.read().splitlines()[1:]:
                rows[line.split("\t")[0]] = line
    rows[row["collection"]] = "\t".join(str(row[c]) for c in COLUMNS)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(["\t".join(COLUMNS)] + [rows[k] for k in sorted(rows)]) + "\n")


def glue_negatives(argv):
    """Let `--bbox -90,38,...` work. argparse reads a leading minus as an option."""
    out = []
    for a in argv:
        if out and out[-1] in ("--bbox", "--center", "--exclude"):
            out[-1] += "=" + a
        else:
            out.append(a)
    return out


def numbers(count):
    def parse(s):
        v = tuple(float(x) for x in s.split(","))
        if len(v) != count:
            raise argparse.ArgumentTypeError("needs %d numbers" % count)
        return v
    return parse


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("collection")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--full", action="store_true", help="frame the whole extent")
    g.add_argument("--window", action="store_true", help="search windows only, from full detail outwards")
    g.add_argument("--bbox", type=numbers(4), help="frame this bbox, W,S,E,N, with no margin; widened to 3:2")
    g.add_argument("--center", type=numbers(2), help="LON,LAT of a window; needs --zoom")
    p.add_argument("--zoom", type=float)
    p.add_argument("--rank", type=int, default=0, help="use the next densest place: 0, 1, 2 ...")
    p.add_argument("--exclude", type=numbers(4), action="append", default=[],
                   help="ignore features in W,S,E,N in the search; repeatable")
    p.add_argument("--data", help="draw this file or URL and not the collection's own")
    p.add_argument("--style", help="key of the style asset; default: the default style")
    p.add_argument("--density", action="store_true", help="draw counts of features in a grid")
    p.add_argument("--basemap", default=buildstyle.DEFAULT_BASEMAP,
                   help="tile service style, style URL, raster template, or none (default: %(default)s)")
    p.add_argument("--basemap-maxzoom", type=int)
    p.add_argument("--no-labels", action="store_true")
    p.add_argument("--scale", type=int, default=2, choices=(1, 2),
                   help="2 draws labels, lines and points twice as large, for a small card (default: 2)")
    p.add_argument("--size", type=int, default=1024)
    p.add_argument("--quality", type=int, default=90)
    p.add_argument("--max-bytes", type=int)
    p.add_argument("--out", help="write here and leave the thumbnail and the record alone")
    a = p.parse_args(glue_negatives(sys.argv[1:] if argv is None else argv))
    if a.center and a.zoom is None:
        p.error("--center needs --zoom")

    info = read_collection.read(a.collection, a.data, a.style)
    with open(os.path.join(a.collection, "collection.json"), encoding="utf-8") as f:
        coll = json.load(f)
    missing = ""
    try:
        base = buildstyle.load_basemap(a.basemap, a.basemap_maxzoom)
    except buildstyle.BasemapError as e:
        base, missing = None, "on white, because the basemap %s did not load: %s" % (a.basemap, e)
        print(missing, file=sys.stderr)

    fixed = a.bbox or a.center or a.full
    pos = positions(info) if a.density or a.data or not fixed else None
    whole = True
    if a.data and pos is not None and pos.shape[1]:
        # The collection's extent does not describe one item or one partition.
        if info["source"] == "geoparquet":
            info["bbox"], whole = framing.parquet_extent(info["parquet"], pos)
        elif info["source"] == "cog":
            b = framing.unwrap(pos)
            info["bbox"] = [float(v) for v in (*b[:2].min(1), *b[2:].max(1))]
    if pos is not None:
        pos = framing.outside(pos, a.exclude)
        pos = framing.unwrap(pos) if pos.shape[1] else None
    if a.density and pos is None:
        raise SystemExit("--density needs a GeoParquet file")
    job = Job(info, coll, base, a.scale, not a.no_labels, framing.middles(pos) if a.density else None, missing)
    if not whole:
        job.add_note("the frame comes from a sample of the features, because the file has too many to read and states no bbox")
    if not a.density and render_local.own_palette(info, coll):
        job.add_note("colors from the color table in the file; portolan-browser does not read it, so add classification:classes")
    try:
        if a.bbox:
            name, frame = "bbox", framing.full(a.bbox, margin=0)
        elif a.center:
            name, frame = "center", framing.window(*a.center, a.zoom, a.size)
        elif a.full:
            name, frame = "full", framing.full(info["bbox"])
        else:
            name, frame = search(job, pos, a.size, "window" if a.window else "search", a.rank)
        image, background = job.draw(frame, a.size)
    except RenderError as e:
        raise SystemExit("FAIL %s: %s. The thumbnail is unchanged" % (info["id"], e))

    share = changed_share(image, background)
    # A raster can have the colors of the basemap, so its own valid pixels count.
    gate = verdict(share if job.coverage is None else job.coverage)
    if gate == "PASS" and share < SPARSE:
        job.add_note("the raster has the colors of the background, so it hardly shows; try another basemap")
    out = a.out or info["thumbnail"]
    fmt = FORMATS.get(os.path.splitext(out)[1].lower())
    if fmt is None:
        raise SystemExit("%s is not PNG, JPEG or WebP (PORTO-CORE-026)" % out)
    result = {
        "gate": gate, "changed": round(share, 4), "frame": name,
        "rank": a.rank if "-rank" in name else "", "center": "%.5f,%.5f" % framing.center(frame),
        "bbox": ",".join("%.6f" % v for v in frame),
        "zoom": round(framing.zoom_of(frame, a.size), 2),
        "basemap": job.base["name"] if job.base else "none",
        "credit": job.base["credit"] if job.base else "",
        "note": job.note, "out": out,
    }
    if job.coverage is not None:
        result["coverage"] = round(job.coverage, 4)
    if gate == "FAIL":
        result["note"] = "no data shows in this frame; the thumbnail is unchanged"
        print(json.dumps(result))
        return 1
    data = encode(image, fmt, a.quality, a.max_bytes)
    with open(out, "wb") as f:
        f.write(data)
    result["bytes"] = len(data)
    path = None if a.out else record_path(a.collection)
    if path:
        record(path, {**result, "collection": os.path.relpath(os.path.abspath(a.collection), os.path.dirname(os.path.dirname(path))),
                      "renderer": "chiitiler" if job.tiles else "local", "review": "pending"})
        result["record"] = path
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
