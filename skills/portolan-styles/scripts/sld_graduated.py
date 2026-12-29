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

It stops at a rule that a `step` cannot hold, such as a range and a value of
another column. A rule with no range is left out, with a warning.

SLD ranges usually hold their upper bound, and a `step` class holds its lower
bound. A feature that is exactly on a break moves up one class.
"""
import argparse, json, sys

import defusedxml.ElementTree as ET

NO_DATA = "#cccccc"
LOWER = {"PropertyIsGreaterThan": ">", "PropertyIsGreaterThanOrEqualTo": ">="}
UPPER = {"PropertyIsLessThan": "<", "PropertyIsLessThanOrEqualTo": "<="}
RANGES = LOWER | UPPER | {"PropertyIsBetween": None}
SYMBOLS = {"PolygonSymbolizer": ("fill", "fill"), "LineSymbolizer": ("line", "stroke"),
           "PointSymbolizer": ("circle", "fill")}


def tag(el):
    return el.tag.split("}")[-1]


def first(el, name):
    return next((x for x in el.iter() if tag(x) == name), None)


def parameter(sym, name):
    for x in sym.iter():
        if tag(x) in ("CssParameter", "SvgParameter") and x.get("name") == name:
            return (x.text or "").strip()
    return None


def comparisons(el):
    """Each test of a filter that joins its tests with And."""
    if tag(el) in ("Filter", "And"):
        for x in el:
            yield from comparisons(x)
    else:
        yield el


def operand(el, name):
    """The number in a test, after a check that the test is a column and a number."""
    lit = None if el is None else first(el, "Literal")
    try:
        return float((lit.text or "").strip())
    except AttributeError:
        raise SystemExit("%s: a test does not compare a column with a number; write this style by hand" % name) from None
    except ValueError:
        raise SystemExit("%s: the limit %r is not a number; write this style by hand" % (name, lit.text)) from None


def read_rule(rule, name):
    """One class: field, bounds with their operators, geometry, colour, opacity.

    None for a rule that tests no range. Stops at a test that a `step` cannot hold.
    """
    flt = next((x for x in rule if tag(x) == "Filter"), None)
    if flt is None or not any(tag(x) in RANGES for x in flt.iter()):
        return None
    lo, hi, fields = [], [], set()
    for el in comparisons(flt):
        t = tag(el)
        if t not in RANGES:
            raise SystemExit("%s: it combines a range with %s, and a step holds ranges only; write this style by hand" % (name, t))
        column = el[0] if len(el) else el
        if tag(column) not in ("PropertyName", "ValueReference") or t != "PropertyIsBetween" and len(el) != 2:
            raise SystemExit("%s: a test does not compare a column with a number; write this style by hand" % name)
        fields.add((column.text or "").strip())
        if t == "PropertyIsBetween":
            lo.append((operand(first(el, "LowerBoundary"), name), ">="))
            hi.append((operand(first(el, "UpperBoundary"), name), "<="))
        else:
            (lo if t in LOWER else hi).append((operand(el, name), (LOWER | UPPER)[t]))
    if len(fields) > 1:
        raise SystemExit("%s: it uses more than one field: %s; write this style by hand" % (name, ", ".join(sorted(fields))))
    for limits, side in ((lo, "lower"), (hi, "upper")):
        if len(limits) > 1:
            raise SystemExit("%s: it has two %s limits; write this style by hand" % (name, side))
    for el in rule:
        if tag(el) in SYMBOLS:
            geom, part = SYMBOLS[tag(el)]
            colour = parameter(el, part)
            if colour:
                return {"field": fields.pop(), "lo": lo[0] if lo else None, "hi": hi[0] if hi else None, "geom": geom,
                        "colour": colour, "opacity": float(parameter(el, part + "-opacity") or 1)}
    raise SystemExit("%s: it has a range and no plain color; write this style by hand" % name)


def convert(sld, source_layer, tiles):
    """A MapLibre style, or an error when the rules are not one set of ranges."""
    rules = [read_rule(r, "rule %d" % i) for i, r in
             enumerate((r for r in ET.fromstring(sld).iter() if tag(r) == "Rule"), 1)]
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
        if a["lo"] and b["lo"] and a["lo"][0] == b["lo"][0]:
            raise SystemExit("two rules have the same lower limit, %g; write this style by hand" % a["lo"][0])
        if not b["lo"] or not a["hi"] or a["hi"][0] != b["lo"][0]:
            print("warning: there is a gap or an overlap after the class %s" % a["colour"], file=sys.stderr)
            if not b["lo"]:
                raise SystemExit("two rules have no lower bound; write this style by hand")

    if len({c["opacity"] for c in classes}) > 1:
        print("warning: the classes have different opacities, and all get that of the first", file=sys.stderr)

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
