"""Run the SQL that the portolan-bootstrap reference files show."""

from __future__ import annotations

import json
import re
from pathlib import Path

import duckdb
import pytest

REFERENCE = Path(__file__).resolve().parent.parent / "skills/portolan-bootstrap/reference"


def sql(page: str, contains: str) -> str:
    blocks = re.findall(r"```sql\n(.*?)```", (REFERENCE / page).read_text(), re.DOTALL)
    [block] = [b for b in blocks if contains in b]
    return block


@pytest.fixture
def con(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return duckdb.connect()


def write(con, path: str, query: str) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    con.execute(f"COPY ({query}) TO '{path}'")


@pytest.fixture
def layers(con):
    for year in (2012, 2013):
        write(con, f"raw/landuse_{year}.parquet", f"SELECT i AS parcel_id, 'A' AS use_code, {year}.0 AS area_m2 FROM range(3) t(i)")
    return con


def slices(rows: list[tuple]) -> None:
    lines = ["file,year,source_rows", *(",".join(map(str, r)) for r in rows)]
    Path("slices.csv").write_text("\n".join(lines) + "\n")


def test_yearly_layers_become_one_table(layers):
    slices([("raw/landuse_2012.parquet", 2012, 3), ("raw/landuse_2013.parquet", 2013, 4)])
    different = layers.execute(sql("collection-layout.md", "CREATE TABLE slices")).fetchall()
    assert different == [(2013, 4, 3)]
    columns = [r[0] for r in layers.execute("DESCRIBE FROM 'landuse.parquet'").fetchall()]
    assert columns == ["parcel_id", "use_code", "area_m2", "year"]
    query = sql("collection-layout.md", "Always filter on year").replace("2023", "2012")
    assert layers.execute(query).fetchall() == [("A", 3 * 2012.0 / 1e6)]


@pytest.mark.parametrize("second_year", [2012, ""])
def test_a_repeated_or_missing_year_stops_the_build(layers, second_year):
    slices([("raw/landuse_2012.parquet", 2012, 3), ("raw/landuse_2013.parquet", second_year, 3)])
    with pytest.raises(duckdb.Error, match="same year"):
        layers.execute(sql("collection-layout.md", "CREATE TABLE slices"))


@pytest.mark.parametrize("years", [(2012,), (2012, 2013, 2014)])
def test_a_file_that_is_not_in_both_places_stops_the_build(layers, years):
    slices([(f"raw/landuse_{y}.parquet", y, 3) for y in years])
    with pytest.raises(duckdb.Error, match=r"not in both places: raw/landuse_201[34].parquet$"):
        layers.execute(sql("collection-layout.md", "CREATE TABLE slices"))
    assert not Path("landuse.parquet").exists()


@pytest.mark.parametrize(
    ("rows", "found"),
    [
        (["a", "b"], []),
        (["a"], [("b", None, None)]),
        (["a", "b", "b"], [("b", "b", 2)]),
        (["a", "b", "c"], [(None, "c", 1)]),
    ],
)
def test_the_index_has_one_row_for_each_item(con, rows, found):
    for name in ("a", "b"):
        Path(f"scenes/{name}").mkdir(parents=True)
        Path(f"scenes/{name}/{name}.json").write_text(json.dumps({"type": "Feature", "id": name}))
    write(con, "scenes/items.parquet", f"SELECT unnest({rows}) AS id")
    assert con.execute(sql("build-checks.md", "row_in_index")).fetchall() == found


def test_the_search_for_an_existing_copy_finds_each_kind_of_match(con):
    # The columns that the README of portolan-registry lists.
    write(con, "collections.parquet", """
      SELECT * FROM (VALUES
        ('a', 'National Land Cover', 'u', NULL, NULL::VARCHAR[], NULL::VARCHAR[]),
        ('b', 'x', 'u', '10.0000/example', NULL, NULL),
        ('c', 'x', 'u', NULL, ['10.0000/example-paper'], NULL),
        ('d', 'x', 'u', NULL, NULL, ['City of Example']),
        ('e', NULL, 'u', NULL, NULL, NULL)
      ) t("portolan_registry:id", title, href, doi, publication_dois, producers)""")
    rows = con.execute(sql("mirror-path.md", "portolan_registry:id")).fetchall()
    assert [r[0] for r in rows] == ["a", "b", "c", "d"]


@pytest.fixture
def tracts(con):
    rows = "SELECT i AS geoid, i % 2 AS county_geoid, 250 AS population, 'R' AS land_use FROM range(4) t(i)"
    write(con, "source/tracts.parquet", rows)
    write(con, "tracts.parquet", rows)
    write(con, "counties.parquet", "SELECT i AS geoid FROM range(2) t(i)")
    write(con, "land_use_codes.csv", "SELECT 'C' AS code")
    return con


def test_the_build_check_template_passes_and_reports(tracts):
    tracts.execute(sql("build-checks.md", "CREATE TABLE checks"))
    result = {r["name"]: r for r in json.loads(Path("build-checks.json").read_text())}
    assert len(result) == 5
    assert result["rows with an unknown land-use code"]["found"] == 4
    assert [n for n, r in result.items() if not r["passed"]] == ["rows with an unknown land-use code"]


def test_the_build_check_template_stops_on_a_lost_row(tracts):
    write(tracts, "source/tracts.parquet", "SELECT i AS geoid FROM range(5) t(i)")
    with pytest.raises(duckdb.Error, match="failed: row count equals the source"):
        tracts.execute(sql("build-checks.md", "CREATE TABLE checks"))
    assert Path("build-checks.json").exists()


def test_lost_and_repeated_ids_are_found_across_partitions(con):
    write(con, "source.parquet", "SELECT i AS id FROM range(4) t(i)")
    write(con, "parts/p=0/a.parquet", "SELECT unnest([0, 1]) AS id")
    write(con, "parts/p=1/a.parquet", "SELECT unnest([1, 2]) AS id")
    found = con.execute(sql("build-checks.md", "in_partitions")).fetchall()
    assert found == [(1, 1, 2), (3, 1, 0)]


def test_the_memory_settings_are_accepted(con):
    con.execute(sql("large-builds.md", "memory_limit").replace("/data/duckdb-tmp", "tmp"))
