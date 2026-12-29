"""skills/portolan-thumbnails/scripts. No server and no network."""

from __future__ import annotations

import json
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


def test_unwrap_moves_the_smaller_side():
    lon = np.array([177.0, 178.0, 179.0, -179.0])
    assert frame.unwrap(lon).tolist() == [177, 178, 179, 181]
    # Most of the United States is west of Greenwich. The Aleutians cross 180.
    assert frame.unwrap(np.array([-120.0, -90.0, -179.0, 179.0])).tolist() == [-120, -90, -179, -181]
    world = np.array([-170.0, -100.0, 0.0, 100.0, 170.0])
    assert frame.unwrap(world) is world


def test_ranked_windows_show_different_places():
    rng = np.random.default_rng(1)
    lon = np.concatenate([rng.normal(10, 0.002, 500), rng.normal(20, 0.002, 200), rng.normal(30, 0.002, 50)])
    lat = np.zeros(len(lon))
    got = frame.dense_windows(lon, lat, 12, 1024, 3)
    assert [round((f[0] + f[2]) / 2) for f, _ in got] == [10, 20, 30]
    assert [n for _, n in got] == [500, 200, 50]


def test_exclude_box():
    lon, lat = frame.outside(np.array([1.0, 29.8]), np.array([1.0, 9.3]), [(29.6, 9.0, 30.4, 9.5)])
    assert lon.tolist() == [1.0]


def test_window_zoom_round_trip():
    assert frame.zoom_of(frame.window(-60.5, -33.9, 15, 1024), 1024) == pytest.approx(15)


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
    lon, lat = frame.parquet_positions(str(p))
    assert lon.tolist() == pytest.approx([0.5, 2.5])


def test_a_frame_over_the_antimeridian_shows_both_sides(tmp_path):
    from shapely.geometry import box
    p = parquet(tmp_path / "a.parquet", [box(177, -2, 178, 2), box(-178, -2, -177, 2)])
    lon = frame.unwrap(frame.parquet_positions(str(p))[0])
    f = frame.trimmed(lon, np.array([-1.0, 1.0]))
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
