#!/usr/bin/env python3
"""Choose the 3:2 map frame of a thumbnail.

A module, not a command. A frame is (west, south, east, north) in degrees. Its
aspect is 3:2 in Web Mercator, the shape of the browser card. West and east can
pass 180 degrees, so one frame can cross the antimeridian. Features are an
array of four rows, west, south, east and north, with one column for each.
"""
import glob, json, math, os

import numpy as np

R = 6378137.0
WORLD = 2 * math.pi * R
ASPECT, MARGIN = 1.5, 0.05
MAX_ROWS = 5_000_000


def mx(lon):
    return np.radians(lon) * R


def my(lat):
    lat = np.clip(lat, -85.05112878, 85.05112878)
    return R * np.log(np.tan(np.pi / 4 + np.radians(lat) / 2))


def inv_mx(x):
    return float(np.degrees(np.asarray(x) / R))


def inv_my(y):
    return float(np.degrees(2 * np.arctan(np.exp(np.asarray(y) / R)) - np.pi / 2))


def zoom_of(frame, size):
    """The zoom, in 256-pixel tiles, at which the frame is `size` pixels wide."""
    return math.log2(WORLD * size / (256 * float(mx(frame[2]) - mx(frame[0]))))


def _shape(cx, cy, w, h):
    """The 3:2 frame around a centre that holds w by h metres, inside the world."""
    w = min(max(w, h * ASPECT), WORLD)
    h = w / ASPECT
    # Move the frame off the poles. Longitude wraps, so it needs no limit.
    cy = min(max(cy, -WORLD / 2 + h / 2), WORLD / 2 - h / 2)
    return inv_mx(cx - w / 2), inv_my(cy - h / 2), inv_mx(cx + w / 2), inv_my(cy + h / 2)


def full(bbox, margin=MARGIN):
    """The frame that holds a whole bbox. The margin is a share of the size, on each side."""
    w, s, e, n = bbox if len(bbox) == 4 else (bbox[0], bbox[1], bbox[3], bbox[4])
    if e < w:  # STAC writes a bbox that crosses the antimeridian this way
        e += 360
    x0, x1, y0, y1 = (float(v) for v in (mx(w), mx(e), my(s), my(n)))
    # One point has no size. Show 1 km around it. A frame that the user gives stays as it is.
    least = 1000.0 if margin else 1.0
    return _shape((x0 + x1) / 2, (y0 + y1) / 2,
                  max((x1 - x0) * (1 + 2 * margin), least),
                  max((y1 - y0) * (1 + 2 * margin), least / ASPECT))


def center(frame):
    """Longitude and latitude of the middle of a frame."""
    return (frame[0] + frame[2]) / 2, inv_my((my(frame[1]) + my(frame[3])) / 2)


def window(lon, lat, zoom, size):
    """The frame at a zoom, centred on a position."""
    w = WORLD * size / (256 * 2 ** zoom)
    return _shape(float(mx(lon)), float(my(lat)), w, w / ASPECT)


def middles(b):
    return (b[0] + b[2]) / 2, (b[1] + b[3]) / 2


def unwrap(b):
    """Shift longitudes so that the widest empty gap is outside the data.

    Fiji is at 177 and at -179. After this step it is at 177 and 181. Data that
    covers more than half of the world stays as it is.
    """
    lon, _ = middles(b)
    s = np.sort(np.unique(np.round(lon, 3)))
    if len(s) < 2 or s[-1] - s[0] <= 180:
        return b
    gaps = np.diff(s)
    i = int(np.argmax(gaps))
    if gaps[i] < 180:
        return b
    east, west = lon > s[i], lon <= s[i]
    # Move the smaller side, so most of the data keeps its own longitudes.
    turn = np.where(west, 360, 0) if east.sum() >= west.sum() else np.where(east, -360, 0)
    return np.stack([b[0] + turn, b[1], b[2] + turn, b[3]])


def trimmed(b):
    """The frame without the outer 1 percent on each side, so one far feature does not decide it.

    With fewer than 100 features, it holds all of them.
    """
    w, s = (np.quantile(v, 0.01, method="lower") for v in b[:2])
    e, n = (np.quantile(v, 0.99, method="higher") for v in b[2:])
    return full((float(w), float(s), float(e), float(n)))


def dense_windows(b, zoom, size, count):
    """Up to `count` frames at a zoom on the densest places, densest first.

    No two frames share a centre region, so rank 1 shows another place than
    rank 0. A place whose usual feature is larger than the window is left out.
    Returns (frame, number of features inside).
    """
    lon, lat = middles(b)
    x, y = mx(lon), my(lat)
    wide, high = mx(b[2]) - mx(b[0]), my(b[3]) - my(b[1])
    w = WORLD * size / (256 * 2 ** zoom)
    h = w / ASPECT
    cells, n = np.unique(np.stack([np.floor(x / w * 2), np.floor(y / h * 2)]), axis=1, return_counts=True)
    out, centres = [], []
    for i in np.argsort(-n, kind="stable"):
        cx, cy = (cells[0, i] + 0.5) * w / 2, (cells[1, i] + 0.5) * h / 2
        inside = (abs(x - cx) < w / 2) & (abs(y - cy) < h / 2)
        # Move to the middle of the features near this cell.
        cx, cy = float(np.median(x[inside])), float(np.median(y[inside]))
        if any(abs(cx - a) < w and abs(cy - b) < h for a, b in centres):
            continue
        centres.append((cx, cy))
        inside = (abs(x - cx) < w / 2) & (abs(y - cy) < h / 2)
        if not inside.any() or np.median(wide[inside]) > w or np.median(high[inside]) > h:
            continue
        out.append((_shape(cx, cy, w, h), int(inside.sum())))
        if len(out) == count:
            break
    return out


def touching(b, frame):
    """How many features touch a frame."""
    return int(((b[2] >= frame[0]) & (b[0] <= frame[2]) & (b[3] >= frame[1]) & (b[1] <= frame[3])).sum())


def outside(b, areas):
    """Drop the features whose middle is inside any (w, s, e, n) area."""
    lon, lat = middles(b)
    keep = np.ones(len(lon), bool)
    for w, s, e, n in areas:
        keep &= ~((lon >= w) & (lon <= e) & (lat >= s) & (lat <= n))
    return b[:, keep]


def to_degrees(crs, x0, y0, x1, y1):
    """Bounds in a projection as bounds in degrees. Curved edges need more than two corners."""
    from pyproj import CRS, Transformer

    crs = CRS.from_user_input(crs)
    if crs.is_geographic:
        return np.stack([x0, y0, x1, y1]).astype(float)
    xm, ym = (x0 + x1) / 2, (y0 + y1) / 2
    lon, lat = Transformer.from_crs(crs, "OGC:CRS84", always_xy=True).transform(
        np.stack([x0, xm, x1, x0, x1, x0, xm, x1]), np.stack([y0, y0, y0, ym, ym, y1, y1, y1]))
    return np.stack([lon.min(0), lat.min(0), lon.max(0), lat.max(0)])


def parquet_files(path):
    if os.path.isdir(path):
        path = os.path.join(path, "**", "*.parquet")
    return sorted(glob.glob(path, recursive=True)) if "*" in path else [path]


def geo_metadata(pf):
    """(geometry column, its GeoParquet metadata, CRS) of an open Parquet file."""
    meta = json.loads((pf.schema_arrow.metadata or {}).get(b"geo", b"{}"))
    name = meta.get("primary_column")
    col = meta.get("columns", {}).get(name, {})
    # A missing crs is OGC:CRS84. A null crs is unknown.
    return name, col, col.get("crs", "OGC:CRS84") or "OGC:CRS84"


def parquet_boxes(path):
    """The bounds of each feature, in degrees.

    Reads the bbox covering column when the file has one, and the geometry
    otherwise. Reads evenly spaced row groups from a very large dataset.
    """
    import pyarrow.parquet as pq

    files = parquet_files(path)
    if not files:
        raise SystemExit("no Parquet file at %s" % path)
    total = sum(pq.ParquetFile(f).metadata.num_rows for f in files)
    step = max(1, math.ceil(total / MAX_ROWS))
    out, k = [], 0
    for f in files:
        pf = pq.ParquetFile(f)
        name, col, crs = geo_metadata(pf)
        box = (col.get("covering") or {}).get("bbox")
        parts = []
        for rg in range(pf.num_row_groups):
            k += 1
            if (k - 1) % step:
                continue
            if box:
                t = pf.read_row_group(rg, columns=[".".join(box[c]) for c in ("xmin", "ymin", "xmax", "ymax")])
                t = t.flatten()
                x0, y0, x1, y1 = (t[".".join(box[c])].to_numpy(zero_copy_only=False)
                                  for c in ("xmin", "ymin", "xmax", "ymax"))
            elif name:
                import shapely
                g = shapely.from_wkb(pf.read_row_group(rg, columns=[name])[name].to_numpy(zero_copy_only=False))
                x0, y0, x1, y1 = shapely.bounds(g).T
            else:
                raise SystemExit("%s has no GeoParquet metadata" % f)
            parts.append(np.stack([x0, y0, x1, y1]).astype(float))
        if parts:
            out.append(to_degrees(crs, *np.concatenate(parts, axis=1)))
    b = np.concatenate(out, axis=1)
    return b[:, np.isfinite(b).all(0)]


def known_boxes(pf):
    """Boxes that hold every feature of a Parquet file, read from its footer. None when it has none.

    One box for each row group, from the statistics of the bbox covering
    column, or one for the file, from its GeoParquet metadata.
    """
    _, col, crs = geo_metadata(pf)
    names = [".".join(v) for v in ((col.get("covering") or {}).get("bbox") or {}).values()]
    keys = list((col.get("covering") or {}).get("bbox") or {})
    out = []
    for i in range(pf.metadata.num_row_groups):
        rg = pf.metadata.row_group(i)
        found = {}
        for j in range(rg.num_columns):
            c = rg.column(j)
            if c.path_in_schema in names and c.statistics is not None and c.statistics.has_min_max:
                key = keys[names.index(c.path_in_schema)]
                found[key] = c.statistics.min if key.endswith("min") else c.statistics.max
        out.append([found.get(k, math.nan) for k in ("xmin", "ymin", "xmax", "ymax")])
    b = np.array(out, float).reshape(-1, 4).T
    if not b.shape[1] or not np.isfinite(b).all():
        box = col.get("bbox")
        if not box:
            return None
        w, s, e, n = box if len(box) == 4 else (box[0], box[1], box[3], box[4])
        b = np.array([[w], [s], [e + 360 if e < w else e], [n]], float)
    return to_degrees(crs, *b)


def parquet_extent(path, boxes):
    """(bbox, whether it holds every feature). `boxes` is what parquet_boxes returned."""
    import pyarrow.parquet as pq

    files = [pq.ParquetFile(f) for f in parquet_files(path)]
    whole = True
    if sum(f.metadata.num_rows for f in files) > MAX_ROWS:
        known = [known_boxes(f) for f in files if f.metadata.num_rows]
        whole = all(b is not None for b in known)
        boxes = np.concatenate([boxes, *(b for b in known if b is not None)], axis=1)
    b = unwrap(boxes)
    return [float(v) for v in (*b[:2].min(1), *b[2:].max(1))], whole


def cog_boxes(path):
    """The bounds of each valid pixel of a small overview, in degrees."""
    import rasterio

    with rasterio.open(path) as src:
        s = 400 / max(src.width, src.height, 400)
        h, w = max(1, round(src.height * s)), max(1, round(src.width * s))
        rows, cols = np.nonzero(src.dataset_mask(out_shape=(h, w)))
        t = src.transform
        c, r = np.stack([cols, cols + 1]) * src.width / w, np.stack([rows, rows + 1]) * src.height / h
        xs, ys = t.a * c + t.b * r + t.c, t.d * c + t.e * r + t.f
        b = to_degrees(src.crs, xs.min(0), ys.min(0), xs.max(0), ys.max(0))
    return b[:, np.isfinite(b).all(0)]
