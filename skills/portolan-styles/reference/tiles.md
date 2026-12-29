# Check tiles, and make dense data readable

A style can only draw what the tiles hold. This page shows how to count what is in each zoom level, and what to do when a dense layer is too heavy or too thin at low zoom.

The commands use [tylertoo](https://github.com/geoparquet-io/tylertoo), which reads any PMTiles archive of vector tiles. portolan-cli makes tiles with tippecanoe.

## Count features per zoom

```bash
tylertoo stats --layers parcels.pmtiles
```

The `Per layer` table gives the features and bytes of each layer at each zoom. For an archive on a server, download it first.

- **Compare the highest zoom with the rows in the GeoParquet.** Fewer features than rows means that the tiler dropped data at full detail. The count is often a little higher than the rows, because a feature in several tiles counts once in each.
- **Look for a sudden drop between two zooms.** Tippecanoe drops the smallest polygons at low zoom. In one catalog of countries and regions, most polygons were gone below zoom 4.
- **An archive that stops at zoom 0 has every feature in one tile.** No style repairs that. Set `pmtiles.max_zoom` in `.portolan/config.yaml`, and make the tiles again:

```bash
portolan add parcels/ --force-pmtiles
```

## Look at the first view

Open the collection at its full extent, which is what a reader sees first. The first tiles must be small, and the data must still look complete. `tylertoo stats` lists the largest tiles. Aim for 500 KiB or less. That is the default limit of `tylertoo tiles`, and `tylertoo pyramid` has no limit unless you set one. portolan-cli runs tippecanoe with no limit, so the first tile of a dense layer can be many megabytes. A tiler that enforces a limit drops or merges features to keep to it, so look for holes too.

Try these in order, and count again after each one:

1. Drop columns that no style and no popup uses. Repeated text and bounding box columns are often most of the bytes.
2. Raise the lowest zoom, when the data has no meaning for a whole country.
3. Use zoom bands.

Tile only the newest edition when a collection has many editions of the same data and tiles for all of them cost too much. Say in the README which edition the map shows.

## Dense data: zoom bands

Simpler shapes do not make fewer features. When the first view of a dense layer is over the size limit, or is one solid color, show a summary at low zoom and the real features from a switch zoom. Both go in one archive, as two layers.

This example counts addresses in H3 cells at zoom 8 to 11, and draws each address from zoom 12:

```bash
tylertoo pyramid addresses.pmtiles \
    --band "8-11:h3:addresses.parquet:cells" \
    --band "12-14:addresses.parquet:addresses" \
    --max-compressed-tile-size 500K --report bands.json
```

The result has a `cells` layer with a `point_count` column, and an `addresses` layer. The metadata of the archive holds the zoom range of each layer, and `bands.json` holds the same for your records. In the style, color the cells with a `step` on `point_count`, and write one layer for each band.

List both layers in `pmtiles:layers` of the `rel: pmtiles` link. `portolan add` puts only the first layer of an archive in that list, and it does so each time it runs. Restore the list after each `add`. `lint_style.py` warns when a layer of the default style is not in it.

### Choose the summary

- **Cells of a grid** suit points and small polygons. Choose a cell size of a few pixels at each zoom. Count, or keep the most common class and its share. `tylertoo` counts points and polygon centers. For other values, make the cells in DuckDB, and give the file as a band with no `h3:`.
- **The next larger official unit** suits census blocks, municipalities, and other nested areas. Use tracts below blocks, and give both bands the same layer name and column names, so that one style draws both.
- **A selection of real features** suits rivers and roads. Rank them by a measured value with its unit, such as river width, and break ties by identifier, so that each build selects the same features. Compare the selection with the decoded tiles (`tylertoo decode`).

### Keep the bands honest

- **Use values that do not depend on the size of the cell**, such as a share, a mean, or a count per square kilometer. Then one set of breaks fits every band. A raw count needs its own breaks at each cell size.
- **Compute coarse cells from the finest cells**, and not from the points again. Compare the total of each level with the number of rows.
- **Choose the switch zoom from measurements.** It is the lowest zoom at which the real features fit in the size limit. Measure each layer by itself.
- **Use the same bands in every archive of a partitioned collection.** Write the plan down once, and compare the zoom range of each layer in each archive with it.
- **Test the cells against the source geometry** when you made them yourself. Check a feature on a cell edge, a feature with several parts, and one that crosses the 180° meridian.

### Tell the reader

Readers see a summary and take it for the data. In the README, in `AGENTS.md`, and in `processing_notes`, write the switch zoom, the cell system and its resolutions, how a value was computed, and which features were left out. Name the GeoParquet file as the one to use for analysis. The specification does not have fields for this yet, and [portolan-spec 302](https://github.com/portolan-sdi/portolan-spec/issues/302) is open.

A cell on the edge of a tile is in both tiles. A client that adds up the cells on screen must count each cell identifier once. Say this in `AGENTS.md`.

### Publish the summary as a table

If readers often ask for the same totals, publish the summary as an asset of its own. A sum over a small file replaces a scan of the full data.

- **Several resolutions in one file** need an `h3_res` column, and a warning in `AGENTS.md` to filter on it before a sum. Without the filter, each feature counts once for each resolution.
- **A summary by cell and month** needs no geometry. Keep the cell identifier, and register the file as an asset, so that clients find it through STAC.
- **State how each column combines.** Counts add up. Means need their counts as weights, and a median cannot be combined.
- **Record the version of the source data** that the summary was made from. A summary that is older than its source is wrong and looks right.
