# Choose the mirror path

Do this during research, before you download or convert anything. First find out whether someone already publishes the data in a usable form. Then decide whether the catalog points to the publisher's files or holds its own copies.

## Look for an existing copy

A project once converted 25.8 million road records, and then set the work aside because a better and current source already existed. Search these places by the name of the dataset, by the DOI of the data, and by the DOI of the paper that describes it:

- the [Portolan registry](https://github.com/portolan-sdi/portolan-registry#catalog-index), which publishes one index of the collections in every registered catalog
- [Source Cooperative](https://source.coop)
- the publisher's own cloud bucket or STAC catalog

Download the index and keep its hash, so that your notes say which edition you searched:

```bash
curl -fsSL -O https://registry.portolan-sdi.org/v0.1/collections.parquet
sha256sum collections.parquet
```

Then search it with DuckDB by title, DOI, and producer. The index holds DOIs in lowercase, with no `https://doi.org/` in front:

```sql
SELECT "portolan_registry:id" AS catalog, title, href, doi, producers
FROM 'collections.parquet'
WHERE title ILIKE '%land cover%'
   OR doi = '10.0000/example'
   OR list_contains(publication_dois, '10.0000/example-paper')
   OR list_contains(producers, 'City of Example');
```

Record the search in your research notes, and show it at the research checkpoint:

```yaml
existing_copies:
  searched:
    - place: Portolan registry, collections.parquet
      terms: ["land cover", "10.0000/example", "City of Example"]
      date: 2026-12-29
      snapshot_sha256: "the hash that the command printed"
      result: no match
  alternatives:
    - source: https://example.org/roads
      relation: newer edition from the same producer
      caveat: covers the national network only
```

A search with no match does not prove that no mirror exists. The index covers registered catalogs only, many of them declare no DOI, and a catalog can use another name or another language.

An alternative is not an equivalent. Compare the exact edition, the area, the columns, and the terms before you write down the relation. When you compared only a sample, say so. When a current copy already meets the user's need, recommend that the user points to it, and put the effort into data that has no usable copy.

If you use citation counts to choose what to publish, use them only with access and licence, and never alone. Take the highest count among the reviewed papers of a dataset. Do not add the counts together, because papers cite each other. Keep the citations of the data's own DOI apart from the citations of the paper.

## Compare the bulk export with the service

A bulk export can cover less than the service it comes from. Before you use an export, compare its area, its dates, and its row count with the service on some samples. [Compare an export with its service](build-checks.md#compare-an-export-with-its-service) shows how to count.

## Probe the upstream files

Prefer references to existing COGs, GeoParquet, and assets discovered through upstream STAC. Reuse published overviews or virtual references before building a mosaic, composite, or new resolution. A preview alone does not justify a full-resolution rebuild. Compute only the missing preview assets when the upstream data already serves the catalog's needs.

A metadata-only mirror points its `data` assets at the upstream copy. A full mirror contains spec-compliant copies that you host. The Data Storage requirements apply to servers that host the catalog's own assets. They do not apply to upstream servers, and a validator MUST NOT require upstream servers to meet them (PORTO-CORE-073). A weak upstream limits what clients can do with that copy. It does not make the catalog non-conformant.

So the probe measures capability. Run it on representative assets:

```bash
bash "$SKILL/scripts/probe-upstream.sh" "$ASSET_URL"
```

`SKILL` is the directory of the `portolan-bootstrap` skill. The script follows redirects, and prints PASS or FAIL for each capability with the header that decided it. It exits with 1 when a capability is missing, and with 2 when it could not read the file at all. The [Data Storage](https://github.com/portolan-sdi/portolan-spec/blob/v0.3.0/specs/portolan/core.md#data-storage) section of the specification lists the headers.

For an archive, run `unzip -v` and distinguish bare files, stored members, and compressed members. A compressed member blocks selective reads of its inner file. For a GeoTIFF, run `gdalinfo` against `/vsicurl/$ASSET_URL` with `GDAL_DISABLE_READDIR_ON_OPEN=EMPTY_DIR` and check tile blocks, overviews, and `LAYOUT=COG`.

Record observed values in a table. Put size, time, and maintenance estimates in a separate table. Then choose:

* Metadata-only mirror when the upstream copy is cloud-native and the probes show range and CORS support. Clients get the full capability set with no hosted bytes.
* Full mirror when the upstream copy is not cloud-native, or when the probes show a limit the users of this catalog will hit. Estimate recurring checks, refreshes, storage, transfer, and conversion.

When a small upstream change would remove the need for hosted copies, offer an optional `upstream-gaps.md` report. Do not block publication on it.

When an upstream asset fails a range or CORS probe, choose the full mirror for that asset. The catalog remains conformant either way.

## Report the gaps upstream

When you write `upstream-gaps.md`, give a measurement for each gap, and rank the changes by how much each one would help. Put first the change that would make the mirror unnecessary. Link the report from the description of the catalog, so that the publisher can find it.

## Special cases

- **The upstream bucket is requester-pays.** Readers without an account cannot open its files. Point the assets at a public mirror of the bucket when one exists. Add a `via` link to the authoritative source and an `alternate` link to the bucket, and state the difference in version.
- **Every archive repeats the same document**, such as a readme or a licence. Compare the copies byte by byte, and then publish one copy for the collection.
