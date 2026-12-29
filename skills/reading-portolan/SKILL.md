---
name: reading-portolan
description: Use when exploring, querying, analyzing, or visualizing data from a Portolan catalog (STAC-based cloud-native geospatial data). Covers AGENTS.md and STAC metadata, assets by role, DuckDB queries over GeoParquet and Parquet, COGs, cross-dataset joins, partitioned collections, and interactive maps with PMTiles and MapLibre.
---

<!-- drift: depends-on: portolan-spec, portolan-registry -->

# Reading Portolan Data

A Portolan catalog is a STAC catalog served as static files from object storage. Vector data is GeoParquet paired with PMTiles. Raster data is Cloud Optimized GeoTIFF (COG). Tabular data is plain Parquet with no geometry column. There is no API server. You read the JSON, then query the files in place with DuckDB or rasterio.

The [Portolan specification](https://github.com/portolan-sdi/portolan-spec) is ground truth. Read `specs/portolan/core.md` and `specs/portolan/formats.md` at the tag for Portolan v0.3.0 when this skill and a catalog disagree. Rule ids such as `PORTO-CORE-061` point into `specs/portolan/requirements.yaml`.

## Step 1: Detect the environment

Check what is installed before you suggest a tool. `uv run "$SKILL/../portolan-cli/scripts/preflight.py" --skill reading-portolan` compares the command-line tools with the versions that this skill describes. `SKILL` is the directory of this skill.

```bash
duckdb --version
python -c "import duckdb; print(duckdb.__version__)"
python -c "import geopandas; print(geopandas.__version__)"
python -c "import rasterio; print(rasterio.__version__)"
python -c "import rioxarray; print('rioxarray ok')"
gpio --version
ogr2ogr --version
```

| Installed | Vectors and tables | Rasters |
|---|---|---|
| DuckDB | `read_parquet` with the `spatial` and `httpfs` extensions. Best choice. | Not applicable |
| GeoPandas only | `gpd.read_parquet()` on a file opened with `fsspec`, as in [Read with GeoPandas](#read-with-geopandas) | Not applicable |
| rioxarray | Not applicable | `rioxarray.open_rasterio()`. Best choice. |
| rasterio only | Not applicable | `rasterio.open()` |
| Nothing | Suggest DuckDB | Suggest rioxarray |

If nothing is installed, explain the options and offer to guide an install. Respect a no. Every tool above reads remote files by HTTP range request, so nobody needs to download a whole file first.

Install a current DuckDB with the `spatial` extension.

## Step 2: Read the metadata

### Catalog Layout

```
catalog-root/
├── catalog.json                 # Root STAC Catalog
├── AGENTS.md                    # Agent guide, linked as rel: agents
├── README.md                    # Human guide, linked as rel: describedby
└── {collection_id}/
    ├── collection.json          # Extent, providers, license, assets, links
    ├── AGENTS.md
    ├── README.md
    ├── {data}.parquet           # data asset
    ├── {data}.pmtiles           # rel: pmtiles link
    ├── thumbnail.png            # thumbnail asset
    ├── styles/default.json      # style asset with the default role
    └── {item_id}/{item_id}.json # one directory per item, when items exist
```

Each catalog and each collection includes an `AGENTS.md` and a `README.md` (PORTO-CORE-061, PORTO-CORE-062). A `versions.json` beside them is a CLI artifact, not part of the specification. Ignore it when you read data. There is no `llms.txt` in the specification.

### Start inventory questions from the registry

For a question across many catalogs, start with the registry. Its versioned exports list every registered catalog and collection, so you do not need to fetch each catalog. The [registry README](https://github.com/portolan-sdi/portolan-registry#consuming-catalog-metadata) says which export answers which question, and the [schema guide](https://github.com/portolan-sdi/portolan-registry/blob/main/schema/README.md) explains the columns.

Use a released version, not `next/`. Before you add numbers up, check for nulls and for the flags that mark a count or a size as partial. A null means that nobody measured the value.

### Explore only the relevant catalog branches

For a question about a known collection, open that collection directly. Otherwise start at `catalog.json` and follow the relevant `rel: child` links. Read the target document's `type`: `Catalog` means a sub-catalog and `Collection` means a dataset. Build a full inventory only when the question requires one. Use registry exports to select catalogs before fetching their metadata.

```bash
BASE=https://example.com/catalog
curl -s $BASE/catalog.json | jq -r '.links[] | select(.rel=="child") | .href'
```

### Read AGENTS.md first

Every collection links its `AGENTS.md` with `rel: agents` and its `README.md` with `rel: describedby`. Read `AGENTS.md` before you write a query. It lists the join keys, the coordinate system, the useful aggregations, and the data quality traps. The README documents the schema and the provenance.

```bash
COLL=$BASE/collection-id
curl -s $COLL/collection.json \
  | jq -r '.links[] | select(.rel=="agents" or .rel=="describedby") | .href'
curl -s $COLL/AGENTS.md
```

### Read collection.json

```bash
curl -s $COLL/collection.json | jq '{
  id, title, license, updated,
  spec: [.stac_extensions[] | select(test("portolan-sdi.org/portolan"))],
  bbox: .extent.spatial.bbox,
  time: .extent.temporal.interval,
  providers: [.providers[] | {name, roles}],
  via: [.links[] | select(.rel=="via" or .rel=="canonical") | .href],
  pmtiles: [.links[] | select(.rel=="pmtiles") | {href, layers: .["pmtiles:layers"]}],
  assets: (.assets | to_entries | map({key, href: .value.href, type: .value.type, roles: .value.roles})),
  glob: .["partition:glob"],
  columns: [.["table:columns"][]? | {name, type}]
}'
```

Each field reports the following:

- `stac_extensions` contains `https://schemas.portolan-sdi.org/portolan/v0.3.0/schema.json`. That URI is the only signal of the specification version (PORTO-CORE-006).
- `license` is an SPDX identifier, or `other` with a `rel: license` link (PORTO-CORE-058, PORTO-CORE-059). Report it before you redistribute anything.
- `providers` lists at least one `producer` and exactly one `host`, last (PORTO-CORE-047). When the producer and the host are the same organization, the catalog is official. When they differ, the catalog is a mirror.
- A mirror has a `via` link (`text/html`) to the original source (PORTO-CORE-053). It has a `canonical` link when the source publishes its own STAC (PORTO-CORE-054). It sets top-level `updated` to the last sync time (PORTO-CORE-057). Compare `updated` with the source when freshness matters.
- `table:columns` documents the columns with names, types, and descriptions. Read it before `DESCRIBE`.
- `partition:glob` is present only on a partitioned collection. See Step 4.

### Find assets by role

An asset key means nothing. Filter on `roles` (PORTO-CORE-027). Each asset has a `type` and at least one role (PORTO-CORE-025).

| Role | What it is | Media type |
|---|---|---|
| `data` | The primary GeoParquet, Parquet, or COG | `application/vnd.apache.parquet` or `image/tiff; application=geotiff; profile=cloud-optimized` |
| `collection-mirror` | `items.parquet`, a stac-geoparquet copy of the items | `application/vnd.apache.parquet` |
| `style` | A MapLibre GL style. One also has the `default` role. | `application/vnd.mapbox.style+json` |
| `visual` | The PMTiles file, when it is also a distribution asset | `application/vnd.pmtiles` |
| `thumbnail` | Preview image | `image/png`, `image/jpeg`, or `image/webp` |
| `source` | The upstream original a mirror converted from | Any |

```bash
curl -s $COLL/collection.json \
  | jq -r '.assets | to_entries[] | select(.value.roles | index("data")) | .value.href'
```

Hrefs are relative to the file that holds them. An absolute asset href should use `https` (PORTO-CORE-023). A non-HTTPS absolute href needs an HTTPS alternate for the same data (PORTO-CORE-087). An asset may add an `s3://` or `gs://` URL under `alternate` (PORTO-CORE-024). Use the `https` href with DuckDB unless you have bucket credentials. Do not rewrite an `https` URL into `s3://` by hand.

### Asset hrefs and access paths

- A single-file vector, tabular, or single-COG collection puts its `data` asset on the collection (PORTO-CORE-017).
- A raster collection with several scenes puts one COG on each item. Items live at `{item_id}/{item_id}.json`. The collection should also publish `items.parquet` with the `collection-mirror` role (PORTO-FMT-040, PORTO-FMT-041). Query that file to find scenes instead of fetching every item JSON.
- A partitioned vector collection puts its files behind `partition:glob` (PORTO-FMT-064). It may also list partitions as items.
- A tabular collection is a Parquet `data` asset with no geometry column (PORTO-FMT-034). Its `extent.spatial.bbox` is the area the table refers to, not a footprint. When geometry and attributes live in separate files, the README documents the join columns and includes a working join example (PORTO-FMT-038). Copy that example.

## Step 3: Query vectors and tables with DuckDB

```sql
INSTALL spatial; LOAD spatial;
INSTALL httpfs; LOAD httpfs;
SET geometry_always_xy = true;  -- read x as longitude in every function
```

### Explore before you query

```sql
-- Schema. Compare with table:columns.
DESCRIBE SELECT * FROM read_parquet('https://.../data.parquet') LIMIT 0;

-- Row count. Reads the footer only.
SELECT count(*) FROM read_parquet('https://.../data.parquet');

-- Always LIMIT during exploration.
SELECT * FROM read_parquet('https://.../data.parquet') LIMIT 10;

-- Sample values for a column.
SELECT DISTINCT column_name FROM read_parquet('https://.../data.parquet') LIMIT 20;
```

The first rows of a file are not a random sample. Portolan files are in spatial order, so the first rows come from one area. In a file of all US counties, the first 200 rows cover only 10 states and territories, and 78 of the rows are in Puerto Rico. To see the range of a column, query that column over the whole file.

Before a query on a large file, find out which columns hold the bytes. This query reads the footer only:

```sql
SELECT path_in_schema AS column_name,
       round(sum(total_compressed_size) / 1e6, 1) AS mb,
       count(DISTINCT row_group_id) AS row_groups
FROM parquet_metadata('https://.../data.parquet')
GROUP BY column_name ORDER BY mb DESC;
```

The geometry is often most of the file. In the US counties file it takes 12.6 of 13.8 MB, so a query that names its columns and leaves the geometry out reads very little. That file has only one row group, so a filter cannot skip anything, and the choice of columns is what makes the query cheap.

### Find out what one row represents

Do this before you count or sum. Look in `AGENTS.md` for what one row stands for and which columns identify it. If the guide does not say, compare the number of rows with the number of distinct keys:

```sql
SELECT count(*) AS row_count, count(DISTINCT geoid) AS counties
FROM read_parquet('https://.../county-trends.parquet');
```

The US Census county trends table has 6,470 rows for 3,235 counties, because each county has one row for each of two periods. `sum(population)` over the whole table gives 662,588,733, which counts everyone about twice. The population is the sum for one period:

```sql
SELECT period, sum(population) AS population
FROM read_parquet('https://.../county-trends.parquet')
GROUP BY period ORDER BY period;
-- 2015-2019: 324,431,925. 2020-2024: 338,156,808.
```

Also check what a zero, a null, and a special value such as `-999` mean in the columns you use. When you group by a category, report how many rows have no category.

### Use the file layout

Portolan GeoParquet follows rules that make remote queries cheap:

- Rows are spatially ordered (PORTO-FMT-006). Hilbert order is common, but it is one scheme among several. Do not assume a specific curve.
- Each file has per-row-group spatial statistics (PORTO-FMT-007). A GeoParquet 1.1 file has a `bbox` covering column with min and max statistics. A GeoParquet 2.x file may have native geometry statistics and no `bbox` column. Check `DESCRIBE` before you reference `bbox`.
- Row groups hold at most 150,000 rows (PORTO-FMT-009). A spatial or attribute filter skips whole groups from metadata.
- Files are compressed, `zstd` by default.

When a `bbox` column exists, filter on it and on the exact geometry together:

```sql
-- Features that touch the window: west 5.0, south 52.0, east 6.0, north 53.0.
SELECT * FROM read_parquet('https://.../data.parquet')
WHERE bbox.xmin <= 6.0 AND bbox.xmax >= 5.0
  AND bbox.ymin <= 53.0 AND bbox.ymax >= 52.0
  AND ST_Intersects(geometry, ST_MakeEnvelope(5.0, 52.0, 6.0, 53.0));
```

The four `bbox` conditions skip row groups without parsing any geometry. They keep every feature whose box overlaps the window, including one that crosses an edge or covers the whole window. Compare each minimum with the opposite edge of the window: `xmin` with east, and `xmax` with west. The conditions also keep a few features whose box overlaps the window but whose shape does not. `ST_Intersects` removes those.

A different question needs a different filter. This one keeps only features that lie entirely inside the window, and drops every feature that crosses an edge:

```sql
-- Only features entirely inside the window.
SELECT * FROM read_parquet('https://.../data.parquet')
WHERE bbox.xmin >= 5.0 AND bbox.xmax <= 6.0
  AND bbox.ymin >= 52.0 AND bbox.ymax <= 53.0;
```

The window must be in the coordinate system of the data. Without a `bbox` column, use `ST_Intersects` alone. DuckDB still skips row groups on native statistics where the file has them.

To see how much a filter skipped, put `EXPLAIN ANALYZE` in front of the query. The Parquet scan prints the filters that reached the file and a line such as `Row Groups Scanned: 1 / 49`.

Keep integer ids above 2^53 as text when you pass them through JavaScript or a CSV file, because both can round them.

### Answer spatial questions

Three mistakes give a wrong number and no error:

- **Coordinate system.** Check the CRS of every table in the query, in `DESCRIBE` or in the collection metadata. Tables in different systems do not match. An area in EPSG:4326 is in square degrees, and an area in EPSG:3857 can be more than 60 percent too large.
- **Axis order.** Some DuckDB functions read the first coordinate as the latitude unless you run `SET geometry_always_xy = true;`, as at the start of this step.
- **Assignment rule.** "The counties in Colorado" is 92 counties if touching the border counts, and 64 if most of the county must be inside. State the rule you used.

[reference/spatial-queries.md](reference/spatial-queries.md) has the recipes: areas, distances, coordinate systems, assignment of features to zones, nearest features, overlapping shapes, and invalid geometry.

### Join collections

Collections in one catalog share a base URL, so a join across them is one query. Read each collection's `AGENTS.md` for the join key first. An attribute join on a documented key runs faster than a spatial join.

A join that runs without an error can still match nothing, or match one row several times. Count the matched rows on both sides before you use the result. [reference/joins.md](reference/joins.md) has the query and explains how to read it.

Large spatial joins are slow. Filter each side with a WHERE clause or a bbox pass first, as in [this example](reference/spatial-queries.md#join-on-location-inside-a-window). Materialize a filtered subset with `CREATE TABLE subset AS SELECT ...`, then join the subset.

### Use survey estimates and compare editions

A column that ends in `_moe` holds a margin of error, and one that ends in `_cv` holds a coefficient of variation. The value beside it is an estimate from a survey. Read [reference/statistics.md](reference/statistics.md) before you rank such values, compare them with a threshold, or add them up. Read it also before you compare two editions of any dataset, because boundaries and definitions change between them.

### Read with GeoPandas

Open the file with `fsspec` first. GeoPandas can then fetch only the columns and the area that you ask for. Some GeoPandas versions fail when you pass the URL itself. Install `geopandas`, `pyarrow`, `fsspec`, and `aiohttp`.

```python
import fsspec
import geopandas as gpd

url = "https://.../counties.parquet"
with fsspec.open(url) as f:
    counties = gpd.read_parquet(
        f,
        columns=["geoid", "geometry"],
        bbox=(-109.06, 36.99, -102.04, 41.01),  # west, south, east, north
    )
```

`bbox` keeps every feature whose box overlaps the window. Test the exact shape afterwards with `counties[counties.intersects(window)]`. Use DuckDB instead when you filter on attributes or combine several files.

### Export

```sql
COPY (SELECT * FROM read_parquet('https://.../data.parquet') WHERE ...)
TO 'subset.parquet' (FORMAT PARQUET, COMPRESSION ZSTD);

COPY (SELECT * FROM read_parquet('https://.../data.parquet') WHERE ...)
TO 'subset.geojson' WITH (FORMAT GDAL, DRIVER 'GeoJSON');
```

For other formats use `ogr2ogr`. It reads remote files through `/vsicurl/https://...`, `/vsis3/bucket/...`, and `/vsigs/bucket/...`. `gpio inspect data.parquet` and `gpio inspect stats data.parquet` summarize a file without SQL. `gpio check all data.parquet` reports whether a file follows the layout rules above.

## Step 4: partitioned collections

A collection with `partition:glob` spreads its rows over several files. The glob reads all of them as one table. Copy it as written. Do not build your own pattern from the asset hrefs, because the scheme determines the directory layout.

The glob must be an absolute URL that clients can list (PORTO-FMT-064). Use `s3://`, `gs://`, or `az://` (PORTO-FMT-075). DuckDB cannot expand an `https` glob, because a web server gives no list of its files.

### Read a public S3 glob

This works without an account. It is the setup for a catalog on Source Cooperative, whose globs start with `s3://us-west-2.opendata.source.coop/`:

```sql
CREATE SECRET public_s3 (
  TYPE s3, PROVIDER config, KEY_ID '', SECRET '',
  REGION 'us-west-2', URL_STYLE 'path', ENDPOINT 's3.us-west-2.amazonaws.com'
);

-- Copy partition:glob from collection.json.
SELECT country, count(*) AS row_count
FROM read_parquet(
  's3://us-west-2.opendata.source.coop/nlebovits/microsoft-ml-road-detections/road-detections/by_country/country=*/*.parquet',
  hive_partitioning = true
)
GROUP BY country ORDER BY row_count DESC;
```

Take the region from the bucket name or from `AGENTS.md`, and use it in both places in the secret. These errors point at this setup:

| What you see | Cause | Fix |
|---|---|---|
| A certificate or TLS error | The bucket name has dots in it, and the default address puts the name in the host | `URL_STYLE 'path'` and an `ENDPOINT` |
| The query hangs, or an error names `169.254.169.254` | A tool looks for AWS credentials that do not exist | In DuckDB, `PROVIDER config` with an empty key and secret |
| 403 from S3, although the data is public | The tool sent old credentials, or credentials for another account | In DuckDB, the empty key and secret above. With the aws CLI, `--no-sign-request` |
| 403 from an `https` address in a Python script, but not in a browser | Some servers refuse the default `User-Agent` of `urllib` | Send your own `User-Agent` header |
| 404 on a path with `*` in it | The glob starts with `https` | Use the published `s3://` glob |

### Read a public Google Cloud Storage glob

```sql
CREATE SECRET (TYPE gcs);
SELECT count(*) FROM read_parquet(
  'gs://bucket/catalog/collection/quadkey_prefix=*/*.parquet'
);
```

### Work with the partitions

Explore one partition before you read them all. Replace the first `*` in the glob with one value, such as `country=NLD/*.parquet`.

The partition key can be missing from the files, because it is only in the path. `hive_partitioning = true` adds it as a column, and a filter on that column skips the other files. Every partition file has the same schema (PORTO-FMT-021). When you read files of different editions or collections together, add `union_by_name = true` to match columns by name, and `filename = true` to keep where each row came from.

### Read exact files when you cannot list

When the collection has no usable glob, or your network blocks the bucket, take the exact file URLs from the items. A collection with `items.parquet` has one row for each item, with its bbox and its assets. Pass the URLs as a list:

```sql
SELECT count(*) FROM read_parquet([
  'https://.../country=NLD/part-0.parquet',
  'https://.../country=BEL/part-0.parquet'
], hive_partitioning = true);
```

For a private bucket, put your key and secret in `CREATE SECRET`.

## Step 5: read rasters

One COG is a collection `data` asset. A multi-scene collection has one item per scene. Query `items.parquet` (role `collection-mirror`) with DuckDB to select scenes by bbox or datetime, then open the COG href from the chosen rows.

Each band of a Portolan COG has an embedded minimum, maximum, mean, and standard deviation (PORTO-FMT-027). They are in the leading header block, so one range request returns them. Read them from the tags. Do not compute statistics from pixels.

```python
import rasterio

with rasterio.open("https://example.com/catalog/collection/scene.tif") as src:
    print(src.crs, src.bounds, src.res, src.count, src.nodata)
    for band in range(1, src.count + 1):
        print(band, src.tags(band))  # STATISTICS_MINIMUM, _MAXIMUM, _MEAN, _STDDEV
```

Read windows, not whole files. `rioxarray.open_rasterio(url)` is lazy. `da.isel(x=slice(0, 512), y=slice(0, 512)).compute()` fetches only the tiles that window touches. Use `src.overviews(1)` and a decimated read for a whole-extent preview.

Before you compare two rasters, average one, or combine one with a table, read [reference/rasters.md](reference/rasters.md). It has a check that the pixels line up, a check for pixels that you must leave out, and a complete example that finds a scene in `items.parquet` and reads part of its COG.

For a job that reads many remote files, set the [GDAL options for remote reads](../portolan-bootstrap/reference/rasters.md#gdal-settings-for-remote-reads) first.

For conversion, `gdal_translate` and `gdalwarp` read the same `/vsicurl/` URLs as `ogr2ogr`. Point cloud support is not yet defined in the specification (PORTO-FMT-039). Do not promise COPC support.

## Step 6: visualize

Use MapLibre GL JS with the PMTiles protocol. Do not export GeoJSON or inline data for a web map. The collection already provides tiles built for the browser.

### Find the tiles

PMTiles is a collection-level link with `rel: pmtiles` and type `application/vnd.pmtiles` (PORTO-FMT-011). Its `pmtiles:layers` array names the layers a client shows by default (PORTO-FMT-012). Those names are the `source-layer` values for MapLibre. Do not guess the layer name from the file name. An asset with the `visual` role may use the same file when the publisher also offers it for download.

```bash
curl -s $COLL/collection.json \
  | jq '.links[] | select(.rel=="pmtiles") | {href, layers: .["pmtiles:layers"]}'
```

`pmtiles show data.pmtiles --metadata` prints the full layer list from a local or remote archive.

### Read tiles that change with the zoom

Some tiles show grid cells at low zoom and features at high zoom. Two neighbouring tiles can both hold the same cell, so count each cell identifier once. Layers declare whole zoom levels. Pick the layer from the whole number below the current zoom, with `Math.floor(map.getZoom())`.

A 64-bit cell identifier loses digits when JavaScript reads it from a tile as a number. Compare identifiers as text. When a file has an `h3_res` column, filter on one resolution before you add anything up. Otherwise you count every feature once for each resolution.

### Use the published style

A collection with PMTiles has at least one style asset (PORTO-FMT-014). Filter assets on the `style` role (PORTO-CORE-069). When there are several, exactly one also has the `default` role (PORTO-CORE-070). Each style is a complete MapLibre GL style, version 8, with media type `application/vnd.mapbox.style+json` (PORTO-FMT-015). Its `sources.data.url` is a path relative to the `styles/` directory, usually `../{name}.pmtiles`. Resolve it against the style URL before you load it.

```bash
curl -s $COLL/collection.json \
  | jq '.assets | to_entries[] | select(.value.roles | index("style")) | {key, href: .value.href, roles: .value.roles}'
```

Reference files in this skill:

- `reference/style-default.json` shows the structure of a published style.
- `reference/map-style.html` loads a style asset and resolves its PMTiles URL. It also switches between styles.
- `reference/map-inline.html` builds a style inline when the collection provides none. It takes the PMTiles URL and the `source-layer` from the `rel: pmtiles` link.
- `reference/map-multi.js` draws two collections on one map.

Read the published style even when you build your own map. It has the right `source-layer`, a palette matched to the attribute values, and the `match` and `filter` expressions that show which values exist.

### Data-Driven Styling

MapLibre expressions style by attribute:

```javascript
"fill-color": ["match", ["get", "category"], "residential", "#4361ee", "commercial", "#e63946", "#999999"]
"fill-opacity": ["interpolate", ["linear"], ["get", "value"], 0, 0.1, 100, 0.9]
"filter": ["==", ["get", "status"], "active"]
```

Use deck.gl only for 3D extrusion or analytical overlays that MapLibre cannot draw. Its `MVTLayer` reads the same PMTiles file. For a COG on a web map you need a tile server. Rendering rasters in the browser is out of scope for this skill.

## Workflow: Answer a question about a catalog

1. For an inventory across catalogs, read the registry's versioned exports first. Otherwise open the known collection or follow only relevant catalog branches.
2. Read the `AGENTS.md` of each relevant collection.
3. Read `collection.json`. Note the license, the providers, `updated`, `table:columns`, and `partition:glob`.
4. Pick the `data` asset by role, or copy `partition:glob`, or query `items.parquet`.
5. Explore with `DESCRIBE`, `count(*)`, and `LIMIT 10`. Find out what one row represents before you count or sum.
6. Answer with one DuckDB query. Filter before you join. After a join, count the matched rows on both sides.
7. For a map, use the `rel: pmtiles` link and the `default` style asset.
8. State the rules you applied, such as which features count as inside an area. Report the license and, for a mirror, the `via` source and the `updated` time.

## Troubleshooting

**403 or 404 on a data URL.** Confirm the href resolves against the file that holds it, not against the catalog root. A private bucket needs credentials. Do not turn an `https` href into `s3://` by hand.

**Glob returns nothing or errors.** Follow the table in [Read a public S3 glob](#read-a-public-s3-glob).

**Column not found.** Column names are case sensitive. Read `table:columns` and `DESCRIBE`. The geometry column is usually `geometry`, but confirm it. A file without a `bbox` column is GeoParquet 2.x with native statistics.

**Wrong units or an impossible distance.** Check the CRS and the axis order, as in [reference/spatial-queries.md](reference/spatial-queries.md).

**Empty map.** The `source-layer` does not match `pmtiles:layers`, or the style's relative `pmtiles://` URL was not resolved against the style file's URL.

**Slow query.** Add `LIMIT`. Filter on `bbox` or an attribute before a spatial predicate. Query one partition first. Check `file:size` on the asset before a full scan.

**Memory pressure.** DuckDB streams. For GeoPandas, pass `columns=` and `bbox=`. For rasters, read windows.
