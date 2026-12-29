"""skills/portolan-bootstrap/scripts/compare_rasters.py and check_vrt.py."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
rasterio = pytest.importorskip("rasterio")
from rasterio.transform import from_origin  # noqa: E402

SCRIPTS = Path(__file__).resolve().parent.parent / "skills/portolan-bootstrap/scripts"


def load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cmp, vrt = load("compare_rasters"), load("check_vrt")
CLASSES = np.random.default_rng(1).choice([10, 20, 30, 255], size=(600, 700)).astype("uint8")


def write(path: Path, values=CLASSES, overviews=(), **options) -> str:
    profile = {
        "driver": "GTiff", "height": values.shape[0], "width": values.shape[1], "count": 1,
        "dtype": values.dtype, "crs": "EPSG:4326", "transform": from_origin(10, 50, 0.01, 0.01),
        "nodata": 255,
    } | options
    colors = profile.pop("colors", {10: (255, 0, 0, 255)})
    with rasterio.open(path, "w", **profile) as ds:
        ds.write(values, 1)
        if colors:
            ds.write_colormap(1, colors)
    if overviews:
        with rasterio.open(path, "r+") as ds:
            ds.build_overviews(list(overviews), rasterio.enums.Resampling.nearest)
    return str(path)


def run(capsys, *argv: str) -> tuple[int, dict]:
    code = cmp.main(list(argv))
    return code, json.loads(capsys.readouterr().out)


def test_a_lossless_conversion_passes(tmp_path, capsys):
    a = write(tmp_path / "a.tif")
    b = write(tmp_path / "b.tif", compress="deflate", tiled=True, overviews=(2, 4))
    code, record = run(capsys, a, b, "--histogram")
    band = record["bands"][0]
    assert code == 0
    assert band["differing_pixels"] == 0
    assert band["gdal_checksum"]["source"] == band["gdal_checksum"]["converted"]
    assert band["histogram"] == {str(v): int((CLASSES == v).sum()) for v in (10, 20, 30, 255)}
    assert [level["factor"] for level in record["overviews"]] == [2, 4]


def test_one_changed_pixel_is_found(tmp_path, capsys):
    changed = CLASSES.copy()
    changed[599, 699] = 20 if CLASSES[599, 699] != 20 else 10
    code, record = run(capsys, write(tmp_path / "a.tif"), write(tmp_path / "b.tif", changed))
    assert code == 1
    assert record["problems"] == ["band 1: 1 pixels differ"]


@pytest.mark.parametrize(
    ("options", "problem"),
    [
        ({"nodata": 0}, "nodata differs"),
        ({"crs": "EPSG:3857"}, "crs differs"),
        ({"transform": from_origin(10.005, 50, 0.01, 0.01)}, "transform differs"),
        ({"colors": {10: (0, 0, 255, 255)}}, "color_tables differs"),
    ],
)
def test_a_changed_grid_is_found(tmp_path, capsys, options, problem):
    code, record = run(capsys, write(tmp_path / "a.tif"), write(tmp_path / "b.tif", **options))
    assert code == 1
    assert problem in record["problems"]


def test_equal_nan_pixels_do_not_differ(tmp_path, capsys):
    values = np.array([[1.5, np.nan], [np.nan, 2.5]], dtype="float32")
    options = {"nodata": float("nan"), "colors": None}
    code, _ = run(capsys, write(tmp_path / "a.tif", values, **options), write(tmp_path / "b.tif", values, **options))
    assert code == 0


def test_overview_values_outside_the_raster_are_found(tmp_path, capsys):
    b = write(tmp_path / "b.tif", overviews=(2,))
    with rasterio.open(b, "r+", overview_level=0) as ds:
        ds.write(np.full((ds.height, ds.width), 99, dtype="uint8"), 1)
    code, record = run(capsys, write(tmp_path / "a.tif"), b)
    assert code == 1
    assert record["problems"] == ["overview 1:2, band 1: values outside the range of the full raster"]


def test_an_unreadable_file_exits_2(tmp_path):
    assert cmp.main([str(tmp_path / "none.tif"), str(tmp_path / "none.tif")]) == 2


def write_vrt(tmp_path: Path, names: list[str]) -> Path:
    sources = "".join(
        f'<SimpleSource><SourceFilename relativeToVRT="1">{n}</SourceFilename></SimpleSource>' for n in names
    )
    path = tmp_path / "mosaic.vrt"
    path.write_text(f'<VRTDataset><VRTRasterBand band="1">{sources}</VRTRasterBand></VRTDataset>')
    return path


def test_a_complete_vrt_passes(tmp_path):
    listing = tmp_path / "inputs.txt"
    listing.write_text(f"{tmp_path}/a.tif\n{tmp_path}/b.tif\n")
    assert vrt.main(["", str(write_vrt(tmp_path, ["a.tif", "b.tif"])), str(listing)]) == 0


def test_a_skipped_input_is_named(tmp_path, capsys):
    listing = tmp_path / "inputs.txt"
    listing.write_text(f"{tmp_path}/a.tif\n{tmp_path}/b.tif\n")
    assert vrt.main(["", str(write_vrt(tmp_path, ["a.tif", "a.tif"])), str(listing)]) == 1
    assert f"missing: {tmp_path}/b.tif" in capsys.readouterr().out


def test_an_empty_list_is_an_error(tmp_path):
    listing = tmp_path / "inputs.txt"
    listing.write_text("\n")
    assert vrt.main(["", str(write_vrt(tmp_path, ["a.tif"])), str(listing)]) == 2
