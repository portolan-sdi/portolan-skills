# Sources that the publisher edits in place

The publisher changes rows in a live service, such as an ArcGIS layer or a GeoNode dataset. The service shows the current rows only. [phl-housing-demo](https://github.com/nlebovits/phl-housing-demo) and [pergamino-ide-catalog](https://github.com/nlebovits/pergamino-ide-catalog) follow this design. Each has a `docs/refresh.md` that explains every step and every failure.

## Steps in each run

The script walks every collection in a source list (`tools/sources.json` in both reference catalogs):

1. **Probe** the source. One request reads the time of the last edit, and one reads the row count. See [source-signals.md](source-signals.md).
2. **Decide** whether the collection is due. See [Due collections](#due-collections). Most runs extract nothing. Publish the new `updated` value for every collection that the probe reached, also when it is not due. [Dates in the metadata](../SKILL.md#dates-in-the-metadata) gives the rule.
3. **Extract** the due collection to a scratch directory. Repair invalid geometries and sort the rows on a Hilbert curve. Read the row count before and after the extract. When the two differ, the publisher edited during the extract. Discard it, and let the next run retry.
4. **Compare** an order-independent hash of every row with the current version. Equal rows mean the source touched nothing that matters. Publish no new version, only the new `updated` value from step 2. See [Skip versions that change nothing](#skip-versions-that-change-nothing).
5. **Check the styles** against the new rows. A styled column that is gone, a category that held rows and now holds none, or a new value with no category holds the collection back. The `portolan-styles` skill explains [why every legend entry must match the data](../../portolan-styles/SKILL.md#the-legend-rule).
6. **Archive** the outgoing current file. Download it from the bucket, check it against the `file:checksum` in `collection.json`, and stage it as an earlier version. See [Versions](#versions).
7. **Record** the new version in `collection.json`, write the new GeoParquet and PMTiles, and render a new thumbnail. pergamino-ide-catalog renders with chiitiler, the renderer that the `portolan-thumbnails` skill documents. A render that fails the blank check keeps the previous image.
8. **Gate** the result with the same checks CI runs on a pull request. The `git-backed-catalog` skill covers [the documented-query checks](../../git-backed-catalog/SKILL.md#test-the-documented-queries-and-claims).
9. **Publish** the archives first and the new data next. Upload the metadata last. Then run every documented query against the bucket.
10. **Commit** the published metadata to the default branch from a separate job.

A collection that fails at any step rolls back. Its folder and its staged files return to their state before the run. The other collections still publish. The job then fails and opens an issue, or comments on the open one.

## Due collections

A collection is due when both conditions hold:

* The edit signal moved past the current version, or past the last check that changed nothing.
* At least `min_days` have passed since the current version.

`min_days` stops a layer that the publisher touches every day from producing a version every day. Take it from the cadence the publisher states. A publisher who edits daily but states a weekly cadence gets weekly versions. Use 7 when the publisher states nothing. Record the source of each value, because the version history later shows the real cadence and the value should follow it.

pergamino-ide-catalog maps GeoNode's `maintenance_frequency`, an ISO 19115 code, like this:

| `maintenance_frequency` | `min_days` |
|---|---|
| `continual`, `daily`, `weekly`, `asNeeded`, `irregular`, `notPlanned`, `unknown` | 7 |
| `fortnightly` | 14 |
| `monthly` and longer | 28 |

phl-housing-demo sets each value by hand in `tools/sources.json`, next to the stated cadence and the URL of the page that states it (`frequency_source`). Its one "as needed" layer gets a `min_days` of 1, not 7. The catalogs disagree on "as needed". Choose per layer, and record the reason next to the value.

The first version of a collection is always due. With the force flag, a run ignores both conditions. It still publishes nothing when the rows hash the same.

## Skip versions that change nothing

An edit signal says the source was saved, not that the rows changed. Hash the rows to find out. The hash must ignore row order, because a service can return the same rows in a different order. It must also give one value for two repairs of the same geometry. Normalize geometry before you hash it. Both reference catalogs use DuckDB with the spatial extension:

```sql
SELECT sum(hash(t)::HUGEINT)::VARCHAR || ':' || count(*)
FROM (
  SELECT * REPLACE (ST_AsWKB(ST_Normalize(geometry)) AS geometry)
  FROM read_parquet('data.parquet')
) AS t;
```

A sum of per-row hashes ignores order. An XOR of the same hashes would also ignore order, but a duplicated row would cancel itself out. The normalization matters in practice. In phl-housing-demo, 29 repaired rows in one layer made an unchanged source look changed until the hash normalized geometry. Store the hash on the version asset, and compare the new extract against it.

Once a month, run the job with the force flag. An edit that changes neither the edit signal nor the row count shows up only in the hash.

## Versions

Portolan has no settled model for earlier versions of collection data yet. [portolan-spec#298](https://github.com/portolan-sdi/portolan-spec/issues/298) and [portolan-cli#1131](https://github.com/portolan-sdi/portolan-cli/issues/1131) track the decision. Until then, both reference catalogs use one layout, which they write with their own scripts:

| Path | Content | Changes |
|---|---|---|
| `<coll>/<coll>.parquet` | The current version | Every new version |
| `<coll>/<coll>.pmtiles` | Tiles for the current version | Every new version |
| `<coll>/versions/<version>.parquet` | An earlier version | Never |
| `<coll>/collection.json` | One asset per version | Every new version |

The asset named after the collection is the current version. Its URL never changes. Each earlier version is an asset named `version-<version>` with the role `archive`. The version label is the UTC date of the extract, and a second forced run on one day gets `<date>-2`.

Never overwrite an object under `versions/`, and upload every archive before you replace any current file. With that order, a failed upload cannot lose the only copy of a version. A checksum mismatch on the archived file means that another process wrote to the bucket, and you must find that process before you continue.

When you set up automated updates, report what the layout cost you on #1131. The maintainers use that issue to choose the Portolan model.
