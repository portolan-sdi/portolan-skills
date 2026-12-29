#!/usr/bin/env python3
"""Find the style defects that rashid does not report, and fix some of them.

    python3 lint_style.py PATH [PATH ...] [--fix] [--offline]

PATH is a collection, or a directory of them. The script reads every asset with
the `style` role and compares it with the tiles it draws. ERROR means that the
map is wrong or does not load. WARN means look at it. NOTE is information. The
exit code is 1 when an ERROR is left.

--fix writes the repairs that have one right answer. Run `portolan check --fix`
after it, because a changed file needs a new size and checksum.
"""
import argparse, copy, gzip, hashlib, json, os, struct, sys, urllib.parse, urllib.request

SERVICE_GLYPHS = "https://tiles.portolan-sdi.org/basemaps/fonts/{fontstack}/{range}.pbf"
POINTS_ONLY = ["match", ["geometry-type"], ["Point", "MultiPoint"], True, False]
WHITE = {"#fff", "#ffffff", "white", "rgb(255,255,255)", "rgb(255, 255, 255)"}
NO_DATA = "#cccccc"


# --- the archive ------------------------------------------------------------

def read_archive(path):
    """Zoom range and vector layers of a local PMTiles file."""
    with open(path, "rb") as f:
        h = f.read(127)
        if h[:7] != b"PMTiles" or len(h) < 127:
            raise ValueError("not a PMTiles version 3 archive")
        start, length = struct.unpack("<QQ", h[24:40])
        f.seek(start)
        raw = f.read(length)
    if h[97] == 2:
        raw = gzip.decompress(raw)
    try:
        meta = json.loads(raw or b"{}")
    except ValueError:  # another compression
        meta = {}
    return {"min": h[100], "max": h[101],
            "layers": {l["id"]: l for l in meta.get("vector_layers", [])}}


# --- expressions ------------------------------------------------------------

def walk(e):
    """Every list and object inside a JSON value."""
    if isinstance(e, (list, dict)):
        yield e
        for x in e.values() if isinstance(e, dict) else e:
            yield from walk(x)


def is_get(e):
    return isinstance(e, list) and len(e) == 2 and e[0] == "get" and isinstance(e[1], str)


def filled(test, result=True):
    """Columns that have a value whenever `test` gives `result`."""
    if not isinstance(test, list) or len(test) < 2:
        return set()
    op, a = test[0], test[1:]
    if op == "!":
        return filled(a[0], not result)
    if op in ("all", "any"):
        parts = [filled(x, result) for x in a]
        return set.union(*parts) if (op == "all") == result else set.intersection(*parts)
    if op in ("has", "!has") and (op == "has") == result:
        return {a[0]} if len(a) == 1 and isinstance(a[0], str) else set()
    if op in ("==", "!=") and len(a) == 2:
        if is_get(a[0]) and a[1] is None and (op == "!=") == result:
            return {a[0][1]}
        if isinstance(a[0], list) and len(a[0]) == 2 and a[0][0] == "typeof" and is_get(a[0][1]) and a[1] == "number" and (op == "==") == result:
            return {a[0][1][1]}
    return set()


def ramps(e, safe=frozenset()):
    """Columns that a `step` or `interpolate` reads with no test for a missing value."""
    if not isinstance(e, list) or not e or e[0] == "literal":
        return
    if e[0] == "case":
        for test, out in zip(e[1:-1:2], e[2:-1:2]):
            yield from ramps(out, safe | filled(test))
            safe = safe | filled(test, False)
        yield from ramps(e[-1], safe)
        return
    column = ramp_input(e)
    if is_get(column) and column[1] not in safe:
        yield column[1]
    for x in e[1:]:
        yield from ramps(x, safe)


def ramp_input(e):
    """What a `step` or `interpolate` reads: a column or the zoom. None for another expression."""
    if isinstance(e, list) and len(e) > 2 and isinstance(e[0], str):
        return e[1] if e[0] == "step" else e[2] if e[0].startswith("interpolate") else None
    return None


def whole_ramp(e):
    """The column of a color that is one ramp, or one ramp at each zoom. None for another color."""
    column = ramp_input(e)
    if is_get(column):
        return column[1]
    if column == ["zoom"]:
        found = {whole_ramp(x) for x in (e[2::2] if e[0] == "step" else e[4::2])}
        return found.pop() if len(found) == 1 else None
    return None


def stops(e):
    return e[3::2]


def filter_parts(flt):
    return flt[1:] if isinstance(flt, list) and flt and flt[0] == "all" else [flt]


def guards(flt, column):
    """True when a filter drops the features with no value."""
    if column in filled(flt):
        return True
    # In a filter, a comparison with a missing value is false.
    return any(isinstance(p, list) and len(p) == 3 and p[0] in ("==", "<", "<=", ">", ">=")
               and p[1] in (["get", column], column) and p[2] is not None for p in filter_parts(flt))


def takes_empty(flt, column):
    """True when a filter keeps only the features with no value."""
    return any(column in filled(p, False) for p in filter_parts(flt))


def has_geometry_test(flt):
    return any(isinstance(x, list) and (x == ["geometry-type"] or x[1:2] == ["$type"]) for x in walk(flt))


def syntax(flt):
    """"old", "expression", or "both" for a filter that is valid as either.

    The same rules as classifyFilter in the MapLibre style specification.
    """
    if isinstance(flt, bool) or flt is None:
        return "both"
    if not isinstance(flt, list) or not flt:
        return "old"
    op = flt[0]
    if op == "has":
        return "old" if len(flt) < 2 or flt[1] in ("$id", "$type") else "both" if len(flt) == 2 else "expression"
    if op == "in":
        return "expression" if len(flt) > 2 and (not isinstance(flt[1], str) or isinstance(flt[2], list)) else "old"
    if op in ("!in", "!has", "none"):
        return "old"
    if op in ("==", "!=", ">", ">=", "<", "<="):
        return "expression" if len(flt) != 3 or isinstance(flt[1], list) or isinstance(flt[2], list) else "old"
    if op in ("any", "all"):
        kinds = {syntax(x) for x in flt[1:]}
        return "expression" if "expression" in kinds else "old" if "old" in kinds else "both"
    return "expression"


def mixed(flt):
    """True when an expression filter has an old-style part, which MapLibre refuses."""
    return syntax(flt) == "expression" and flt[0] in ("all", "any", "!") and any(
        syntax(x) == "old" or mixed(x) for x in flt[1:])


def with_filter(layer, test):
    flt = layer.get("filter")
    if flt is None:
        layer["filter"] = test
    else:
        layer["filter"] = ["all", test, *filter_parts(flt)]


def labels(match):
    for x in match[2:-1:2]:
        yield from x if isinstance(x, list) else [x]


def as_text(v):
    if isinstance(v, bool):
        return str(v).lower()
    return str(int(v)) if isinstance(v, float) and v.is_integer() else str(v)


def drop_duplicates(match):
    """Remove repeated labels with equal outputs. Raise on conflicting outputs."""
    seen, out, dropped = {}, [], 0
    for label, value in zip(match[2:-1:2], match[3:-1:2]):
        many = label if isinstance(label, list) else [label]
        keep = []
        for x in many:
            key = (type(x) is str, x)
            if key in seen:
                if seen[key] != value:
                    raise ValueError("a repeated label has different outputs")
                dropped += 1
            else:
                seen[key] = value
                keep.append(x)
        if keep:
            out += [keep if isinstance(label, list) else keep[0], value]
    match[2:-1] = out
    return dropped


# --- the checks -------------------------------------------------------------

class Report:
    def __init__(self, fix):
        self.fix, self.rows, self.fixed = fix, [], 0

    def add(self, level, where, text):
        self.rows.append((level, where, text))

    def repair(self, level, where, text, action):
        """Do the repair when --fix is on. Otherwise report the defect."""
        if self.fix:
            action()
            self.fixed += 1
            self.add("FIXED", where, text)
        else:
            self.add(level, where, text + " (--fix repairs this)")

    def repair_filter(self, level, where, text, layer, action):
        """A repair that adds an expression to the filter of a layer."""
        if syntax(layer.get("filter")) == "old" or mixed(layer.get("filter")):
            self.add(level, where, text + ". --fix cannot add to its old-style filter; write the filter as an expression")
        else:
            self.repair(level, where, text, action)


def check_source(name, src, style_path, linked, r):
    """Check one vector source. Returns its archive when it is a local file."""
    def found(path):
        try:
            return read_archive(path)
        except (OSError, ValueError) as e:
            r.add("ERROR", name, "%s: %s" % (path, e))
            return None

    here = os.path.dirname(style_path)
    url = src.get("url")
    if not url and not src.get("tiles"):
        if not linked:
            r.add("ERROR", name, "the source has no url, and the collection has no local rel: pmtiles link")
            return None
        rel = "pmtiles://" + os.path.relpath(linked, here).replace(os.sep, "/")
        r.repair("ERROR", name, "the source has no url, so no tiles load", lambda: src.update(url=rel))
        return found(linked)
    if not url:
        return None
    path = url.removeprefix("pmtiles://")
    if "://" in path:
        return None
    path = os.path.normpath(os.path.join(here, path))
    if not os.path.exists(path):
        r.add("ERROR", name, "%s does not exist" % url)
        return None
    if not path.endswith(".pmtiles"):
        r.add("NOTE", name, "%s is not an archive of tiles, so MapLibre cannot draw this style" % url)
        return None
    if not url.startswith("pmtiles://"):
        r.repair("ERROR", name, "the url of an archive needs pmtiles:// before it",
                 lambda: src.update(url="pmtiles://" + url))
    archive = found(path)
    if archive:
        for key, want in (("minzoom", archive["min"]), ("maxzoom", archive["max"])):
            if key in src and src[key] != want:
                r.repair("ERROR", name, "%s is %s, and the archive has %s" % (key, src[key], want),
                         lambda key=key, want=want: src.update({key: want}))
    return archive


def check_tile_layer(layer, archive, tiled, r):
    """Compare a style layer with the tile layer it draws. Returns the column types.

    `tiled` is false when the source is not vector tiles, which have named layers.
    """
    where, name = layer["id"], layer.get("source-layer")
    if not archive or not archive["layers"]:
        if not name and tiled:
            r.add("ERROR", where, "the layer names no source-layer, so the style does not load")
        return None
    if name not in archive["layers"]:
        only = list(archive["layers"])
        text = "source-layer is %s, and the archive has %s" % (name, ", ".join(only))
        if len(only) == 1:
            r.repair("ERROR", where, text, lambda: layer.update({"source-layer": only[0]}))
            name = only[0]
        else:
            r.add("ERROR", where, text)
            return None
    tiles = archive["layers"][name]
    lo, hi = tiles.get("minzoom", archive["min"]), tiles.get("maxzoom", archive["max"])
    # Tiles are drawn past the last zoom of the archive, but not past that of
    # a layer that stops earlier.
    if layer.get("maxzoom", 24) <= lo or (hi < archive["max"] and layer.get("minzoom", 0) > hi):
        r.add("ERROR", where, "it is on at zooms where the tiles do not have %s (%d to %d)" % (name, lo, hi))
    return tiles.get("fields") or None


def check_expressions(layer, fields, r):
    where = layer["id"]
    parts = [layer.get("paint", {}), layer.get("layout", {}), layer.get("filter", [])]
    if fields:
        for x in walk(parts):
            if is_get(x) and x[1] not in fields:
                r.add("ERROR", where, "the tiles have no column %s" % x[1])
    if mixed(layer.get("filter")):
        r.add("ERROR", where, "the filter mixes the old syntax with expressions, so the style does not load")
    for x in walk(parts):
        if not isinstance(x, list) or not x or not isinstance(x[0], str):
            continue
        if x[0] == "match" and len(x) >= 5:
            check_match(x, fields, where, r)
        elif x[0] in ("step", "interpolate") and len(x) > 4:
            s = stops(x)
            if any(b <= a for a, b in zip(s, s[1:]) if isinstance(a, (int, float)) and isinstance(b, (int, float))):
                r.add("ERROR", where, "the breaks of a %s do not increase: %s" % (x[0], s))


def check_match(m, fields, where, r):
    many = list(labels(m))
    if any(not isinstance(x, (str, int, float, bool)) for x in many):
        r.add("ERROR", where, "match labels must be all integers or all strings")
        return
    text = [isinstance(x, str) for x in many]
    whole = all(isinstance(x, str) or not isinstance(x, bool) and float(x).is_integer() for x in many)
    converted = (any(text) and not all(text)) or not whole
    if not converted and fields and is_get(m[1]):
        kind = str(fields.get(m[1][1], "")).lower()
        if (kind == "number" and all(text)) or (kind == "string" and not any(text)):
            r.add("ERROR", where, "%s is a %s in the tiles, and the match labels are not, so no branch applies"
                  % (m[1][1], kind))
    proposed = copy.deepcopy(m)
    if converted:
        if not isinstance(proposed[1], list) or proposed[1][:1] != ["to-string"]:
            proposed[1] = ["to-string", proposed[1]]
        proposed[2:-1:2] = [[as_text(v) for v in x] if isinstance(x, list) else as_text(x) for x in proposed[2:-1:2]]
    try:
        copies = drop_duplicates(proposed)
    except ValueError:
        r.add("ERROR", where, "match labels repeat with different outputs. Choose which output to keep")
        return
    if converted:
        r.repair("ERROR", where, "match labels must be all integers or all strings, or the style does not load",
                 lambda: m.__setitem__(slice(None), proposed))
    elif copies:
        r.repair("ERROR", where, "%d match labels repeat an earlier one, or the style does not load" % copies,
                 lambda: m.__setitem__(slice(None), proposed))



def check_paint(layer, layers, r):
    where, kind, paint = layer["id"], layer["type"], layer.get("paint", {})
    if paint.get(kind + "-opacity") == 0:
        r.add("WARN", where, "%s-opacity is 0, so the layer does not show" % kind)
    colour = paint.get(kind + "-color")
    if isinstance(colour, str) and colour.lower() in WHITE:
        if kind == "circle" and not paint.get("circle-stroke-width"):
            r.add("WARN", where, "white circles with no stroke do not show on a light basemap")
        if kind == "fill" and not paint.get("fill-outline-color"):
            r.add("WARN", where, "a white fill with no outline does not show on a light basemap")
    for column in dict.fromkeys(ramps(colour)):
        if guards(layer.get("filter"), column):
            continue
        text = "a feature with no value for %s draws in black" % column
        if set(ramps(colour)) != {column} or whole_ramp(colour) != column:
            r.add("WARN", where, text + ". --fix leaves a color with other parts alone; test for the value in it")
            continue

        def split(column=column):
            same = [l for l in layers if l is not layer and l["type"] == kind and l.get("source") == layer["source"]
                    and l.get("source-layer") == layer.get("source-layer")]
            if not any(takes_empty(l.get("filter"), column) for l in same):
                gray = copy.deepcopy(layer)
                gray["id"] = free_id(where + "-no-data", layers)
                for k, v in gray["paint"].items():
                    if k.endswith("-color") and column in ramps(v):
                        gray["paint"][k] = NO_DATA
                with_filter(gray, ["==", ["get", column], None])
                layers.insert(layers.index(layer), gray)
            with_filter(layer, ["!=", ["get", column], None])
        r.repair_filter("WARN", where, text, layer, split)


def free_id(name, layers):
    used, n = {l["id"] for l in layers}, 1
    new = name
    while new in used:
        n += 1
        new = "%s-%d" % (name, n)
    return new


def check_labels(style, r, offline):
    for layer in [l for l in style["layers"] if l["type"] == "symbol"]:
        where, field = layer["id"], layer.get("layout", {}).get("text-field")
        if field in (None, "", ["get"], ["get", ""]) and not layer.get("layout", {}).get("icon-image"):
            r.repair("ERROR", where, "the label layer names no column", lambda l=layer: style["layers"].remove(l))
            continue
        if field and not style.get("glyphs"):
            r.repair("ERROR", where, "the style has labels and no glyphs URL, so they do not show",
                     lambda: style.update(glyphs=SERVICE_GLYPHS))
    if offline or style.get("glyphs") != SERVICE_GLYPHS:
        return
    named = set()
    for layer in style["layers"]:
        stack = layer.get("layout", {}).get("text-font", [])
        if stack and all(isinstance(x, str) for x in stack):
            named.add(stack[0])
        named |= {x[1][0] for x in walk(stack) if isinstance(x, list) and x[:1] == ["literal"]}
    for font in sorted(named):
        try:
            if not is_hosted(font):
                r.add("ERROR", "glyphs", "the tile service does not have %s and sends Noto Sans; "
                      "see https://tiles.portolan-sdi.org/llms.txt" % font)
        except OSError as e:
            r.add("NOTE", "glyphs", "fonts not checked: %s" % e)
            return


def font_digest(font):
    url = SERVICE_GLYPHS.replace("{fontstack}", urllib.parse.quote(font)).replace("{range}", "0-255")
    with urllib.request.urlopen(url, timeout=20) as f:
        return hashlib.sha256(f.read()).hexdigest()


def is_hosted(font):
    """The service answers for every name, so compare with a family that does not exist."""
    if font.lower().startswith("noto sans"):
        return True
    return font_digest(font) not in {font_digest("No Such Family " + cut) for cut in ("Regular", "Medium", "Italic")}


def legend(style):
    """The kind of the first legend, as in portolan-browser's extractLegend.

    "classes" for a match or step, "one color" for one plain color, else None.
    """
    def color(layer):
        return layer.get("paint", {}).get(layer["type"] + "-color") if layer["type"] in ("fill", "circle", "line") else None

    def features(layer):
        return layer.get("source"), layer.get("source-layer")

    # A line over the features of a colored fill or circle is their outline.
    areas = {features(l) for l in style["layers"] if l["type"] in ("fill", "circle") and color(l) is not None}
    colors = []
    for layer in style["layers"]:
        e = color(layer)
        if e is None or layer["type"] == "line" and features(layer) in areas:
            continue
        while isinstance(e, list) and e[:2] == ["step", ["zoom"]]:
            e = e[2]
        colors.append(e)
    for e in colors:
        if isinstance(e, list) and e and e[0] in ("match", "step"):
            if all(isinstance(c, str) for c in (e[3:-1:2] if e[0] == "match" else e[2::2])):
                return "classes"
    return "one color" if any(isinstance(e, str) for e in colors) else None


def lint(style, style_path, linked=None, fix=False, offline=True):
    """Check one style. Returns a Report. With `fix`, changes `style`."""
    r = Report(fix)
    if style.get("version") != 8 or not style.get("layers"):
        r.add("ERROR", "style", "it needs version 8 and at least one layer")
        return r
    archives = {}
    for name, src in style.get("sources", {}).items():
        if "type" not in src:
            text = "the source has no type, so the style does not load"
            if any(l.get("source") == name and "source-layer" in l for l in style["layers"]):
                r.repair("ERROR", name, text, lambda src=src: src.update(type="vector"))
            else:
                r.add("ERROR", name, text)
        if src.get("type", "vector") == "vector":
            archives[name] = check_source(name, src, style_path, linked, r)
    layers = style["layers"]
    shaped = {(l.get("source"), l.get("source-layer")) for l in layers if l["type"] in ("fill", "line")}
    for layer in list(layers):
        if layer["type"] == "background":
            continue
        if layer.get("source") not in style.get("sources", {}):
            r.add("ERROR", layer["id"], "the style has no source named %s" % layer.get("source"))
            continue
        circles = layer["type"] == "circle" and (layer["source"], layer.get("source-layer")) in shaped
        if circles and not has_geometry_test(layer.get("filter")):
            r.repair_filter("ERROR", layer["id"], "it draws a circle at every vertex of a line or polygon", layer,
                            lambda l=layer: with_filter(l, POINTS_ONLY))
        src = style["sources"][layer["source"]]
        tiled = src.get("type") == "vector" and not src.get("url", "").endswith("parquet")
        fields = check_tile_layer(layer, archives.get(layer["source"]), tiled, r)
        check_expressions(layer, fields, r)
        check_paint(layer, layers, r)
    check_labels(style, r, offline)
    kind = legend(style)
    if kind is None:
        r.add("NOTE", "style", "the browser shows no legend for it")
    elif kind == "one color":
        name = (style.get("name") or "").strip()
        r.add("NOTE", "style", "%sthe legend is one color, %s" % (
            "" if any(is_get(x) for l in layers if l["type"] != "symbol" for k, v in l.get("paint", {}).items()
                      if k.endswith("-color") for x in walk(v)) else "all features have the same color, and ",
            "labeled %r" % name if name else "labeled with a layer id, because the style has no name"))
    return r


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


def collections(paths):
    for root in paths:
        for d, dirs, files in os.walk(root):
            dirs[:] = sorted(x for x in dirs if not x.startswith("."))
            if "collection.json" in files:
                yield d


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("paths", nargs="+")
    p.add_argument("--fix", action="store_true")
    p.add_argument("--offline", action="store_true", help="do not ask the tile service about fonts")
    a = p.parse_args()
    count = {"ERROR": 0, "WARN": 0, "NOTE": 0, "FIXED": 0}
    styles = 0
    for d in collections(a.paths):
        with open(os.path.join(d, "collection.json"), encoding="utf-8") as f:
            coll = json.load(f)

        def show(level, name, where, text):
            count[level] += 1
            print("%-5s %s [%s] %s" % (level, os.path.join(d, name), where, text))

        root = catalog_root(d)

        def local(href):
            return None if "://" in href else os.path.normpath(os.path.join(d, href))

        link = next((l for l in coll.get("links", []) if l.get("rel") == "pmtiles"), None)
        linked = local(link["href"]) if link else None
        there, listed = {}, link.get("pmtiles:layers", []) if link else []
        if linked and os.path.exists(linked):
            try:
                there = read_archive(linked)["layers"]
                for name in listed:
                    if there and name not in there:
                        show("ERROR", "collection.json", "pmtiles:layers", "%s is not in the archive, which has %s"
                             % (name, ", ".join(there)))
            except ValueError as e:
                show("ERROR", link["href"], "pmtiles", str(e))
        for key, asset in coll.get("assets", {}).items():
            path = local(asset["href"]) if "style" in (asset.get("roles") or []) else None
            if not path:
                continue
            styles += 1
            try:
                with open(path, encoding="utf-8") as f:
                    style = json.load(f)
            except (OSError, ValueError) as e:
                show("ERROR", asset["href"], key, str(e))
                continue
            # `portolan add` lists only the first layer of an archive, each time it runs.
            drawn = {l.get("source-layer") for l in style.get("layers", [])}
            for name in there if "default" in asset["roles"] else ():
                if name in drawn and name not in listed:
                    show("WARN", "collection.json", "pmtiles:layers", "the default style draws %s, and the list does not have it" % name)
            fix = a.fix
            if os.path.commonpath([root, os.path.realpath(path)]) != root:
                show("ERROR", asset["href"], key, "the style is outside the catalog %s, so --fix does not write it" % root)
                fix = False
            report = lint(style, path, linked, fix, a.offline)
            for level, where, text in report.rows:
                show(level, os.path.relpath(path, d), where, text)
            if report.fixed:
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(style, f, ensure_ascii=False, indent=2)
                    f.write("\n")
    print("%d styles: %d errors, %d warnings, %d notes, %d fixed"
          % (styles, count["ERROR"], count["WARN"], count["NOTE"], count["FIXED"]))
    return 1 if count["ERROR"] or not styles else 0


if __name__ == "__main__":
    sys.exit(main())
