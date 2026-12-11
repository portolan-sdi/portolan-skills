#!/usr/bin/env python3
"""Build render, probe and blank styles for one collection.

Usage: buildstyle.py STYLE PMTILES USE_BASEMAP BASEMAP_URL OPACITY OUTDIR

BASEMAP_URL is either an XYZ raster template, which becomes a raster source
under the data, or a MapLibre style document URL ending in `.json`, whose
sources and layers are merged in. A vector basemap also supplies `glyphs`
and `sprite`, so its place labels survive, which a raster basemap cannot
offer at an arbitrary zoom.
"""
import json, os, sys, urllib.request

style_path, pmtiles_path, use_basemap, basemap_url, basemap_opacity, outdir = sys.argv[1:7]
use_basemap = use_basemap == "true"
basemap_opacity = float(basemap_opacity)

style = json.load(open(style_path))
# Symbol layers need a glyphs endpoint. Without one the renderer worker dies.
# Browsers still draw the labels from the published style.
layers = [l for l in style.get("layers", []) if l.get("type") != "symbol"]

h = open(pmtiles_path, "rb").read(127)
MINZ, MAXZ = h[100], h[101]


# Repoint every source at the local PMTiles file and keep the source keys the
# layers already reference. The declared zoom range makes MapLibre overzoom
# the deepest stored tile instead of asking for one that does not exist.
def pmtiles_source(src=None):
    return {"type": (src or {}).get("type", "vector"),
            "tiles": ["pmtiles://%s/{z}/{x}/{y}" % pmtiles_path],
            "minzoom": MINZ, "maxzoom": MAXZ}


sources = {k: pmtiles_source(v) for k, v in style.get("sources", {}).items()}
sources = sources or {"data": pmtiles_source()}

white = {"id": "background", "type": "background",
         "paint": {"background-color": "#ffffff"}}


def vector_basemap(url):
    """Fetch a MapLibre style and inline its TileJSON.

    A `url` source makes the renderer fetch the TileJSON itself. Resolving
    it here keeps the style self-contained, so one unreachable document
    cannot turn every thumbnail into bare background.
    """
    with urllib.request.urlopen(url, timeout=30) as r:
        base = json.loads(r.read())
    for src in base.get("sources", {}).values():
        tj_url = src.pop("url", None)
        if not tj_url:
            continue
        with urllib.request.urlopen(tj_url, timeout=30) as r:
            tj = json.loads(r.read())
        src["tiles"] = tj["tiles"]
        src.setdefault("minzoom", tj.get("minzoom", 0))
        src.setdefault("maxzoom", tj.get("maxzoom", 15))
    return base

render = dict(style)
render["sources"] = dict(sources)
# White under the basemap: a failed tile fetch then leaves white rather
# than transparent, and transparent becomes black in JPEG.
base_layers = [white]
if use_basemap and basemap_url.endswith(".json"):
    base = vector_basemap(basemap_url)
    render["glyphs"] = base.get("glyphs")
    render["sprite"] = base.get("sprite")
    for key, src in base.get("sources", {}).items():
        render["sources"].setdefault(f"basemap:{key}", src)
    for layer in base.get("layers", []):
        layer = dict(layer)
        if layer.get("source"):
            layer["source"] = f"basemap:{layer['source']}"
        layer["id"] = f"basemap-{layer['id']}"
        base_layers.append(layer)
elif use_basemap:
    render["sources"]["basemap"] = {
        "type": "raster", "tiles": [basemap_url], "tileSize": 256}
    base_layers.append(
        {"id": "basemap", "type": "raster", "source": "basemap",
         "paint": {"raster-opacity": basemap_opacity}})
render["layers"] = base_layers + layers

probe = dict(style)
probe["sources"] = sources
probe["layers"] = [white] + layers

blank = {"version": 8, "sources": {}, "layers": [white]}

for name, doc in (("render", render), ("probe", probe), ("blank", blank)):
    with open(os.path.join(outdir, "%s-style.json" % name), "w") as f:
        json.dump(doc, f)
print("ok")
