# Lay out the collections

Decide the layout before the first `portolan add`, because the address of a collection comes from its directory and readers will depend on it.

## File layout

**Single file.** A collection with one GeoParquet or one COG exposes it as a collection-level asset with no item directory (PORTO-CORE-017, PORTO-CORE-072). Move any file at the catalog root into a named directory before you add it. `portolan add` writes a `catalog.json` at each intermediate level. A collection never contains a child collection (PORTO-CORE-014). A collection with more than one scene uses the multi-scene layout below.

**Multi-scene raster.** A collection with more than one raster scene MUST model each scene as an item. The item exposes its COG as an item-level asset (PORTO-CORE-071). A collection directory contains one subdirectory per item (PORTO-CORE-015). `portolan add` derives the item id from the parent directory name, so lay the files out that way before you add them:

```text
population/
├── collection.json
├── items.parquet             # derived, role collection-mirror
├── styles/
├── 1975/
│   ├── 1975.json
│   └── 1975.tif
└── 1990/
    ├── 1990.json
    └── 1990.tif
```

Such a collection SHOULD also publish `items.parquet` in the collection root (PORTO-FMT-040). Register it as a collection asset with media type `application/vnd.apache.parquet` and the role `collection-mirror` (PORTO-FMT-041). It is a derived copy. The item JSON remains normative, and the mirror MUST reproduce every item at publication time (PORTO-FMT-042). The mirror never replaces item JSON or the collection's `item` links. Generate it with `portolan add --stac-geoparquet` or `portolan stac-geoparquet`. The rule applies at any item count.

**Many children.** A catalog or collection with twenty or more children SHOULD group them into subcatalogs (PORTO-CORE-078). Group by the publisher's own topics or by year, never by a taxonomy you invented.

`portolan add` in portolan-cli 0.10.0 refuses a single COG beside `collection.json` and asks for `collection/item/`. PORTO-CORE-072 describes the collection-level layout. For a collection with one COG, write the asset by hand and check it with `rashid`.

### Tables with no geometry

`portolan add` refuses a Parquet file with no geometry until this setting is in `.portolan/config.yaml` at the root of the catalog:

```yaml
tabular:
  enabled: true
```

portolan-cli 0.10.0 has a fault with these tables. In a mirror, the first `add --force` that finds a `source_url` writes the `via` link. The next `add --force` stops with `STACError: Relative path ../catalog.json encountered without owner "self" link set`, and `add . --force` stops for the whole catalog. To apply new metadata, remove the link first. `add` writes it again from `source_url`:

```bash
jq '.links |= map(select(.rel != "via"))' prices/collection.json > /tmp/collection.json
mv /tmp/collection.json prices/collection.json
portolan add . --force
```

Do this for each collection of plain tables. If you wrote a second `via` link by hand, add it again afterwards. `add . --pmtiles` and `add .` without `--force` do not have the fault.

The README that portolan-cli 0.10.0 generates for such a table shows a GeoPandas example, which stops because the file has no geometry. The `examples` key of `metadata.yaml` does not replace it. Change the example to pandas after each `portolan readme`, in the script that builds the catalog:

```bash
perl -pi -e 's/geopandas as gpd/pandas as pd/; s/gdf/df/g; s/gpd\./pd./' prices/README.md
```

## Make an inventory of the source layers

Before you decide on collections, list every source layer in one table that you commit with the build. Give each layer an id made from the resource and the layer name, because two packages can hold layers with the same name:

| Column | Content |
|---|---|
| `source_id` | Resource and layer, such as `basemap-2023.gdb/roads` |
| `url` | Where the resource came from |
| `geometry`, `columns`, `rows` | What the layer holds |
| `collection`, `role` | What you propose to do with it: data, code list, or left out |
| `reason` | The rule that put it there, or a note that a person decided |

Generate the counts in the documentation from this table. Packages, files, layers, and rows are different numbers, so say which one you give.

Look again at every collection that got its layers from a fallback rule. Give it a title and a description that name what it holds. "Other layers" tells the reader nothing.

### Choose between copies of the same export

A portal often offers one export in several formats. Compare them by layer, row count, and columns to confirm that they are the same data. Then prefer FileGDB, then GeoPackage, then shapefile, because a shapefile cuts names to 10 characters and drops coded-value domains. If the first choice has no usable layer, use the next one. Record which copy supplied the data, and keep the addresses of the others. Treat each archive as untrusted: check the paths of its members before you extract it.

## Combine layers that are slices of one dataset

Combine layers into one collection when they have the same columns, the same geometry type, and the same meaning, and differ only in a year, a region, or a scale of processing. Compare the schemas to decide. Similar names are not enough. Layers with different geometry types stay in separate collections.

1. Add a column that says which slice a row came from. Name it for what it holds, such as `year` or `region`, and not `layer` or `source_file`. Do not publish a path from your disk.
2. Give each source layer its own value. Stop the build when two layers share a value, or when a layer has none.
3. Compare the row count of each slice with its source layer.
4. When one layer has a few columns that the others do not, put them in one JSON column named `other_attributes`. When they carry most of the meaning, keep the layer separate.
5. When two layers describe the same features, join them on their key instead. Stop the build when the key is duplicated on either side.
6. Set the temporal extent to cover every slice.

### Example: twelve yearly layers

A service has the layers `landuse_2012` to `landuse_2023`, with the same three columns. `slices.csv` has the columns `file`, `year`, and `source_rows`, where `source_rows` is the count that the service reported. The join in the third statement drops a file that is not in the list, so the second statement compares the list with the files first:

```sql
CREATE TABLE slices AS SELECT * FROM read_csv('slices.csv');

-- Stops the build when a year is missing or used twice.
SELECT CASE WHEN count(*) <> count(DISTINCT year)
  THEN error('two layers have the same year, or a year is missing') END
FROM slices;

-- Stops the build when a file is not in the list, or a listed file is not on disk.
SELECT CASE WHEN count(*) > 0
  THEN error('not in both places: ' || string_agg(file, ', ')) END
FROM (
  SELECT coalesce(g.file, s.file) AS file
  FROM glob('raw/landuse_*.parquet') g FULL JOIN slices s USING (file)
  WHERE g.file IS NULL OR s.file IS NULL
);

COPY (
  SELECT d.* EXCLUDE (filename), s.year
  FROM read_parquet('raw/landuse_*.parquet', filename = true) d
  JOIN slices s ON s.file = d.filename
  ORDER BY s.year
) TO 'landuse.parquet' (FORMAT parquet);

-- Returns a row for each year whose count differs from the source.
SELECT s.year, s.source_rows, count(d.year) AS published_rows
FROM slices s LEFT JOIN 'landuse.parquet' d USING (year)
GROUP BY ALL HAVING s.source_rows <> count(d.year);
```

Then sort the file spatially with `gpio` before you publish it. Tell the reader about the column in `AGENTS.md`, because a query without the filter counts every parcel twelve times:

```sql
-- One row per parcel and year. Always filter on year.
SELECT use_code, sum(area_m2) / 1e6 AS km2
FROM read_parquet('landuse.parquet')
WHERE year = 2023
GROUP BY use_code ORDER BY km2 DESC;
```

## Convert a FileGDB or a set of shapefiles

- **Decode coded values.** A FileGDB stores the labels of a coded column in a domain. Keep the code column, and add a label column beside it, such as `use_code` and `use_label`. [Describe the columns](../../enrich-metadata/reference/columns.md) says how to check the labels.
- **Watch the geometry repair.** `gpio` repairs geometry by default, and this can be slow on large multipolygons. One UNOSAT layer took 120 seconds with repair and 3.6 seconds with `--no-repair-geometry`. If you turn repair off, count the invalid geometries yourself and write the number in `known_issues`.

After you convert a shapefile, check for these faults of the format:

- [ ] Names cut to 10 characters are restored from the data dictionary or the service.
- [ ] Integer ids that were stored as `Real` are cast back to integers, after a check that no value has a fraction.
- [ ] Columns that the export tool added and that are empty in every row are dropped, and `processing_notes` names them.
- [ ] Text with accents reads correctly. A missing `.cpg` file often causes wrong characters.
- [ ] `lat` and `lon` columns are dropped when a geometry column has the same information. They survive extraction from tabular sources and show up in `table:columns` as noise.

## Other cases

- **A very wide table.** Before you split it by theme, measure the compressed size of each column and time a few typical queries over the network. Parquet reads only the columns that a query names, so one wide file is often fast enough. When you do split it, select the columns of each theme from the wide table, and compare the row counts and totals of each part with it.
- **The same layers at several scales**, as in Natural Earth. Make one subcatalog for each scale and one collection for each layer. Drive the build from the inventory table. Say in the README which scale suits which size of map.
- **A statistical table whose key names a geometry.** Publish the table without geometry, and a second collection with the geometry joined to it. PORTO-FMT-038 says how to document the join. Link the two with `rel: related`, and name the join column in the title of the link.
