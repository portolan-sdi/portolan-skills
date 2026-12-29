# Convert and check rasters

[Lay out the collections](collection-layout.md#file-layout) says where raster files go. The `portolan-styles` skill covers their colours and when to use `renders` or PMTiles. In the commands below, `SKILL` is the directory of the `portolan-bootstrap` skill.

## Classified rasters

The [classified rasters](https://github.com/portolan-sdi/portolan-spec/blob/v0.3.0/specs/portolan/formats.md#classified-rasters) section of the specification says how to publish the list of classes. Count the pixels of each value during the conversion (`compare_rasters.py --histogram` does this for one file). You can then state exact shares, and you will find values that the class list does not have. Report such values in `known_issues` with their pixel counts.

## Name the bands of a yearly stack

One COG can hold one band for each year. Without names, the reader sees only band 1 to band 23. Name each band in two places, so that both GIS software and STAC clients show the year:

- in the file, as the band description
- in the asset, in the `bands` array, in the same order as in the file

This example names the bands of a file before you convert it to a COG. A change to a finished COG can break its layout:

```python
import rasterio

years = range(2001, 2024)
with rasterio.open("stack.tif", "r+") as ds:
    if ds.count != len(years):
        raise SystemExit(f"{ds.count} bands for {len(years)} years")
    for band, year in enumerate(years, start=1):
        ds.set_band_description(band, str(year))
```

```json
"bands": [
  {"name": "2001", "description": "Forest cover in 2001"},
  {"name": "2002", "description": "Forest cover in 2002"}
]
```

Show in `AGENTS.md` how to read one year, with the band number and the year side by side.

## RGB imagery and collection overviews

The [collection overviews](https://github.com/portolan-sdi/portolan-spec/blob/v0.3.0/specs/portolan/formats.md#collection-overviews) section of the specification says when an overview is expected and what it contains.

For an imagery collection, provide a collection thumbnail and a whole-extent overview when readers need one. Reuse the upstream overview first. Confirm the band order and color interpretation before rendering RGB.

Preserve transparency with an alpha band or mask. If nodata marks the background, compress overviews losslessly so compression does not turn nodata into dark pixels. Avoid automatic `STATISTICS=YES` on a sparse or masked mosaic. Compute statistics over valid pixels, excluding nodata and transparent areas, and check that the result represents the imagery.

See the [GDAL documentation](https://gdal.org/en/stable/drivers/raster/cog.html) for compression and overview options. Pass each creation option separately, such as `-co COMPRESS=DEFLATE -co OVERVIEW_COMPRESS=DEFLATE`. A quoted string containing several options can leave the output with unintended settings.

After a build, inspect `gdalinfo` for compression, color interpretation, masks or nodata, and overview levels. Render the coarsest overview and inspect it for black backgrounds, white footprints, and washed-out colors. For Source Cooperative, open the published COG in its viewer at the default 2 to 98 percent stretch before calling the imagery done. A valid COG and a thumbnail from raw pixels do not prove the overview renders correctly.

## Prove that the values are unchanged

When you say that a converted file has the same values as its source, publish the evidence. Compare each pair of files before you upload:

```bash
uv run "$SKILL/scripts/compare_rasters.py" source.tif converted.tif > source.check.json
```

The script compares the size, transform, CRS, data type, nodata value, colour table, scale, and offset. It also finds band names and units that the conversion lost or changed. It counts the pixels whose value or mask differs in each band, and records the GDAL checksum of both files. It also reads each overview level, because an overview that was copied from the source can be wrong while the full raster is right. It exits with 1 when it finds a difference.

- Commit the result, and generate the sentence in the README from it.
- Record the encoder and its version in `processing:software`. Record what you checked in `processing:lineage`.
- When you change the values on purpose, such as a new data type or a reprojection, the files will differ. Compare the count of each class, or the minimum, maximum, and mean, and state the tolerance.
- Rebuild any overview that fails the check from the full raster.

## Build a mosaic

`gdalbuildvrt` leaves out a file that it cannot open, prints a warning, and exits with 0. Use `-strict`, which turns warnings into failures, and then compare the mosaic with the list of inputs:

```bash
gdalbuildvrt -strict -input_file_list inputs.txt mosaic.vrt
python3 "$SKILL/scripts/check_vrt.py" mosaic.vrt inputs.txt
```

- **Use one thread to write from a warped VRT.** In GDAL 3.13.1, one project found blocks in the wrong place after a write with several threads. A comparison of the file with itself does not show this fault. Compare the mosaic with the source files.
- **Look at the seams.** Render a window across the edge of two source files at every overview level. When tiles overlap, resampling can mix nodata into the edge pixels and make a dark line. Keep a separate mask of valid pixels while you combine the files, and divide by it.
- **State which file wins** where the inputs overlap, such as the newest image.

### Virtual or materialized cube

A virtual cube is an index that points to the bytes in existing files. It needs no second copy, but it works only when the files agree. Before you choose, check that the files share one grid with aligned tiles, that their chunks have the same size and codec, that they do not overlap, and that readers can reach them with range requests. If one of these fails, build a mosaic. In both cases, document what happens where files overlap.

## GDAL settings for remote reads

Set these before a job that reads many remote files:

```bash
export GDAL_DISABLE_READDIR_ON_OPEN=EMPTY_DIR    # do not look for sidecar files beside each raster
export CPL_VSIL_CURL_ALLOWED_EXTENSIONS=.tif,.tiff,.vrt  # do not request any other file name
export GDAL_HTTP_VERSION=2TLS                    # use HTTP/2, which GDAL does not do by default
export GDAL_HTTP_MULTIPLEX=YES                   # read several ranges at once over one connection
export GDAL_HTTP_MAX_RETRY=5                     # the default is 0, so one error ends the read
export GDAL_HTTP_RETRY_DELAY=2                   # seconds before a retry; the default is 30
export GDAL_HTTP_LOW_SPEED_LIMIT=1000            # cancel a request slower than 1,000 bytes a second
export GDAL_HTTP_LOW_SPEED_TIME=30               # when it stays that slow for 30 seconds
```

When the raster depends on a sidecar file, such as `.ovr`, `.aux.xml`, or `.tfw`, change both of the first two settings. Remove `GDAL_DISABLE_READDIR_ON_OPEN`, and add the extension of the sidecar file to `CPL_VSIL_CURL_ALLOWED_EXTENSIONS`, such as `.tif,.tiff,.vrt,.ovr`. Each setting alone makes GDAL ignore the file without a warning.

A server can answer a range request with status 206 and too few bytes. The retry settings do not catch every such case, and GDAL can return an error for one block in the middle of a long job. Run the whole read of that file again. Do not continue from the block that failed.
