#!/usr/bin/env python3
"""Draw a COG or GeoParquet file into a map frame, without chiitiler.

A module, not a command: render.py calls `draw`. The result is an RGBA image
that is transparent where the data is.

It draws rasters the way portolan-browser does, with one exception: when no
metadata sets the colors, it uses the color table in the file, which the
specification makes the authority and the browser does not read. It draws vectors with a subset
of the MapLibre expressions and stops with an error on any other, because a
guessed colour looks like a correct one. It draws no labels.
"""
import json, math
from contextlib import ExitStack

import numpy as np
from PIL import Image, ImageColor, ImageDraw

from frame import geo_metadata, mx, my, parquet_files, zoom_of

# The ramps in portolan-browser's src/utils/renders.js, and no others.
RAMPS = {
    "rdylgn": [(0, "#d7191c"), (0.7, "#fec379"), (0.8, "#f3fabb"), (0.9, "#cfecb0"), (1, "#33a02c")],
    "ftw_density": [(0, "#ff00ee"), (1, "#00ff00")],
    "viridis": [(0, "#440154"), (0.25, "#3b528b"), (0.5, "#21918c"), (0.75, "#5ec962"), (1, "#fde725")],
    "magma": [(0, "#000004"), (0.25, "#51127c"), (0.5, "#b73779"), (0.75, "#fc8961"), (1, "#fcfdbf")],
    "ylgn": [(0, "#ffffe5"), (0.5, "#78c679"), (1, "#006837")],
}
EMPTY_CLASSES = {"background", "nodata", "no_data", "no-data"}
# Drawing more features than this in Python takes minutes. Use --density.
MAX_FEATURES = 200_000


def frame_size(frame, size):
    """Width and height in pixels, with `size` on the longer side."""
    w, h = float(mx(frame[2]) - mx(frame[0])), float(my(frame[3]) - my(frame[1]))
    s = size / max(w, h)
    return max(1, round(w * s)), max(1, round(h * s))


# --- Rasters ----------------------------------------------------------------

def class_colours(asset, bands):
    """value -> RGBA from classification:classes, or None unless every class has a colour."""
    band = bands[0] if bands else {}
    classes = band.get("classification:classes") or asset.get("classification:classes") or []
    out = {}
    for c in classes:
        empty = c.get("nodata") is True or str(c.get("name", "")).lower() in EMPTY_CLASSES
        if empty or c["value"] == band.get("nodata"):
            out[c["value"]] = (0, 0, 0, 0)
        elif len(c.get("color_hint") or "") == 6:
            out[c["value"]] = ImageColor.getrgb("#" + c["color_hint"]) + (255,)
        else:
            return None
    return out or None


def raster_plan(coll, key, palette, count):
    """How to colour a raster: (kind, value, bands, nodata values).

    kind is `classes` (value -> RGBA), `intervals`, `ramp` (stops and range) or
    `rgb` (one range for each band). Order: class colours, `renders`, the
    file's own palette, three bands, a ramp.
    """
    asset = coll.get("assets", {}).get(key) or {}
    bands = asset.get("bands") or asset.get("raster:bands") or []
    nodata = [b["nodata"] for b in bands[:3] if b.get("nodata") is not None]
    classes = class_colours(asset, bands)
    if classes:
        return "classes", classes, [1], nodata

    renders = coll.get("renders") or {}
    render = next((r for r in renders.values() if key in (r.get("assets") or [])), None)
    if render is None and count == 1 and renders:
        render = next(iter(renders.values()))
    if render:
        nd = render.get("nodata", nodata)
        nd = nd if isinstance(nd, list) else [nd]
        bidx = render.get("bidx") or [1]
        cm, scale = render.get("colormap"), render.get("rescale")
        named = render.get("colormap_name") in RAMPS
        if len(bidx) == 3 or (not cm and not named and scale and len(scale) == 3):
            return "rgb", (scale * 3 if scale and len(scale) == 1 else scale), bidx if len(bidx) == 3 else [1, 2, 3], nd
        scale = scale[0] if scale and isinstance(scale[0], list) else scale
        if named:
            return "ramp", (RAMPS[render["colormap_name"]], scale), bidx[:1], nd
        if isinstance(cm, dict):
            return "classes", {int(k): tuple(v) if len(v) == 4 else tuple(v) + (255,) for k, v in cm.items()}, bidx[:1], nd
        if cm and isinstance(cm[0][0], list):
            return "intervals", cm, bidx[:1], nd
        if cm:
            return "ramp", ([(t, "#%02x%02x%02x" % tuple(c[:3])) for t, c in cm], scale), bidx[:1], nd
        return "ramp", (RAMPS["viridis"], scale), bidx[:1], nd
    if palette:
        return "classes", palette, [1], nodata
    if count >= 3:
        stats = [b.get("statistics") or {} for b in bands[:3]]
        scale = [[s.get("minimum"), s.get("maximum")] for s in stats]
        usable = len(scale) == 3 and all(None not in s and s[1] > s[0] for s in scale)
        return "rgb", scale if usable else None, [1, 2, 3], nodata
    return "ramp", (RAMPS["viridis"], None), [1], nodata


def own_palette(info, coll):
    """True when the colours come from the color table in the file."""
    import rasterio
    from rasterio.enums import ColorInterp

    if info["source"] != "cog":
        return False
    with rasterio.open(info["data"]) as src:
        return src.colorinterp[0] == ColorInterp.palette and raster_plan(coll, info["asset"], "own", src.count)[1] == "own"


def ramp(v, stops):
    xs = [s[0] for s in stops]
    rgb = np.array([ImageColor.getrgb(s[1])[:3] for s in stops], float)
    return np.stack([np.interp(v, xs, rgb[:, i]) for i in range(3)])


def stretch(d, scale, valid):
    """Values as 0 to 1. The default range is the 2nd to 98th percentile."""
    lo, hi = scale or (np.percentile(d[valid], (2, 98)) if valid.any() else (0, 1))
    return np.clip((d.astype(float) - lo) / max(hi - lo, 1e-12), 0, 1)


def overview_index(src, box, width, height):
    """Coarsest available overview that preserves the requested frame resolution."""
    from rasterio.warp import transform_bounds

    overviews = src.overviews(1)
    if not overviews:
        return None
    left, bottom, right, top = transform_bounds("EPSG:3857", src.crs, *box)
    if src.crs.is_geographic and right < left:
        right += 360
    bounds = src.bounds
    full_world = src.crs.is_geographic and box[2] - box[0] >= float(mx(180) - mx(-180)) - 1
    if src.crs.is_geographic:
        # Align the unwrapped longitude interval with the raster's longitude domain.
        longitude_width = right - left
        if full_world:
            left, right = bounds.left, bounds.left + 360
        else:
            left += 360 * round((bounds.left - left) / 360)
            right = left + longitude_width
    whole = (left <= bounds.left + src.res[0] and right >= bounds.right - src.res[0]
             and bottom <= bounds.bottom + src.res[1] and top >= bounds.top - src.res[1])
    if src.crs.is_geographic or src.crs.to_epsg() == 3857:
        ratio = min((right - left) / (width * src.res[0]), (top - bottom) / (height * src.res[1]))
    else:
        # A projected envelope can exaggerate the scale where the output grid
        # rotates or contracts. Sample local output-pixel steps in source pixels.
        dx, dy = (box[2] - box[0]) / width, (box[3] - box[1]) / height
        xs, ys = np.meshgrid(np.linspace(box[0], box[2] - dx, 5), np.linspace(box[1], box[3] - dy, 5))
        x, y = xs.ravel(), ys.ravel()
        from pyproj import Transformer
        transformer = Transformer.from_crs("EPSG:3857", src.crs, always_xy=True)
        u, v = transformer.transform(np.concatenate([x, x + dx, x]), np.concatenate([y, y, y + dy]))
        u0, ux, uy = np.split(np.asarray(u) / src.res[0], 3)
        v0, vx, vy = np.split(np.asarray(v) / src.res[1], 3)
        finite = np.isfinite([u0, v0, ux, vx, uy, vy]).all(axis=0)
        if not finite.any():
            return None
        jacobian = np.stack([ux[finite] - u0[finite], uy[finite] - u0[finite],
                             vx[finite] - v0[finite], vy[finite] - v0[finite]], axis=-1).reshape(-1, 2, 2)
        ratio = np.linalg.svd(jacobian, compute_uv=False).min()
    # A whole-raster card may upsample a stored preview by at most twice.
    if (whole or full_world) and ratio >= 1:
        ratio *= 2
    usable = [i for i, factor in enumerate(overviews) if factor <= ratio]
    return usable[-1] if usable else None


def raster(path, coll, key, frame, W, H):
    import rasterio
    from rasterio.enums import ColorInterp, Resampling
    from rasterio.transform import from_bounds
    from rasterio.vrt import WarpedVRT

    box = [float(v) for v in (mx(frame[0]), my(frame[1]), mx(frame[2]), my(frame[3]))]
    with ExitStack() as stack:
        src = stack.enter_context(rasterio.open(path))
        try:
            palette = src.colormap(1) if src.colorinterp[0] == ColorInterp.palette else None
        except ValueError:
            palette = None
        kind, how, bidx, nodata = raster_plan(coll, key, palette, src.count)
        level = overview_index(src, box, W, H)
        if level is not None:
            # Opening the overview explicitly prevents full-resolution block reads.
            src = stack.enter_context(rasterio.open(path, overview_level=level))
        # Mixing two class codes gives a third class that is not there.
        method = Resampling.nearest if kind in ("classes", "intervals") else Resampling.bilinear
        opts = {} if src.nodata is not None or ColorInterp.alpha in src.colorinterp else {"add_alpha": True}
        with WarpedVRT(src, crs="EPSG:3857", transform=from_bounds(*box, W, H),
                       width=W, height=H, resampling=method, **opts) as vrt:
            d = vrt.read(bidx)
            alpha = vrt.dataset_mask()
    if d.dtype.kind == "f":
        alpha = np.where(np.isfinite(d).all(0), alpha, 0)
        d = np.nan_to_num(d)
    if nodata:
        alpha = np.where(np.isin(d, nodata).all(0), 0, alpha)
    valid = alpha > 0

    rgb = np.zeros((3, H, W))
    if kind in ("classes", "intervals"):
        drawn = np.zeros((H, W))
        for k, c in how.items() if kind == "classes" else how:
            hit = d[0] == k if kind == "classes" else (d[0] >= k[0]) & (d[0] < k[1])
            rgb[:, hit] = np.array(c[:3], float)[:, None]
            drawn[hit] = c[3] if len(c) > 3 else 255
        alpha = np.where(valid, drawn, 0)
    elif kind == "ramp":
        rgb = ramp(stretch(d[0], how[1], valid), how[0])
    elif how is None and d.dtype == np.uint8:
        rgb = d
    else:
        rgb = np.stack([stretch(d[i], how[i] if how else None, valid) for i in range(3)]) * 255
    out = np.concatenate([np.asarray(rgb), alpha[None]]).astype("uint8").transpose(1, 2, 0)
    return Image.fromarray(np.ascontiguousarray(out), "RGBA")


# --- Vectors ----------------------------------------------------------------

COMPARE = {
    "==": lambda a, b: a == b, "!=": lambda a, b: a != b,
    "<": lambda a, b: a < b, "<=": lambda a, b: a <= b,
    ">": lambda a, b: a > b, ">=": lambda a, b: a >= b,
}


def text(v):
    if v is None:
        return ""
    if isinstance(v, bool):
        return str(v).lower()
    return str(int(v)) if isinstance(v, float) and v.is_integer() else str(v)


def evaluate(e, row, zoom=10.0):
    """One MapLibre expression for one feature. `row` holds its non-null columns."""
    if not isinstance(e, list):
        return e
    op, a = e[0], e[1:]

    def ev(x):
        return evaluate(x, row, zoom)

    if op == "literal":
        return a[0]
    if op == "get":
        return row.get(a[0])
    if op == "has":
        return a[0] in row
    if op == "!":
        return not ev(a[0])
    if op == "all":
        return all(ev(x) for x in a)
    if op == "any":
        return any(ev(x) for x in a)
    if op in COMPARE:
        # An old-style filter names the column without `get`.
        old = isinstance(a[0], str) and not isinstance(a[1], list)
        l, r = (ev(["geometry-type"]) if a[0] == "$type" else row.get(a[0])) if old else ev(a[0]), ev(a[1])
        if op not in ("==", "!=") and (l is None or r is None or isinstance(l, str) != isinstance(r, str)):
            return False
        return COMPARE[op](l, r)
    if op == "in":
        if isinstance(a[0], str) and not isinstance(a[1], list):
            return row.get(a[0]) in a[1:]
        return ev(a[0]) in ev(a[1])
    if op == "geometry-type":
        return row["$geometry"]
    if op == "zoom":
        return zoom
    if op == "to-string":
        return text(ev(a[0]))
    if op in ("to-number", "number"):
        v = ev(a[0])
        return float(v) if v not in (None, "") else 0.0
    if op in ("string", "to-color", "rgb"):
        return "rgb(%d,%d,%d)" % tuple(ev(x) for x in a) if op == "rgb" else ev(a[0])
    if op == "coalesce":
        return next((v for v in map(ev, a) if v is not None), None)
    if op == "case":
        for cond, out in zip(a[:-1:2], a[1::2]):
            if ev(cond):
                return ev(out)
        return ev(a[-1])
    if op == "match":
        v = ev(a[0])
        for label, out in zip(a[1:-1:2], a[2::2]):
            if v in label if isinstance(label, list) else v == label:
                return ev(out)
        return ev(a[-1])
    if op == "step":
        v, out = ev(a[0]), a[1]
        # MapLibre draws a null here in black. lint_style.py reports it.
        if v is None:
            return None
        for t, o in zip(a[2::2], a[3::2]):
            if v >= t:
                out = o
        return ev(out)
    if op == "interpolate" and a[0][0] in ("linear", "exponential"):
        v, base = ev(a[1]), a[0][1] if len(a[0]) > 1 else 1
        if v is None:
            return None
        stops = [(t, ev(o)) for t, o in zip(a[2::2], a[3::2])]
        if v <= stops[0][0]:
            return stops[0][1]
        for (t0, o0), (t1, o1) in zip(stops, stops[1:]):
            if v < t1:
                f = (v - t0) / (t1 - t0) if base == 1 else (base ** (v - t0) - 1) / (base ** (t1 - t0) - 1)
                if isinstance(o0, str):
                    c0, c1 = ImageColor.getrgb(o0), ImageColor.getrgb(o1)
                    return "#%02x%02x%02x" % tuple(round(p + (q - p) * f) for p, q in zip(c0[:3], c1[:3]))
                return o0 + (o1 - o0) * f
        return stops[-1][1]
    raise SystemExit("the local renderer does not support the %r expression. "
                     "Pass --style with a simpler style, or build PMTiles and use chiitiler" % op)


def read_features(path, frame, limit=MAX_FEATURES):
    """Features that touch the frame, in Web Mercator."""
    import geopandas as gpd
    import pandas as pd
    import pyarrow.parquet as pq

    parts, count = [], 0
    for f in parquet_files(path):
        _, col, crs = geo_metadata(pq.ParquetFile(f))
        box = gpd.GeoSeries.from_xy([frame[0], frame[2]], [frame[1], frame[3]], crs="OGC:CRS84")
        kw = {"bbox": tuple(box.to_crs(crs).total_bounds)} if col.get("covering") else {}
        g = gpd.read_parquet(f, **kw)
        g = g.set_crs(crs) if g.crs is None else g
        g = g.rename_geometry("$geom").to_crs(3857)
        x0, y0, x1, y1 = (float(v) for v in (mx(frame[0]), my(frame[1]), mx(frame[2]), my(frame[3])))
        g = g.cx[x0:x1, y0:y1]
        count += len(g)
        if count > limit:
            raise SystemExit("more than %d features in the frame. Zoom in, or use --density" % limit)
        parts.append(g)
    return pd.concat(parts) if parts else None


def rgba(colour, opacity):
    c = ImageColor.getrgb(colour if colour is not None else "#000000")
    return c[:3] + (round((c[3] if len(c) > 3 else 255) * float(opacity)),)


def vector(path, style, frame, W, H, zoom, scale=1):
    SS = 2  # draw at twice the size, then reduce it, for smooth edges
    U = SS * scale  # pixels on the canvas for one pixel in the style
    g = read_features(path, frame)
    canvas = Image.new("RGBA", (W * SS, H * SS))
    if g is None or not len(g):
        return canvas.resize((W, H))
    x0, y1 = float(mx(frame[0])), float(my(frame[3]))
    k = W * SS / float(mx(frame[2]) - mx(frame[0]))

    rows = []
    for r in g.to_dict("records"):
        geom = r.pop("$geom")
        if geom is None or geom.is_empty:
            continue
        # Lists and structs, such as the assets in items.parquet, set no color.
        row = {c: v.item() if isinstance(v, np.generic) else v for c, v in r.items()
               if v is not None and not isinstance(v, (np.ndarray, list, dict))
               and not (isinstance(v, float) and math.isnan(v))}
        row["$geometry"] = geom.geom_type
        rows.append((row, [p for p in getattr(geom, "geoms", [geom])]))

    def px(coords):
        return [((c[0] - x0) * k, (y1 - c[1]) * k) for c in coords]

    for layer in style.get("layers", []):
        kind, paint = layer["type"], layer.get("paint", {})
        if kind not in ("fill", "line", "circle") or layer.get("layout", {}).get("visibility") == "none":
            continue
        if not layer.get("minzoom", 0) <= zoom < layer.get("maxzoom", 24):
            continue
        top = Image.new("RGBA", canvas.size)
        pen = ImageDraw.Draw(top)
        for row, parts in rows:
            if "filter" in layer and not evaluate(layer["filter"], row, zoom):
                continue

            def value(name, default):
                return evaluate(paint.get(name, default), row, zoom)

            colour = rgba(value(kind + "-color", "#000000"), value(kind + "-opacity", 1))
            for p in parts:
                rings = ([p.exterior, *p.interiors] if p.geom_type == "Polygon" else
                         [p] if p.geom_type in ("LineString", "LinearRing") else [])
                if kind == "fill" and rings and p.geom_type == "Polygon":
                    if p.interiors:
                        hole = Image.new("1", top.size)
                        d = ImageDraw.Draw(hole)
                        d.polygon(px(p.exterior.coords), fill=1)
                        for q in p.interiors:
                            d.polygon(px(q.coords), fill=0)
                        top.paste(colour, mask=hole)
                    else:
                        pen.polygon(px(p.exterior.coords), fill=colour)
                    if paint.get("fill-outline-color"):
                        edge = rgba(value("fill-outline-color", None), value("fill-opacity", 1))
                        for q in rings:
                            pen.line(px(q.coords), fill=edge, width=U)
                elif kind == "line":
                    for q in rings:
                        pen.line(px(q.coords), fill=colour, joint="curve",
                                 width=max(1, round(value("line-width", 1) * U)))
                elif kind == "circle":
                    # MapLibre draws a circle at every vertex, so draw them here too.
                    points = [c for q in rings for c in q.coords] or list(getattr(p, "coords", []))
                    edge = round(value("circle-stroke-width", 0) * U)
                    r = value("circle-radius", 5) * U + edge
                    line = rgba(value("circle-stroke-color", "#000000"), value("circle-stroke-opacity", 1))
                    for x, y in px(points):
                        pen.ellipse((x - r, y - r, x + r, y + r), fill=colour,
                                    outline=line if edge else None, width=edge)
        canvas.alpha_composite(top)
    return canvas.resize((W, H), Image.LANCZOS)


def density(lon, lat, frame, W, H, cell=6):
    """Counts of features in square cells, on a log scale, light to dark."""
    nx, ny = math.ceil(W / cell), math.ceil(H / cell)
    k = W / float(mx(frame[2]) - mx(frame[0]))
    col = np.floor((mx(lon) - float(mx(frame[0]))) * k / cell).astype(int)
    row = np.floor((float(my(frame[3])) - my(lat)) * k / cell).astype(int)
    ok = (col >= 0) & (col < nx) & (row >= 0) & (row < ny)
    n = np.zeros((ny, nx))
    np.add.at(n, (row[ok], col[ok]), 1)
    v = np.log1p(n) / max(np.log1p(n.max()), 1e-9)
    rgb = ramp(v, [(0, "#fdd49e"), (0.5, "#ef6548"), (1, "#7f0000")])
    a = np.concatenate([rgb, np.where(n > 0, 230, 0)[None]]).astype("uint8").transpose(1, 2, 0)
    im = Image.fromarray(np.ascontiguousarray(a), "RGBA").resize((nx * cell, ny * cell), Image.NEAREST)
    return im.crop((0, 0, W, H))


DEFAULT_STYLE = {"layers": [
    {"type": "fill", "paint": {"fill-color": "#3b7dd8", "fill-opacity": 0.6, "fill-outline-color": "#1f4e8c"}},
    {"type": "line", "filter": ["match", ["geometry-type"], ["LineString", "MultiLineString"], True, False],
     "paint": {"line-color": "#1f4e8c", "line-width": 1.5}},
    {"type": "circle", "filter": ["match", ["geometry-type"], ["Point", "MultiPoint"], True, False],
     "paint": {"circle-color": "#3b7dd8", "circle-radius": 3}},
]}


def draw(info, coll, frame, size, positions=None, scale=1):
    """An RGBA image of the data. `positions` (lon, lat) draws a density grid."""
    W, H = frame_size(frame, size)
    if positions is not None:
        return density(*positions, frame, W, H)
    style = DEFAULT_STYLE
    if info["source"] == "geoparquet" and info["style"]:
        with open(info["style"], encoding="utf-8") as f:
            style = json.load(f)
    # The map zoom, as MapLibre counts it: 512-pixel tiles, and never below 0.
    zoom = max(0.0, zoom_of(frame, W / scale) - 1)
    out = Image.new("RGBA", (W, H))
    # A frame that passes 180 degrees also shows data from the other side.
    for turn in (0, -360, 360):
        f = (frame[0] + turn, frame[1], frame[2] + turn, frame[3])
        if f[2] <= -180 or f[0] >= 180:
            continue
        if info["source"] == "cog":
            out.alpha_composite(raster(info["data"], coll, info["asset"], f, W, H))
        else:
            out.alpha_composite(vector(info["data"], style, f, W, H, zoom, scale))
    return out
