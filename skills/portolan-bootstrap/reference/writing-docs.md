# Write descriptions and AGENTS.md

The [documentation standards](https://github.com/portolan-sdi/portolan-spec/blob/main/specs/best-practices/documentation.md) say what each document contains. This page covers the mistakes that they do not. The README is generated from `metadata.yaml`, so its text belongs to [`enrich-metadata`](../../enrich-metadata/SKILL.md#step-4-get-approval-and-write-the-file).

## Descriptions

Every URL is a markdown link. A bare URL renders as plain text in the data browser. This includes URLs inside text copied from the source, which is where most of them come from.

```markdown
File a new service request at
https://example.gov/csb/submit        <- renders as text

File a new [service request](https://example.gov/csb/submit).
```

Mention the agent guide in the prose with an inline `[AGENTS.md](AGENTS.md)` link. A trailing "Start at the catalog agent guide" reads as boilerplate and gets skipped.

Call the browser page the "data browser" or the "interactive data page". It is not an "interactive map". It is also where a reader downloads the data. The same page shows the license, the schema, and the outbound links.

Do not link a collection description to itself.

When the catalog is on Source Cooperative, a link for a person and a link for a program have different hosts. Take both from [Addresses for readers](../../sourcecoop/SKILL.md#addresses-for-readers).

- **Describe the files that exist.** Generate the description of an item from its assets. A template that promises map tiles is wrong for each item that has only a data file.
- **Leave out the state of the project.** "Draft" and "to be published next month" stay in the text long after they stop being true. Track the work in an issue.
- **Explain internal codes.** A reader does not know what recipe `R7` is. Say what the step did.

## AGENTS.md

The CLI scaffolds a stub and never overwrites an existing file. Replacing the stub prose is your job. An unedited stub is a published defect, and validation will not catch it.

Write the join keys, the CRS and what it costs a consumer, the quirks a query will hit, and recipes that run. When a join connects a tabular dataset to the map, the join belongs here as a query someone can paste:

```sql
-- Sales joined to parcel geometry on parcel id
SELECT s.sale_price, s.sale_date, p.geometry
FROM read_parquet('sales.parquet') s
JOIN read_parquet('parcels.parquet') p
  ON s.parcel_id = p.parcel_id;
```

Every query in `AGENTS.md` must have been run against the published data. A recipe that fails on the first try is worse than no recipe.

### Say what one row is

Most wrong totals come from a wrong idea of what a row is. Give this block for each table, near the top of the file:

```markdown
## Row grain

One row is one county in one five-year period. The key is
`geoid` and `period`. Measured on 2026-12-29: 6,470 rows,
3,235 counties, 2 periods, no repeated key.

Filter on `period` before you add `population`. Without the
filter, every person is counted twice.

An empty `median_income` means that the publisher withheld
the value. It does not mean zero.
```

State these facts, each with the query that measured it: what one row is, the columns that make a row unique, the number of rows and the number of distinct things, and what zero, NULL, a missing row, and any sentinel value mean. When the publisher states a headline figure, show the query that reproduces it, or say why the table gives another number.

### Document a join

A join can lose rows without an error. Beside each join, give the result of the check in [joins.md](../../reading-portolan/reference/joins.md), with its date:

- how many rows matched on each side, and how many did not
- how many keys are empty, and whether the key repeats on either side
- which edition of each table you joined
- how you changed the key, exactly, such as `lpad(tract, 6, '0')`
- what a reader can do with the rows that have no match

When this catalog leaves out a table that the publisher's own guide joins to, name the table and link to it. The root `AGENTS.md` shows one join between collections that you ran, with its date.

### Look for traps

Check the data for these before you write the queries, and put the filter in the query itself:

- sentinel values, such as `ISO_A3 = '-99'` in Natural Earth
- rows with no geometry
- bounding boxes that cross the antimeridian and cover the whole world
- rows that count one thing twice, such as a total row beside its parts

### Write queries that a reader can trust

- Start with a small query that has a `LIMIT` or a bounding box, before one that reads the whole table.
- Match the queries to the files. Do not show a query on table columns for a collection that has only rasters.
- Take the names of columns and files from the metadata, not from memory.
- Show the result that you got, the date, and the version of the engine, so that the reader can compare.
- Write the date beside a number that you measured: "Measured on 2026-12-29". When the catalog is refreshed on a schedule, give the query and not the number.
- Mark a plan as a plan. Do not describe work that is not done as if it were done.
