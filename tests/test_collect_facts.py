"""Test catalog fact collection with local fixtures."""

from __future__ import annotations

import gzip
import importlib.util
import io
import itertools
import json
import struct
import subprocess
import sys
from pathlib import Path

import pytest

duckdb = pytest.importorskip("duckdb")
Image = pytest.importorskip("PIL.Image")

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "catalog-grader" / "scripts" / "collect_facts.py"


@pytest.fixture(scope="session")
def facts_mod():
    spec = importlib.util.spec_from_file_location("collect_facts", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules["collect_facts"] = module
    spec.loader.exec_module(module)
    return module


def png(color=(255, 255, 255), size=(300, 200), stripes=False) -> bytes:
    img = Image.new("RGB", size, color)
    if stripes:
        for x in range(0, size[0], 10):
            for y in range(size[1]):
                img.putpixel((x, y), ((x * 7) % 255, (y * 3) % 255, 90))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


AGENTS = """# Agent guide, {title}

Query the data with DuckDB. The key column is `kind`.

```sql
SELECT kind, count(*) AS n FROM read_parquet('data.parquet') GROUP BY kind ORDER BY n DESC;
```

-- road 3, river 2.

```python
import duckdb
print(duckdb.sql("SELECT count(*) FROM 'data.parquet'").fetchall())
```

```python
factor = 21
```

```python
print(factor * 2)
```

```sql
COPY (SELECT 1 AS one) TO 'written-by-docs.csv';
```

```bash
touch shell-ran
```

Every feature has a kind.
<!-- claim check: SELECT * FROM read_parquet('data.parquet') WHERE kind IS NULL -->

Every n is below 5.
<!--
SELECT * FROM read_parquet('data.parquet') WHERE n >= 5
-->
"""


def collection(tmp: Path, name: str, labels: list[str], thumb: bytes) -> dict:
    d = tmp / name
    (d / "styles").mkdir(parents=True)
    con = duckdb.connect()
    con.execute(
        f"COPY (SELECT * FROM (VALUES ('road', 1), ('road', 2), ('road', 3), ('river', 4), ('river', 5)) t(kind, n)) "
        f"TO '{d / 'data.parquet'}' (FORMAT parquet)"
    )
    (d / "thumbnail.png").write_bytes(thumb)
    style = {"version": 8, "layers": [{"id": "f", "type": "fill", "paint": {"fill-color": ["match", ["get", "kind"], *sum(([lab, "#f00"] for lab in labels), []), "#ccc"]}}]}
    (d / "styles" / "kind.json").write_text(json.dumps(style))
    (d / "README.md").write_text(f"# {name}\n\nAll 5 features of {name}, from [the source](https://example.com/{name}).\n")
    (d / "AGENTS.md").write_text(AGENTS.format(title=name))
    coll = {
        "type": "Collection", "stac_version": "1.1.0", "id": name, "title": name, "description": f"{name} lines.",
        "license": "CC0-1.0", "extent": {"spatial": {"bbox": [[-71.2, 42.2, -70.9, 42.4]]}, "temporal": {"interval": [[None, None]]}},
        "table:row_count": 5,
        "table:columns": [{"name": "kind", "type": "varchar", "description": "Feature kind."}, {"name": "n", "type": "int"}],
        "links": [
            {"rel": "root", "href": "../catalog.json"},
            {"rel": "agents", "href": "./AGENTS.md", "type": "text/markdown"},
            {"rel": "describedby", "href": "./README.md", "type": "text/markdown"},
            {"rel": "license", "href": "./missing-license.txt"},
        ],
        "assets": {
            "data": {"href": "./data.parquet", "type": "application/vnd.apache.parquet", "roles": ["data"]},
            "thumbnail": {"href": "./thumbnail.png", "type": "image/png", "roles": ["thumbnail"]},
            "style-kind": {"href": "./styles/kind.json", "type": "application/vnd.mapbox.style+json", "roles": ["style", "default"]},
        },
    }
    (d / "collection.json").write_text(json.dumps(coll))
    return {"rel": "child", "href": f"./{name}/collection.json", "type": "application/json"}


@pytest.fixture
def catalog(tmp_path: Path) -> Path:
    cat = tmp_path / "cat"
    cat.mkdir()
    children = [
        collection(cat, "roads", ["road", "river", "ghost"], png(stripes=True)),
        collection(cat, "rivers", ["road", "river"], png()),
    ]
    (cat / "README.md").write_text("# Test\n\nTwo collections, 10 features in 2026.\n")
    (cat / "AGENTS.md").write_text("# Agents\n")
    (cat / "catalog.json").write_text(json.dumps({
        "type": "Catalog", "stac_version": "1.1.0", "id": "t", "description": "t",
        "links": [
            {"rel": "root", "href": "./catalog.json"},
            {"rel": "agents", "href": "./AGENTS.md", "type": "text/markdown"},
            {"rel": "describedby", "href": "./README.md", "type": "text/markdown"},
            {"rel": "vcs", "href": "https://github.com/example/cat"},
            *children,
        ],
    }))
    return cat


# ------------------------------------------------------------------ units


def test_blank_and_real_images(facts_mod):
    assert facts_mod.image_facts(png())["likely_blank"] is True
    real = facts_mod.image_facts(png(stripes=True))
    assert real["likely_blank"] is False
    assert real["aspect"] == 1.5


def test_style_match_labels_include_list_labels(facts_mod):
    style = {"layers": [{"type": "fill", "paint": {"fill-color": ["match", ["to-string", ["get", "c"]], ["a", "b"], "#111", "z", "#222", "#000"]}}]}
    got = facts_mod.style_facts(style)
    assert got["match_labels"] == {"c": ["a", "b", "z"]}
    assert got["layer_types"] == ["fill"]


def test_unfiltered_vertex_circles(facts_mod):
    fill = {"id": "fill", "type": "fill", "source": "data", "source-layer": "eez"}
    dots = {"id": "dots", "type": "circle", "source": "data", "source-layer": "eez"}
    points_only = ["match", ["geometry-type"], ["Point", "MultiPoint"], True, False]
    other = {"id": "other", "type": "circle", "source": "data", "source-layer": "ports"}

    flagged = facts_mod.style_facts({"layers": [fill, dots, other]})
    assert flagged["unfiltered_vertex_circles"] == ["dots"]

    filtered = facts_mod.style_facts({"layers": [fill, {**dots, "filter": points_only}]})
    assert filtered["unfiltered_vertex_circles"] == []

    combined = {**dots, "filter": ["all", points_only, ["==", ["get", "kind"], "a"]]}
    assert facts_mod.style_facts({"layers": [fill, combined]})["unfiltered_vertex_circles"] == []

    legacy = {**dots, "filter": ["==", "$type", "Point"]}
    assert facts_mod.style_facts({"layers": [fill, legacy]})["unfiltered_vertex_circles"] == []

    attribute_only = {**dots, "filter": ["==", ["get", "kind"], "a"]}
    assert facts_mod.style_facts({"layers": [fill, attribute_only]})["unfiltered_vertex_circles"] == ["dots"]


def test_full_extent_zoom(facts_mod):
    assert facts_mod.full_extent_zoom([-180, -85, 180, 85]) == 0
    assert 10 <= facts_mod.full_extent_zoom([-71.2, 42.2, -70.9, 42.4]) <= 12


def test_pmtiles_header(facts_mod):
    head = bytearray(127)
    head[:7] = b"PMTiles"
    head[7] = 3
    head[99] = 1
    head[100], head[101] = 6, 14
    head[102:118] = struct.pack("<iiii", -712000000, 422000000, -709000000, 424000000)
    got = facts_mod.pmtiles_header(bytes(head))
    assert (got["tile_type"], got["min_zoom"], got["max_zoom"]) == ("mvt", 6, 14)
    assert got["bounds"][0] == pytest.approx(-71.2)
    assert facts_mod.pmtiles_header(b"nope" * 40) is None


def test_numeric_claims_skip_years_and_list_markers(facts_mod):
    prose = [(1, "1. First item"), (2, "All 63,073 monuments, surveyed in 2024."), (3, "Coverage is 85% of parcels.")]
    values = [c["value"] for c in facts_mod.numeric_claims(prose)]
    assert values == ["63,073", "85"]


def test_comments_are_not_prose(facts_mod):
    md = facts_mod.parse_markdown("Intro.\n<!-- 12345 rows: SELECT 1 -->\nAll 900 rows.\n<!--\nmulti\nline -->\n")
    assert [c["text"] for c in md["comments"]] == ["12345 rows: SELECT 1", "multi\nline"]
    assert [c["value"] for c in facts_mod.numeric_claims(md["prose"])] == ["900"]


def test_prepare_sql_resolves_relative_paths_for_published_docs(facts_mod):
    sql, rewritten = facts_mod.prepare_sql("SELECT * FROM read_parquet('data.parquet');", "https://h.example/c/AGENTS.md")
    assert "https://h.example/c/data.parquet" in sql
    assert rewritten == ["data.parquet -> https://h.example/c/data.parquet"]
    assert facts_mod.prepare_sql("SELECT 1", "/local/AGENTS.md") == ("SELECT 1", [])


def test_prepare_sql_resolves_bare_file_scans(facts_mod):
    code = "SELECT * FROM 'stops/stops.parquet' s\nJOIN 'routes.parquet' r USING (id)\nWHERE s.x IN (SELECT x FROM read_parquet('a.parquet'));"
    sql, rewritten = facts_mod.prepare_sql(code, "https://h.example/c/AGENTS.md")
    assert "FROM 'https://h.example/c/stops/stops.parquet'" in sql
    assert "JOIN 'https://h.example/c/routes.parquet'" in sql
    assert "read_parquet('https://h.example/c/a.parquet')" in sql
    assert len(rewritten) == 3
    keep = "SELECT * FROM 's3://b/k.parquet'"
    assert facts_mod.prepare_sql(keep, "https://h.example/c/AGENTS.md") == (keep, [])


def test_sql_setup_statements(facts_mod):
    code = "INSTALL spatial;\nLOAD spatial; -- for ST_ functions\nSET VARIABLE base = 'https://h.example';\nSELECT 1;\nCREATE OR REPLACE SECRET s (TYPE s3);"
    assert facts_mod.sql_setup_statements(code) == [
        "INSTALL spatial;", "LOAD spatial;", "SET VARIABLE base = 'https://h.example';", "CREATE OR REPLACE SECRET s (TYPE s3);",
    ]
    assert facts_mod.sql_setup_statements("-- LOAD spatial;\nSELECT 1;") == []


def test_registry_urls_reads_child_links(facts_mod):
    export = {
        "type": "Catalog",
        "links": [
            {"rel": "self", "href": "https://raw.example/exports/catalogs.json"},
            {"rel": "child", "href": "https://data.example/cholmes/trimet/catalog.json"},
            {"rel": "child", "href": "https://data.example/other/catalog.json/"},
        ],
    }
    urls = facts_mod.registry_urls(json.dumps(export).encode())
    assert urls == {"https://data.example/cholmes/trimet/catalog.json", "https://data.example/other/catalog.json"}
    assert facts_mod.registry_urls(b'{"entries": [{"url": "https://x.example/catalog.json"}]}') == {"https://x.example/catalog.json"}


def test_python_packages(facts_mod):
    code = "import os, json\nimport geopandas as gpd\nfrom odc.stac import load\nfrom pystac_client import Client\n"
    assert facts_mod.python_packages(code) == ["aiohttp", "fsspec", "geopandas", "odc-stac", "pyarrow", "pystac-client"]


def test_environment_errors_are_classified(facts_mod):
    got = facts_mod.classify({"ok": False}, 'IO Error: Failed to download extension "spatial"')
    assert got["environment_error"] is True and got["missing_file"] is False
    got = facts_mod.classify({"ok": False}, "FileNotFoundError: data.parquet")
    assert got["environment_error"] is False and got["missing_file"] is True
    got = facts_mod.classify({"ok": False}, "ModuleNotFoundError: No module named 'numpy'")
    assert got["environment_error"] is True
    got = facts_mod.classify({"ok": False}, 'ImportError: Missing optional dependency \'fsspec\'.  Use pip or conda to install fsspec.')
    assert got["environment_error"] is True


# ------------------------------------------------------------ end to end


def test_main_on_fixture(facts_mod, catalog, tmp_path):
    out = tmp_path / "out"
    assert facts_mod.main([str(catalog), "--out", str(out), "--no-rashid", "--timeout", "60"]) == 0
    facts = json.loads((out / "facts.json").read_text())
    nodes = {n["path"]: n for n in facts["nodes"]}
    assert set(nodes) == {"", "roads", "rivers"}

    roads, rivers = nodes["roads"], nodes["rivers"]
    assert roads["parquet_row_count"] == 5 == roads["table_row_count"]
    [check] = roads["legend_checks"]
    assert check["labels_absent_from_data"] == ["ghost"]
    assert rivers["legend_checks"][0]["labels_absent_from_data"] == []
    assert rivers["thumbnail"]["likely_blank"] is True
    assert roads["thumbnail"]["likely_blank"] is False
    assert roads["table_columns"]["undescribed"] == ["n"]
    assert (out / roads["AGENTS.md"]["saved"]).read_text().startswith("# Agent guide, roads")

    blocks = [q for q in facts["queries"] if q["node"] == "roads"]
    sql, py_count, py_define, py_use, copy = blocks
    assert sql["ok"] is True and sql["rows"][0] == ["road", "3"]
    assert sql["followed_by"] == "-- road 3, river 2."
    assert py_count["ok"] is True, py_count
    assert "(5,)" in py_count["stdout"] and py_count["packages"] == ["duckdb"]
    assert py_define["ok"] is True
    assert py_use["ok"] is True and py_use["ran_after_earlier_blocks"] == 2
    assert py_use["stdout"].strip().endswith("42")
    assert copy["ok"] is True
    # New output files stay in the scratch directory.
    assert not list(catalog.rglob("written-by-docs.csv"))
    assert not (out / "work").exists()
    # Shell blocks run only with --run-shell.
    assert [b["lang"] for b in facts["code_blocks_not_run"] if b["node"] == "roads"] == ["bash"]

    checks = {(c["node"], c["line"]): c["claim_holds"] for c in facts["claim_checks"]}
    assert sorted(checks.values(), key=str) == [False, False, True, True]
    assert facts["summary"]["claim_checks_failed"] == 2
    assert roads["AGENTS.md"]["claim_check_count"] == 2

    assert facts["agents_similarity"][0]["ratio"] == 1.0
    # External link status depends on the network.
    broken = {Path(b["target"]).name for b in facts["links"]["broken"] if not b["target"].startswith("http")}
    assert broken == {"missing-license.txt"}
    assert facts["summary"]["thumbnails_likely_blank"] == ["rivers"]
    assert facts["registry"] == {"skipped": True}
    assert facts["summary"]["code_blocks_failed"] == 0
    assert facts["rashid"] == {"skipped": True}


def test_shell_and_registry_submission(facts_mod, catalog, tmp_path):
    out = tmp_path / "out2"
    args = [str(catalog), "--out", str(out), "--no-rashid", "--no-links", "--run-shell", "--registry-submission", "--timeout", "60"]
    assert facts_mod.main(args) == 0
    facts = json.loads((out / "facts.json").read_text())
    shell = [q for q in facts["queries"] if q["lang"] == "bash"]
    assert shell and all(q["ok"] for q in shell)
    assert not list(catalog.rglob("shell-ran"))
    assert facts["registry"] == {"submission": True}


def test_repo_facts(facts_mod, tmp_path):
    repo = tmp_path / "repo"
    wf = repo / ".github" / "workflows"
    wf.mkdir(parents=True)
    (wf / "ci.yml").write_text("on:\n  pull_request:\n  push:\njobs:\n  v:\n    steps:\n      - run: rashid check catalog/\n")
    (wf / "docs.yml").write_text("on:\n  schedule:\n    - cron: '0 6 * * 1'\njobs:\n  d:\n    steps:\n      - run: pytest tests/test_queries.py\n")
    (repo / "tests").mkdir()
    (repo / "tests" / "test_queries.py").write_text("import duckdb, pathlib\nfor md in pathlib.Path('catalog').rglob('*.md'):\n    pass\n")
    (repo / "catalog.parquet").write_text("x")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", "commit", "-qm", "init"],
        check=True,
    )
    subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", "git@github.com:example/cat.git"], check=True)
    got = facts_mod.repo_facts(repo, "https://github.com/example/cat")
    assert got["is_git"] is True
    assert got["vcs_link_matches_remote"] is True
    assert got["ci_validates_on_pull_request"] is True
    ci, docs = got["workflows"]
    assert ci["triggers"] == ["pull_request", "push"]
    assert docs["scheduled"] is True and "text" not in docs
    assert got["tests_run_doc_queries"] == ["tests/test_queries.py"]
    assert got["ci_checks_docs_on_schedule"] is True
    assert got["tracked_data_files"] == ["catalog.parquet"]


# ------------------------------------------------- catalogs with known faults


def write_parquet(path: Path, select: str) -> None:
    con = duckdb.connect()
    con.execute(f"COPY ({select}) TO '{path}' (FORMAT parquet)")


def pmtiles(layers: list[dict], zooms=(0, 10), gzipped=True) -> bytes:
    """Build an archive that has a header and metadata, but no tiles."""
    meta = json.dumps({"vector_layers": layers}).encode()
    meta = gzip.compress(meta) if gzipped else meta
    head = bytearray(127)
    head[:8] = b"PMTiles\x03"
    head[24:40] = struct.pack("<QQ", 127, len(meta))
    head[97] = 2 if gzipped else 1
    head[99] = 1
    head[100], head[101] = zooms
    head[102:118] = struct.pack("<iiii", -712000000, 422000000, -709000000, 424000000)
    return bytes(head) + meta


@pytest.fixture
def crawl(facts_mod, tmp_path):
    return facts_mod.Crawl(str(tmp_path / "catalog.json"), tmp_path / "facts", str(tmp_path), 60, 400)


def collect(facts_mod, catalog, out, *args) -> dict:
    argv = [str(catalog), "--out", str(out), "--no-rashid", "--registry-submission", "--timeout", "60", *args]
    assert facts_mod.main(argv) == 0
    return json.loads((out / "facts.json").read_text())


def edit_json(path: Path, change) -> None:
    obj = json.loads(path.read_text())
    change(obj)
    path.write_text(json.dumps(obj))


def test_style_checks(facts_mod, tmp_path):
    archive = tmp_path / "tiles.pmtiles"
    archive.write_bytes(pmtiles([{"id": "roads", "fields": {"kind": "String"}}]))
    style = {
        "sources": {"t": {"type": "vector", "url": "pmtiles://./tiles.pmtiles", "maxzoom": 14}, "base": {"url": "https://b.example/tiles.json"}},
        "layers": [
            {"id": "good", "source": "t", "source-layer": "roads", "type": "line", "paint": {"line-color": ["get", "kind"]}},
            {"id": "wrong-layer", "source": "t", "source-layer": "gone", "type": "line"},
            {"id": "wrong-field", "source": "t", "source-layer": "roads", "type": "line", "filter": ["==", ["get", "speed"], 3]},
            {"id": "wrong-shape", "source": "t", "source-layer": "roads", "type": "fill", "paint": {"fill-color": ["literal", ["get", "x"]]}},
            {"id": "other", "source": "base", "source-layer": "gone", "type": "line"},
        ],
    }

    def read(target):
        got = facts_mod.fetch_range(target, 0, 127)
        return {"error": None, "header": facts_mod.pmtiles_header(got.data), "vector": facts_mod.pmtiles_layers(target, got.data, 5)}

    found = facts_mod.style_checks(style, str(tmp_path / "s.json"), read, {"kind", "speed"}, ["LineString"])
    assert [(f["check"], f["layers"]) for f in found] == [
        ("maxzoom-above-archive", ["good", "wrong-layer", "wrong-field", "wrong-shape"]),
        ("source-layer-missing", ["wrong-layer"]),
        ("field-missing", ["wrong-field"]),
        ("geometry-not-drawable", ["wrong-shape"]),
    ]
    assert found[2]["field"] == "speed" and found[2]["in_table_columns"] is True


@pytest.mark.parametrize("gzipped", [True, False])
def test_pmtiles_layers(facts_mod, tmp_path, gzipped):
    data = pmtiles([{"id": "a", "fields": {"y": "Number", "x": "String"}}], gzipped=gzipped)
    (tmp_path / "t.pmtiles").write_bytes(data)
    assert facts_mod.pmtiles_layers(str(tmp_path / "t.pmtiles"), data[:127], 5) == {"layers": {"a": ["x", "y"]}}


@pytest.mark.parametrize(
    "start,value",
    [
        (24, struct.pack("<QQ", 2**63, 10)),
        (24, struct.pack("<QQ", 127, 2**40)),
        (24, struct.pack("<QQ", 100, 20)),
        (97, b"\x04"),
    ],
)
def test_pmtiles_layers_reports_a_bad_archive(facts_mod, tmp_path, start, value):
    data = bytearray(pmtiles([]))
    data[start : start + len(value)] = value
    (tmp_path / "t.pmtiles").write_bytes(data)
    assert facts_mod.pmtiles_layers(str(tmp_path / "t.pmtiles"), bytes(data[:127]), 5)["error"]


def test_match_values_on_the_fallback(facts_mod, crawl, tmp_path):
    write_parquet(tmp_path / "d.parquet", "SELECT unnest(['a', 'a', 'b', 'c', 'c', 'c', NULL]) AS kind, unnest([1, 1, 2, 3, 3, 3, NULL]) AS code")
    source = str(tmp_path / "d.parquet")
    got = facts_mod.match_check(crawl, "kind", ["a", "ghost"], source, source)
    assert got["labels_absent_from_data"] == ["ghost"]
    assert got["values_on_fallback"] == [{"value": "c", "rows": 3}, {"value": "b", "rows": 1}]
    assert (got["fallback_rows"], got["rows_with_value"]) == (4, 6)
    got = facts_mod.match_check(crawl, "code", [1, 2.0, 3], source, source)
    assert (got["labels_absent_from_data"], got["fallback_rows"]) == ([], 0)


def test_step_class_without_rows(facts_mod, crawl, tmp_path):
    write_parquet(tmp_path / "d.parquet", "SELECT unnest([1, 2, 60]) AS v")
    source = str(tmp_path / "d.parquet")
    got = facts_mod.step_check(crawl, "v", [10, 50], source, source)
    assert [c["rows"] for c in got["classes"]] == [2, 0, 1]
    assert len(got["empty_step_classes"]) == 1


def test_legend_uses_the_asset_that_has_the_column(facts_mod, crawl, tmp_path):
    write_parquet(tmp_path / "a.parquet", "SELECT 1 AS id")
    write_parquet(tmp_path / "b.parquet", "SELECT 'bus' AS mode")
    ref = str(tmp_path / "collection.json")
    sources = {str(tmp_path / f): facts_mod.source_columns(crawl, str(tmp_path / f), ref) for f in ("a.parquet", "b.parquet")}
    paint = lambda col: {"layers": [{"id": "x", "type": "line", "paint": {"line-color": ["match", ["get", col], "bus", "#f00", "#ccc"]}}]}
    styles = [{"key": col, **facts_mod.style_facts(paint(col))} for col in ("mode", "nowhere")]
    mode, nowhere = facts_mod.legend_checks(crawl, styles, sources, ref)
    assert mode["labels_absent_from_data"] == []
    assert nowhere["not_checked"] and "labels_absent_from_data" not in nowhere


@pytest.mark.parametrize("covering", [True, False])
def test_one_distant_point_shows_in_the_robust_extent(facts_mod, crawl, tmp_path, covering):
    # 100 points in one degree, and one point at null island.
    points = "SELECT i, -71 + (i % 10) / 10.0 AS x, 42 + (i // 10) / 10.0 AS y FROM range(100) r(i) UNION ALL SELECT 100, 0, 0"
    bbox = ", {'xmin': x, 'ymin': y, 'xmax': x, 'ymax': y} AS bbox" if covering else ""
    con = duckdb.connect()
    con.execute("INSTALL spatial; LOAD spatial")
    con.execute(f"COPY (SELECT i{bbox}, ST_Point(x, y) AS geom FROM ({points})) TO '{tmp_path}/d.parquet' (FORMAT parquet)")
    source = str(tmp_path / "d.parquet")
    geo = facts_mod.geometry_facts(crawl, source, source)
    assert geo == {"column": "geom", "geometry_types": ["Point"], "crs": "OGC:CRS84"}
    columns = facts_mod.source_columns(crawl, source, source)["columns"]
    obj = {"extent": {"spatial": {"bbox": [[-71, 0, 0, 42.9]]}}}
    got = facts_mod.robust_extent(crawl, obj, source, columns, geo, source)
    assert got["features"] == 101 and got["features_far_outside"] == 1
    # The declared box is 71 by 42.9 degrees. The points fill 0.9 by 0.9.
    assert got["declared_to_robust_area"] > 1000


def test_geometry_facts_read_the_crs(facts_mod, crawl, tmp_path):
    con = duckdb.connect()
    con.execute("INSTALL spatial; LOAD spatial")
    source = str(tmp_path / "d.parquet")
    for crs, expected in (('{"id": {"authority": "EPSG", "code": 28992}}', "EPSG:28992"), ("null", None)):
        geo = f'{{"version": "1.1.0", "primary_column": "g", "columns": {{"g": {{"encoding": "WKB", "geometry_types": ["Polygon"], "crs": {crs}}}}}}}'
        con.execute(f"COPY (SELECT 'x'::BLOB AS g) TO '{source}' (FORMAT parquet, KV_METADATA {{geo: '{geo}'}})")
        assert facts_mod.geometry_facts(crawl, source, source) == {"column": "g", "geometry_types": ["Polygon"], "crs": expected}


def test_robust_extent_in_a_projected_crs(facts_mod, crawl, tmp_path):
    write_parquet(tmp_path / "d.parquet", "SELECT {'xmin': x, 'ymin': y, 'xmax': x, 'ymax': y} AS bbox FROM (SELECT 500000 + 1000 * (i % 10) AS x, 4000000 + 1000 * (i // 10) AS y FROM range(100) r(i))")
    source = str(tmp_path / "d.parquet")
    columns = facts_mod.source_columns(crawl, source, source)["columns"]
    got = facts_mod.robust_extent(crawl, {"extent": {"spatial": {"bbox": [[2, 35, 4, 37]]}}}, source, columns, {"column": "g", "crs": "EPSG:32631"}, source)
    # Zone 31 has its central meridian, x = 500000, at 3 degrees east.
    assert got["box"][0] == pytest.approx(3.0, abs=0.01) and got["box"][1] == pytest.approx(36.1, abs=0.1)
    assert facts_mod.robust_extent(crawl, {}, source, columns, {"column": "g", "crs": None}, source)["not_checked"]


def test_plausibility(facts_mod, crawl, tmp_path):
    write_parquet(tmp_path / "items.parquet", "SELECT unnest(['old', 'new']) AS id, unnest([TIMESTAMP '0202-01-01', TIMESTAMP '2020-01-01']) AS datetime")
    obj = {
        "extent": {"spatial": {"bbox": [[-180, -90, 0, 180, 90, 100]]}, "temporal": {"interval": [["0202-01-01T00:00:00Z", None]]}},
        "summaries": {"gsd": {"minimum": 0.1, "maximum": 30}},
    }
    got = facts_mod.plausibility(crawl, obj, str(tmp_path / "items.parquet"), str(tmp_path / "collection.json"))
    assert got == {"world_bbox": True, "temporal_start_before_1800": "0202-01-01T00:00:00Z", "items_before_1800": ["old"], "gsd_span": 300.0}
    normal = {"extent": {"spatial": {"bbox": [[-71, 42, -70, 43]]}, "temporal": {"interval": [["2020-01-01T00:00:00Z", None]]}}}
    assert facts_mod.plausibility(crawl, normal, None, "c.json") == {"world_bbox": False, "temporal_start_before_1800": None, "gsd_span": None}


@pytest.mark.parametrize("links,children,expected", [(2, 0, True), (3, 0, False), (0, 2, None)])
def test_item_links_against_items_parquet(facts_mod, crawl, tmp_path, links, children, expected):
    write_parquet(tmp_path / "items.parquet", "SELECT unnest(['a', 'b']) AS id")
    got = facts_mod.item_facts(crawl, {"item_link_count": links, "child_count": children}, str(tmp_path / "items.parquet"), str(tmp_path / "c.json"))
    assert (got["mirror_rows"], got["agree"], "not_checked" in got) == (2, expected, children > 0)


def test_declared_units(facts_mod):
    obj = {
        "table:columns": [{"name": "depth", "unit": "m"}, {"name": "id"}],
        "assets": {"cog": {"bands": [{"name": "dem", "unit": "ft", "nodata": 0}], "raster:bands": [{}, {"nodata": -9999}]}},
    }
    assert facts_mod.declared_units(obj) == [{"name": "depth", "unit": "m"}, {"name": "dem", "unit": "ft", "nodata": 0}, {"name": "band 2", "nodata": -9999}]


def test_identical_totals(facts_mod):
    result = {"columns": ["year", "n_rows", "total"], "rows": [["2020", "10", "555.5"], ["2021", "12", "555.5"], ["2022", "15", "555.5"]]}
    assert facts_mod.identical_totals(result) == ["total"]
    same_count = {**result, "rows": [[y, "10", t] for y, _, t in result["rows"]]}
    assert facts_mod.identical_totals(same_count) == []
    assert facts_mod.identical_totals({**result, "rows": result["rows"][:2]}) == []


def test_thin_docs(facts_mod):
    node = lambda path, words: {"type": "Collection", "path": path, "README.md": {"saved": "x", "words": words}}
    nodes = [node("a/one", 900), node("a/two", 600), node("a/three", 100), node("b/alone", 20)]
    assert facts_mod.thin_docs(nodes) == [{"node": "a/three", "doc": "README.md", "words": 100, "sibling_median": 600}]


@pytest.mark.parametrize(
    "comment,expected",
    [
        ("claim check: SELECT 1", "SELECT 1"),
        ("claim-check: rows-with-geometry\nSELECT 1 WHERE false", "SELECT 1 WHERE false"),
        ("claim-check: from select sources\nWITH a AS (SELECT 1) SELECT * FROM a", "WITH a AS (SELECT 1) SELECT * FROM a"),
        ("Keep in step with the source.", None),
    ],
)
def test_claim_sql(facts_mod, comment, expected):
    assert facts_mod.claim_sql(comment) == expected


def test_distinct_from_is_not_a_file(facts_mod):
    code = "SELECT * FROM 'a.parquet' WHERE level IS DISTINCT FROM 'P.1' AND x IS NOT DISTINCT FROM 'q.r'"
    sql, rewritten = facts_mod.prepare_sql(code, "https://h.example/c/AGENTS.md")
    assert sql == code.replace("'a.parquet'", "'https://h.example/c/a.parquet'")
    assert len(rewritten) == 1


def test_a_claim_check_that_cannot_run_is_no_failure(facts_mod, catalog, tmp_path):
    (catalog / "roads" / "README.md").write_text("# r\n<!-- claim check: SELECT * FROM read_parquet('gone.parquet') -->\n")
    facts = collect(facts_mod, catalog, tmp_path / "out", "--no-links")
    [check] = [c for c in facts["claim_checks"] if c["doc"] == "README.md"]
    assert check["claim_holds"] is None
    assert facts["summary"]["claim_checks_errored"] == 1


def test_similarity_stays_in_its_budget(facts_mod, monkeypatch, tmp_path):
    monkeypatch.setattr(facts_mod, "OUT_DIR", tmp_path)
    nodes = []
    for n in range(6):
        (tmp_path / f"{n}.md").write_text(" ".join(f"word{i}" for i in range(50)) + (" extra" if n else ""))
        nodes.append({"type": "Collection", "path": str(n), "id": f"c{n}", "AGENTS.md": {"saved": f"{n}.md"}})
    pairs, coverage = facts_mod.similarity(nodes, "AGENTS.md")
    assert coverage == {"documents": 6, "pairs": 15, "pairs_compared": 15, "pairs_similar": 15}
    assert pairs[0]["ratio"] == 1.0
    clock = itertools.count()
    monkeypatch.setattr(facts_mod.time, "time", lambda: next(clock))
    _, coverage = facts_mod.similarity(nodes, "AGENTS.md", budget=4)
    assert 0 < coverage["pairs_compared"] < 15


def test_unreadable_data_is_not_a_missing_geometry(facts_mod, catalog, tmp_path):
    (catalog / "roads" / "data.parquet").write_text("not parquet")
    facts = collect(facts_mod, catalog, tmp_path / "out", "--no-links", "--no-code")
    nodes = {n["path"]: n for n in facts["nodes"]}
    assert "could not be read" in nodes["roads"]["robust_extent"]["not_checked"]
    assert nodes["rivers"]["robust_extent"] is None


def test_a_removed_registry_entry_is_not_registered(facts_mod):
    link = {"rel": "child", "href": "https://a.example/catalog.json", "portolan_registry:status": "removed"}
    assert facts_mod.registry_urls(json.dumps({"url": "https://a.example/catalog.json", "links": [link]}).encode()) == set()


# -------------------------------------------------- grade before publication

BASE = "https://data.example.org/me/cat/"


def test_base_url_reads_the_local_files(facts_mod, catalog, tmp_path):
    (catalog / "roads" / "README.md").write_text(
        f"# roads\n\n[data]({BASE}roads/data.parquet) and [gone]({BASE}roads/gone.parquet).\n\n"
        f"```sql\nSELECT count(*) AS n FROM read_parquet('{BASE}roads/data.parquet')\n```\n"
        f"```python\nimport duckdb\nprint(duckdb.sql(\"SELECT 7 FROM '{BASE}roads/data.parquet' LIMIT 1\").fetchall())\n```\n"
        f"<!-- claim check: SELECT * FROM read_parquet('{BASE}roads/data.parquet') WHERE n > 5 -->\n"
    )
    facts = collect(facts_mod, catalog, tmp_path / "out", "--base-url", BASE)
    assert facts["base_url"] == BASE
    sql, py = [q for q in facts["queries"] if q["doc"] == "README.md"]
    assert sql["rows"] == [["5"]] and "7" in py["stdout"]
    assert BASE in sql["code"]
    [check] = [c for c in facts["claim_checks"] if c["doc"] == "README.md"]
    assert check["claim_holds"] is True
    broken = {b["target"] for b in facts["links"]["broken"]}
    assert str(catalog / "roads" / "gone.parquet") in broken
    assert str(catalog / "roads" / "data.parquet") not in broken


def test_blocks_read_a_sibling_collection(facts_mod, catalog, tmp_path):
    query = "SELECT count(*) AS n FROM read_parquet('../rivers/data.parquet')"
    (catalog / "roads" / "README.md").write_text(
        f"# r\n```sql\n{query}\n```\n```python\nimport duckdb\nprint(duckdb.sql(\"{query}\").fetchall())\n```\n"
        "```python\nopen('../made-by-docs.txt', 'w').write('x')\n```\n"
    )
    facts = collect(facts_mod, catalog, tmp_path / "out", "--no-links")
    sql, py, write = [q for q in facts["queries"] if q["doc"] == "README.md"]
    assert sql["rows"] == [["5"]] and "(5,)" in py["stdout"]
    assert write["ok"] is True and not list(catalog.rglob("made-by-docs.txt"))


def test_base_url_stays_inside_the_catalog(facts_mod, monkeypatch, tmp_path):
    monkeypatch.setattr(facts_mod, "BASE_URL", BASE)
    monkeypatch.setattr(facts_mod, "LOCAL_ROOT", str(tmp_path))
    assert facts_mod.to_local(BASE + "a%20b.md#part") == str(tmp_path / "a b.md")
    assert facts_mod.to_local(BASE.rstrip("/")) == str(tmp_path)
    for url in (BASE + "../../etc/passwd", BASE + "%2e%2e/secret", "https://data.example.org/me/cat-two/x"):
        assert facts_mod.to_local(url) == url


def test_base_url_needs_a_local_catalog(facts_mod, tmp_path):
    with pytest.raises(SystemExit):
        facts_mod.main(["https://h.example/catalog.json", "--out", str(tmp_path / "out"), "--base-url", BASE])


def test_repeated_thumbnail_missing_links_and_raw_pages(facts_mod, catalog, tmp_path):
    (catalog / "rivers" / "thumbnail.png").write_bytes((catalog / "roads" / "thumbnail.png").read_bytes())
    raw = "https://data.source.coop/me/cat"
    (catalog / "roads" / "README.md").write_text(f"# r\n[a]({raw}/roads/) [b]({raw}/roads/README.md) [c]({raw}/roads/data.parquet) [d](https://source.coop/me/cat)\n")
    alternate = {"rel": "alternate", "href": "./x", "type": "application/json"}
    edit_json(catalog / "catalog.json", lambda o: o["links"].append(alternate))
    facts = collect(facts_mod, catalog, tmp_path / "out", "--no-links", "--no-code")
    assert [t["nodes"] for t in facts["shared_thumbnails"]] == [["roads", "rivers"]]
    nodes = {n["path"]: n for n in facts["nodes"]}
    assert nodes[""]["navigation_links_missing"] == ["alternate", "issues", "about"]
    assert nodes["roads"]["raw_host_links"] == [f"{raw}/roads/", f"{raw}/roads/README.md"]
    assert facts["tools"]["duckdb"] == duckdb.__version__
