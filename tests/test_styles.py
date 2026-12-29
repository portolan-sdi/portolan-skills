"""skills/portolan-styles/scripts, on small files. No network."""

from __future__ import annotations

import copy
import gzip
import importlib.util
import json
import shutil
import struct
import subprocess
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
    "repeated label": ({"type": "fill", "paint": {"fill-color": ["match", ["get", "kind"], "a", "#111", "a", "#111", "#ccc"]}}, {}, "repeat"),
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
    "mixed filter": ({**GOOD, "filter": ["all", ["==", "kind", "a"], ["!=", ["get", "v"], None]]}, {}, "mixes the old syntax"),
    "yes or no labels": ({"type": "fill", "paint": {"fill-color": ["match", ["get", "kind"], True, "#111", "#ccc"]}}, {}, "all integers or all strings"),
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


def test_a_source_that_is_not_a_local_archive(archive):
    (archive.parent / "a.parquet").write_bytes(b"")
    s = style({"type": "fill", "paint": GOOD["paint"]})
    del s["layers"][0]["source-layer"]
    s["sources"]["data"]["url"] = "pmtiles://https://example.com/a.pmtiles"
    assert "names no source-layer" in found(run(archive, s), "ERROR")[0]
    s["sources"]["data"]["url"] = "../a.parquet"
    r = run(archive, s)
    assert found(r, "ERROR") == [] and "not an archive of tiles" in found(r, "NOTE")[0]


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


RAMP_V = ["step", ["get", "v"], "#111", 5, "#222"]


@pytest.mark.parametrize("color,filt,bad", [
    (["case", ["has", "v"], RAMP_V, "#abc"], None, False),
    (["case", ["!", ["has", "v"]], "#abc", RAMP_V], None, False),
    (["case", ["==", ["get", "v"], None], "#abc", RAMP_V], None, False),
    (["case", ["all", ["has", "kind"], ["!=", ["get", "v"], None]], RAMP_V, "#abc"], None, False),
    (["case", ["any", ["has", "kind"], ["has", "v"]], RAMP_V, "#abc"], None, True),
    (["case", ["has", "v"], "#abc", RAMP_V], None, True),
    # MapLibre stops at the missing value inside the step, so the second color is not used.
    (["coalesce", RAMP_V, "#abc"], None, True),
    (RAMP_V, ["has", "v"], False),
    (RAMP_V, [">", "v", 0], False),
    (RAMP_V, ["all", ["has", "kind"], [">=", ["get", "v"], 0]], False),
    (RAMP_V, ["any", ["has", "v"], ["has", "kind"]], True),
    (RAMP_V, ["!", ["has", "v"]], True),
])
def test_which_ramps_draw_black(archive, color, filt, bad):
    layer = {"type": "fill", "paint": {"fill-color": color}, **({"filter": filt} if filt else {})}
    assert bool(found(run(archive, style(layer)), "WARN")) == bad


# What --fix may do to a ramp. Each case: the layers, and how many of them stay the same.
RAMP_K = ["step", ["get", "code"], "#333", 5, "#444"]
KEEP = {
    "a guarded ramp": ([{"type": "fill", "paint": {"fill-color": ["case", ["has", "v"], RAMP_V, "#abc"]}}], 1),
    "a ramp with a color of the author": ([{"type": "fill", "paint": {"fill-color": ["coalesce", RAMP_V, "#abc"]}}], 1),
    "a plain color at some zooms": ([{"type": "fill", "paint": {"fill-color": ["step", ["zoom"], "#abc", 8, RAMP_V]}}], 1),
    "ramps on two columns": ([{"type": "fill", "paint": {"fill-color": ["step", ["zoom"], RAMP_V, 8, RAMP_K]}}], 1),
    "an old filter": ([{"type": "fill", "filter": ["==", "kind", "06"], "paint": {"fill-color": RAMP_V}}], 1),
    "old filters in all": ([{"type": "fill", "filter": ["all", ["==", "kind", "06"], ["has", "code"]], "paint": {"fill-color": RAMP_V}}], 1),
    "a circle with an old filter": ([GOOD, {"type": "circle", "filter": ["in", "kind", "a", "b"], "paint": {"circle-color": "#123456"}}], 2),
}


@pytest.mark.parametrize("case", KEEP)
def test_fix_leaves_alone(archive, case):
    layers, n = KEEP[case]
    s = style(*layers)
    before = copy.deepcopy(s["layers"])
    run(archive, s, fix=True)
    assert s["layers"] == before and len(before) == n


FIXABLE = {
    "one ramp": [{"type": "fill", "paint": {"fill-color": RAMP_V, "fill-outline-color": RAMP_V}}],
    "a neutral filter": [{"type": "fill", "filter": ["all", ["has", "kind"]], "paint": {"fill-color": RAMP_V}}],
    "one ramp at each zoom": [{"type": "fill", "paint": {"fill-color": ["step", ["zoom"], RAMP_V, 8, RAMP_V]}}],
    "the id is in use": [{"id": "x-no-data", "type": "line", "paint": {"line-color": "#123456"}},
                         {"id": "x", "type": "fill", "paint": {"fill-color": RAMP_V}}],
    "a gray layer exists": [{"id": "x-no-data", "type": "fill", "filter": ["!", ["has", "v"]], "paint": {"fill-color": "#abcdef"}},
                            {"id": "x", "type": "fill", "paint": {"fill-color": RAMP_V}}],
    "two layers": [{"type": "fill", "paint": {"fill-color": RAMP_V}}, {"type": "line", "paint": {"line-color": RAMP_K}}],
    "circles": [GOOD, {"type": "circle", "filter": ["has", "v"], "paint": {"circle-color": "#123456"}}],
}


def colors(s):
    return [json.dumps(v) for l in s["layers"] for k, v in l.get("paint", {}).items() if k.endswith("-color")]


@pytest.mark.parametrize("case", FIXABLE)
def test_fix_keeps_every_color_and_every_id_apart(archive, case):
    s = style(*FIXABLE[case])
    before = colors(s)
    run(archive, s, fix=True)
    assert found(run(archive, s), "ERROR") + found(run(archive, s), "WARN") == []
    left = colors(s)
    for c in before:
        left.remove(c)
    assert set(left) <= {'"#cccccc"'}
    ids = [l["id"] for l in s["layers"]]
    assert len(ids) == len(set(ids))
    assert len(s["layers"]) == len(FIXABLE[case]) + {"a gray layer exists": 0, "two layers": 2, "circles": 0}.get(case, 1)


def test_a_source_with_no_type(archive):
    s = style(GOOD)
    s["sources"]["data"] = {}
    s["sources"]["unknown"] = {"url": "https://example.com/x.json"}
    assert "has no type" in found(run(archive, copy.deepcopy(s)), "ERROR")[0]
    run(archive, s, fix=True)
    assert s["sources"]["data"] == {"type": "vector", "url": "pmtiles://../a.pmtiles"}
    assert "type" not in s["sources"]["unknown"]


def test_maplibre_accepts_what_fix_writes(archive, tmp_path):
    """MapLibre's own validator, on every style that this file repairs."""
    npm = shutil.which("npm")
    if not npm:
        pytest.skip("no npm")
    fixable = [c for c in CASES if c not in ("missing column", "no such source", "breaks go down", "mixed filter")]
    styles = [style(CASES[c][0], **CASES[c][1]) for c in fixable]
    styles += [style(*x) for x in FIXABLE.values()] + [style(*x) for x, _ in KEEP.values()]
    for s in styles:
        if s.get("glyphs") == "x":
            s["glyphs"] = ls.SERVICE_GLYPHS
        run(archive, s, fix=True)
    subprocess.run([npm, "install", "--prefix", str(tmp_path / "npm"), "--silent", "--no-audit", "--no-fund", "--ignore-scripts",
                    "@maplibre/maplibre-gl-style-spec@26.11.0"], check=True)
    (tmp_path / "styles.json").write_text(json.dumps(styles))
    (tmp_path / "npm" / "check.cjs").write_text("""
        const {validateStyleMin} = require('@maplibre/maplibre-gl-style-spec');
        const styles = JSON.parse(require('fs').readFileSync(process.argv[2]));
        console.log(JSON.stringify(styles.map((s) => validateStyleMin(s).map((e) => e.message))));""")
    out = subprocess.run(["node", str(tmp_path / "npm" / "check.cjs"), str(tmp_path / "styles.json")],
                         check=True, capture_output=True, text=True).stdout
    refused = {json.dumps(s["layers"]): e for s, e in zip(styles, json.loads(out)) if e}
    assert not refused


# The circle rule and these cases came with PR 142.
POINTS = ["match", ["geometry-type"], ["Point", "MultiPoint"], True, False]


@pytest.mark.parametrize("before,after", [
    (None, POINTS),
    (["==", ["get", "kind"], "a"], ["all", POINTS, ["==", ["get", "kind"], "a"]]),
    (["all", ["has", "v"]], ["all", POINTS, ["has", "v"]]),
    (POINTS, POINTS),
    (["==", "$type", "Point"], ["==", "$type", "Point"]),
    (["any", ["==", ["geometry-type"], "Point"], ["has", "v"]], ["any", ["==", ["geometry-type"], "Point"], ["has", "v"]]),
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


def test_fix_writes_inside_the_catalog_only(tmp_path, monkeypatch, capsys):
    c = tmp_path / "catalog" / "topic" / "c"
    c.mkdir(parents=True)
    (tmp_path / "catalog" / "catalog.json").write_text("{}")
    (tmp_path / "catalog" / "topic" / "catalog.json").write_text("{}")
    pmtiles(c / "a.pmtiles", {"a": FIELDS})
    broken = json.dumps(style(CASES["repeated label"][0]))
    monkeypatch.setattr(sys, "argv", ["lint_style.py", str(c), "--offline", "--fix"])
    for href, written in (("../shared.json", True), ("../../../outside.json", False)):
        target = (c / href).resolve()
        target.write_text(broken)
        (c / "collection.json").write_text(json.dumps({
            "assets": {"s": {"href": href, "roles": ["style"]}}, "links": [{"rel": "pmtiles", "href": "./a.pmtiles"}]}))
        ls.main()
        assert (target.read_text() != broken) == written
        assert ("outside the catalog" in capsys.readouterr().out) != written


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
    assert "all features have the same color" in found(run(archive, style(plain)), "NOTE")[0]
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


def coded(tmp_path, sql, name="t"):
    p = tmp_path / (name + ".parquet")
    duckdb.sql("COPY (%s) TO '%s' (FORMAT parquet)" % (sql, p))
    return stats.Data(str(p))


def check_labels(d, labels, wrap=None, col="c"):
    get = ["get", col] if wrap is None else [wrap, ["get", col]]
    e = ["match", get, *[x for l in labels for x in (l, "#111")], "#ccc"]
    [r], bad = stats.check_style(d, {"layers": [{"id": "x", "paint": {"fill-color": e}}]})
    return r, bad


@pytest.mark.parametrize("kind,labels,wrap,ok", [
    ("INTEGER", [1, 2], None, True),
    ("INTEGER", ["1", "2"], None, False),
    ("INTEGER", ["1", "2"], "to-string", True),
    ("INTEGER", [1, 2], "to-string", False),
    ("DOUBLE", [1, 2], None, True),
    ("DOUBLE", ["1", "2"], "to-string", True),
    ("DECIMAL(10,2)", [1, 2], None, True),
    ("DECIMAL(10,2)", ["1", "2"], "to-string", True),
    ("DECIMAL(10,2)", ["1", "2"], None, False),
    ("VARCHAR", ["1", "2"], None, True),
    ("VARCHAR", [1, 2], None, False),
    ("VARCHAR", [1, 2], "to-number", True),
])
def test_labels_have_the_type_of_the_column(tmp_path, kind, labels, wrap, ok):
    d = coded(tmp_path, "SELECT unnest([1, 1, 2])::%s c" % kind)
    r, bad = check_labels(d, labels, wrap)
    assert (not bad) == ok, bad
    assert list(r["labels"].values()) == ([2, 1] if ok else [0, 0])
    if not ok:
        assert "is %s" % kind in bad[0]


def test_yes_or_no_columns(tmp_path):
    d = coded(tmp_path, "SELECT unnest([true, false]) c")
    assert not check_labels(d, ["true"], "to-string")[1]
    assert check_labels(d, ["true"])[1]


def test_timestamps_with_a_time_zone(tmp_path, monkeypatch):
    # DuckDB needs pytz to make a Python value of them.
    monkeypatch.setitem(sys.modules, "pytz", None)
    d = coded(tmp_path, "SELECT TIMESTAMPTZ '2026-12-29 10:00:00+00' c")
    assert d.column("c")["top"][0][1] == 1
    assert check_labels(d, ["x"])[1]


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


def rule(tests, colour="#111111"):
    return """<Rule><ogc:Filter>%s</ogc:Filter><PolygonSymbolizer><Fill><CssParameter name="fill">%s</CssParameter>
      </Fill></PolygonSymbolizer></Rule>""" % (tests, colour)


def compare(op, value, field="idx"):
    return "<ogc:%s><ogc:PropertyName>%s</ogc:PropertyName><ogc:Literal>%s</ogc:Literal></ogc:%s>" % (op, field, value, op)


def both(*tests):
    return "<ogc:And>%s</ogc:And>" % "".join(tests)


EQ, NE = "PropertyIsEqualTo", "PropertyIsNotEqualTo"


@pytest.mark.parametrize("tests,message", [
    (both(compare(EQ, "a", "kind"), compare(GT, 5), compare(LE, 9)), "PropertyIsEqualTo"),
    (both(compare(GT, 5), compare(LE, 9), compare(NE, 7)), "PropertyIsNotEqualTo"),
    ("<ogc:Or>%s%s</ogc:Or>" % (compare(GT, 5), compare(LE, 1)), "Or"),
    ("<ogc:Not>%s</ogc:Not>" % compare(GT, 5), "Not"),
    (both(compare(GT, 5), compare(LE, 9, "other")), "more than one field"),
    (both(compare(GT, 5), compare(GT, 7)), "two lower limits"),
    (both(compare(GT, 0), compare(LE, 9)), "same lower limit"),
    (both(compare(GT, "high"), compare(LE, 9)), "not a number"),
    ("<ogc:PropertyIsGreaterThan><ogc:Literal>5</ogc:Literal><ogc:PropertyName>idx</ogc:PropertyName></ogc:PropertyIsGreaterThan>",
     "a column with a number"),
])
def test_an_sld_that_a_step_cannot_hold_stops(grad, tests, message):
    doc = sld(([(GT, 0), (LE, 5)], "#111111")).replace(b"</StyledLayerDescriptor>", (rule(tests, "#222222") + "</StyledLayerDescriptor>").encode())
    with pytest.raises(SystemExit, match=message):
        grad.convert(doc, "a", "x")


def test_a_rule_for_one_value_beside_the_ranges_is_left_out(grad, capsys):
    doc = sld(([(GT, 0), (LE, 5)], "#111111"), ([(GT, 5), (LE, 9)], "#222222"))
    out = grad.convert(doc.replace(b"</StyledLayerDescriptor>", (rule(compare(EQ, 0)) + "</StyledLayerDescriptor>").encode()), "a", "x")
    assert out["layers"][1]["paint"]["fill-color"] == ["step", ["get", "idx"], "#111111", 5, "#222222"]
    assert "1 of 3 rules" in capsys.readouterr().err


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


def test_whole_numbers_with_a_decimal_point(ct, tmp_path):
    p = tmp_path / "c.csv"
    p.write_text("value,name,title,color,nodata\n11.0,a,A,00FF00,\n")
    assert ct.read_table(p)[0]["value"] == 11
    for bad in ("11.5", "", "x", "nan", "inf"):
        p.write_text("value,name,title,color,nodata\n%s,a,A,00FF00,\n" % bad)
        with pytest.raises(SystemExit, match="line 2: value .* is not a whole number"):
            ct.read_table(p)


def test_a_cog_with_other_values_stops(ct, raster, monkeypatch):
    import numpy as np
    import rasterio.shutil

    def spoil(src, dst, **kw):
        with rasterio.open(src) as s:
            profile, data = s.profile, s.read(1)
        with rasterio.open(dst, "w", **profile) as d:
            d.write(np.where(data == 2, 1, data), 1)

    monkeypatch.setattr(rasterio.shutil, "copy", spoil)
    with pytest.raises(SystemExit, match="differ"):
        ct.main(["color", str(raster / "classes.csv"), str(raster / "in.tif"), str(raster / "out.tif")])


def test_an_unusable_table_stops(ct, tmp_path):
    p = tmp_path / "c.csv"
    p.write_text("value,name,title,color,nodata\n1,a b,,red,\n1,c,C,00FF00,\n")
    with pytest.raises(SystemExit) as e:
        ct.read_table(p)
    for part in ("letters, digits", "title is empty", "six hexadecimal", "value 1 is in the table twice"):
        assert part in str(e.value)


@pytest.mark.parametrize("labels", [("a", "a"), (1, "1")])
def test_conflicting_match_colors_require_a_choice(archive, labels):
    color = ["match", ["get", "kind"], labels[0], "#111", labels[1], "#222", "#ccc"]
    s = style({"type": "fill", "paint": {"fill-color": color}})
    before = copy.deepcopy(s)
    r = run(archive, s, fix=True)
    assert s == before
    assert "different outputs" in found(r, "ERROR")[0]


def test_constant_comparison_does_not_crash_ramp_check(archive):
    s = style({"type": "fill", "filter": ["==", 1, 1], "paint": {"fill-color": RAMP_V}})
    assert run(archive, s, fix=True).rows


def test_fix_still_reports_wrong_column_type_for_duplicate_labels(archive):
    s = style({"type": "fill", "paint": {"fill-color": ["match", ["get", "code"], "1", "#111", "1", "#111", "#ccc"]}})
    r = run(archive, s, fix=True)
    assert any("no branch applies" in message for message in found(r, "ERROR"))
