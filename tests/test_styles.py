"""skills/portolan-styles/scripts, on small files. No network."""

from __future__ import annotations

import copy
import gzip
import importlib.util
import json
import struct
import sys
from pathlib import Path

import pytest

duckdb = pytest.importorskip("duckdb")

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "skills" / "portolan-styles" / "scripts"


def load(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


ls = load("lint_style")
stats = load("style_stats")


def pmtiles(path: Path, layers: dict, lo=0, hi=9) -> Path:
    """A PMTiles header and metadata. `layers` is layer name -> column types."""
    meta = gzip.compress(json.dumps(
        {"vector_layers": [{"id": n, "fields": f, "minzoom": lo, "maxzoom": hi} for n, f in layers.items()]}).encode())
    h = bytearray(127)
    h[:8] = b"PMTiles\x03"
    h[24:40] = struct.pack("<QQ", 127, len(meta))
    h[97], h[100], h[101] = 2, lo, hi
    path.write_bytes(bytes(h) + meta)
    return path


FIELDS = {"kind": "String", "code": "Number", "v": "Number"}


@pytest.fixture
def archive(tmp_path):
    (tmp_path / "styles").mkdir()
    return pmtiles(tmp_path / "a.pmtiles", {"a": FIELDS})


def style(*layers, **extra):
    return {"version": 8, "sources": {"data": {"type": "vector", "url": "pmtiles://../a.pmtiles"}},
            "layers": [{"id": "l%d" % i, "source": "data", "source-layer": "a", **l} for i, l in enumerate(copy.deepcopy(layers))], **extra}


def run(archive, s, fix=False):
    return ls.lint(s, str(archive.parent / "styles" / "s.json"), str(archive), fix)


def found(report, level):
    return [text for l, _, text in report.rows if l == level]


GOOD = {"type": "fill", "paint": {"fill-color": ["match", ["get", "kind"], "a", "#111111", "#cccccc"]}}


def test_a_good_style_has_no_findings(archive):
    assert run(archive, style(GOOD)).rows == []


# Each case: the layer, extra style keys, and a part of the one ERROR or WARN.
CASES = {
    "missing column": ({"type": "fill", "paint": {"fill-color": ["match", ["get", "nope"], "a", "#111", "#ccc"]}}, {}, "no column nope"),
    "wrong layer name": ({**GOOD, "source-layer": "b"}, {}, "source-layer is b"),
    "repeated label": ({"type": "fill", "paint": {"fill-color": ["match", ["get", "kind"], "a", "#111", "a", "#222", "#ccc"]}}, {}, "repeat"),
    "mixed labels": ({"type": "fill", "paint": {"fill-color": ["match", ["get", "code"], 1, "#111", "x", "#222", "#ccc"]}}, {}, "all integers or all strings"),
    "float labels": ({"type": "fill", "paint": {"fill-color": ["match", ["get", "code"], 1.5, "#111", 2, "#222", "#ccc"]}}, {}, "all integers or all strings"),
    "text labels on a number": ({"type": "fill", "paint": {"fill-color": ["match", ["get", "code"], "1", "#111", "2", "#222", "#ccc"]}}, {}, "no branch applies"),
    "breaks go down": ({"type": "fill", "filter": ["has", "v"], "paint": {"fill-color": ["step", ["get", "v"], "#111", 5, "#222", 5, "#333"]}}, {}, "do not increase"),
    "null is black": ({"type": "fill", "paint": {"fill-color": ["step", ["get", "v"], "#111", 5, "#222"]}}, {}, "draws in black"),
    "invisible": ({"type": "fill", "paint": {"fill-opacity": 0, **GOOD["paint"]}}, {}, "opacity is 0"),
    "white circle": ({"type": "circle", "paint": {"circle-color": "#FFFFFF"}}, {}, "white circles"),
    "labels without fonts": ({"type": "symbol", "layout": {"text-field": ["get", "kind"]}}, {}, "no glyphs URL"),
    "empty label": ({"type": "symbol", "layout": {"text-field": ["get", ""]}}, {"glyphs": "x"}, "names no column"),
    "no such source": ({**GOOD, "source": "other"}, {}, "no source named other"),
    "off where tiles exist": ({**GOOD, "maxzoom": 0}, {}, "zooms where the tiles do not have"),
}


@pytest.mark.parametrize("case", CASES)
def test_each_defect_is_reported(archive, case):
    layer, extra, text = CASES[case]
    r = run(archive, style(layer, **extra))
    assert any(text in t for t in found(r, "ERROR") + found(r, "WARN")), r.rows


def test_fix_leaves_nothing_to_fix(archive):
    s = style(*[CASES[c][0] for c in ("wrong layer name", "repeated label", "mixed labels", "float labels",
                                      "null is black", "labels without fonts", "empty label")])
    del s["sources"]["data"]["url"]
    run(archive, s, fix=True)
    again = run(archive, copy.deepcopy(s))
    assert found(again, "ERROR") == [] and found(again, "WARN") == []
    assert s["sources"]["data"]["url"] == "pmtiles://../a.pmtiles"


def test_only_the_archive_source_gets_a_url(archive):
    s = style(GOOD)
    s["sources"]["photo"] = {"type": "raster", "tiles": ["https://x/{z}/{x}/{y}.png"], "maxzoom": 19}
    before = copy.deepcopy(s)
    run(archive, s, fix=True)
    assert s == before


def test_declared_zooms_come_from_the_archive(archive):
    s = style(GOOD)
    s["sources"]["data"] |= {"minzoom": 0, "maxzoom": 15}
    run(archive, s, fix=True)
    assert s["sources"]["data"]["maxzoom"] == 9


def test_no_data_gets_its_own_gray_layer(archive):
    s = style(CASES["null is black"][0])
    run(archive, s, fix=True)
    gray, ramp = s["layers"]
    assert gray["paint"]["fill-color"] == "#cccccc" and gray["filter"] == ["==", ["get", "v"], None]
    assert ramp["filter"] == ["!=", ["get", "v"], None] and ls.legend(s) == "classes"


# The circle rule and these cases came with PR 142.
POINTS = ["match", ["geometry-type"], ["Point", "MultiPoint"], True, False]


@pytest.mark.parametrize("before,after", [
    (None, POINTS),
    (["==", ["get", "kind"], "a"], ["all", POINTS, ["==", ["get", "kind"], "a"]]),
    (["all", ["has", "v"]], ["all", POINTS, ["has", "v"]]),
    (POINTS, POINTS),
    (["==", "$type", "Point"], ["==", "$type", "Point"]),
    (["all", ["has", "v"], POINTS], ["all", ["has", "v"], POINTS]),
])
def test_circles_on_a_polygon_source_keep_to_points(archive, before, after):
    dots = {"type": "circle", "paint": {"circle-color": "#123456"}, **({"filter": before} if before else {})}
    s = style(GOOD, dots)
    assert bool(found(run(archive, copy.deepcopy(s)), "ERROR")) == (before != after)
    run(archive, s, fix=True)
    assert s["layers"][1]["filter"] == after


def test_circles_on_their_own_source_layer_are_free(tmp_path):
    (tmp_path / "styles").mkdir()
    a = pmtiles(tmp_path / "a.pmtiles", {"a": FIELDS, "ports": {}})
    s = style(GOOD, {"type": "circle", "source-layer": "ports", "paint": {"circle-color": "#123456"}})
    assert run(a, s).rows == []


def test_the_link_lists_the_layers_of_the_default_style(tmp_path, monkeypatch, capsys):
    (tmp_path / "styles").mkdir()
    pmtiles(tmp_path / "a.pmtiles", {"a": FIELDS, "cells": {}})
    (tmp_path / "styles" / "s.json").write_text(json.dumps(
        style(GOOD, {"type": "fill", "source-layer": "cells", "paint": {"fill-color": "#123456"}})))
    monkeypatch.setattr(sys, "argv", ["lint_style.py", str(tmp_path), "--offline"])
    for listed, warnings in ((["a"], 1), (["a", "cells"], 0)):
        (tmp_path / "collection.json").write_text(json.dumps({
            "assets": {"s": {"href": "./styles/s.json", "roles": ["style", "default"]}},
            "links": [{"rel": "pmtiles", "href": "./a.pmtiles", "pmtiles:layers": listed}]}))
        assert ls.main() == 0
        assert "%d warnings" % warnings in capsys.readouterr().out


def test_unhosted_font(archive, monkeypatch):
    monkeypatch.setattr(ls, "font_digest", lambda f: "own" if f.startswith("Nunito") else "noto")
    label = {"type": "symbol", "layout": {"text-field": ["get", "kind"], "text-font": ["Comic Sans Regular"]}}
    s = style(GOOD, label, glyphs=ls.SERVICE_GLYPHS)
    path = str(archive.parent / "styles" / "s.json")
    assert "does not have Comic Sans Regular" in found(ls.lint(s, path, str(archive), offline=False), "ERROR")[0]
    label["layout"]["text-font"] = ["case", ["has", "v"], ["literal", ["Nunito Medium"]], ["literal", ["Noto Sans Regular"]]]
    assert ls.lint(style(GOOD, label, glyphs=ls.SERVICE_GLYPHS), path, str(archive), offline=False).rows == []


RAMP = ["match", ["get", "kind"], "a", "#111", "#ccc"]


@pytest.mark.parametrize("layers,want", [
    ([{"type": "circle", "paint": {"circle-color": ["step", ["get", "v"], "#111", 5, "#222"]}}], "classes"),
    ([{"type": "fill", "paint": {"fill-color": ["step", ["zoom"], ["step", ["get", "v"], "#111", 5, "#222"], 8, "#333"]}}], "classes"),
    ([{"type": "line", "paint": {"line-color": RAMP}}], "classes"),
    # A colored fill makes the line its outline. A fill with an opacity only does not.
    ([{"type": "fill", "paint": {"fill-color": "#111"}}, {"type": "line", "paint": {"line-color": RAMP}}], "one color"),
    ([{"type": "fill", "paint": {"fill-opacity": 0.1}}, {"type": "line", "paint": {"line-color": RAMP}}], "classes"),
    ([{"type": "fill", "source": "b", "paint": {"fill-color": "#111"}}, {"type": "line", "paint": {"line-color": RAMP}}], "classes"),
    ([{"type": "fill", "paint": {"fill-color": "#111"}}, {"type": "circle", "paint": {"circle-color": RAMP}}], "classes"),
    ([{"type": "fill", "paint": {"fill-color": ["interpolate", ["linear"], ["get", "v"], 0, "#111", 5, "#222"]}},
      {"type": "line", "paint": {"line-color": "#111"}}], None),
    ([{"type": "fill", "paint": {"fill-color": ["case", ["has", "v"], "#111", "#222"]}}], None),
    ([{"type": "symbol", "paint": {"text-color": "#111"}}], None),
])
def test_legend_rule(layers, want):
    assert ls.legend({"layers": layers}) == want


def test_a_one_color_legend_needs_a_name(archive):
    plain = {"type": "fill", "paint": {"fill-color": "#111111"}}
    assert "layer id" in found(run(archive, style(plain)), "NOTE")[0]
    assert "'Parks'" in found(run(archive, style(plain, name="Parks")), "NOTE")[0]


def test_command_line_fixes_and_exit_code(archive, monkeypatch, capsys):
    c = archive.parent
    s = c / "styles" / "s.json"
    s.write_text(json.dumps(style(CASES["repeated label"][0])))
    (c / "collection.json").write_text(json.dumps({
        "assets": {"s": {"href": "./styles/s.json", "roles": ["style", "default"]}},
        "links": [{"rel": "pmtiles", "href": "./a.pmtiles", "pmtiles:layers": ["a"]}]}))
    for args, code in ((["--offline"], 1), (["--offline", "--fix"], 0), (["--offline"], 0)):
        monkeypatch.setattr(sys, "argv", ["lint_style.py", str(c), *args])
        assert ls.main() == code, capsys.readouterr().out
    (c / "collection.json").write_text("{}")
    assert ls.main() == 1  # nothing was checked


# --- style_stats.py ---------------------------------------------------------

@pytest.fixture
def data(tmp_path):
    p = tmp_path / "d.parquet"
    duckdb.sql("""COPY (SELECT * FROM (VALUES ('a', 1.0, 1), ('a', 5.0, 2), ('b', 'NaN'::DOUBLE, 3), (NULL, NULL, 4))
               t(kind, v, code)) TO '%s' (FORMAT parquet)""" % p)
    return str(p)


def test_column_counts_nan_and_null_as_empty(data):
    got = stats.Data(data).column("v")
    assert (got["null_share"], got["distinct"], got["quantiles"]["1"]) == (0.5, 2, 5.0)
    assert stats.Data(data).column("kind")["top"] == [["a", 2], ["b", 1]]


def test_a_break_starts_its_class(data):
    d = stats.Data(data)
    classes, bad = stats.check_breaks(d, "v", [5])
    assert [c["rows"] for c in classes] == [1, 1] and not bad
    assert "no row of v is from 9" in stats.check_breaks(d, "v", [5, 9])[1][0]
    assert "do not increase" in stats.check_breaks(d, "v", [5, 5])[1][0]
    assert "not a number" in stats.check_breaks(d, "kind", [5])[1][0]


def test_style_labels_are_compared_with_the_data(data):
    e = ["match", ["get", "kind"], "a", "#111", "z", "#222", "#ccc"]
    [r], bad = stats.check_style(stats.Data(data), {"layers": [{"id": "x", "paint": {"fill-color": e}}]})
    assert r["labels"] == {"a": 2, "z": 0} and r["other_values"] == [["b", 1]]
    assert bad == ["x: no row has the label 'z' of kind"]


def test_integer_codes_as_text(data):
    e = ["match", ["to-string", ["get", "code"]], ["1", "2"], "#111", "3", "#222", "#ccc"]
    [r], bad = stats.check_style(stats.Data(data), {"layers": [{"paint": {"circle-color": e}}]})
    assert r["labels"] == {"1": 1, "2": 1, "3": 1} and not bad


def test_exit_code_and_evidence(data, tmp_path):
    out = tmp_path / "e.json"
    assert stats.main([data, "--column", "v", "--breaks", "5", "--out", str(out)]) == 0
    assert json.loads(out.read_text())["columns"][0]["classes"][1]["rows"] == 1
    assert stats.main([data, "--column", "nope"]) == 1


# --- sld_graduated.py -------------------------------------------------------

def sld(*rules):
    body = "".join("""<Rule><ogc:Filter><ogc:And>%s</ogc:And></ogc:Filter><PolygonSymbolizer><Fill>
      <CssParameter name="fill">%s</CssParameter></Fill></PolygonSymbolizer></Rule>""" % (
        "".join("<ogc:%s><ogc:PropertyName>idx</ogc:PropertyName><ogc:Literal>%s</ogc:Literal></ogc:%s>" % (op, v, op)
                for op, v in tests), colour) for tests, colour in rules)
    return ('<StyledLayerDescriptor xmlns="http://www.opengis.net/sld" xmlns:ogc="http://www.opengis.net/ogc">'
            + body + "</StyledLayerDescriptor>").encode()


GT, LE = "PropertyIsGreaterThan", "PropertyIsLessThanOrEqualTo"


@pytest.fixture(scope="module")
def grad():
    pytest.importorskip("defusedxml")
    return load("sld_graduated")


def test_graduated_sld(grad):
    out = grad.convert(sld(([(GT, 5), (LE, 9)], "#222222"), ([(GT, 0), (LE, 5)], "#111111")), "a", "pmtiles://../a.pmtiles")
    gray, ramp = out["layers"]
    assert ramp["paint"]["fill-color"] == ["step", ["get", "idx"], "#111111", 5, "#222222"]
    # The first and last limits stay, so a 0 is not drawn as the first class.
    assert ramp["filter"] == ["all", ["!=", ["get", "idx"], None], [">", ["get", "idx"], 0], ["<=", ["get", "idx"], 9]]
    assert gray["filter"] == ["==", ["get", "idx"], None]


def test_graduated_sld_warns_about_a_gap(grad, capsys):
    grad.convert(sld(([(GT, 0), (LE, 5)], "#111111"), ([(GT, 7), (LE, 9)], "#222222")), "a", "x")
    assert "gap" in capsys.readouterr().err


def test_an_sld_with_no_ranges_stops(grad):
    with pytest.raises(SystemExit, match="fewer than two range rules"):
        grad.convert(sld(([("PropertyIsEqualTo", 5)], "#111111")), "a", "x")


# --- class_table.py ---------------------------------------------------------

@pytest.fixture(scope="module")
def ct():
    pytest.importorskip("rasterio")
    return load("class_table")


TABLE = "value,name,title,color,nodata\n0,none,No data,,true\n1,forest,Forest,00FF00,\n2,water,Open water,#0000ff,\n"


@pytest.fixture
def raster(tmp_path, ct):
    import numpy as np
    import rasterio
    a = np.zeros((600, 600), "uint8")
    a[100:300], a[300:] = 1, 2
    p = tmp_path / "in.tif"
    with rasterio.open(p, "w", driver="GTiff", width=600, height=600, count=1, dtype="uint8", nodata=0,
                       crs="EPSG:4326", transform=rasterio.transform.from_bounds(0, 0, 1, 1, 600, 600)) as d:
        d.write(a, 1)
    (tmp_path / "classes.csv").write_text(TABLE)
    return tmp_path


def test_class_table_check(ct, raster, capsys):
    t = str(raster / "classes.csv")
    assert ct.main(["check", t, str(raster / "in.tif")]) == 0
    (raster / "classes.csv").write_text(TABLE.replace("2,water,Open water,#0000ff,\n", "").replace(",true", ",").replace("none,No data,", "none,No data,999999"))
    capsys.readouterr()
    assert ct.main(["check", t, str(raster / "in.tif")]) == 1
    out = capsys.readouterr().out
    assert "value 2 is in 180000 pixels" in out and "PORTO-FMT-057" in out


def test_class_table_color_and_start(ct, raster, capsys):
    import rasterio
    t, out = str(raster / "classes.csv"), str(raster / "out.tif")
    assert ct.main(["color", t, str(raster / "in.tif"), out]) == 0
    with rasterio.open(out) as d, rasterio.open(raster / "in.tif") as s:
        assert (d.read(1) == s.read(1)).all() and d.nodata == 0
        assert d.colormap(1)[1] == (0, 255, 0, 255)
        assert d.tags(ns="IMAGE_STRUCTURE")["LAYOUT"] == "COG"
        assert set(d.read(1, out_shape=(50, 50)).flat) == {0, 1, 2}
    ct.main(["start", out])
    assert capsys.readouterr().out.splitlines() == ["value,name,title,color,nodata", "0,,,,true", "1,,,00FF00,", "2,,,0000FF,"]


@pytest.mark.parametrize("asset,where", [
    ({}, lambda a: a), ({"bands": [{"nodata": 0}]}, lambda a: a["bands"][0]), ({"bands": [{}], "nodata": 0}, lambda a: a)])
def test_class_table_stac(ct, raster, asset, where):
    doc = raster / "collection.json"
    doc.write_text(json.dumps({"assets": {"data": {"render:colormap_name": "viridis", **asset}}}))
    ct.main(["stac", str(raster / "classes.csv"), str(doc), "--asset", "data"])
    got = json.loads(doc.read_text())
    a = got["assets"]["data"]
    assert where(a)["classification:classes"] == [
        {"value": 0, "name": "none", "title": "No data", "nodata": True},
        {"value": 1, "name": "forest", "title": "Forest", "color_hint": "00FF00"},
        {"value": 2, "name": "water", "title": "Open water", "color_hint": "0000FF"}]
    assert "render:colormap_name" not in a and "classification" in got["stac_extensions"][0]


def test_an_unusable_table_stops(ct, tmp_path):
    p = tmp_path / "c.csv"
    p.write_text("value,name,title,color,nodata\n1,a b,,red,\n1,c,C,00FF00,\n")
    with pytest.raises(SystemExit) as e:
        ct.read_table(p)
    for part in ("letters, digits", "title is empty", "six hexadecimal", "value 1 is in the table twice"):
        assert part in str(e.value)
