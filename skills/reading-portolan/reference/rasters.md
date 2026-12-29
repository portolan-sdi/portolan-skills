# Compare, average and combine rasters

## Check that the pixels line up

Pixel (100, 100) in two files is the same place only when the files share a CRS, a transform, and a shape. The resolution alone does not prove it, because one grid can be shifted by half a pixel. Run this check before you subtract, stack, or join rasters cell by cell:

```python
import rasterio

def check_same_grid(urls):
    """Print every difference between the first raster and the others."""
    with rasterio.open(urls[0]) as first:
        for url in urls[1:]:
            with rasterio.open(url) as other:
                for name in ("crs", "transform", "shape", "dtypes", "units", "nodata", "scales", "offsets"):
                    a, b = getattr(first, name), getattr(other, name)
                    if a != b and not (a != a and b != b):
                        print(f"{name}: {a} in {urls[0]}, {b} in {url}")

check_same_grid(["https://.../2020.tif", "https://.../2025.tif"])
```

No output means that you can compare the arrays pixel by pixel. When the CRS, the transform, or the shape differs, resample one file to the grid of the other with `rasterio.vrt.WarpedVRT`. Use `nearest` for classes, and `average` or `bilinear` for measurements.

`read()` returns the stored numbers and does not apply the scale or the offset. When a band has a scale other than 1 or an offset other than 0, the value is `stored * scale + offset`. Take both from `src.scales` and `src.offsets`, and mask the nodata pixels first. Two files with different scales give a wrong difference unless you do this for each of them.

Two files on the same grid can still describe different things. Also compare these points in the metadata and in `AGENTS.md`:

- the date and the season
- the processing level, for example raw brightness or surface reflectance
- the vertical datum, for elevation
- the area that each file really covers
- the resolution of the source, which can be much coarser than the pixels

## Leave out the right pixels

A raster can mark a pixel as "no measurement" in three ways: a nodata value, a mask, or an ordinary value that the publisher chose. The file declares the first two. Only the documentation tells you about the third.

The World Bank fire weather rasters show why this matters. They declare a nodata value, but 72 percent of the pixels are 0, and `AGENTS.md` says that 0 can mean either "left out" or "no fire weather". The mean of the 2-year layer is 14.70 with the zeros and 52.62 without them. A check of the nodata value alone shows no problem.

```python
import rasterio

with rasterio.open(url) as src:
    values = src.read(1, masked=True)  # applies the nodata value and the mask
    print("nodata:", src.nodata, "mask:", src.mask_flag_enums[0])
    print("left out:", values.mask.mean(), "zero:", (values == 0).mean())
```

When many pixels are zero, find out what zero means before you report a mean. State your choice with the result. Check this for each file, because the scenes of one collection can use different masks. Do not treat zero as "no measurement" for a whole collection after you looked at one scene.

Pixels in a CRS with degrees do not have equal areas. A pixel at 60 degrees north covers half the ground of one at the equator. Weight each row by the cosine of its latitude, or reproject to an equal-area CRS, before you add up areas.

## Choose scenes by date

A scene has a start and an end time, and "scenes from June" can mean two things. Use the same condition for the whole question, and say which one you used:

```sql
-- scenes whose recording started in June
WHERE start_datetime >= TIMESTAMPTZ '2025-06-01 00:00:00Z' AND start_datetime < TIMESTAMPTZ '2025-07-01 00:00:00Z'

-- scenes that cover any part of June
WHERE start_datetime < TIMESTAMPTZ '2025-07-01 00:00:00Z' AND end_datetime >= TIMESTAMPTZ '2025-06-01 00:00:00Z'
```

Use the first one to count scenes for each month, because each scene then belongs to one month. Use the second one to find everything that shows the ground in a period. Items with a single time have only `datetime`, so look at the columns first.

## Find a scene and read part of it

This example searches the index of a collection, opens the COG of the first match, and reads only the pixels inside the window:

```python
import duckdb
import rasterio
from rasterio.warp import transform_bounds
from rasterio.windows import from_bounds

index = "https://data.source.coop/geospatialjeff/oam-portolan/oam-cc-by-sa-4-0/items.parquet"
west, south, east, north = -74.1936, -13.0680, -74.1934, -13.0678  # longitude and latitude

scenes = duckdb.execute(
    """
    SELECT id, assets.visual.href
    FROM read_parquet(?)
    WHERE bbox.xmin <= ? AND bbox.xmax >= ? AND bbox.ymin <= ? AND bbox.ymax >= ?
    """,
    [index, east, west, north, south],
).fetchall()
print(len(scenes), "scene found")

with rasterio.open(scenes[0][1]) as src:
    bounds = transform_bounds("OGC:CRS84", src.crs, west, south, east, north)
    pixels = src.read(1, window=from_bounds(*bounds, transform=src.transform))
    print(src.crs, pixels.shape)
# 1 scene found
# EPSG:32718 (1110, 1088)
```

A scene that overlaps the window can still have no pixels there, because a scene is rarely a rectangle along the axes. Check the mask of the pixels that you read. The name of the asset, here `visual`, differs between collections, so look at the `assets` column first.

`rioxarray` leaves out coordinate systems that a file stores as a coordinate variable. Open such a file with `decode_coords="all"`. Weather satellites in a fixed position, such as GOES, store x and y as angles. Multiply them by the height of the satellite before you use them as metres.

## Choose the file for the question

| Question | File |
|---|---|
| What is the value at this point? | The COG with the original values, and not a rendered image |
| How large is the area of a class? | A table of corrected statistics, when the publisher has one. A count of pixels can differ from it. |
| What changed between two years? | Two files from the same product version |
| What does it look like? | The PMTiles, the overview, or the thumbnail |
