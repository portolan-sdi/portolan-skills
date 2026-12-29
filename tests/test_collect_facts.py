"""Test catalog fact collection with local fixtures."""

from __future__ import annotations

import difflib
import gzip
import importlib.util
import io
import itertools
import json
import random
import re
import struct
import subprocess
import sys
import time
from pathlib import Path

import duckdb
import jsonschema
import pytest
from PIL import Image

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


@pytest.mark.parametrize("text,expected", [
    ("Prefix bare relative SQL paths with `https://h.example/c/`.", "https://h.example/c/"),
    ("The recipes use bare relative paths (`'roads/data.parquet'`) for\nreadability. "
     "Prefix them with [`https://h.example/c/`](https://page.example/roads/) to run remotely.", "https://h.example/c/"),
    ("The recipes use bare relative paths. Prefix\nthem with `https://h.example/c/`.", "https://h.example/c/"),
    ("The recipes use bare relative\npaths. Prefix them with `https://h.example/c/`.", "https://h.example/c/"),
    ("Prefix bare relative SQL\npaths with `https://h.example/c/`.", "https://h.example/c/"),
    ("Prefix bare relative SQL\n\npaths with `https://h.example/c/`.", None),
    ("Prefix them with `https://h.example/c/`.", None),
    ("These recipes use bare relative paths.\n```sql\nSELECT 1;\n```\n"
     "Prefix them with `https://h.example/c/`.", None),
    ("These recipes use bare relative paths.\n<!-- An unrelated comment -->\n"
     "Prefix them with `https://h.example/c/`.", None),
    ("Prefix bare relative SQL paths with `https://h.example/c`.", None),
    ("Prefix bare relative SQL paths with `https://h.example/c/?secret=x`.", None),
    ("Prefix bare relative SQL paths with `https://user@h.example/c/`.", None),
    ("Prefix bare relative SQL paths with `https://h.example:invalid/c/`.", None),
    ("Prefix bare relative SQL paths with `https://h.example/c'd/`.", None),
    ("Prefix bare relative SQL paths with `https://h.example/c%27d/`.", "https://h.example/c%27d/"),
    ("Prefix bare relative SQL paths with `../`.", None),
    ("Prefix bare relative SQL paths with `https://h.example/c/`.\n\n"
     "Prefix bare relative SQL paths with `https://other.example/c/`.", None),
    ("```sql\n-- Prefix bare relative SQL paths with `https://h.example/c/`.\n```", None),
])
def test_documented_sql_base(facts_mod, text, expected):
    found = facts_mod.documented_sql_base(facts_mod.parse_markdown(text)["prose"])
    assert (found[0] if found else None) == expected


def test_prepare_sql_uses_the_explicit_base(facts_mod):
    code = "SELECT * FROM 'roads/data.parquet' JOIN read_parquet('rivers/data.parquet') USING (id)"
    doc = "https://h.example/c/roads/AGENTS.md"
    base = "https://h.example/c/"
    sql, resolved = facts_mod.prepare_sql(code, doc, base)
    assert "'https://h.example/c/roads/data.parquet'" in sql
    assert "'https://h.example/c/rivers/data.parquet'" in sql
    assert resolved == [
        "rivers/data.parquet -> https://h.example/c/rivers/data.parquet",
        "roads/data.parquet -> https://h.example/c/roads/data.parquet",
    ]
    for doc in (doc, "/local/c/roads/AGENTS.md"):
        assert facts_mod.prepare_sql(code, doc, base) == (sql, resolved)
    default, _ = facts_mod.prepare_sql(code, "https://h.example/c/roads/AGENTS.md")
    assert "'https://h.example/c/roads/roads/data.parquet'" in default


def test_prepare_sql_rewrites_list_of_paths(facts_mod):
    code = "SELECT count(*) FROM read_parquet(['roads/a.parquet',\n 'https://other.example/b.parquet', 'rivers/c.parquet'], union_by_name=true)"
    doc = "https://h.example/c/roads/AGENTS.md"
    base = "https://h.example/c/"
    rewritten, paths = facts_mod.prepare_sql(code, doc, base)
    assert rewritten == code.replace("roads/a.parquet", base + "roads/a.parquet").replace("rivers/c.parquet", base + "rivers/c.parquet")
    assert paths == [
        f"roads/a.parquet -> {base}roads/a.parquet",
        f"rivers/c.parquet -> {base}rivers/c.parquet",
    ]
    default, _ = facts_mod.prepare_sql(code, doc)
    assert "https://h.example/c/roads/roads/a.parquet" in default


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


def test_explicit_sql_base_runs_the_documented_files(facts_mod, catalog, tmp_path):
    # Both locations exist and contain different data. Do not select by existence.
    nested = catalog / "roads" / "roads"
    nested.mkdir()
    write_parquet(nested / "data.parquet", "SELECT 999 AS n")
    (catalog / "roads" / "AGENTS.md").write_text("# Roads\n")
    (catalog / "rivers" / "AGENTS.md").write_text("# Rivers\n")
    (catalog / "roads" / "README.md").write_text(
        "# Roads\n\n```sql\nSELECT sum(n) FROM 'roads/data.parquet';\n```\n"
        "<!-- claim check: SELECT * FROM 'roads/data.parquet' WHERE n < 99 -->\n\n"
        "```sql\nSET VARIABLE source_n = (SELECT sum(n) FROM 'roads/data.parquet');\n```\n\n"
        f"The recipes below use bare relative paths (`'roads/data.parquet'`) for\n"
        f"readability. Prefix them with [`{BASE}`](https://page.example/roads/) to run remotely.\n\n"
        "```sql\nSELECT sum(n) FROM 'roads/data.parquet';\n```\n"
        "```sql\nSET VARIABLE ready = 1;\n```\n"
        "```sql\nSELECT sum(n) FROM 'roads/data.parquet' WHERE CASE WHEN getvariable('ready') IS NULL "
        "OR getvariable('source_n') IS NULL THEN error('setup required') "
        "ELSE getvariable('source_n') = 999 END;\n```\n"
        "<!-- claim check: SELECT * FROM 'roads/data.parquet' WHERE n >= 99 -->\n"
    )
    (catalog / "rivers" / "README.md").write_text("# Rivers\n```sql\nSELECT sum(n) FROM 'data.parquet';\n```\n")
    facts = collect(facts_mod, catalog, tmp_path / "out", "--base-url", BASE, "--no-links")
    earlier, _, direct, _, retry = [q for q in facts["queries"] if q["node"] == "roads"]
    assert earlier["rows"] == [["999"]]
    assert earlier["relative_paths_resolved"] == [f"roads/data.parquet -> {BASE}roads/roads/data.parquet"]
    assert direct["rows"] == retry["rows"] == [["15"]]
    assert retry["ran_after_earlier_blocks"] == 2
    assert retry["relative_paths_resolved"] == [f"roads/data.parquet -> {BASE}roads/roads/data.parquet", f"roads/data.parquet -> {BASE}roads/data.parquet"]
    assert direct["relative_paths_resolved"] == [f"roads/data.parquet -> {BASE}roads/data.parquet"]
    before, after = facts["claim_checks"]
    assert before["claim_holds"] is after["claim_holds"] is True
    [default] = [q for q in facts["queries"] if q["node"] == "rivers"]
    assert default["rows"] == [["15"]]
    assert default["relative_paths_resolved"] == [f"data.parquet -> {BASE}rivers/data.parquet"]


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


# ------------------------------------------ documented code cannot change files


def tree(folder: Path) -> dict:
    return {str(p.relative_to(folder)): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


SIBLING_AND_OWN = pytest.mark.parametrize("target", ["../rivers", ".", BASE + "rivers"])


@SIBLING_AND_OWN
def test_documented_code_cannot_change_the_catalog(facts_mod, catalog, tmp_path, monkeypatch, target):
    # A file system that can clone would hide the fallback for large files.
    monkeypatch.setattr(facts_mod, "clone", lambda source, target: False)
    (catalog / "roads" / "README.md").write_text(
        f"# r\n```sql\nCOPY (SELECT 1 AS a) TO '{target}/new.csv'\n```\n"
        f"```python\nopen('{target}/made.txt', 'w').write('x')\n```\n"
        f"```python\nimport os\nos.remove('{target}/README.md')\n```\n"
    )
    before = tree(catalog)
    facts = collect(facts_mod, catalog, tmp_path / "out", "--no-links", "--base-url", BASE)
    assert [q["ok"] for q in facts["queries"] if q["doc"] == "README.md"] == [True, True, True]
    assert tree(catalog) == before
    assert facts["catalog_files_changed"] == []


@SIBLING_AND_OWN
def test_an_overwrite_changes_only_the_copy(facts_mod, catalog, tmp_path, target):
    (catalog / "roads" / "README.md").write_text(
        f"# r\n```python\nopen('{target}/thumbnail.png', 'w').write('x')\n```\n"
        f"```sql\nCOPY (SELECT 1 AS a) TO '{target}/data.parquet'\n```\n"
        f"```sql\nSELECT count(*) AS n FROM read_parquet('{target}/data.parquet')\n```\n"
    )
    before = tree(catalog)
    facts = collect(facts_mod, catalog, tmp_path / "out", "--no-links", "--base-url", BASE)
    *_, count = [q for q in facts["queries"] if q["doc"] == "README.md"]
    # Each block starts with an unchanged copy.
    assert count["rows"] == [["5"]]
    assert tree(catalog) == before


def test_large_catalog_code_is_skipped_when_copy_cannot_fit(facts_mod, catalog, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(facts_mod, "COPY_LIMIT", 0)
    monkeypatch.setattr(facts_mod, "clone", lambda source, target: False)
    (catalog / "roads" / "README.md").write_text("# r\n```python\nopen('../rivers/thumbnail.png', 'w').write('x')\n```\n")
    before = tree(catalog)
    facts = collect(facts_mod, catalog, tmp_path / "out", "--no-links")
    [block] = [q for q in facts["queries"] if q["doc"] == "README.md"]
    assert block["ok"] is None and block["environment_error"]
    assert "copy limit" in block["error"]
    assert facts["catalog_files_changed"] == [] and tree(catalog) == before
    assert any(q["doc"] == "README.md" for q in facts["code_blocks_not_run"])


def test_output_inside_the_catalog(facts_mod, catalog):
    (catalog / "roads" / "README.md").write_text(f"# r\n```sql\nSELECT count(*) AS n FROM read_parquet('{BASE}roads/data.parquet')\n```\n")
    facts = collect(facts_mod, catalog, catalog / "facts", "--no-links", "--base-url", BASE)
    assert facts["summary"]["code_blocks_failed"] == 0


@pytest.mark.parametrize("lang", ["python", "bash"])
def test_the_path_of_the_catalog_leads_to_the_copy(facts_mod, catalog, tmp_path, lang):
    code = {"python": f"open('{catalog}/rivers/README.md', 'w').write('x')", "bash": f"echo x > {catalog}/rivers/README.md"}[lang]
    (catalog / "roads" / "README.md").write_text(f"# r\n```{lang}\n{code}\n```\n")
    before = tree(catalog)
    facts = collect(facts_mod, catalog, tmp_path / "out", "--no-links", "--run-shell")
    [block] = [q for q in facts["queries"] if q["doc"] == "README.md"]
    assert block["ok"] is True and tree(catalog) == before


def test_a_folder_replaced_by_a_file_comes_back(facts_mod, catalog, tmp_path):
    (catalog / "roads" / "README.md").write_text(
        "# r\n```python\nimport os, shutil\nshutil.rmtree('../rivers')\nopen('../rivers', 'w').write('x')\n```\n"
        "```python\nprint(len(open('../rivers/data.parquet', 'rb').read()) > 0)\n```\n"
    )
    facts = collect(facts_mod, catalog, tmp_path / "out", "--no-links")
    _, after = [q for q in facts["queries"] if q["doc"] == "README.md"]
    assert after["stdout"].strip() == "True"


@pytest.mark.parametrize("href", ["../README.md", "https://h.example/other/README.md"])
def test_a_document_outside_the_catalog(facts_mod, catalog, tmp_path, monkeypatch, href):
    text = "# r\n```sql\nSELECT 1 AS n\n```\n<!-- claim check: SELECT 1 WHERE false -->\n"
    (catalog.parent / "README.md").write_text(text)
    real = facts_mod.fetch
    monkeypatch.setattr(facts_mod, "fetch", lambda ref, *a, **k: facts_mod.Fetched(True, 200, text.encode()) if ref == href else real(ref, *a, **k))
    edit_json(catalog / "catalog.json", lambda o: next(l for l in o["links"] if l["rel"] == "describedby").update(href=href))
    facts = collect(facts_mod, catalog, tmp_path / "out", "--no-links")
    [query] = [q for q in facts["queries"] if q["node"] == "."]
    assert query["rows"] == [["1"]]
    assert [c["claim_holds"] for c in facts["claim_checks"] if c["node"] == "."] == [True]


def test_a_timed_out_block_stops_its_children(facts_mod, tmp_path):
    marker = tmp_path / "alive"
    code = f"(sleep 3; touch {marker}) & wait"
    out = facts_mod.run_program(["bash", "-c", code], str(tmp_path), 1)
    assert out["ok"] is False and "timed out" in out["error"]
    time.sleep(3)
    assert not marker.exists()


# ------------------------------------------------------------ similar documents


def similar(facts_mod, monkeypatch, folder, texts, **kwargs):
    monkeypatch.setattr(facts_mod, "OUT_DIR", folder)
    nodes = []
    for n, text in enumerate(texts):
        (folder / f"{n}.md").write_text(text)
        nodes.append({"type": "Collection", "path": str(n), "id": f"collection-{n}", "AGENTS.md": {"saved": f"{n}.md"}})
    return facts_mod.similarity(nodes, "AGENTS.md", **kwargs)


TEMPLATE = "The {0}{0}4 stations in zone {0}17 report {0}2{0} readings, from {0}9 sensors at {0}31 sites.\n"


@pytest.mark.parametrize("lines", [4, 60])
def test_templated_documents_score_as_near_copies(facts_mod, monkeypatch, tmp_path, lines):
    texts = [f"# Guide\n{''.join(TEMPLATE.format(digit) for _ in range(lines))}" for digit in (3, 8)]
    [pair], _ = similar(facts_mod, monkeypatch, tmp_path, texts)
    # The rubric compares the ratio of equal characters, not of equal words.
    a, b = (re.sub(r"\s+", " ", t) for t in texts)
    assert pair["ratio"] == pytest.approx(difflib.SequenceMatcher(None, a, b, autojunk=False).ratio(), abs=0.03)
    assert pair["ratio"] > 0.9


def test_the_budget_holds_inside_a_pair(facts_mod, monkeypatch, tmp_path):
    pick = random.Random(2)
    cells = ["a", "b", "yes", "no", "12"]
    table = lambda: "".join("| " + " | ".join(pick.choice([*cells, f"x_{pick.randrange(200)}"]) for _ in range(6)) + " |\n" for _ in range(6000))
    started = time.time()
    _, coverage = similar(facts_mod, monkeypatch, tmp_path, [table() for _ in range(4)], budget=2)
    assert time.time() - started < 10
    assert coverage["pairs_compared"] < coverage["pairs"] == 6


# --------------------------------------------------------------- code and paths


def test_base_url_without_its_last_slash(facts_mod, catalog, tmp_path):
    address = BASE.rstrip("/")
    (catalog / "roads" / "README.md").write_text(
        f"# r\n```python\nimport duckdb\nBASE = \"{address}\"\nprint(duckdb.sql(f\"SELECT 7 FROM '{{BASE}}/roads/data.parquet' LIMIT 1\").fetchall())\n```\n"
        f"```sql\nSET VARIABLE base = '{address}';\nSELECT count(*) AS n FROM read_parquet(getvariable('base') || '/roads/data.parquet')\n```\n"
    )
    facts = collect(facts_mod, catalog, tmp_path / "out", "--no-links", "--base-url", BASE)
    py, sql = [q for q in facts["queries"] if q["doc"] == "README.md"]
    assert "(7,)" in py["stdout"] and sql["rows"] == [["5"]]


def test_localize_leaves_longer_addresses(facts_mod, monkeypatch):
    monkeypatch.setattr(facts_mod, "BASE_URL", BASE)
    code = "a = 'https://data.example.org/me/cat-two/x'\nb = 'https://data.example.org/me/cat.json'\nc = 'https://data.example.org/me/category'"
    assert facts_mod.localize(code, "/copy") == code
    assert facts_mod.localize(f"'{BASE}x' '{BASE.rstrip('/')}'", "/copy") == "'/copy/x' '/copy'"


def test_a_local_run_records_relative_paths(facts_mod, catalog, tmp_path):
    (catalog / "roads" / "README.md").write_text(
        "# r\n```sql\nSELECT 1 FROM read_parquet('data.parquet')\n```\n"
        "```python\nimport duckdb\nduckdb.sql(\"SELECT 1 FROM 'data.parquet'\").fetchall()\n```\n"
        "```python\nopen('../rivers/README.md').read()\n```\n"
        f"```python\nBASE = '{BASE}'\nurl = BASE + 'roads/data.parquet'\nother = f'{{BASE}}roads/data.parquet'\nprint('data')\n```\n"
    )
    facts = collect(facts_mod, catalog, tmp_path / "out", "--no-links", "--base-url", BASE)
    found = [q.get("relative_paths_resolved") for q in facts["queries"] if q["doc"] == "README.md"]
    data = [f"data.parquet -> {BASE}roads/data.parquet"]
    assert found == [data, data, [f"../rivers/README.md -> {BASE}rivers/README.md"], None]


# --------------------------------------------------------------------- legends


def legend(facts_mod, crawl, tmp_path, select, layer) -> list[dict]:
    write_parquet(tmp_path / "d.parquet", select)
    source = str(tmp_path / "d.parquet")
    styles = [{"key": "s", **facts_mod.style_facts({"layers": [{"id": "x", "type": "fill", **layer}]})}]
    return facts_mod.legend_checks(crawl, styles, {source: facts_mod.source_columns(crawl, source, source)}, source)


def fill(value, *labels) -> dict:
    return {"paint": {"fill-color": ["match", value, *sum(([label, "#f00"] for label in labels), []), "#ccc"]}}


KINDS = "SELECT unnest(['a', 'b', NULL]) AS kind"


def test_a_match_in_a_filter_is_no_legend(facts_mod, crawl, tmp_path):
    flt = ["match", ["get", "kind"], ["ghost"], True, False]
    assert legend(facts_mod, crawl, tmp_path, KINDS, {"filter": flt, "paint": {"fill-opacity": ["match", ["get", "kind"], "ghost", 1, 0]}}) == []


def test_a_default_value_stands_for_missing_values(facts_mod, crawl, tmp_path):
    column = ["coalesce", ["get", "kind"], "none"]
    [check] = legend(facts_mod, crawl, tmp_path, KINDS, fill(column, "a", "b", "none"))
    assert (check["labels_absent_from_data"], check["fallback_rows"], check["rows_with_value"]) == ([], 0, 3)
    [check] = legend(facts_mod, crawl, tmp_path, "SELECT 'a' AS kind", fill(column, "a", "none"))
    assert check["labels_absent_from_data"] == ["none"]


def test_whole_doubles_as_text(facts_mod, crawl, tmp_path):
    [check] = legend(facts_mod, crawl, tmp_path, "SELECT unnest([1.0::DOUBLE, 2.5::DOUBLE]) AS n", fill(["to-string", ["get", "n"]], "1", "2.5", "3"))
    assert (check["labels_absent_from_data"], check["fallback_rows"]) == (["3"], 0)


@pytest.mark.parametrize("value", [["concat", ["get", "kind"], "x"], ["coalesce", ["get", "kind"], ["get", "other"]], ["downcase", ["get", "kind"]]])
def test_a_form_that_cannot_be_evaluated(facts_mod, crawl, tmp_path, value):
    [check] = legend(facts_mod, crawl, tmp_path, KINDS, fill(value, "ghost"))
    assert check["not_checked"] and "labels_absent_from_data" not in check


def test_step_of_a_default_value(facts_mod, crawl, tmp_path):
    paint = {"paint": {"fill-color": ["step", ["to-number", ["get", "n"], 0], "#111", 10, "#222"]}}
    [check] = legend(facts_mod, crawl, tmp_path, "SELECT unnest([20, NULL]) AS n", paint)
    assert [c["rows"] for c in check["classes"]] == [1, 1]


@pytest.mark.parametrize(
    "status,data,finding",
    [(404, b"", True), (410, b"", True), (200, b"<html>", True), (403, b"", False), (503, b"", False), (None, b"", False)],
)
def test_tiles_that_do_not_open(facts_mod, monkeypatch, crawl, status, data, finding):
    got = facts_mod.Fetched(status == 200, status, data, error=None if status == 200 else "failed")
    monkeypatch.setattr(facts_mod, "fetch_range", lambda *a: got)
    style = {"sources": {"t": {"url": "pmtiles://https://h.example/t.pmtiles"}}, "layers": [{"id": "x", "source": "t", "source-layer": "l", "type": "line"}]}
    [entry] = facts_mod.style_checks(style, "https://h.example/s.json", lambda t: facts_mod.read_archive(t, 5), set(), [])
    assert ("check" in entry, "not_checked" in entry) == (finding, not finding)


# ------------------------------------------------------------ malformed metadata


@pytest.mark.parametrize(
    "change",
    [
        {"extent": {"spatial": {"bbox": "all"}, "temporal": {"interval": [5]}}},
        {"table:columns": "none"},
        {"table:columns": ["kind", "n"]},
        {"assets": {"data": "data.parquet"}},
        {"providers": ["me"]},
        {"links": "none"},
        {"links": ["x"]},
        {"links": [{"rel": "describedby"}, {"rel": "icon"}]},
        {"summaries": [1], "description": 5, "stac_extensions": 3},
        {"bands": ["red"], "item_assets": {"a": {"bands": ["red"]}}},
        {"assets": {"thumbnail": {"roles": ["thumbnail"]}, "style": {"roles": "style"}}},
    ],
)
def test_malformed_metadata_is_recorded(facts_mod, catalog, tmp_path, change):
    edit_json(catalog / "roads" / "collection.json", lambda o: o.update(change))
    facts = collect(facts_mod, catalog, tmp_path / "out", "--no-links", "--no-code")
    nodes = {n["path"]: n for n in facts["nodes"]}
    assert set(nodes) == {"", "roads", "rivers"}
    assert nodes["roads"]["facts_errors"]
    assert "facts_errors" not in nodes["rivers"]
    assert nodes["rivers"]["legend_checks"] and nodes["rivers"]["plausibility"]


@pytest.mark.parametrize("text", ["[]", "3", "null", "{"])
def test_a_document_that_is_no_object(facts_mod, catalog, tmp_path, text):
    (catalog / "roads" / "collection.json").write_text(text)
    facts = collect(facts_mod, catalog, tmp_path / "out", "--no-links", "--no-code")
    assert {n["path"] for n in facts["nodes"]} == {"", "rivers"}
    assert [e["href"] for e in facts["crawl_errors"]] == [str(catalog / "roads" / "collection.json")]


# ----------------------------------------------------------- extent, claims, rashid


def test_the_extent_of_a_polar_box(facts_mod, crawl, tmp_path):
    grid = "SELECT -3000000 + 300000 * (i % 21) AS x, -3000000 + 300000 * (i // 21) AS y FROM range(441) r(i)"
    write_parquet(tmp_path / "d.parquet", f"SELECT {{'xmin': x, 'ymin': y, 'xmax': x, 'ymax': y}} AS bbox FROM ({grid})")
    source = str(tmp_path / "d.parquet")
    columns = facts_mod.source_columns(crawl, source, source)["columns"]
    # The box reaches the south pole and, in its corners, about 51 degrees south.
    stated = {"extent": {"spatial": {"bbox": [[-180, -90, 180, -51.5]]}}}
    got = facts_mod.robust_extent(crawl, stated, source, columns, {"column": "g", "crs": "EPSG:3031"}, source)
    assert 0.9 < got["declared_to_robust_area"] < 1.5


def test_the_distant_features_are_named(facts_mod, crawl, tmp_path):
    points = "SELECT -71 + (i % 10) / 10.0 AS x, 42 + (i // 10) / 10.0 AS y FROM range(100) r(i) UNION ALL SELECT 0, 0"
    write_parquet(tmp_path / "d.parquet", f"SELECT {{'xmin': x, 'ymin': y, 'xmax': x, 'ymax': y}} AS bbox FROM ({points})")
    source = str(tmp_path / "d.parquet")
    columns = facts_mod.source_columns(crawl, source, source)["columns"]
    got = facts_mod.robust_extent(crawl, {}, source, columns, {"column": "g", "crs": "OGC:CRS84"}, source)
    assert (got["features_far_outside"], got["far_examples"]) == (1, [[0.0, 0.0]])


@pytest.mark.parametrize("label", ["select-only-valid", "select rows are unique", "with one row per id", "check that we select every row"])
def test_a_label_that_looks_like_a_query(facts_mod, label):
    assert facts_mod.claim_sql(f"claim-check: {label}\nSELECT 1 WHERE false;") == "SELECT 1 WHERE false;"


def test_the_progress_bar_is_off(facts_mod):
    out = facts_mod.run_sql("SELECT current_setting('enable_progress_bar') AS bar", "https://h.example/a.md", None, 30)
    assert out["rows"] == [["False"]]


@pytest.mark.parametrize("version,differs", [("0.0.1", True), (None, False)])
def test_another_rashid_is_reported(facts_mod, tmp_path, capsys, version, differs):
    fake = tmp_path / "rashid"
    version = version or facts_mod.RASHID.split("==")[1]
    fake.write_text(f"#!/bin/sh\n[ \"$1\" = --version ] && echo 'rashid, version {version}' || echo '{{\"error_count\": 0}}'\n")
    fake.chmod(0o755)
    out = facts_mod.run_rashid([str(fake)], "x", False, 30)
    assert out["version_differs"] is differs
    assert ("describes" in capsys.readouterr().err) is differs


# ------------------------------------------------------ every fact reaches facts.json


def test_every_fact_reaches_the_output(facts_mod, catalog, tmp_path):
    roads = catalog / "roads"
    (roads / "tiles.pmtiles").write_bytes(pmtiles([{"id": "other", "fields": {}}]))
    style = {"sources": {"t": {"url": "pmtiles://../tiles.pmtiles"}}, "layers": [{"id": "x", "source": "t", "source-layer": "gone", "type": "line"}]}
    (roads / "styles" / "kind.json").write_text(json.dumps(style))
    (roads / "README.md").write_text(
        "# r\n" + "word " * 300 + "\n```sql\nSELECT i AS year, i AS n, 555.5 AS total FROM range(1, 4) r(i)\n```\n"
    )
    child = collection(catalog, "lakes", ["road"], png())
    (catalog / "lakes" / "README.md").write_text("# lakes\n" + "word " * 300)
    edit_json(catalog / "catalog.json", lambda o: o["links"].append(child))
    edit_json(roads / "collection.json", lambda o: (o["table:columns"][1].update(unit="km"), o["extent"]["spatial"].update(bbox=[[-180, -90, 180, 90]])))
    facts = collect(facts_mod, catalog, tmp_path / "out", "--no-links")
    node = next(n for n in facts["nodes"] if n["path"] == "roads")
    assert [c["check"] for c in node["style_checks"]] == ["source-layer-missing"]
    assert node["plausibility"]["world_bbox"] is True
    assert node["declared_units"] == [{"name": "n", "unit": "km"}]
    assert [q["identical_totals"] for q in facts["queries"] if q.get("identical_totals")] == [["total"]]
    assert [(d["node"], d["doc"]) for d in facts["thin_docs"]] == [("rivers", "README.md")]


# --------------------------------------------------------------------- the report


def report() -> dict:
    where = {"node": "roads", "file": "docs/roads/README.md", "line": 3}
    area = {"grade": "B", "summary": "Some columns have no description."}
    unknown = {"met": None, "evidence": "No repository was given."}
    return {
        "schema": "catalog-grader-report/2",
        "catalog": "./catalog",
        "publication_url": BASE + "catalog.json",
        "repo": None,
        "grade": "C",
        "conformance": {"result": "not-checked", "errors": None, "warnings": None, "rashid_version": None, "spec_version": "v0.3.0", "limit": "C", "reason": "rashid did not run."},
        "content": {"grade": "B", "reason": "Every area has a B."},
        "coverage": {
            "complete": False, "incomplete_reasons": ["rashid did not run"], "collections_total": 1, "collections_read": ["roads"],
            "claims_checked": 1, "queries_run": 1, "queries_failed": 0, "unverified": [{"quote": "All 5", "where": where, "reason": "The source did not answer."}],
        },
        "invented_claims": 0,
        "areas": {a: area for a in ("machine-contract", "honesty", "documentation", "access", "visuals", "organization", "maintenance", "concision")},
        "a_requirements": {"met": False, "requirements": {r: unknown for r in ("git", "ci", "logo", "registry")}},
        "a_plus": {"awarded": False, "requirements": {r: unknown for r in ("rashid-clean", "candid", "narrative", "experience")}},
        "computation": ["Limit C", "Lowest area B"],
        "findings": [
            {"id": "F1", "area": "machine-contract", "severity": "minor", "kind": "missing", "where": where, "quote": None,
             "fact": "/nodes/1/table_columns/undescribed", "evidence": "One column has no description.", "fix": "Describe the column."}
        ],
    }


def test_the_report_schema():
    schema = json.loads((ROOT / "skills" / "catalog-grader" / "reference" / "report.schema.json").read_text())
    jsonschema.Draft202012Validator.check_schema(schema)
    check = jsonschema.Draft202012Validator(schema)
    assert list(check.iter_errors(report())) == []
    old = {**report(), "schema": "catalog-grader-report/1"}
    wrong_limit = {**report(), "conformance": {**report()["conformance"], "limit": "B"}}
    no_coverage = {k: v for k, v in report().items() if k != "coverage"}
    for bad in (old, wrong_limit, no_coverage, {**report(), "ceiling": {}}):
        assert list(check.iter_errors(bad))


def test_original_change_and_restore_failure_are_reported(facts_mod, tmp_path, monkeypatch, capsys):
    root = tmp_path / "cat"
    root.mkdir()
    (root / "example.txt").write_text("original")
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setattr(facts_mod, "clone", lambda source, target: False)
    copied = facts_mod.CatalogCopy(str(root), work, set())
    monkeypatch.setattr(facts_mod, "CATALOG_COPY", copied)
    monkeypatch.setattr(facts_mod, "CATALOG_COPY_ERROR", None)
    monkeypatch.setattr(facts_mod, "PLACE", "collection/README.md:2")
    (root / "example.txt").unlink()
    (Path(copied.target) / "example.txt").unlink()
    facts_mod.restore_copy()
    assert copied.changed == [{"file": "example.txt", "after": "collection/README.md:2"}]
    assert "example.txt changed" in capsys.readouterr().err
    assert "cannot restore the catalog copy" in facts_mod.CATALOG_COPY_ERROR


def test_oversized_copy_fails_before_copying_bytes(facts_mod, tmp_path, monkeypatch):
    root = tmp_path / "cat"
    root.mkdir()
    (root / "small").write_bytes(b"abc")
    (root / "large").write_bytes(b"abcd")
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setattr(facts_mod, "clone", lambda source, target: False)
    monkeypatch.setattr(facts_mod, "COPY_LIMIT", 5)
    calls = []
    monkeypatch.setattr(facts_mod.shutil, "copyfile", lambda *args: calls.append(args))
    with pytest.raises(facts_mod.CatalogCopyError, match="copy limit"):
        facts_mod.CatalogCopy(str(root), work, set())
    assert calls == []
    assert list(work.iterdir()) == []
