"""skills/portolan-thumbnails/scripts. No server and no network."""

from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import subprocess
import sys
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
rasterio = pytest.importorskip("rasterio")
gpd = pytest.importorskip("geopandas")
pytest.importorskip("pyarrow")
from PIL import Image  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "skills" / "portolan-thumbnails" / "scripts"))

import buildstyle  # noqa: E402
import contact_sheet  # noqa: E402
import frame  # noqa: E402
import read_collection  # noqa: E402
import render  # noqa: E402
import render_local  # noqa: E402

SERVICE_GLYPHS = "https://tiles.portolan-sdi.org/basemaps/fonts/{fontstack}/{range}.pbf"


def pmtiles(path: Path, lo=0, hi=9) -> Path:
    head = bytearray(127)
    head[:7], head[100], head[101] = b"PMTiles", lo, hi
    path.write_bytes(bytes(head))
    return path


def collection(d: Path, assets: dict, links=(), bbox=(0, 0, 3, 2), **extra) -> Path:
    d.mkdir(parents=True, exist_ok=True)
    assets = {"thumbnail": {"href": "./t.png", "type": "image/png", "roles": ["thumbnail"]}, **assets}
    (d / "collection.json").write_text(json.dumps({
        "id": d.name, "title": d.name, "assets": assets, "links": list(links),
        "extent": {"spatial": {"bbox": [list(bbox)]}}, **extra}))
    return d


COG = "image/tiff; application=geotiff; profile=cloud-optimized"
PARQUET = "application/vnd.apache.parquet"


# --- reading a collection ---------------------------------------------------

def test_reads_a_cog_collection_with_no_style(tmp_path):
    c = collection(tmp_path / "c", {"data": {"href": "./a.tif", "type": COG, "roles": ["data"]}})
    info = read_collection.read(c)
    assert (info["source"], info["asset"], info["style"]) == ("cog", "data", None)


def test_an_overview_cog_wins_over_the_data(tmp_path):
    c = collection(tmp_path / "c", {
        "data": {"href": "./a.tif", "type": COG, "roles": ["data"]},
        "overview": {"href": "./o.tif", "type": COG, "roles": ["visual", "overview"]}})
    assert read_collection.read(c)["asset"] == "overview"


def test_pmtiles_link_wins_and_the_parquet_is_kept_for_the_search(tmp_path):
    c = collection(tmp_path / "c", {"data": {"href": "./a.parquet", "type": PARQUET, "roles": ["data"]}},
                   [{"rel": "pmtiles", "href": "https://example.com/a.pmtiles"}])
    info = read_collection.read(c)
    assert info["source"] == "pmtiles"
    assert info["data"] == "https://example.com/a.pmtiles"
    assert info["parquet"] == str(c / "a.parquet")


def test_data_option_replaces_the_source(tmp_path):
    c = collection(tmp_path / "c", {})
    with pytest.raises(SystemExit, match="Pass --data"):
        read_collection.read(c)
    assert read_collection.read(c, data=str(tmp_path / "x.pmtiles"))["source"] == "pmtiles"


def test_two_styles_need_one_default(tmp_path):
    style = {"href": "./s.json", "roles": ["style"]}
    c = collection(tmp_path / "c", {"data": {"href": "./a.tif", "type": COG, "roles": ["data"]},
                                    "one": style, "two": style})
    with pytest.raises(SystemExit, match="PORTO-CORE-070"):
        read_collection.read(c)
    assert read_collection.read(c, style="two")["style_key"] == "two"


# --- frames -----------------------------------------------------------------

def mercator_aspect(f):
    return float((frame.mx(f[2]) - frame.mx(f[0])) / (frame.my(f[3]) - frame.my(f[1])))


@pytest.mark.parametrize("bbox", [
    (0, 0, 10, 1), (0, 0, 1, 10), (5, 5, 5, 5), (-180, -90, 180, 90), (177, -19, -178, -16), (10, 60, 30, 85)])
def test_every_frame_is_3_to_2(bbox):
    assert mercator_aspect(frame.full(bbox)) == pytest.approx(1.5, abs=1e-6)


def test_a_bbox_over_the_antimeridian_stays_small():
    w, _, e, _ = frame.full((177, -19, -178, -16))
    assert w < 177 and 182 < e < 190


def points(lon, lat=None):
    lat = np.zeros(len(lon)) if lat is None else lat
    return np.stack([lon, lat, lon, lat])


def boxes(*rows):
    return np.array(rows, float).T


def holds(outer, inner):
    return outer[0] <= inner[0] and outer[1] <= inner[1] and outer[2] >= inner[2] and outer[3] >= inner[3]


def test_a_few_large_features_stay_whole():
    """The middles of 12 provinces lie far inside their outlines."""
    rows = [(x, y, x + 1.2, y + 1.2) for x in range(4) for y in range(3)] + [(3.4, -0.8, 3.8, 0.1)]
    assert holds(frame.trimmed(boxes(*rows)), (0, -0.8, 4.2, 3.2))


def test_one_far_feature_of_many_does_not_decide_the_frame():
    rng = np.random.default_rng(1)
    b = points(np.append(rng.uniform(0, 1, 500), 90.0), np.append(rng.uniform(0, 1, 500), 40.0))
    assert frame.trimmed(b)[2] < 2


def test_a_window_is_not_smaller_than_its_features():
    b = boxes((0, 0, 1, 1), (1, 0, 2, 1))
    zoom = frame.zoom_of(frame.full((0, 0, 1, 1), 0), 1024)
    assert frame.dense_windows(b, zoom + 1, 1024, 1) == []
    assert len(frame.dense_windows(b, zoom - 0.1, 1024, 1)) == 1


def test_unwrap_moves_the_smaller_side():
    lon = np.array([177.0, 178.0, 179.0, -179.0])
    assert frame.unwrap(points(lon))[0].tolist() == [177, 178, 179, 181]
    # Most of the United States is west of Greenwich. The Aleutians cross 180.
    assert frame.unwrap(points(np.array([-120.0, -90.0, -179.0, 179.0])))[2].tolist() == [-120, -90, -179, -181]
    world = points(np.array([-170.0, -100.0, 0.0, 100.0, 170.0]))
    assert frame.unwrap(world) is world


def test_ranked_windows_show_different_places():
    rng = np.random.default_rng(1)
    lon = np.concatenate([rng.normal(10, 0.002, 500), rng.normal(20, 0.002, 200), rng.normal(30, 0.002, 50)])
    lat = np.zeros(len(lon))
    got = frame.dense_windows(points(lon, lat), 12, 1024, 3)
    assert [round((f[0] + f[2]) / 2) for f, _ in got] == [10, 20, 30]
    assert [n for _, n in got] == [500, 200, 50]


def test_exclude_box():
    left = frame.outside(points(np.array([1.0, 29.8]), np.array([1.0, 9.3])), [(29.6, 9.0, 30.4, 9.5)])
    assert left[0].tolist() == [1.0]


def test_window_zoom_round_trip():
    assert frame.zoom_of(frame.window(-60.5, -33.9, 15, 1024), 1024) == pytest.approx(15)


@pytest.mark.parametrize("bbox", [(4.7, 52.3, 5.1, 52.45), (177, -19, 184, -15), (-60.501, -33.9, -60.5, -33.8999)])
def test_a_recorded_frame_repeats(bbox):
    """--bbox adds no margin, so the bbox of framing.tsv gives the same frame."""
    first = frame.full(bbox, margin=0)
    again = first
    for _ in range(5):
        again = frame.full(tuple(round(v, 6) for v in again), margin=0)
    assert again == pytest.approx(first, abs=3e-6)
    assert first[0] == pytest.approx(bbox[0]) or first[1] == pytest.approx(bbox[1])


# --- styles for chiitiler ---------------------------------------------------

BASE = {"name": "b", "credit": "c", "sources": {"p": {"type": "vector", "tiles": ["https://x/{z}/{x}/{y}"]}},
        "layers": [{"id": "earth", "type": "fill", "source": "p"},
                   {"id": "dash", "type": "line", "source": "p", "paint": {"line-width": 1, "line-dasharray": [3, 2]}},
                   {"id": "places", "type": "symbol", "source": "p"}],
        "glyphs": SERVICE_GLYPHS}


def styled(tmp_path, **extra):
    a = pmtiles(tmp_path / "a.pmtiles", 2, 9)
    style = {"version": 8, "sources": {"data": {"type": "vector", "url": "pmtiles://../a.pmtiles"}},
             "layers": [{"id": "f", "type": "fill", "source": "data", "source-layer": "a"},
                        {"id": "n", "type": "symbol", "source": "data", "source-layer": "a"}], **extra}
    return style, str(tmp_path / "styles" / "s.json"), str(a)


def test_labels_are_above_the_data(tmp_path):
    out, background = buildstyle.build(*styled(tmp_path, glyphs="https://own/{fontstack}/{range}.pbf"), BASE)
    assert [l["id"] for l in out["layers"]] == ["background", "basemap:earth", "basemap:dash", "f", "basemap:places", "n"]
    assert out["glyphs"] == SERVICE_GLYPHS
    assert [l["id"] for l in background["layers"]] == ["background", "basemap:earth", "basemap:dash", "basemap:places"]


def test_collection_labels_need_a_glyphs_url(tmp_path):
    out, _ = buildstyle.build(*styled(tmp_path), None)
    assert [l["id"] for l in out["layers"]] == ["background", "f"]


def test_the_background_of_a_collection_style_is_left_out(tmp_path):
    """Two layers with one id make chiitiler refuse the style. An opaque one hides the basemap."""
    style, path, main = styled(tmp_path)
    for name in ("background", "paper"):
        style["layers"].insert(0, {"id": name, "type": "background", "paint": {"background-color": "#ff0000"}})
    out, background = buildstyle.build(style, path, main, BASE)
    assert [l["id"] for l in out["layers"] if l["type"] == "background"] == ["background"]
    assert out["layers"][0] == buildstyle.WHITE == background["layers"][0]


def test_a_photo_under_the_data_is_not_data(tmp_path):
    style, path, main = styled(tmp_path)
    style["sources"]["photo"] = {"type": "raster", "tiles": ["https://x/{z}/{x}/{y}.png"]}
    style["layers"].insert(0, {"id": "p", "type": "raster", "source": "photo"})
    out, background = buildstyle.build(style, path, main, None)
    assert [l["id"] for l in out["layers"]] == ["background", "p", "f"]
    assert [l["id"] for l in background["layers"]] == ["background", "p"] and "photo" in background["sources"]


def test_no_null_sprite_or_glyphs(tmp_path):
    for base in (None, {**BASE, "glyphs": None}, BASE):
        for labels in (True, False):
            for doc in buildstyle.build(*styled(tmp_path), base, labels):
                assert None not in doc.values()
                if not labels:
                    assert "glyphs" not in doc and "symbol" not in [l["type"] for l in doc["layers"]]


def test_each_source_keeps_its_own_archive_and_zooms(tmp_path):
    style, path, main = styled(tmp_path)
    pmtiles(tmp_path / "ports.pmtiles", 0, 4)
    style["sources"]["ports"] = {"type": "vector", "url": "pmtiles://../ports.pmtiles"}
    style["sources"]["photo"] = {"type": "raster", "tiles": ["https://x/{z}/{x}/{y}.png"], "maxzoom": 7}
    src = buildstyle.build(style, path, main, None)[0]["sources"]
    assert (src["data"]["minzoom"], src["data"]["maxzoom"]) == (2, 9)
    assert src["ports"]["tiles"][0].endswith("/ports.pmtiles/{z}/{x}/{y}")
    assert src["ports"]["maxzoom"] == 4
    assert src["photo"] == {"type": "raster", "tiles": ["https://x/{z}/{x}/{y}.png"], "maxzoom": 7}


def test_dashes_leave_the_basemap_only():
    _, under, _ = buildstyle.basemap_parts(BASE)
    assert under[1]["paint"] == {"line-width": 1}
    assert BASE["layers"][1]["paint"]["line-dasharray"] == [3, 2]


def test_a_placeholder_basemap_is_refused(monkeypatch):
    monkeypatch.setattr(buildstyle, "fetch", lambda url, headers=None: b"API KEY REQUIRED")
    with pytest.raises(buildstyle.BasemapError, match="placeholder"):
        buildstyle.load_basemap("https://t/{z}/{x}/{y}.png")


def test_gray_canvas_stops_at_zoom_15(monkeypatch):
    monkeypatch.setattr(buildstyle, "fetch", lambda url, headers=None: url.encode())
    esri = "https://services.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Base/MapServer/tile/{z}/{y}/{x}"
    assert buildstyle.load_basemap(esri)["sources"]["raster"]["maxzoom"] == 15
    assert buildstyle.load_basemap(esri, 13)["sources"]["raster"]["maxzoom"] == 13


# --- the local renderer -----------------------------------------------------

def tif(path, data, palette=None, nodata=None):
    count, h, w = data.shape
    with rasterio.open(path, "w", driver="GTiff", width=w, height=h, count=count, dtype=data.dtype,
                       crs="EPSG:4326", transform=rasterio.transform.from_bounds(0, 0, 3, 2, w, h),
                       nodata=nodata) as d:
        d.write(data)
        if palette:
            d.write_colormap(1, palette)
    return path


def halves(left, right):
    a = np.full((1, 40, 60), left, "uint8")
    a[0, :, 30:] = right
    return a


def pixel(image, lon, lat, f):
    x = float((frame.mx(lon) - frame.mx(f[0])) / (frame.mx(f[2]) - frame.mx(f[0]))) * image.width
    y = float((frame.my(f[3]) - frame.my(lat)) / (frame.my(f[3]) - frame.my(f[1]))) * image.height
    return image.getpixel((int(x), int(y)))


F = frame.full((0, 0, 3, 2))


def cog(tmp_path, data, asset=None, palette=None, nodata=None, **coll):
    p = tif(tmp_path / "a.tif", data, palette, nodata)
    info = {"source": "cog", "data": str(p), "asset": "data", "style": None}
    return render_local.draw(info, {"assets": {"data": asset or {}}, **coll}, F, 300)


def test_a_paletted_raster_uses_its_palette(tmp_path):
    im = cog(tmp_path, halves(1, 2), palette={1: (255, 0, 0, 255), 2: (0, 0, 255, 255)})
    assert pixel(im, 0.5, 1, F) == (255, 0, 0, 255)
    assert pixel(im, 2.5, 1, F) == (0, 0, 255, 255)
    # Class codes are not mixed, so there is no third colour.
    assert {c for _, c in im.getcolors() if c[3]} == {(255, 0, 0, 255), (0, 0, 255, 255)}


def test_raster_opens_an_overview_that_matches_the_frame(tmp_path, monkeypatch):
    p = tif(tmp_path / "a.tif", halves(1, 2), palette={1: (255, 0, 0, 255), 2: (0, 0, 255, 255)})
    with rasterio.open(p, "r+") as ds:
        ds.build_overviews([2, 4], rasterio.enums.Resampling.nearest)
    original_open = rasterio.open
    levels = []

    def record_open(*args, **kwargs):
        levels.append(kwargs.get("overview_level"))
        return original_open(*args, **kwargs)

    monkeypatch.setattr(rasterio, "open", record_open)
    im = render_local.raster(str(p), {"assets": {"data": {}}}, "data", F, 20, 13)
    assert levels == [None, 1]
    assert pixel(im, 0.5, 1, F) == (255, 0, 0, 255)
    assert pixel(im, 2.5, 1, F) == (0, 0, 255, 255)
    levels.clear()
    zoomed = (0.25, 0.25, 0.75, 0.75)
    im = render_local.raster(str(p), {"assets": {"data": {}}}, "data", zoomed, 60, 60)
    assert levels == [None]
    assert pixel(im, 0.5, 0.5, zoomed) == (255, 0, 0, 255)


@pytest.mark.parametrize("crs,bounds,shape,viewport,size,expected", [
    # The transformed envelope wraps at 180°, while these source pixels are 170° to 190°.
    ("EPSG:4326", (170, -10, 190, 10), (80, 80), (170, -10, 190, 10), (20, 20), 2),
    # The polar projection's envelope suggests factor 4, but local scale requires full resolution.
    ("EPSG:3413", (-2000000, -2000000, 2000000, 2000000), (400, 400), (-180, 70, 180, 85), (100, 100), None),
    # The frame covers the world's width but Web Mercator cannot represent the poles.
    ("EPSG:4326", (-180, -90, 180, 90), (400, 200), (-180, -85, 180, 85), (100, 80), 1),
    # A zoomed detail with ratio between 1 and 2 cannot use the whole-image upsampling tolerance.
    ("EPSG:4326", (0, 0, 3, 2), (60, 40), (0.25, 0.25, 0.75, 0.75), (6, 6), None),
])
def test_overview_selection_with_transformed_bounds(crs, bounds, shape, viewport, size, expected):
    box = [float(v) for v in (frame.mx(viewport[0]), frame.my(viewport[1]), frame.mx(viewport[2]), frame.my(viewport[3]))]
    with rasterio.io.MemoryFile() as mem:
        with mem.open(driver="GTiff", width=shape[0], height=shape[1], count=1, dtype="uint8", crs=crs,
                      transform=rasterio.transform.from_bounds(*bounds, *shape)) as src:
            src.build_overviews([2, 4, 8], rasterio.enums.Resampling.nearest)
            assert render_local.overview_index(src, box, *size) == expected


def test_class_colours_win_and_a_nodata_class_is_clear(tmp_path):
    asset = {"bands": [{"classification:classes": [
        {"value": 1, "name": "forest", "color_hint": "00ff00"},
        {"value": 2, "name": "none", "nodata": True}]}]}
    im = cog(tmp_path, halves(1, 2), asset, palette={1: (255, 0, 0, 255), 2: (0, 0, 255, 255)})
    assert pixel(im, 0.5, 1, F) == (0, 255, 0, 255)
    assert pixel(im, 2.5, 1, F)[3] == 0


def test_a_class_without_a_colour_falls_back_as_the_browser_does(tmp_path):
    asset = {"classification:classes": [{"value": 1, "color_hint": "00ff00"}, {"value": 2}]}
    renders = {"r": {"assets": ["data"], "colormap": {"1": [9, 9, 9, 255], "2": [8, 8, 8]}}}
    im = cog(tmp_path, halves(1, 2), asset, renders=renders)
    assert pixel(im, 0.5, 1, F) == (9, 9, 9, 255)
    assert pixel(im, 2.5, 1, F) == (8, 8, 8, 255)


def test_a_ramp_uses_rescale_and_nodata(tmp_path):
    renders = {"r": {"assets": ["data"], "colormap_name": "ylgn", "rescale": [[0, 100]], "nodata": 0}}
    im = cog(tmp_path, halves(0, 100), renders=renders)
    assert pixel(im, 0.5, 1, F)[3] == 0
    assert pixel(im, 2.5, 1, F) == (0, 104, 55, 255)  # the end of the ramp in the browser's source


def test_intervals(tmp_path):
    renders = {"r": {"assets": ["data"], "colormap": [[[0, 5], [1, 2, 3]], [[5, 10], [4, 5, 6]]]}}
    im = cog(tmp_path, halves(4, 5), renders=renders)
    assert (pixel(im, 0.5, 1, F)[:3], pixel(im, 2.5, 1, F)[:3]) == ((1, 2, 3), (4, 5, 6))


@pytest.mark.parametrize("expr,row,want", [
    (["match", ["get", "k"], "a", "red", ["b", "c"], "blue", "gray"], {"k": "c"}, "blue"),
    (["match", ["to-string", ["get", "k"]], "1", "red", "gray"], {"k": 1.0}, "red"),
    (["step", ["get", "v"], "a", 10, "b", 20, "c"], {"v": 10}, "b"),
    (["step", ["get", "v"], "a", 10, "b"], {}, None),
    (["interpolate", ["linear"], ["get", "v"], 0, "#000000", 10, "#ffffff"], {"v": 5}, "#808080"),
    (["interpolate", ["linear"], ["zoom"], 5, 1, 15, 3], {}, 2.0),
    (["case", ["has", "v"], "x", "y"], {}, "y"),
    (["==", "k", "a"], {"k": "a"}, True),
    (["in", "k", "a", "b"], {"k": "b"}, True),
    (["match", ["geometry-type"], ["Point", "MultiPoint"], True, False], {"$geometry": "MultiPoint"}, True),
])
def test_expressions(expr, row, want):
    assert render_local.evaluate(expr, row) == want


def test_an_unknown_expression_stops():
    with pytest.raises(SystemExit, match="does not support"):
        render_local.evaluate(["feature-state", "x"], {})


def parquet(path, geoms, crs="EPSG:4326", **cols):
    gpd.GeoDataFrame(cols, geometry=geoms, crs=crs).to_parquet(path, write_covering_bbox=True)
    return path


def vector_info(path, style=None):
    return {"source": "geoparquet", "data": str(path), "asset": None, "style": style, "parquet": str(path)}


def test_a_projected_parquet_lands_in_the_right_place(tmp_path):
    from shapely.geometry import box
    g = gpd.GeoSeries([box(0, 0, 1, 1), box(2, 0, 3, 1)], crs="EPSG:4326").to_crs(3857)
    p = parquet(tmp_path / "a.parquet", list(g), crs="EPSG:3857", k=["a", None])
    s = tmp_path / "s.json"
    s.write_text(json.dumps({"layers": [{"type": "fill", "paint": {
        "fill-color": ["match", ["get", "k"], "a", "#ff0000", "#00ff00"]}}]}))
    im = render_local.draw(vector_info(p, str(s)), {}, F, 300)
    assert pixel(im, 0.5, 0.5, F) == (255, 0, 0, 255)
    assert pixel(im, 2.5, 0.5, F) == (0, 255, 0, 255)
    assert pixel(im, 1.5, 0.5, F)[3] == 0
    w, south, e, n = frame.parquet_boxes(str(p))
    assert (w.tolist(), e.tolist()) == (pytest.approx([0, 2]), pytest.approx([1, 3]))
    assert (south.tolist(), n.tolist()) == (pytest.approx([0, 0], abs=1e-9), pytest.approx([1, 1]))


def test_a_frame_over_the_antimeridian_shows_both_sides(tmp_path):
    from shapely.geometry import box
    p = parquet(tmp_path / "a.parquet", [box(177, -2, 178, 2), box(-178, -2, -177, 2)])
    f = frame.trimmed(frame.unwrap(frame.parquet_boxes(str(p))))
    im = render_local.draw(vector_info(p), {}, f, 300)
    assert pixel(im, 177.5, 0, f)[3] > 0 and pixel(im, 182.5, 0, f)[3] > 0
    assert pixel(im, 180, 0, f)[3] == 0


def test_holes_stay_empty(tmp_path):
    from shapely.geometry import Polygon
    p = parquet(tmp_path / "a.parquet", [Polygon([(0, 0), (3, 0), (3, 2), (0, 2)], [[(1, 0.5), (2, 0.5), (2, 1.5), (1, 1.5)]])])
    im = render_local.draw(vector_info(p), {}, F, 300)
    assert pixel(im, 1.5, 1, F)[3] == 0 and pixel(im, 0.5, 1, F)[3] > 0


def test_footprints_in_a_file_with_nested_columns(tmp_path):
    """items.parquet holds lists and structs, which render.py once stopped at."""
    from shapely.geometry import box
    p = tmp_path / "items.parquet"
    gpd.GeoDataFrame({"links": [[{"rel": "self"}, {"rel": "root"}]], "assets": [{"data": {"href": "a.tif"}}]},
                     geometry=[box(0, 0, 3, 2)], crs="OGC:CRS84").to_parquet(p)
    assert pixel(render_local.draw(vector_info(p), {}, F, 300), 1, 1, F)[3] > 0


def test_class_codes_are_not_mixed(tmp_path):
    """A class table in STAC only: a mean of the codes 1 and 9 would be the class 5."""
    a = np.ones((1, 41, 61), "uint8")
    a[0, :, ::2] = 9
    colours = {1: "ff0000", 5: "00ff00", 9: "0000ff"}
    asset = {"classification:classes": [{"value": v, "color_hint": c} for v, c in colours.items()]}
    im = cog(tmp_path, a, asset)
    assert {c for _, c in im.getcolors() if c[3]} == {(255, 0, 0, 255), (0, 0, 255, 255)}
    im = cog(tmp_path, a, renders={"r": {"assets": ["data"], "colormap": [[[0, 4], [1, 1, 1]], [[4, 6], [2, 2, 2]], [[6, 10], [3, 3, 3]]]}})
    assert {c for _, c in im.getcolors() if c[3]} == {(1, 1, 1, 255), (3, 3, 3, 255)}


# --- the gate and the record -------------------------------------------------

def gray(n=0):
    a = np.full((100, 100, 3), 200, "uint8")
    a.reshape(-1, 3)[:n] = (10, 10, 10)
    return Image.fromarray(a)


def test_the_gate_counts_changed_pixels():
    share = render.changed_share(gray(150), gray())
    assert share == pytest.approx(0.015)
    assert [render.verdict(s) for s in (0, share, 0.02)] == ["FAIL", "SPARSE", "PASS"]


def raster_collection(tmp_path):
    (tmp_path / ".portolan").mkdir()
    c = collection(tmp_path / "topic" / "c", {"data": {"href": "./a.tif", "type": COG, "roles": ["data"]}})
    tif(c / "a.tif", halves(10, 200))
    return c


def test_a_run_writes_the_thumbnail_and_one_record_row(tmp_path, capsys):
    c = raster_collection(tmp_path)
    for _ in range(2):
        assert render.main([str(c), "--basemap", "none", "--size", "300"]) == 0
    out = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert out["gate"] == "PASS" and Image.open(c / "t.png").width == 300
    head, row = (tmp_path / ".portolan" / "framing.tsv").read_text().splitlines()
    assert head.split("\t")[0] == "collection"
    got = dict(zip(head.split("\t"), row.split("\t")))
    assert [float(v) for v in got["center"].split(",")] == pytest.approx([1.5, 1], abs=0.01) and got["rank"] == ""
    assert row.split("\t")[0] == "topic/c" and row.split("\t")[-1] == "pending"


def test_an_empty_frame_keeps_the_old_thumbnail(tmp_path, capsys):
    c = raster_collection(tmp_path)
    (c / "t.png").write_bytes(b"old")
    assert render.main([str(c), "--basemap", "none", "--bbox", "-50,10,-49,11"]) == 1
    assert (c / "t.png").read_bytes() == b"old"
    assert json.loads(capsys.readouterr().out)["gate"] == "FAIL"
    assert not (tmp_path / ".portolan" / "framing.tsv").exists()


def test_labels_and_then_the_basemap_are_dropped_when_a_host_is_down(tmp_path, monkeypatch):
    style, path, archive = styled(tmp_path, glyphs="https://own/{fontstack}/{range}.pbf")
    Path(path).parent.mkdir()
    Path(path).write_text(json.dumps(style))
    info = {"source": "pmtiles", "style": path, "data": archive}

    def server(broken):
        def draw(doc, f, size, scale=1):
            if broken(doc):
                raise render.RenderError("HTTP 500")
            return gray()
        return draw

    job = render.Job(info, {}, BASE)
    monkeypatch.setattr(render, "chiitiler", server(lambda d: "glyphs" in d))
    job.draw(F, 100)
    assert (job.base, job.labels) == (BASE, False) and "without labels" in job.note

    job = render.Job(info, {}, BASE)
    monkeypatch.setattr(render, "chiitiler", server(lambda d: "basemap:p" in d["sources"]))
    job.draw(F, 100)
    assert (job.base, job.labels) == (None, True) and "on white" in job.note


class Scores:
    """A job whose frames have the shares of data in `shares`, by frame name."""
    def __init__(self, shares):
        self.shares, self.info, self.tried = shares, {"bbox": (0, 0, 1, 1), "source": "geoparquet"}, []

    def score(self, f):
        self.tried.append(f)
        return self.shares[len(self.tried) - 1]


@pytest.mark.parametrize("shares,want", [
    ([0.049, 0.05, 0.9], "b"),        # the first with 5% ends the search
    ([0.01, 0.03, 0.02], "b"),        # no frame has 5%, so the best one
    ([0.01, 0.99, 0.04], "c"),        # a frame that is almost all data shows no shape
    ([0.99, 1.0, 0.98], "c"),         # nothing else is left
])
def test_the_search_stops_at_the_first_good_frame(monkeypatch, shares, want):
    monkeypatch.setattr(render, "candidates", lambda *a: [(n, (0, 0, 1, 1)) for n in "abc"])
    job = Scores(shares)
    assert render.search(job, None, 1024, "search", 0)[0] == want
    assert len(job.tried) == (2 if shares[1] == 0.05 else 3)


@pytest.mark.parametrize("features,want", [(9, "a"), (2, "c")])
def test_a_full_window_needs_several_features(monkeypatch, features, want):
    monkeypatch.setattr(render, "candidates", lambda *a: [(n, (0, 0, 1, 1)) for n in "abc"])
    pos = boxes(*[(0.1 * i, 0, 0.1 * i + 0.1, 1) for i in range(features)])
    assert render.search(Scores([1.0, 0.99, 0.5]), pos, 1024, "window", 0)[0] == want


def test_the_search_does_not_zoom_into_one_feature(tmp_path, capsys):
    """Thin outlines cover little of any frame, until the frame is inside the line."""
    from shapely.geometry import box
    (tmp_path / ".portolan").mkdir()
    c = collection(tmp_path / "c", {"data": {"href": "./a.parquet", "type": PARQUET, "roles": ["data"]}}, bbox=(0, 0, 60, 40))
    parquet(c / "a.parquet", [box(10, 10, 11, 12), box(40, 20, 41, 21)])
    for args in ([], ["--window"]):
        assert render.main([str(c), "--basemap", "none", "--size", "300", *args]) == 0
        out = json.loads(capsys.readouterr().out)
        f = [float(v) for v in out["bbox"].split(",")]
        assert out["changed"] < 0.95
        assert holds(f, (10, 10, 11, 12)) or holds(f, (40, 20, 41, 21))


def test_a_window_on_parcels_may_be_all_data(tmp_path, capsys):
    from shapely.geometry import box
    c = collection(tmp_path / "c", {"data": {"href": "./a.parquet", "type": PARQUET, "roles": ["data"]}}, bbox=(0, 0, 3, 3))
    parquet(c / "a.parquet", [box(x / 10, y / 10, x / 10 + .1, y / 10 + .1) for x in range(30) for y in range(30)])
    assert render.main([str(c), "--basemap", "none", "--size", "300", "--window"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["frame"].startswith("z") and out["changed"] > 0.8


def test_data_option_shows_the_whole_file(tmp_path, capsys):
    from shapely.geometry import box
    c = collection(tmp_path / "c", {"data": {"href": "./x.parquet", "type": PARQUET, "roles": ["data"]}}, bbox=(-90, -40, 90, 40))
    p = parquet(tmp_path / "part.parquet", [box(0, 0, 10, 2), box(4, -8, 5, 0)])
    assert render.main([str(c), "--basemap", "none", "--size", "300", "--full", "--data", str(p)]) == 0
    assert holds([float(v) for v in json.loads(capsys.readouterr().out)["bbox"].split(",")], (0, -8, 10, 2))


@pytest.mark.parametrize("known", ["covering", "metadata", "nothing"])
@pytest.mark.parametrize("args", [[], ["--exclude", "79,39,82,42"]])
def test_a_far_feature_outside_the_sample_stays_in_the_extent(tmp_path, monkeypatch, capsys, known, args):
    import pyarrow.parquet as pq
    from shapely.geometry import box
    c = collection(tmp_path / "c", {"data": {"href": "./x.parquet", "type": PARQUET, "roles": ["data"]}}, bbox=(0, 0, 1, 1))
    near = [box(x / 10, 0, x / 10 + .1, 1) for x in range(30)]
    p = tmp_path / "part.parquet"
    # Rows 10 to 19 are the row group that a sample of every second group leaves out.
    gpd.GeoDataFrame(geometry=near[:15] + [box(80, 40, 81, 41)] + near[16:], crs="OGC:CRS84").to_parquet(
        p, write_covering_bbox=known == "covering", row_group_size=10)
    if known != "metadata":
        t = pq.read_table(p)
        geo = json.loads(t.schema.metadata[b"geo"])
        del geo["columns"]["geometry"]["bbox"]
        pq.write_table(t.replace_schema_metadata({b"geo": json.dumps(geo)}), p, row_group_size=10)
    monkeypatch.setattr(frame, "MAX_ROWS", 15)
    assert frame.parquet_boxes(str(p))[2].max() < 4
    assert render.main([str(c), "--basemap", "none", "--size", "300", "--full", "--data", str(p), *args]) == 0
    out = json.loads(capsys.readouterr().out)
    f = [float(v) for v in out["bbox"].split(",")]
    assert holds(f, (0, 0, 81, 41)) == (known != "nothing")
    assert ("from a sample" in out["note"]) == (known == "nothing")


def test_an_extent_in_another_projection_and_over_the_antimeridian(tmp_path, monkeypatch):
    from shapely.geometry import box
    g = gpd.GeoSeries([box(177, -2, 178, 2), box(178, 0, 179, 1), box(-178, -2, -177, 2)], crs="EPSG:4326").to_crs(3832)
    p = tmp_path / "a.parquet"
    gpd.GeoDataFrame(geometry=g).to_parquet(p, write_covering_bbox=True, row_group_size=1)
    monkeypatch.setattr(frame, "MAX_ROWS", 2)
    bbox, whole = frame.parquet_extent(str(p), frame.parquet_boxes(str(p)))
    assert whole and [v % 360 for v in (bbox[0], bbox[2])] == pytest.approx([177, 183], abs=1e-6)
    assert bbox[2] - bbox[0] == pytest.approx(6)


def test_a_raster_in_the_colors_of_the_basemap_passes(tmp_path, capsys):
    """The gate of a COG is the share of its valid pixels. No pixel changes here."""
    c = collection(tmp_path / "c", {"data": {"href": "./a.tif", "type": COG, "roles": ["data"]}})
    tif(c / "a.tif", np.full((3, 40, 60), 255, "uint8"))
    assert render.main([str(c), "--basemap", "none", "--size", "300"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert (out["gate"], out["changed"]) == ("PASS", 0) and out["coverage"] > 0.8
    assert "colors of the background" in out["note"]


def test_a_raster_with_no_valid_pixels_fails(tmp_path, capsys):
    c = collection(tmp_path / "c", {"data": {"href": "./a.tif", "type": COG, "roles": ["data"]}})
    tif(c / "a.tif", np.zeros((1, 40, 60), "uint8"), nodata=0)
    assert render.main([str(c), "--basemap", "none", "--size", "300", "--full"]) == 1
    out = json.loads(capsys.readouterr().out)
    assert (out["gate"], out["coverage"]) == ("FAIL", 0) and not (c / "t.png").exists()


def test_a_local_source_needs_no_server(tmp_path, monkeypatch, capsys):
    c = raster_collection(tmp_path)
    monkeypatch.setattr(buildstyle, "load_basemap", lambda *a: {**BASE, "name": "b"})

    def down(*a, **k):
        raise render.RenderError("no answer from chiitiler on port 1")

    monkeypatch.setattr(render, "chiitiler", down)
    assert render.main([str(c), "--size", "300"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert (out["gate"], out["basemap"]) == ("PASS", "none")
    assert "on white" in out["note"] and "start_server.sh" in out["note"]


def test_a_basemap_that_does_not_load_is_in_the_note(tmp_path, monkeypatch, capsys):
    c = raster_collection(tmp_path)

    def refuse(*a):
        raise buildstyle.BasemapError("HTTP 404")

    monkeypatch.setattr(buildstyle, "load_basemap", refuse)
    assert render.main([str(c), "--size", "300"]) == 0
    note = json.loads(capsys.readouterr().out)["note"]
    assert "on white" in note and "HTTP 404" in note


def test_a_failed_render_exits_with_an_error(tmp_path, monkeypatch):
    style, path, archive = styled(tmp_path)
    c = collection(tmp_path, {"s": {"href": "./styles/s.json", "roles": ["style", "default"]}},
                   [{"rel": "pmtiles", "href": "./a.pmtiles"}])
    (c / "styles").mkdir()
    Path(path).write_text(json.dumps(style))
    (c / "t.png").write_bytes(b"old")

    def broken(*a, **k):
        raise render.RenderError("HTTP 500")

    monkeypatch.setattr(render, "chiitiler", broken)
    with pytest.raises(SystemExit) as e:
        render.main([str(c), "--basemap", "none", "--full"])
    # Python prints a text and exits with 1.
    assert isinstance(e.value.code, str) and "HTTP 500" in e.value.code
    assert (c / "t.png").read_bytes() == b"old"


def test_the_palette_of_the_file_is_in_the_note(tmp_path, capsys):
    c = collection(tmp_path / "c", {"data": {"href": "./a.tif", "type": COG, "roles": ["data"]}})
    tif(c / "a.tif", halves(1, 2), palette={1: (255, 0, 0, 255), 2: (0, 0, 255, 255)})
    assert render.main([str(c), "--basemap", "none", "--size", "300"]) == 0
    assert "portolan-browser does not read it" in json.loads(capsys.readouterr().out)["note"]


def test_a_thumbnail_outside_the_catalog_is_refused(tmp_path):
    root = tmp_path / "catalog"
    c = collection(root / "topic" / "c", {"data": {"href": "./a.tif", "type": COG, "roles": ["data"]}})
    tif(c / "a.tif", halves(10, 200))
    for d in (root, root / "topic"):
        (d / "catalog.json").write_text("{}")
    doc = json.loads((c / "collection.json").read_text())
    for href, inside in (("../../shared/t.png", True), ("../../../outside.png", False), ("/tmp/outside.png", False)):
        doc["assets"]["thumbnail"]["href"] = href
        (c / "collection.json").write_text(json.dumps(doc))
        if inside:
            assert read_collection.read(c)["thumbnail"] == str(root / "shared" / "t.png")
        else:
            with pytest.raises(SystemExit, match="outside the catalog"):
                render.main([str(c), "--basemap", "none"])
    os.symlink(tmp_path, c / "link")
    doc["assets"]["thumbnail"]["href"] = "./link/outside.png"
    (c / "collection.json").write_text(json.dumps(doc))
    with pytest.raises(SystemExit, match="outside the catalog"):
        read_collection.read(c)


def test_the_server_answers_this_machine_only(tmp_path):
    """The start script, with a stand-in for chiitiler that listens as chiitiler 2.1.1 does."""
    if not shutil.which("node"):
        pytest.skip("no node")
    stub = tmp_path / "node_modules" / ".bin" / "chiitiler"
    stub.parent.mkdir(parents=True)
    stub.write_text("""#!/usr/bin/env node
        const s = require('node:http').createServer((q, r) => r.end('OK'));
        s.listen(Number(process.env.CHIITILER_PORT), undefined, () => {});""")
    stub.chmod(0o755)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    out = subprocess.run(["bash", str(ROOT / "skills/portolan-thumbnails/scripts/start_server.sh")],
                         env={**os.environ, "PORT": str(port), "CHIITILER_DIR": str(tmp_path), "LOG": str(tmp_path / "log")},
                         check=True, capture_output=True, text=True).stdout
    try:
        socket.create_connection(("127.0.0.1", port), 5).close()
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))  # sends nothing; it gives the address of this machine
            own = s.getsockname()[0]
        for address in {own, "127.0.0.2"}:
            with pytest.raises(OSError):
                socket.create_connection((address, port), 5).close()
    finally:
        os.kill(int(out.split("pid=")[1].split()[0]), signal.SIGTERM)


def test_max_bytes_lowers_the_quality():
    noise = Image.fromarray(np.random.default_rng(0).integers(0, 255, (200, 200, 3), "uint8"))
    full = render.encode(noise, "WEBP", 90, None)
    small = render.encode(noise, "WEBP", 90, len(full) * 3 // 4)
    assert len(small) <= len(full) * 3 // 4
    with pytest.raises(SystemExit, match="cannot get the image under"):
        render.encode(noise, "PNG", 90, 100)


def test_contact_sheet_marks_a_missing_image(tmp_path):
    a = collection(tmp_path / "a", {})
    gray().save(a / "t.png")
    collection(tmp_path / "b", {})
    items = contact_sheet.thumbnails(tmp_path)
    assert [(n, bool(p)) for n, p in items] == [("a", True), ("b", False)]
    assert contact_sheet.sheet(items, 2).getpixel((400, 50)) == (214, 39, 40)


def test_geostationary_overview_selection_handles_outside_domain():
    crs = "+proj=geos +h=35785831 +lon_0=0 +sweep=x +ellps=WGS84 +units=m +no_defs"
    box = [float(v) for v in (frame.mx(-180), frame.my(-80), frame.mx(180), frame.my(80))]
    with rasterio.io.MemoryFile() as mem:
        with mem.open(driver="GTiff", width=100, height=100, count=1, dtype="uint8", crs=crs,
                      transform=rasterio.transform.from_bounds(-5000000, -5000000, 5000000, 5000000, 100, 100)) as src:
            src.build_overviews([2, 4], rasterio.enums.Resampling.nearest)
            assert render_local.overview_index(src, box, 80, 60) is None
            partial = [float(v) for v in (frame.mx(-180), frame.my(-40), frame.mx(180), frame.my(40))]
            assert render_local.overview_index(src, partial, 80, 20) == 0


def test_utm_overview_preview_tolerance_only_for_whole_raster():
    bounds = (500000, 4500000, 500640, 4500640)
    box = rasterio.warp.transform_bounds("EPSG:32618", "EPSG:3857", *bounds)
    x0, y0, x1, y1 = box
    zoomed = (x0 + (x1-x0)/4, y0 + (y1-y0)/4, x1 - (x1-x0)/4, y1 - (y1-y0)/4)
    with rasterio.io.MemoryFile() as mem:
        with mem.open(driver="GTiff", width=64, height=64, count=1, dtype="uint8", crs="EPSG:32618",
                      transform=rasterio.transform.from_bounds(*bounds, 64, 64)) as src:
            src.build_overviews([2, 4, 8], rasterio.enums.Resampling.nearest)
            assert render_local.overview_index(src, box, 20, 20) == 1
            assert render_local.overview_index(src, zoomed, 20, 20) is None
