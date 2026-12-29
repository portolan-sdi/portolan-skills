#!/usr/bin/env python3
"""Read the signals a thumbnail render needs from one collection.json.

Usage: read_collection.py COLL_DIR [--data PATH_OR_URL] [--style ASSET_KEY]

Prints JSON. The script finds each file by its asset role or link relation,
never by its name. `source` says what to draw: `pmtiles`, `geoparquet` or `cog`.
Use --data to draw another file, such as one item of a raster collection, one
partition, or a PMTiles archive the collection does not link to. The path is
relative to the current directory.
"""
import argparse, json, os

REMOTE = ("http://", "https://", "s3://", "gs://")


def is_cog(asset):
    return (asset.get("type") or "").startswith("image/tiff")


def is_parquet(asset):
    return "parquet" in (asset.get("type") or "")


def kind_of(path):
    """The kind of source a path or URL names, from its extension."""
    p = path.split("?")[0].lower()
    if p.endswith(".pmtiles"):
        return "pmtiles"
    if p.endswith((".tif", ".tiff")):
        return "cog"
    if p.endswith((".parquet", ".geoparquet")) or os.path.isdir(path):
        return "geoparquet"
    raise SystemExit("cannot tell what kind of file %s is" % path)


def roles(asset):
    return asset.get("roles") or []


def pick_style(assets, key=None):
    """The named style, the default one, or the only one. None without styles."""
    styles = [k for k, a in assets.items() if "style" in roles(a)]
    if key:
        if key not in styles:
            raise SystemExit("%s is not a style asset; styles: %s" % (key, ", ".join(styles)))
        return key
    default = [k for k in styles if "default" in roles(assets[k])]
    if len(default) == 1:
        return default[0]
    if len(styles) > 1:
        raise SystemExit("%d of %d style assets carry the default role; it must be one "
                         "(PORTO-CORE-070)" % (len(default), len(styles)))
    return styles[0] if styles else None


def pick_source(coll):
    """(kind, asset key, href) of the file to draw, best first."""
    assets = coll.get("assets", {})
    link = next((l for l in coll.get("links", []) if l.get("rel") == "pmtiles"), None)
    if link:
        return "pmtiles", None, link["href"]
    # A mosaic or overview shows the whole collection, so it wins over the data.
    for role in ("overview", "visual", "data"):
        for key, a in assets.items():
            if role in roles(a) and is_cog(a):
                return "cog", key, a["href"]
    for role in ("data", "collection-mirror"):
        for key, a in assets.items():
            if role in roles(a) and is_parquet(a):
                return "geoparquet", key, a["href"]
    raise SystemExit("no rel: pmtiles link, COG or GeoParquet asset on the collection. "
                     "Pass --data with one item's COG, one partition, or a PMTiles archive")


def catalog_root(directory):
    """The top directory of the catalog that holds a collection."""
    root = d = os.path.realpath(directory)
    while d != os.path.dirname(d):
        if os.path.isdir(os.path.join(d, ".portolan")):
            return d
        d = os.path.dirname(d)
    while os.path.exists(os.path.join(os.path.dirname(root), "catalog.json")) and root != os.path.dirname(root):
        root = os.path.dirname(root)
    return root


def read(coll_dir, data=None, style=None):
    coll_dir = os.path.abspath(coll_dir)
    with open(os.path.join(coll_dir, "collection.json"), encoding="utf-8") as f:
        c = json.load(f)
    assets = c.get("assets", {})

    def resolve(href):
        return href if href.startswith(REMOTE) else os.path.normpath(os.path.join(coll_dir, href))

    if data:
        path = data if data.startswith(REMOTE) else os.path.abspath(data)
        kind = kind_of(path)
        key = next((k for k, a in assets.items() if resolve(a.get("href", "")) == path), None)
    else:
        kind, key, href = pick_source(c)
        path = resolve(href)

    # A PMTiles collection usually has a GeoParquet file too. The frame search
    # reads feature positions from it.
    parquet = next((resolve(a["href"]) for a in assets.values()
                    if "data" in roles(a) and is_parquet(a)), None)
    if kind == "geoparquet":
        parquet = path

    thumb = next((k for k, a in assets.items() if "thumbnail" in roles(a)), None)
    if thumb is None:
        raise SystemExit("no asset with the thumbnail role; run portolan add first")
    target = resolve(assets[thumb]["href"])
    if target.startswith(REMOTE):
        raise SystemExit("the thumbnail %s is remote; work in a local checkout" % target)
    root = catalog_root(coll_dir)
    if os.path.commonpath([root, os.path.realpath(target)]) != root:
        raise SystemExit("the thumbnail %s is outside the catalog %s; correct its href" % (target, root))

    style_key = pick_style(assets, style)
    pm = next((l for l in c.get("links", []) if l.get("rel") == "pmtiles"), {})
    return {
        "id": c.get("id"),
        "title": c.get("title"),
        "bbox": c["extent"]["spatial"]["bbox"][0],
        "source": kind,
        "data": path,
        "asset": key,
        "parquet": parquet,
        "style_key": style_key,
        "style": resolve(assets[style_key]["href"]) if style_key else None,
        "pmtiles_layers": pm.get("pmtiles:layers", []),
        "thumbnail": target,
        "thumbnail_type": assets[thumb].get("type"),
        # table:row_count is from the STAC table extension. portolan-cli writes
        # the geoparquet:* properties, and other tools do not.
        "feature_count": c.get("table:row_count", c.get("geoparquet:feature_count")),
        "geometry_type": c.get("geoparquet:geometry_type"),
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("collection")
    p.add_argument("--data")
    p.add_argument("--style")
    a = p.parse_args()
    print(json.dumps(read(a.collection, a.data, a.style)))
