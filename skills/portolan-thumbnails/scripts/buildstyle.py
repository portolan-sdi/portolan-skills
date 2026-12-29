#!/usr/bin/env python3
"""Build the MapLibre styles that render.py sends to chiitiler.

A module, not a command. `load_basemap` turns a basemap name or URL into a
style fragment. `build` puts a collection's style over it.
"""
import hashlib, json, os, re, struct, urllib.request

SERVICE = "https://tiles.portolan-sdi.org/basemaps"
DEFAULT_BASEMAP = "portolan-paper"
AGENT = "portolan-thumbnails (+https://github.com/portolan-sdi/portolan-skills)"
WHITE = {"id": "background", "type": "background",
         "paint": {"background-color": "#ffffff"}}
# London and Tokyo at zoom 13. Every street basemap differs between the two.
PROBES = ((13, 4093, 2723), (13, 7276, 3225))


class BasemapError(Exception):
    """The basemap cannot be used. The message says why."""


def fetch(url, headers=None):
    req = urllib.request.Request(url, headers={"User-Agent": AGENT, **(headers or {})})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def zoom_range(archive):
    """Minimum and maximum zoom from the header of a local or remote PMTiles."""
    if archive.startswith(("http://", "https://")):
        h = fetch(archive, {"Range": "bytes=0-126"})[:127]
    else:
        with open(archive, "rb") as f:
            h = f.read(127)
    if h[:7] != b"PMTiles" or len(h) < 127:
        raise SystemExit("%s is not a PMTiles archive" % archive)
    return h[100], h[101]


def plain(html):
    """Attribution text without its HTML tags."""
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", html or "")).strip()


def vector_basemap(url):
    """Fetch a MapLibre style and write its TileJSON documents into it.

    Attribution lives in the TileJSON, and a fetch that fails here is easier to
    report than one that fails inside the renderer.
    """
    base = json.loads(fetch(url))
    credits = []
    for src in base.get("sources", {}).values():
        if src.get("url", "").startswith("http"):
            tj = json.loads(fetch(src.pop("url")))
            src["tiles"] = tj["tiles"]
            src.setdefault("minzoom", tj.get("minzoom", 0))
            src.setdefault("maxzoom", tj.get("maxzoom", 15))
            src.setdefault("attribution", tj.get("attribution", ""))
        credits.append(plain(src.get("attribution")))
    base["credit"] = ", ".join(dict.fromkeys(c for c in credits if c))
    return base


def raster_basemap(template, maxzoom=None):
    """A raster basemap, after a check that it is a map.

    A provider that moves behind an API key can answer 200 with one placeholder
    image for every tile. Two distant cities then have the same bytes.
    """
    digests = set()
    for z, x, y in PROBES:
        url = template.replace("{z}", str(z)).replace("{x}", str(x)).replace("{y}", str(y))
        digests.add(hashlib.sha256(fetch(url)).hexdigest())
    if len(digests) == 1:
        raise BasemapError("every tile is the same image, so the provider sends a placeholder")
    if maxzoom is None:
        # Past zoom 15 the Esri gray canvases draw "Map data not yet available".
        maxzoom = 15 if "/Canvas/World_" in template else 19
    return {"sources": {"raster": {"type": "raster", "tiles": [template],
                                   "tileSize": 256, "maxzoom": maxzoom}},
            "layers": [{"id": "raster", "type": "raster", "source": "raster"}],
            "credit": ""}


def load_basemap(name, maxzoom=None):
    """None for "none"; otherwise a style fragment with `credit` and `name`.

    `name` is a style of the Portolan tile service, the URL of a MapLibre style
    that ends in .json, or a raster template with {z}, {x} and {y}.
    """
    if name == "none":
        return None
    try:
        if "{z}" in name:
            base = raster_basemap(name, maxzoom)
        else:
            url = name if name.startswith("http") else "%s/styles/%s.json" % (SERVICE, name)
            base = vector_basemap(url)
    except (OSError, ValueError, KeyError) as e:
        raise BasemapError("%s: %s" % (type(e).__name__, e)) from e
    base["name"] = name
    return base


def basemap_parts(base):
    """Sources, lower layers and label layers, with `basemap:` before each name."""
    if not base:
        return {}, [], []
    sources = {"basemap:" + k: v for k, v in base["sources"].items()}
    under, labels = [], []
    for layer in base["layers"]:
        layer = {**layer, "id": "basemap:" + layer["id"]}
        # chiitiler 2.1.1 draws some dashed lines in solid black at zooms
        # between two whole numbers, such as the tunnel casings of Paper and Positron.
        layer["paint"] = {k: v for k, v in layer.get("paint", {}).items() if k != "line-dasharray"}
        if "source" in layer:
            layer["source"] = "basemap:" + layer["source"]
        (labels if layer["type"] == "symbol" else under).append(layer)
    return sources, under, labels


def local_source(src, style_path, archive):
    """Point one vector source at its archive on disk, with its real zoom range.

    Without the range, MapLibre asks for tiles down to zoom 22 and draws
    nothing where the archive has none.
    """
    url = src.get("url", "")
    if url.startswith("pmtiles://"):
        named = url[len("pmtiles://"):]
        if not named.startswith("http"):
            named = os.path.normpath(os.path.join(os.path.dirname(style_path), named))
        if named.startswith("http") or os.path.exists(named):
            archive = named
    lo, hi = zoom_range(archive)
    return {"type": "vector", "tiles": ["pmtiles://%s/{z}/{x}/{y}" % archive],
            "minzoom": lo, "maxzoom": hi}


def build(style, style_path, archive, base, labels=True):
    """Return (render, background): the thumbnail's style, and the same without data.

    From bottom to top: white, the basemap, the data, the basemap's labels, the
    collection's labels. MapLibre places the top labels first, so the
    collection's own names win a collision. The collection's background layers
    are left out, because they hide the basemap. Its raster layers are in both
    styles, because a photo under the data does not show that the data draws.
    """
    sources, under, place_names = basemap_parts(base)
    data, own_names, photos = [], [], []
    has_glyphs = bool(style.get("glyphs"))
    for layer in style.get("layers", []):
        if layer["type"] == "background":
            continue
        if layer["type"] == "raster":
            photos.append(layer)
        if layer["type"] != "symbol":
            data.append(layer)
        elif labels and has_glyphs:
            own_names.append(layer)
    if not labels:
        place_names = []

    top = {"version": 8, "sources": sources, "layers": [WHITE] + under}
    # One style holds one glyphs URL. The tile service answers for every font
    # name, so its URL also serves a collection that names another host.
    glyphs = (base or {}).get("glyphs") or style.get("glyphs")
    sprite = style.get("sprite") or (base or {}).get("sprite")
    if labels and glyphs:
        top["glyphs"] = glyphs
    if labels and sprite:
        top["sprite"] = sprite

    own = {k: local_source(s, style_path, archive) if s.get("type", "vector") == "vector" else s
           for k, s in style.get("sources", {}).items()}
    under_data = {k: own[k] for k in dict.fromkeys(l["source"] for l in photos) if k in own}
    background = {**top, "sources": {**sources, **under_data}, "layers": top["layers"] + photos + place_names}
    render = {**top, "sources": {**sources, **own},
              "layers": top["layers"] + data + place_names + own_names}
    return render, background
