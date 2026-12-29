#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy>=2", "rasterio>=1.4.3"]
# ///
"""Keep one class table for a classified raster, and make the rest from it.

    uv run class_table.py start RASTER > classes.csv        # codes and colors in the file
    uv run class_table.py check classes.csv RASTER [...]    # every code is in the table
    uv run class_table.py color classes.csv IN.tif OUT.tif  # a COG with the color table
    uv run class_table.py stac classes.csv collection.json --asset data
    uv run class_table.py legend classes.csv                # a Markdown table

The columns of classes.csv are value, name, title, color and nodata. `color` is
six hexadecimal digits. `nodata` is true for the one class that has the nodata
value of the raster (PORTO-FMT-057), and empty for the others.
"""
import argparse, csv, json, os, re, sys, tempfile

COLUMNS = ["value", "name", "title", "color", "nodata"]


def whole(value):
    """The class code in a cell. A spreadsheet can write 11 as 11.0."""
    v = float(value or "x")
    if not v.is_integer():
        raise ValueError(value)
    return int(v)


def read_table(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    bad = []
    for i, r in enumerate(rows, 2):
        try:
            r["value"] = whole(r["value"])
        except ValueError:
            bad.append("line %d: value %r is not a whole number" % (i, r["value"]))
        r["nodata"] = (r.get("nodata") or "").strip().lower() == "true"
        r["color"] = (r.get("color") or "").strip().lstrip("#").upper()
        if not re.fullmatch(r"[0-9A-Za-z_-]+", r.get("name") or ""):
            bad.append("line %d: name %r may have letters, digits, - and _ only" % (i, r.get("name")))
        if not (r.get("title") or "").strip():
            bad.append("line %d: the title is empty" % i)
        if not r["nodata"] and not re.fullmatch(r"[0-9A-F]{6}", r["color"]):
            bad.append("line %d: color %r is not six hexadecimal digits" % (i, r["color"]))
    for name in ("value", "name"):
        many = [r[name] for r in rows]
        bad += ["%s %s is in the table twice" % (name, v) for v in sorted({v for v in many if many.count(v) > 1}, key=str)]
    if sum(r["nodata"] for r in rows) > 1:
        bad.append("more than one class has nodata: true, and a raster has one nodata value")
    if bad or not rows:
        raise SystemExit("\n".join(["%s: the table is not usable" % path, *bad]))
    return rows


def codes(path):
    """Pixels of each value in band 1, and the nodata value."""
    import numpy as np
    import rasterio

    counts = {}
    with rasterio.open(path) as src:
        if src.dtypes[0].startswith("float"):
            raise SystemExit("%s holds %s values. Class codes are integers" % (path, src.dtypes[0]))
        for _, window in src.block_windows(1):
            for v, n in zip(*np.unique(src.read(1, window=window), return_counts=True)):
                counts[int(v)] = counts.get(int(v), 0) + int(n)
            if len(counts) > 1024:
                raise SystemExit("%s has more than 1024 values, so it is not a classified raster" % path)
        return counts, src.nodata


def start(raster):
    import rasterio
    from rasterio.enums import ColorInterp

    counts, nodata = codes(raster)
    with rasterio.open(raster) as src:
        palette = src.colormap(1) if src.colorinterp[0] == ColorInterp.palette else {}
    out = csv.writer(sys.stdout, lineterminator="\n")
    out.writerow(COLUMNS)
    for v in sorted(counts):
        rgb = "%02X%02X%02X" % palette[v][:3] if v in palette else ""
        out.writerow([v, "", "", "" if v == nodata else rgb, "true" if v == nodata else ""])


def problems(table, path):
    counts, nodata = codes(path)
    known = {r["value"]: r for r in table}
    out = ["%s: value %d is in %d pixels and not in the table" % (path, v, n)
           for v, n in sorted(counts.items()) if v not in known]
    for r in table:
        if r["nodata"] != (nodata is not None and r["value"] == nodata):
            out.append("%s: class %d has nodata %s, and the nodata value of the raster is %s (PORTO-FMT-057)"
                       % (path, r["value"], str(r["nodata"]).lower(), nodata))
    return out


def color(table, src_path, out_path):
    """Write a COG with the color table. The class codes stay the same."""
    import rasterio
    from rasterio.shutil import copy

    bad = problems(table, src_path)
    if bad:
        raise SystemExit("\n".join(bad))
    with rasterio.open(src_path) as src:
        if src.count != 1 or src.dtypes[0] not in ("uint8", "uint16"):
            raise SystemExit("a color table needs one uint8 or uint16 band, and %s has %d of %s"
                             % (src_path, src.count, src.dtypes[0]))
        profile = dict(driver="GTiff", width=src.width, height=src.height, count=1, dtype=src.dtypes[0],
                       crs=src.crs, transform=src.transform, nodata=src.nodata, tiled=True,
                       blockxsize=512, blockysize=512, compress="deflate", bigtiff="if_safer")
        with tempfile.TemporaryDirectory(dir=os.path.dirname(os.path.abspath(out_path))) as d:
            step = os.path.join(d, "a.tif")
            with rasterio.open(step, "w", **profile) as dst:
                dst.update_tags(**src.tags())
                # Before the pixels, because a TIFF puts its color table in the header.
                dst.write_colormap(1, {r["value"]: (0, 0, 0, 0) if r["nodata"] else
                                       tuple(bytes.fromhex(r["color"])) + (255,) for r in table})
                if src.descriptions[0]:
                    dst.set_band_description(1, src.descriptions[0])
                for _, w in dst.block_windows(1):
                    dst.write(src.read(1, window=w), 1, window=w)
            # Nearest is the overview method that keeps class codes.
            copy(step, out_path, driver="COG", compress="DEFLATE", blocksize=512, overview_resampling="NEAREST")
        with rasterio.open(out_path) as dst:
            if dst.checksum(1) != src.checksum(1):
                raise SystemExit("the values in %s differ from %s" % (out_path, src_path))


def classes(table):
    """classification:classes. The browser draws from color_hint, so each class has one."""
    out = []
    for r in table:
        c = {"value": r["value"], "name": r["name"], "title": r["title"]}
        c |= {"nodata": True} if r["nodata"] else {"color_hint": r["color"]}
        out.append(c)
    return out


def stac(table, path, key, extension):
    with open(path, encoding="utf-8") as f:
        doc = json.load(f)
    asset = doc.get("assets", {}).get(key)
    if asset is None:
        raise SystemExit("%s has no asset %s; assets: %s" % (path, key, ", ".join(doc.get("assets", {}))))
    bands = asset.get("bands") or []
    if len(bands) > 1:
        raise SystemExit("asset %s has %d bands; add the classes to the right one by hand" % (key, len(bands)))
    # The list goes beside the nodata value that it describes.
    band = bands[0] if bands and "nodata" in bands[0] else asset
    for x in (asset, *bands):
        x.pop("classification:classes", None)
    band["classification:classes"] = classes(table)
    # portolan-cli writes viridis on every raster. It is wrong for class codes.
    if asset.pop("render:colormap_name", None):
        print("removed render:colormap_name from %s" % key, file=sys.stderr)
    used = doc.setdefault("stac_extensions", [])
    if not any("/classification/" in u for u in used):
        used.append(extension)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)
        f.write("\n")


def legend(table):
    print("| Value | Class | Color |\n|---|---|---|")
    for r in table:
        print("| %d | %s | %s |" % (r["value"], r["title"].replace("|", "\\|"),
                                    "no data" if r["nodata"] else "`#%s`" % r["color"]))


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(dest="cmd", required=True)
    s.add_parser("start").add_argument("raster")
    for name in ("check", "color", "stac", "legend"):
        c = s.add_parser(name)
        c.add_argument("table")
        if name == "check":
            c.add_argument("rasters", nargs="+")
        elif name == "color":
            c.add_argument("src")
            c.add_argument("out")
        elif name == "stac":
            c.add_argument("document", help="collection.json or an item")
            c.add_argument("--asset", required=True)
            c.add_argument("--extension", default="https://stac-extensions.github.io/classification/v2.0.0/schema.json")
    a = p.parse_args(argv)
    if a.cmd == "start":
        start(a.raster)
        return 0
    table = read_table(a.table)
    if a.cmd == "check":
        bad = [x for r in a.rasters for x in problems(table, r)]
        print("\n".join(bad) or "%d classes, %d rasters, every code is in the table" % (len(table), len(a.rasters)))
        return 1 if bad else 0
    if a.cmd == "color":
        color(table, a.src, a.out)
    elif a.cmd == "stac":
        stac(table, a.document, a.asset, a.extension)
    else:
        legend(table)
    return 0


if __name__ == "__main__":
    sys.exit(main())
