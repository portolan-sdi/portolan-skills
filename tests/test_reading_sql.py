"""Run the SQL that reading-portolan teaches, as printed, on small files.

Each file has values worked out by hand, or with a library other than DuckDB.
The queries that need DuckDB's spatial extension skip where it cannot be
installed. In CI they fail instead.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import duckdb
import pytest

SKILLS = Path(__file__).resolve().parent.parent / "skills"
READING = SKILLS / "reading-portolan"
FENCE = re.compile(r"^```sql\n(.*?)^```", re.M | re.S)

# Window 5..6 by 52..53. (name, touches the window, WKT)
WINDOW_FEATURES = [
    ("inside", True, "POLYGON((5.2 52.2,5.4 52.2,5.4 52.4,5.2 52.4,5.2 52.2))"),
    ("crosses west edge", True, "POLYGON((4.8 52.4,5.2 52.4,5.2 52.6,4.8 52.6,4.8 52.4))"),
    ("crosses east edge", True, "POLYGON((5.9 52.5,6.3 52.5,6.3 52.7,5.9 52.7,5.9 52.5))"),
    ("covers the window", True, "POLYGON((4 51,7 51,7 54,4 54,4 51))"),
    ("box overlaps, shape does not", False, "POLYGON((4 52.5,4 54,5.5 54,4 52.5))"),
    ("outside", False, "POLYGON((7.1 52.1,7.2 52.1,7.2 52.2,7.1 52.2,7.1 52.1))"),
]


def fences(page: str) -> list[str]:
    return FENCE.findall((READING / page).read_text(encoding="utf-8"))


def query(page: str, marker: str) -> str:
    """Return the one SQL block on a page that holds the marker."""
    found = [block for block in fences(page) if marker in block]
    assert len(found) == 1, f"{page}: {len(found)} blocks hold {marker!r}"
    return found[0]


def local(sql: str, folder: Path) -> str:
    """Point the placeholder URLs at the test files."""
    return re.sub(r"https://\.\.\./([\w-]+\.parquet)", rf"{folder}/\1", sql)


def write(con, folder: Path, name: str, select: str) -> None:
    con.execute(f"COPY ({select}) TO '{folder}/{name}.parquet' (FORMAT parquet)")


def with_bbox(rows: list[tuple[str, str]]) -> str:
    """A SELECT that gives name, geometry, and bbox for (name, WKT) rows."""
    out = []
    for name, wkt in rows:
        numbers = [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", wkt)]
        xs, ys = numbers[::2], numbers[1::2]
        out.append(
            f"SELECT '{name}' AS name, '{name}' AS id, '{wkt}'::GEOMETRY AS geometry, "
            f"{{'xmin': {min(xs)}::DOUBLE, 'ymin': {min(ys)}::DOUBLE, "
            f"'xmax': {max(xs)}::DOUBLE, 'ymax': {max(ys)}::DOUBLE}} AS bbox"
        )
    return " UNION ALL ".join(out)


@pytest.fixture
def con():
    return duckdb.connect()


@pytest.fixture
def spatial(con):
    try:
        con.execute("INSTALL spatial")
        con.execute("LOAD spatial")
    except duckdb.Error as error:
        if os.environ.get("CI"):
            pytest.fail(f"the spatial extension did not install: {error}")
        pytest.skip("the spatial extension is not available here")
    con.execute("SET geometry_always_xy = true")
    return con


# The bbox filter


def containment_filters(sql: str) -> list[str]:
    """Return the filters that keep only features inside a window without a label."""
    return [
        statement.strip()
        for statement in sql.split(";")
        if re.search(r"xmin\s*>=?", statement)
        and re.search(r"xmax\s*<=?", statement)
        and not re.search(r"--.*\binside\b", statement)
    ]


def test_the_check_finds_the_old_filter():
    old = "SELECT * FROM t\nWHERE bbox.xmin > 5.0 AND bbox.xmax < 6.0"
    assert containment_filters(old)
    assert not containment_filters("-- Only features entirely inside the window.\n" + old)


def test_no_skill_drops_features_at_the_edge():
    bad = {
        str(page.relative_to(SKILLS)): found
        for page in sorted(SKILLS.rglob("*.md"))
        for block in FENCE.findall(page.read_text(encoding="utf-8"))
        if (found := containment_filters(block))
    }
    assert bad == {}


def test_bbox_conditions_keep_every_feature_that_touches(con, tmp_path):
    write(con, tmp_path, "data", with_bbox([(n, w) for n, _, w in WINDOW_FEATURES]))
    sql = query("SKILL.md", "Features that touch the window")
    boxes_only = re.sub(r"\n  AND ST_Intersects\(.*", ";", sql)
    names = {r[0] for r in con.execute(local(boxes_only, tmp_path)).fetchall()}
    assert names == {n for n, _, _ in WINDOW_FEATURES} - {"outside"}


def test_window_query_is_exact(spatial, tmp_path):
    write(spatial, tmp_path, "data", with_bbox([(n, w) for n, _, w in WINDOW_FEATURES]))
    sql = query("SKILL.md", "Features that touch the window")
    names = {r[0] for r in spatial.execute(local(sql, tmp_path)).fetchall()}
    assert names == {n for n, touches, _ in WINDOW_FEATURES if touches}


def test_inside_query_drops_the_edges(con, tmp_path):
    write(con, tmp_path, "data", with_bbox([(n, w) for n, _, w in WINDOW_FEATURES]))
    sql = query("SKILL.md", "Only features entirely inside")
    assert [r[0] for r in con.execute(local(sql, tmp_path)).fetchall()] == ["inside"]


# Row grain and joins


def test_row_grain_queries(con, tmp_path):
    write(
        con,
        tmp_path,
        "county-trends",
        "SELECT * FROM (VALUES ('01', '2015-2019', 10), ('01', '2020-2024', 12), "
        "('02', '2015-2019', 5), ('02', '2020-2024', 7)) t(geoid, period, population)",
    )
    counts = query("SKILL.md", "count(DISTINCT geoid)")
    assert con.execute(local(counts, tmp_path)).fetchall() == [(4, 2)]
    totals = query("SKILL.md", "GROUP BY period")
    assert con.execute(local(totals, tmp_path)).fetchall() == [
        ("2015-2019", 15),
        ("2020-2024", 19),
    ]


def test_column_size_query(con, tmp_path):
    write(con, tmp_path, "data", "SELECT range AS id, uuid()::VARCHAR AS big FROM range(5000)")
    sql = query("SKILL.md", "parquet_metadata")
    rows = con.execute(local(sql, tmp_path)).fetchall()
    assert [r[0] for r in rows] == ["big", "id"]
    assert rows[0][1] > rows[1][1]


def test_join_counts(con, tmp_path):
    # A: x twice, y once, one null, one without a partner. B: x three times, y once, z once.
    write(con, tmp_path, "stops", "SELECT unnest(['x', 'x', 'y', 'w', NULL]) AS stop_id")
    write(con, tmp_path, "route-stops", "SELECT unnest(['x', 'x', 'x', 'y', 'z']) AS stop_id")
    cursor = con.execute(local(query("reference/joins.md", "joined_rows"), tmp_path))
    names = [d[0] for d in cursor.description]
    assert dict(zip(names, cursor.fetchone())) == {
        "a_rows": 5,
        "a_null_keys": 1,
        "a_matched": 3,
        "a_rows_per_key": 2,
        "b_rows": 5,
        "b_null_keys": 0,
        "b_matched": 4,
        "b_rows_per_key": 3,
        "joined_rows": 7,  # x: 2 * 3, y: 1 * 1
    }


# Statistics


def test_threshold_uses_the_low_end(con, tmp_path):
    write(
        con,
        tmp_path,
        "county-connectivity",
        "SELECT * FROM (VALUES (12.4, 0.6), (5.3, 1.1), (4.9, 0.1), (0.0, NULL)) "
        "t(pct_commute_transit, pct_commute_transit_moe)",
    )
    sql = query("reference/statistics.md", "clearly_above")
    assert con.execute(local(sql, tmp_path)).fetchall() == [(2, 1)]


def test_difference_example(con):
    # The difference is 3 and the combined margin is sqrt(8) = 2.83.
    assert con.execute(query("reference/statistics.md", "AS different")).fetchall() == [(True,)]


def test_missing_margins_are_counted(con, tmp_path):
    write(
        con,
        tmp_path,
        "counties",
        "SELECT * FROM (VALUES ('CO', 100, 3), ('CO', 200, 4), ('CO', 300, NULL), "
        "('UT', 900, 9)) t(state, population, population_moe)",
    )
    sql = query("reference/statistics.md", "with_margin")
    assert con.execute(local(sql, tmp_path)).fetchall() == [(3, 2, 600, 5.0)]


def test_reliability_filter_loses_zeros(con, tmp_path):
    write(
        con,
        tmp_path,
        "zcta-connectivity",
        "SELECT * FROM (VALUES (0.0, NULL), (0.0, NULL), (8.0, 0.1), (2.0, 0.6), (NULL, NULL)) "
        "t(pct_commute_transit, pct_commute_transit_cv)",
    )
    sql = query("reference/statistics.md", "zeros_without_cv")
    assert con.execute(local(sql, tmp_path)).fetchall() == [(4, 2, 2, 1)]


def test_boundary_change_query(con, tmp_path):
    write(
        con,
        tmp_path,
        "county-trends",
        "SELECT * FROM (VALUES ('identical', 1.0), ('identical', NULL), ('mixed', NULL)) "
        "t(geo_change, chg_pct_below_poverty)",
    )
    sql = query("reference/statistics.md", "GROUP BY geo_change")
    assert con.execute(local(sql, tmp_path)).fetchall() == [("identical", 2, 1), ("mixed", 1, 0)]


# Spatial recipes

PAGE = "reference/spatial-queries.md"


def test_axis_order_example(spatial):
    sql = query(PAGE, "ST_Point(4.9, 52.37), 'EPSG:4326', 'EPSG:3857'")

    def xy():
        return [round(float(n)) for n in re.findall(r"-?[\d.]+", spatial.execute(sql).fetchone()[0])]

    # Web Mercator x is the radius times the longitude in radians:
    # 6378137 * radians(4.9) = 545465.505. y and the swapped pair are from pyproj.
    assert xy() == [545466, 6867305]
    spatial.execute("SET geometry_always_xy = false")
    assert xy() == [5829802, 546132]


def test_projected_window(spatial, tmp_path):
    # EPSG:28992. Dam square in Amsterdam is at about (121370, 487330), Utrecht at (136600, 456000).
    write(
        spatial,
        tmp_path,
        "data",
        with_bbox([("amsterdam", "POINT(121370 487330)"), ("utrecht", "POINT(136600 456000)")]),
    )
    sql = query(PAGE, "The file is in EPSG:28992")
    assert [r[0] for r in spatial.execute(local(sql, tmp_path)).fetchall()] == ["amsterdam"]


def test_area_in_square_kilometres(spatial, tmp_path):
    # A 1 degree box at the equator is 12,308.8 km2 on WGS84 (pyproj.Geod).
    box = "POLYGON((0 0,1 0,1 1,0 1,0 0))"
    north = "POLYGON((0 60,1 60,1 61,0 61,0 60))"
    write(spatial, tmp_path, "states", with_bbox([("equator", box), ("north", north)]))
    rows = spatial.execute(local(query(PAGE, "AS km2"), tmp_path)).fetchall()
    assert [r[0] for r in rows] == ["equator", "north"]
    assert rows[0][1] == pytest.approx(12308.8, rel=1e-4)
    assert rows[1][1] == pytest.approx(6122.9, rel=1e-4)


def test_points_within_a_radius(spatial, tmp_path):
    # 0.01 degrees north is 1,112 m. 0.014 degrees east at 52.37 N is 950 m.
    points = [("here", "POINT(4.9 52.37)"), ("east", "POINT(4.914 52.37)"), ("north", "POINT(4.9 52.38)")]
    write(spatial, tmp_path, "points", with_bbox(points))
    rows = spatial.execute(local(query(PAGE, "Points within 1,000 m"), tmp_path)).fetchall()
    assert [r[0] for r in rows] == ["here", "east"]
    assert rows[1][1] == pytest.approx(950, abs=3)


@pytest.fixture
def zones(spatial, tmp_path):
    # Zone W is x 0..10, zone E is x 10..20. The long feature has 70 percent in E.
    left, right = "POLYGON((0 0,10 0,10 10,0 10,0 0))", "POLYGON((10 0,20 0,20 10,10 10,10 0))"
    write(spatial, tmp_path, "zones", with_bbox([("W", left), ("E", right)]))
    features = [
        ("long", "POLYGON((7 1,17 1,17 2,7 2,7 1))"),
        ("west", "POLYGON((1 1,2 1,2 2,1 2,1 1))"),
        ("nowhere", "POLYGON((50 50,51 50,51 51,50 51,50 50))"),
    ]
    write(spatial, tmp_path, "features", with_bbox(features))
    return spatial


def test_assign_by_point(zones, tmp_path):
    rows = zones.execute(local(query(PAGE, "ST_PointOnSurface"), tmp_path)).fetchall()
    assert sorted(rows, key=str) == [("long", "E"), ("nowhere", None), ("west", "W")]


def test_assign_by_majority(zones, tmp_path):
    rows = zones.execute(local(query(PAGE, "AS share"), tmp_path)).fetchall()
    assert sorted(rows) == [("long", "E", pytest.approx(0.7)), ("west", "W", pytest.approx(1.0))]


def test_touching_gives_more_matches_than_majority(zones, tmp_path):
    touching = zones.execute(
        f"SELECT count(*) FROM '{tmp_path}/features.parquet' f "
        f"JOIN '{tmp_path}/zones.parquet' z ON ST_Intersects(f.geometry, z.geometry)"
    ).fetchone()
    assert touching == (3,)


def test_nearest_keeps_ties_and_the_limit(spatial, tmp_path):
    # b1 and b2 are equally far from a1. a2 has nothing within 500 m.
    write(spatial, tmp_path, "a", with_bbox([("a1", "POINT(0 0)"), ("a2", "POINT(1 1)")]))
    near = [("b1", "POINT(0.001 0)"), ("b2", "POINT(-0.001 0)"), ("b3", "POINT(0.002 0)")]
    write(spatial, tmp_path, "b", with_bbox(near))
    rows = spatial.execute(local(query(PAGE, "QUALIFY rank()"), tmp_path)).fetchall()
    assert sorted(rows) == [("a1", "b1", 111.0), ("a1", "b2", 111.0)]


def test_overlap_is_counted_once(spatial, tmp_path):
    # Two 1 degree boxes at the equator that share half their area.
    first = "POLYGON((0 0,1 0,1 1,0 1,0 0))"
    second = "POLYGON((0.5 0,1.5 0,1.5 1,0.5 1,0.5 0))"
    rows = with_bbox([("1", first), ("2", second)])
    write(spatial, tmp_path, "zones", f"SELECT *, 'north' AS region FROM ({rows})")
    total, covered = spatial.execute(local(query(PAGE, "covered_km2"), tmp_path)).fetchone()
    assert covered / total == pytest.approx(0.75, rel=1e-3)


def test_repair_keeps_polygons(spatial, tmp_path):
    bow_tie = "POLYGON((0 0,2 2,2 0,0 2,0 0))"
    rows = with_bbox([("bad", bow_tie), ("good", "POLYGON((0 0,1 0,1 1,0 1,0 0))")])
    write(spatial, tmp_path, "zones", f"SELECT *, 'north' AS region FROM ({rows})")
    sql = local(query(PAGE, "ST_MakeValid"), tmp_path).strip().rstrip(";")
    # The bow tie is two triangles with an area of 1 each.
    result = spatial.execute(f"SELECT id, ST_IsValid(geometry), ST_Area(geometry) FROM ({sql})")
    assert result.fetchall() == [("bad", True, pytest.approx(2.0))]
