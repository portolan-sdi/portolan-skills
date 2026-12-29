#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.11"
# dependencies = ["defusedxml==0.7.1"]
# ///
"""Convert a graduated (class-break) SLD into a MapLibre style with a `step` ramp.

    uv run sld_graduated.py source.sld LAYER --tiles pmtiles://../data.pmtiles > default.json

portolan-cli converts rules that test for one value. It skips rules that test
for a range, which this script converts:

    <PropertyIsGreaterThan>       <field> > 0
    <PropertyIsLessThanOrEqualTo> <field> <= 3.4725

SLD ranges usually hold their upper bound, and a `step` class holds its lower
bound. A feature that is exactly on a break moves up one class.
"""
import argparse, json, sys

import defusedxml.ElementTree as ET

NO_DATA = "#cccccc"
LOWER = {"PropertyIsGreaterThan": ">", "PropertyIsGreaterThanOrEqualTo": ">="}
UPPER = {"PropertyIsLessThan": "<", "PropertyIsLessThanOrEqualTo": "<="}
SYMBOLS = {"PolygonSymbolizer": ("fill", "fill"), "LineSymbolizer": ("line", "stroke"),
           "PointSymbolizer": ("circle", "fill")}


def tag(el):
    return el.tag.split("}")[-1]


def first(el, name):
    return next((x for x in el.iter() if tag(x) == name), None)


def number(el):
    return float((el.text or "").strip())


def parameter(sym, name):
    for x in sym.iter():
        if tag(x) in ("CssParameter", "SvgParameter") and x.get("name") == name:
            return (x.text or "").strip()
    return None


def read_rule(rule):
    """One class: field, bounds with their operators, geometry, colour, opacity."""
    lo = hi = field = None
    for el in rule.iter():
        t = tag(el)
        if t in LOWER or t in UPPER:
            lit = first(el, "Literal")
            if lit is None:
                continue
            bound = (number(lit), (LOWER | UPPER)[t])
            lo, hi = (bound, hi) if t in LOWER else (lo, bound)
        elif t == "PropertyIsBetween":
            lo = (number(first(first(el, "LowerBoundary"), "Literal")), ">=")
            hi = (number(first(first(el, "UpperBoundary"), "Literal")), "<=")
        elif t in ("PropertyName", "ValueReference") and field is None:
            field = (el.text or "").strip()
    if lo is None and hi is None:
        return None
    for el in rule:
        if tag(el) in SYMBOLS:
            geom, name = SYMBOLS[tag(el)]
            colour = parameter(el, name)
            if colour:
                return {"field": field, "lo": lo, "hi": hi, "geom": geom, "colour": colour,
                        "opacity": float(parameter(el, name + "-opacity") or 1)}
    return None


def convert(sld, source_layer, tiles):
    """A MapLibre style, or an error when the rules are not one set of ranges."""
    rules = [read_rule(r) for r in ET.fromstring(sld).iter() if tag(r) == "Rule"]
    classes = [r for r in rules if r]
    if len(classes) < 2:
        raise SystemExit("fewer than two range rules; portolan-cli converts the other kinds")
    if len({(c["field"], c["geom"]) for c in classes}) > 1:
        raise SystemExit("the rules use more than one field or geometry; write this style by hand")
    if len(classes) < len(rules):
        print("warning: %d of %d rules have no range, and are not in the style"
              % (len(rules) - len(classes), len(rules)), file=sys.stderr)
    classes.sort(key=lambda c: c["lo"][0] if c["lo"] else float("-inf"))
    for a, b in zip(classes, classes[1:]):
        if not b["lo"] or not a["hi"] or a["hi"][0] != b["lo"][0]:
            print("warning: there is a gap or an overlap after the class %s" % a["colour"], file=sys.stderr)
            if not b["lo"]:
                raise SystemExit("two rules have no lower bound; write this style by hand")

    field, geom = classes[0]["field"], classes[0]["geom"]
    value = ["get", field]
    ramp = ["step", value, classes[0]["colour"]]
    for c in classes[1:]:
        ramp += [c["lo"][0], c["colour"]]
    # A step has no outer limits, so a filter keeps the limits of the SLD.
    keep = ["all", ["!=", value, None]]
    for bound in (classes[0]["lo"], classes[-1]["hi"]):
        if bound:
            keep.append([bound[1], value, bound[0]])

    def layer(name, colour, test):
        paint = {geom + "-color": colour, geom + "-opacity": classes[0]["opacity"]}
        paint |= {"fill": {"fill-outline-color": "#ffffff"}, "line": {"line-width": 1.5},
                  "circle": {"circle-radius": 5}}[geom]
        return {"id": name, "type": geom, "source": "data", "source-layer": source_layer,
                "filter": test, "paint": paint}

    return {"version": 8, "name": field, "sources": {"data": {"type": "vector", "url": tiles}},
            "layers": [layer("no-data", NO_DATA, ["==", value, None]), layer("classes", ramp, keep)]}


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("sld")
    p.add_argument("source_layer")
    p.add_argument("--tiles", required=True, help="source URL as the style file sees it")
    a = p.parse_args()
    with open(a.sld, "rb") as f:
        json.dump(convert(f.read(), a.source_layer, a.tiles), sys.stdout, indent=2, ensure_ascii=False)
    print()


if __name__ == "__main__":
    main()
