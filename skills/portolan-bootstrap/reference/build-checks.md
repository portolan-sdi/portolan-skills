# Check the build before you upload

A first build has no earlier version to compare with, so compare it with the source. These checks find rows that were lost, counted twice, or changed during conversion. Validation does not find them.

## Which failures stop the build

| Stop the build | Count it and report it |
|---|---|
| The row count differs from the source | A code has no label in the publisher's code list |
| A key is empty or used twice | The same feature appears in two partitions under different ids |
| A total differs from the total that the publisher prints | A fault that was already in the source |
| A child area has no parent, such as a tract with no county | A row that the build left out on purpose, with the reason |
| A partition is missing rows or has extra rows | |

Write each reported fault in `known_issues`, as [Known issues](../../enrich-metadata/SKILL.md#known-issues) describes. Name the faults of the source one by one. Do not repair them without a note.

## Run the checks and keep the result

Put the checks in one SQL file that the build runs after conversion. This template compares a table of tracts with its source file, a table of counties, and a population total from the publisher's own report. The build stops when a required check fails, and the result stays in `build-checks.json`:

```sql
-- build-checks.sql
CREATE TABLE checks AS
SELECT 'row count equals the source' AS name, true AS required,
  (SELECT count(*) FROM 'source/tracts.parquet') AS expected,
  (SELECT count(*) FROM 'tracts.parquet') AS found,
  'rows in the downloaded file' AS basis
UNION ALL SELECT 'key is present and unique', true,
  (SELECT count(*) FROM 'tracts.parquet'),
  (SELECT count(DISTINCT geoid) FROM 'tracts.parquet'),
  'distinct geoid'
UNION ALL SELECT 'tracts with no county', true, 0,
  (SELECT count(*) FROM 'tracts.parquet' t
   ANTI JOIN 'counties.parquet' c ON c.geoid = t.county_geoid),
  'join on county_geoid'
UNION ALL SELECT 'population equals the published total', true, 1000,
  (SELECT sum(population) FROM 'tracts.parquet'),
  'https://example.gov/report.pdf, table 1, read 2026-12-29'
UNION ALL SELECT 'rows with an unknown land-use code', false, 0,
  (SELECT count(*) FROM 'tracts.parquet' t
   ANTI JOIN 'land_use_codes.csv' c ON c.code = t.land_use),
  'code list of 2025';

COPY (SELECT *, expected = found AS passed, today() AS checked_on FROM checks)
  TO 'build-checks.json' (ARRAY true);

SELECT CASE WHEN count(*) > 0
  THEN error('failed: ' || string_agg(name, ', ')) END
FROM checks WHERE required AND expected IS DISTINCT FROM found;
```

```bash
duckdb -bail -f build-checks.sql
```

Commit `build-checks.json` with each release, and generate the counts in the documentation from it. Name every check for what it tests. A check of population says nothing about income, and a check of one state says nothing about the others. When several collections share one method, test the method once, link to that result, and say which checks ran on each collection itself.

At least one total must come from outside the files that you converted, such as a printed table or a figure on the publisher's page. A total that you calculated from the same file only shows that your copy is complete.

## Partitions

**Every feature in exactly one partition.** Assign each whole feature to one partition, and never cut it at the edge. This query returns the ids that were lost or written twice:

```sql
WITH s AS (SELECT id, count(*) AS n FROM 'source.parquet' GROUP BY id),
  p AS (SELECT id, count(*) AS n FROM read_parquet('parts/**/*.parquet') GROUP BY id)
SELECT coalesce(s.id, p.id) AS id,
  coalesce(s.n, 0) AS in_source, coalesce(p.n, 0) AS in_partitions
FROM s FULL JOIN p ON s.id = p.id
WHERE s.n IS DISTINCT FROM p.n
ORDER BY id;
```

**The same feature under two ids.** When the source was delivered in tiles, a feature at the edge can be in two tiles with different ids. A check of the keys does not find it. This query compares shapes from different partitions, and returns pairs that share more than half of the smaller one. Run it on the features near the edges, because it compares every pair that touches:

```sql
LOAD spatial;
SELECT a.id AS id_a, b.id AS id_b,
  round(ST_Area(ST_Intersection(a.geometry, b.geometry))
    / least(ST_Area(a.geometry), ST_Area(b.geometry)), 3) AS overlap
FROM edge_features a
JOIN edge_features b
  ON a.part < b.part AND ST_Intersects(a.geometry, b.geometry)
WHERE ST_Area(ST_Intersection(a.geometry, b.geometry))
  > 0.5 * least(ST_Area(a.geometry), ST_Area(b.geometry));
```

When the tiles of the source overlap, give each feature to the tile that contains a point inside it (`ST_PointOnSurface`), and keep one copy. Publish the number of copies that you removed.

## The index of items

`items.parquet` must have one row for each item. This query returns the ids that are in only one of the two, or more than once in the index:

```sql
WITH i AS (SELECT id FROM read_json('scenes/*/*.json', columns = {id: 'VARCHAR'})),
  p AS (SELECT id, count(*) AS n FROM 'scenes/items.parquet' GROUP BY id)
SELECT i.id AS item, p.id AS row_in_index, p.n
FROM i FULL JOIN p ON i.id = p.id
WHERE p.n IS DISTINCT FROM 1 OR i.id IS NULL;
```

When it returns a row, make the index again with `portolan stac-geoparquet`.

## Compare an export with its service

A bulk export can be older than the service, or can stop at a row limit. Ask the service for its count with the same filter as the export. For ArcGIS:

```bash
curl -fsS "$LAYER_URL/query?where=1%3D1&returnCountOnly=true&f=json"
```

For WFS 2.0, `resultType=hits` returns `numberMatched`. For Socrata, use `$select=count(*)`. Record the count and the time of the request, because a live service can change between the two reads.

## Check the extent

Check the bbox with a query, because one stray row is invisible at full extent and moves the whole frame:

```sql
SELECT count(*)
FROM read_parquet('data.parquet')
WHERE NOT ST_Within(
  geometry,
  ST_MakeEnvelope(-90.4, 38.5, -90.1, 38.8)
);
```

## Check for personal data

Look for personal data in two passes. First search the column names for words such as name, owner, phone, email, and birth. Then read a few values of each match, and of every free-text column. In one catalog, the names alone flagged 41 collections, and the values cleared 38 of them. The one real finding came from the free text and from the combination of columns.

The publisher decides what to do with a finding. Ask before you leave data out. If you do leave layers out, publish the list only when the publisher agrees, and never publish the reasons, because they point to the sensitive data. Do not print sample values of these columns in the documentation.

`scan_emails.py` checks the text of the metadata. See [Personal contact details](../../enrich-metadata/SKILL.md#personal-contact-details).

## Tables that you derive

- **A layout that you read by position**, such as a fixed-width file or a spreadsheet with grouped headers. Write down the expected number of fields and the expected label of each line, and stop when they differ. A new edition then fails instead of shifting every column by one. Do not read with `ignore_errors`.
- **A column that the source does not have for an edition.** Leave the column out. A column that is empty in every row looks like missing data. Never publish a modelled value as a measurement.
- **Several tables reshaped from one workbook.** Test a relation that must hold between them, such as gain minus loss equals the change in area.
- **Totals from many input files.** Add a small test with a fixed list of input files and a total that you worked out by hand. It finds a file pattern that matches too much.
- **Vector totals from a raster.** Compare the total of each band before and after, and state the tolerance. Do not publish areas that are smaller than the cells of the source.
- **Data joined from other sources.** Publish a table with each build that says, for each source, how many rows matched, how they matched, and how many did not.
- **Modelled data.** Compare it with an independent benchmark, and say which area, years, and measures the benchmark covers.
- **A live source.** Its counts change between builds. Test what must always hold, and give the counts a permitted range around a baseline with a date.
