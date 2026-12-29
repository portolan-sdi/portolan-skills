#!/usr/bin/env python3
"""Choose the 3:2 map frame of a thumbnail.

A module, not a command. A frame is (west, south, east, north) in degrees. Its
aspect is 3:2 in Web Mercator, the shape of the browser card. West and east can
pass 180 degrees, so one frame can cross the antimeridian.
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


def full(bbox):
    """The frame that holds a whole bbox, with a margin on each side."""
    w, s, e, n = bbox if len(bbox) == 4 else (bbox[0], bbox[1], bbox[3], bbox[4])
    if e < w:  # STAC writes a bbox that crosses the antimeridian this way
        e += 360
    x0, x1, y0, y1 = (float(v) for v in (mx(w), mx(e), my(s), my(n)))
    # One point has no size. Show 1 km around it.
    return _shape((x0 + x1) / 2, (y0 + y1) / 2,
                  max((x1 - x0) * (1 + 2 * MARGIN), 1000.0),
                  max((y1 - y0) * (1 + 2 * MARGIN), 1000.0 / ASPECT))


def window(lon, lat, zoom, size):
    """The frame at a zoom, centred on a position."""
    w = WORLD * size / (256 * 2 ** zoom)
    return _shape(float(mx(lon)), float(my(lat)), w, w / ASPECT)


def unwrap(lon):
    """Shift longitudes so that the widest empty gap is outside the data.

    Fiji is at 177 and at -179. After this step it is at 177 and 181. Data that
    covers more than half of the world stays as it is.
    """
    s = np.sort(np.unique(np.round(lon, 3)))
    if len(s) < 2 or s[-1] - s[0] <= 180:
        return lon
    gaps = np.diff(s)
    i = int(np.argmax(gaps))
    if gaps[i] < 180:
        return lon
    east, west = lon > s[i], lon <= s[i]
    # Move the smaller side, so most of the data keeps its own longitudes.
    if east.sum() >= west.sum():
        return np.where(west, lon + 360, lon)
    return np.where(east, lon - 360, lon)


def trimmed(lon, lat):
    """The frame of the middle 98 percent, so one far outlier does not decide it."""
    w, e = np.quantile(lon, (0.01, 0.99))
    s, n = np.quantile(lat, (0.01, 0.99))
    return full((float(w), float(s), float(e), float(n)))


def dense_windows(lon, lat, zoom, size, count):
    """Up to `count` frames at a zoom on the densest places, densest first.

    No two frames share a centre region, so rank 1 shows another place than
    rank 0. Returns (frame, number of positions inside).
    """
    x, y = mx(lon), my(lat)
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
        out.append((_shape(cx, cy, w, h), int(inside.sum())))
        if len(out) == count:
            break
    return out


def outside(lon, lat, boxes):
    """Drop positions inside any (w, s, e, n) box."""
    keep = np.ones(len(lon), bool)
    for w, s, e, n in boxes:
        keep &= ~((lon >= w) & (lon <= e) & (lat >= s) & (lat <= n))
    return lon[keep], lat[keep]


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


def parquet_positions(path):
    """Longitude and latitude of the middle of each feature.

    Reads the bbox covering column when the file has one, and the geometry
    otherwise. Reads evenly spaced row groups from a very large dataset.
    """
    import pyarrow.parquet as pq
    from pyproj import CRS, Transformer

    files = parquet_files(path)
    if not files:
        raise SystemExit("no Parquet file at %s" % path)
    total = sum(pq.ParquetFile(f).metadata.num_rows for f in files)
    step = max(1, math.ceil(total / MAX_ROWS))
    xs, ys, k = [], [], 0
    for f in files:
        pf = pq.ParquetFile(f)
        name, col, crs = geo_metadata(pf)
        box = (col.get("covering") or {}).get("bbox")
        fx, fy = [], []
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
            fx.append((x0 + x1) / 2)
            fy.append((y0 + y1) / 2)
        if fx:
            x, y = np.concatenate(fx).astype(float), np.concatenate(fy).astype(float)
            crs = CRS.from_user_input(crs)
            if not crs.is_geographic:
                x, y = Transformer.from_crs(crs, "OGC:CRS84", always_xy=True).transform(x, y)
            xs.append(x)
            ys.append(y)
    x, y = np.concatenate(xs), np.concatenate(ys)
    ok = np.isfinite(x) & np.isfinite(y)
    return x[ok], y[ok]


def cog_positions(path):
    """Longitude and latitude of the valid pixels, from a small overview."""
    import rasterio
    from rasterio.warp import transform

    with rasterio.open(path) as src:
        s = 400 / max(src.width, src.height, 400)
        h, w = max(1, round(src.height * s)), max(1, round(src.width * s))
        rows, cols = np.nonzero(src.dataset_mask(out_shape=(h, w)))
        t = src.transform
        c, r = (cols + 0.5) * src.width / w, (rows + 0.5) * src.height / h
        xs, ys = t.a * c + t.b * r + t.c, t.d * c + t.e * r + t.f
        lon, lat = transform(src.crs, "OGC:CRS84", xs, ys)
    lon, lat = np.array(lon), np.array(lat)
    ok = np.isfinite(lon) & np.isfinite(lat)
    return lon[ok], lat[ok]
