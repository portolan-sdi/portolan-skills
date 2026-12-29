---
name: portolan-migrate
description: Bring an existing non-compliant catalog or published dataset into Portolan compliance without rebuilding it. Audit what is there, decide whether to patch or re-extract, repair metadata, styles and data, prove conformance, then republish and prune what went stale. Use when a catalog already exists and does not meet the spec, when a dataset was published before Portolan, or when someone says a catalog needs migrating, upgrading, or fixing.
---

<!-- drift: depends-on: portolan-cli, rashid, portolan-spec, portolan-catalog-template -->

# Portolan Migrate

Use this skill when a catalog or a published dataset already exists and must survive. It can be a catalog from an older toolchain, a folder of GeoParquet with a README, or a Source Cooperative product from before Portolan. People already use it and have written down its addresses. Bring it into compliance without breaking any of that.

When there is no catalog yet, use `portolan-bootstrap` instead.

The examples come from two migrations in August 2026: pergamino-ide-catalog, with 183 collections from a WFS service, and microsoft-ml-road-detections, one collection with 235 partitions and 12 GB.

## Principles

**Leave the data alone until a rule requires a change.** Do not download the source again, filter rows, rename columns, or change the CRS, the geometry, or the partitions because it would be tidier. When a rule does force a change, name the rule, say whether the change can be undone, and show the counts before and after:

```
files       235 -> 235
rows        256,555,010 -> 256,555,010
length      54,225,233 km -> 54,225,233 km
row groups  376 -> 2,709
max rg rows 3,593,665 -> 100,000   (PORTO-FMT-009 caps at 150,000)
bytes       11,415,256,478 -> 11,999,057,592   (+5.11%)
```

Without this table, nobody can tell a repair from damage.

**Audit before you plan.** The audit often shows that little work is needed. One audit of fourteen points found a single required change.

**The old catalog is online now.** Readers see its faults today, and its old files stay online after your upload until somebody removes them.

**Ask the publisher.** The licence, the exclusions, and what counts as sensitive are their decisions.

**Report faults where they belong.** File an issue on the tool or the specification. A workaround in this catalog helps no other catalog.

## Before You Touch Anything

To see which tools are missing, run `uv run "$SKILL/../portolan-cli/scripts/preflight.py" --skill portolan-migrate`. `SKILL` is the directory of this skill.

### Back up before you change anything

```bash
BK=~/backups/<catalog>-premigration-<YYYYMMDD>
rsync -a \
  --exclude='.git/' --exclude='.venv/' \
  --exclude='.env*' --exclude='.claude/' \
  "$SRC/" "$BK/tree/"
diff -r -q "$SRC" "$BK/tree"
chmod -R a-w "$BK/tree"
```

A plain `rsync -a` also copies credentials, such as `.env.local`. Check that the backup has none. This command must print nothing:

```bash
find "$BK" \( -name '.env*' -o -name '*credential*' \
  -o -name '*secret*' \) -print
```

Write a manifest with the sha256 of every file, and compare the number of files with the number you expect. Use Python for this. Colors and other decoration in terminal output have broken manifests that were made with `find` and `ls`.

Git is not a backup of the dataset, because the data files are not in the repository.

### Compare the published files with yours

Download the published metadata, and compare the content of each file with your local copy. The better version can be the published one. In one migration, only the server still had a `metadata.yaml` with a title, a description, and a licence. A new extraction had replaced the local file with a template.

Look also for files that the metadata names and the server does not have, and for files on the server that nothing names.

For a large partitioned dataset, compare the partition keys and the sizes instead of downloading everything. Then compare the MD5 of a few local files with their ETag. An ETag with a `-` in it belongs to an upload in parts and is not the MD5 of the file.

Stop and ask when you cannot tell which copy is the right one.

### Record the published addresses

Run this before you change anything, because you cannot collect the old addresses afterwards. The script follows the links from the root and writes down the address of every metadata file with its id, every data file, and every other linked file such as `AGENTS.md`:

```bash
uv run "$SKILL/reference/tools/check_urls.py" inventory "$CATALOG_URL" old-urls.json
```

It tests each address once and lists the problems that exist already, so that you do not take them for damage later.

The script leaves out other hosts and prints their names. Some of them can hold files of this catalog. For example, a catalog that you read from its bucket can link to `data.source.coop`. Delete the output, and run the script again with `--host data.source.coop`.

 [Keep data URLs working](#keep-data-urls-working) uses this file.

## Audit

### Read the extraction report first

If the catalog came from `portolan extract`, `.portolan/extraction-report.json` names every layer that failed and the reason. It does not name every problem. In one catalog, a layer whose geometries were all empty was missing without a message, and a layer that failed later, while its tiles were made, was still linked.

So compare three lists: the layers of the source, the folders on disk, and the child links in `catalog.json`. A folder without a link is a collection that nobody can find.

### Count every defect in every collection

A sample hides how much work there is. Run the validator over the whole catalog, and let the `catalog-grader` script collect the facts for every collection:

```bash
rashid check "$CATALOG_URL" --summary
uv run "$SKILL/../catalog-grader/scripts/collect_facts.py" "$CATALOG_URL" --out facts
```

Then look for these problems, which old catalogs often have:

- Template text such as `TODO: Add value` in `.portolan/metadata.yaml`. The README is made from that file, so the placeholder is on the public page too.
- A CRS in the metadata that differs from the CRS of the data.
- A README on disk that no asset or link names.
- Fields that no extension declares, and asset roles that differ between similar collections.
- `rel: via` links whose media type is wrong, such as `text/html` for a link that returns GML.

For checks of the data, read the footers of the Parquet files instead of the rows. They hold the number of empty values, the minimum and maximum, the geometry types, and the schema of each file.

### Classify, then size the work

Sort every collection into one of these groups, and show the user the counts:

- already conformant
- metadata only
- documentation only
- style only
- thumbnail only
- conversion required
- data-quality problem
- provenance or licence problem
- unresolved

Before any conversion, run the `portolan-bootstrap` [mirror-path assessment](../portolan-bootstrap/reference/mirror-path.md) against representative upstream assets. Add its evidence and maintenance estimate to the migration checkpoint. Use a metadata-only mirror only when the upstream data meets the specification requirements that apply to it. Otherwise, build a full mirror with conformant data copies.

## Compare with a new extraction before you patch

A new extraction with the current tools can be cheaper than repairs and give a better catalog. In one migration, the current tools extracted eight of eight failed layers in 103 seconds. They also wrote metadata, legends, and styles that the old catalog did not have.

1. Read which tool versions made the old catalog. They are recorded in `.portolan/`.
2. Extract one typical collection again with the current version.
3. Compare the result with the published collection.

A new extraction can also be the wrong choice. The source can have changed or gone, and the old catalog can hold text that somebody wrote by hand. When the source no longer works, read [Sources that disappear](../automated-catalog-updates/reference/disappearing-sources.md) before you look for another one.

Stop at the **patch or re-extract** checkpoint.

## Validate against the specification

The [specification](https://github.com/portolan-sdi/portolan-spec) decides what conforms. rashid checks its rules, and `portolan check` runs rashid. When rashid and the specification disagree, file an issue on rashid with the `PORTO` id, and record the workaround in `docs/conformance.md`. Do not switch off a rule to get a clean result.

- **Know which rashid runs.** `portolan check` uses the rashid that portolan-cli installs, and `rashid check` uses the one on your `PATH`. They can differ. The template's conformance test names the range of versions that it accepts.
- **Declare one version of the specification.** rashid reads the version from the root catalog and reports every catalog and collection with another one as `PTL-CNF-002`. Choose the version, set the same schema URI everywhere (PORTO-CORE-006), and check what the CLI wrote.
- **Prove that the check can fail.** A clean result means little until you have seen the same check find a fault. Break a copy of the catalog on purpose, run the validator, and confirm that it reports the fault.
- **Accept a deviation only in writing.** A rule id goes into `ACCEPTED` in `tests/test_conformance.py` together with a row in `docs/conformance.md` that gives the reason and the issue.

A partitioned collection needs one more check before you publish. [conformance.md](reference/conformance.md) explains how to test all the partitions on your disk.

## Old styles usually need replacing

An old catalog usually validates long before it communicates anything. One had 177 `styles/default.json` files containing **three distinct paint blocks** between them. Those blocks were a flat blue fill, a flat blue circle, and a flat blue line. No data-driven expressions at all. The source URL was a bare relative path with no `pmtiles://` prefix, so nothing loaded in MapLibre and every thumbnail came out monochrome.

The publisher's real cartography was already in the catalog, sitting in `styles/source.json`, 75 of them data-driven. Those files had **no `url` key at all**.

The highest-leverage fix in that migration was one sentence: `source.json` has the semantics and `default.json` has the working source, so merge them. Combined with a re-harvest of the remaining SLDs from the WMS `GetStyles` endpoint, that took the catalog from 0 to 90 data-driven styles and from 3 to 68 distinct colours.

So before writing any style of your own, look for cartography the catalog already contains or the publisher still serves. Read the styling rules and the legend rule in `portolan-bootstrap`, which apply unchanged here.

Expect two conversion limits. The CLI's SLD converter handles categorical rules, where a filter is `PropertyIsEqualTo` and becomes a `match` expression. A graduated class-break SLD has a range filter instead, and the converter **skips those rules in silence**. There is no warning and no entry in the conversion report. Because of that silence, a choropleth degrades to a flat style that looks intentional. Where every rule is graduated, the converter reports the misleading `No valid symbolizers found in SLD rules`.

Worse, a rule mixing equality with a range converts to something quietly wrong, because the filter search descends through the enclosing `And` and finds the equality alone.

Those styles are frequently the publisher's most considered cartography. In one catalog 81 of 92 SLDs converted, and all 11 failures were choropleths. `reference/tools/sld_graduated.py` converts them to a `step` expression, which is also the form the browser can derive a legend from. Its output carries no source `url`. Run `reference/tools/fix_styles.py` after it, or the style will not load.

### Defects no validator sees

rashid does not parse style bodies. These appear only when you render, and `portolan-thumbnails` has the full detail:

* `fill-opacity: 0.0`, which is invisible and valid.
* `circle-color: #ffffff` against a white background.
* A `symbol` layer with no `glyphs` endpoint, which crashes MapLibre GL Native outright.
* `match` labels mixing types. MapLibre requires all-integer or all-string, so floats, or integers beside a string, return HTTP 400.
* A `circle` layer on a polygon or line source with no `["geometry-type"]` filter. MapLibre draws it at every vertex. Each polygon or line then shows a ring of dots. Add `"filter": ["match", ["geometry-type"], ["Point", "MultiPoint"], true, false]`. `reference/tools/fix_styles.py` adds it.

Render every collection and look at the images. That is the only gate that catches these.

## Measure Before You Write the Number

Compute every number in the documentation over the whole dataset, with a query that you ran. Do not estimate, and do not use a sample. If you cannot compute a number over everything, say in the text what it covers.

Lengths and areas in DuckDB need the right axis order. Without it, the result is wrong and there is no error. See [spatial queries](../reading-portolan/reference/spatial-queries.md).

To test whether the files are sorted by location, measure each file against its own extent. Measured against the extent of the whole catalog, a well-sorted file looks random. Sort one file yourself, and measure it too, so that you know what a good value looks like.

## Sensitive Data

[Check for personal data](../portolan-bootstrap/reference/build-checks.md#check-for-personal-data) explains how to look through the columns, and what to do with a finding. Also scan the metadata for email addresses, as [Personal contact details](../enrich-metadata/SKILL.md#personal-contact-details) describes.

In a migration the data is already public. Tell the publisher about a finding right away, before you finish the rest.

## Restructure

A flat list of 178 collections is hard to browse. Grouping them into sub-catalogs helps readers, and it also removes many validation errors at once. A group changes the address of the metadata of each collection in it, so ask before you do it.

- Write a table that assigns each collection to a group. Do not use a name pattern, because a wrong match is hard to see. Test that each collection is in exactly one group, and list the excluded ones.
- Do not merge or split collections only because of their number. People have saved the ids and the addresses.
- Use one folder for each dataset when several share a bucket, with everything that the dataset needs inside it. Files that belong to several datasets go into a separate folder, such as `meta/`.
- When a collection has only a few features, check that its tiles go deep enough. [Count features per zoom](../portolan-styles/reference/tiles.md#count-features-per-zoom) has the repair.

### Keep data URLs working

People have the old addresses in queries, notebooks, and maps, and you cannot ask them all to change. Metadata can move, because a reader who starts at the root finds it again. Data files should stay where they are.

**The default is to move no data.** Write the new `collection.json` in its new folder, and let its links point back to the old place of the file, such as `"href": "../counties.parquet"`. The [us-census-catalog](https://source.coop/portolan-mirrors/us-census-catalog) does this.

**When a file must move, keep it reachable at the old address:**

| What people use | What to do |
|---|---|
| A data file | Keep a copy at the old address, or let your server answer the old address with the new file. Do not rely on a redirect. Nobody has tested which tools follow one when they read part of a file |
| A pattern such as `latest/country=*/*.parquet` | The listing must work too. Keep copies, or let the server list the files under the old names and also accept those names |
| A folder that people open in a web browser | Redirect to the new place with status 301 |

Most object storage cannot answer one address with another file. There, keeping a copy is the only choice. Give the copies an end date only when the publisher agrees, and write that date in the README.

**Keep the ids.** When the publisher renames a layer, keep the id of your collection. Record the pairs of names in a table in the repository, so that the next build does not make a second collection. Decide early whether a layer must be split because its parts have different licences, since that creates new ids.

**Keep old editions unchanged.** When you add a new edition beside an old one, put a new root above both. Leave the files of the old edition where they are, and link the editions with `predecessor-version` and `latest-version`. When you find a mistake in a file that you promised never to change, publish the corrected file under a new name. Upload it first, then update the metadata, and say how long the old file stays.

After you publish, test every old address:

```bash
uv run "$SKILL/reference/tools/check_urls.py" check old-urls.json
```

The script reports each address that is gone, that redirects, that has another id, or that no longer supports reading a part of the file. After an approved restructuring, the old metadata addresses are in that list. Every data file must pass, except those that had the same problem before. The script prints each partition pattern for you, because only a query can test one.

## Publication

Do all the work locally first. Then compare, publish, check as a reader, and remove old files, in that order.

### Compare before you publish

List which objects are new, which are replaced, and which are on the server but no longer in your catalog. Uploading deletes nothing, so the third group stays online at its old addresses. One restructuring left 1,492 such files.

With `portolan push`, a collection whose metadata changed and whose data did not needs `--force`. In a test with portolan-cli 0.10.0, a push without it left the old `collection.json` on the server.

### Check as a reader

Run every query in the documentation against the published data, from a clean environment, with only the setup that the documentation gives. Fix or delete a query that fails. Then run the validator on the public address, and test the old addresses as above:

```bash
rashid check "$CATALOG_URL" --data-scope all
```

For partitioned data on Source Cooperative, readers need [one more setting](../sourcecoop/SKILL.md#partitioned-data).

### Remove old files

Delete a file only when all of these are true:

- The file is in your backup, and you compared the checksum.
- Nobody needs the address. It is not a data address in `old-urls.json`, or the user approved its removal.
- The missing local copy is deliberate. When a file under one of your new folders is on the server and not on your disk, your local copy is probably incomplete. Report it, and do not delete it.

Show the list, do a dry run, and wait for approval.

## Mechanics

The `portolan-cli` skill covers the commands, and `git-backed-catalog` covers the repository, the tests, and publishing. Migration adds the points below.

For runs that take longer than one turn, see [Long runs](../portolan-bootstrap/reference/large-builds.md#long-runs).

If you make the thumbnails later, `portolan add --no-thumbnails` skips them, and `PTL-VIZ-001` fails until they exist. That is expected. Do not switch the rule off for a catalog that will get thumbnails.

### Apply what add cannot derive

<!-- keep-version: 0.8.0 - the release that changed this -->
`portolan add` regenerates `collection.json`. Since portolan-cli 0.8.0 a collection's own `metadata.yaml` is authoritative for its title, description, license, and providers, and an ancestor's `metadata.yaml` only fills a field the collection still lacks. A re-add no longer replaces a title a maintainer set on the collection. A catalog title never becomes a collection title.

What `add` still cannot derive is metadata that is stored outside the tree:

- titles and descriptions harvested from an upstream service
- originators credited in a free-text attribution field
- hand-written text for layers whose upstream abstract is useless

Keep that in a generator and re-apply it as an idempotent last pass after every `add`. See `reference/tools/apply_metadata.py`. Add a CI gate that regenerates and diffs, so a hand-edit to generated output fails the build rather than surviving until the next regeneration wipes it.

The generator must leave two fields alone. It keeps the absolute `self` link of the root (PORTO-CORE-081). It does not touch `updated`, because a mirror sets `updated` to the time of the last sync from source (PORTO-CORE-057), and a metadata re-apply is not a sync.

### Reference scripts

[reference/README.md](reference/README.md) lists the scripts and the problem that each one solves. Copy a script into the repository and edit the values at its top.

## Checkpoints

| Checkpoint | Present | Ask |
|---|---|---|
| Starting state | Local and remote inventory, what differs, which is authoritative | Proceed, or resolve the discrepancy first? |
| Audit findings | Defect counts per field, collections per bucket, estimated work | Is this the right scope? |
| Patch or re-extract | Version delta, sample diff, runtime estimate, what re-extraction would destroy | Which path? |
| Licence and contact | The terms the source states, with a link to them | Confirm licence, name, email |
| Sensitive layers | Flagged columns, sample values, and a proposed exclusion list | Confirm with the publisher before excluding |
| Restructuring | Proposed grouping table, collection IDs that would change | Approve before IDs move |
| Style plan | Recovered publisher cartography, measured distributions, legend viability | Approve before tiling |
| Data transformation | Before and after counts, the rule forcing it, reversibility | Approve? |
| Publication diff | Objects added, replaced, orphaned, unchanged | Publish? |
| Prune list | Objects to delete, proof each is in the backup | Delete? |

## Failure Handling

| Situation | Action |
|---|---|
| The backup contains a credential file | Delete the backup, and make it again with that file excluded |
| The local and the published metadata disagree | Stop, and ask which one is right. Do not assume that yours is |
| Publisher styles exist and do not convert | Convert them by hand. Do not invent other colors |
| A finding cannot be fixed | Record it in `docs/conformance.md` with an issue, and then add the rule id to `ACCEPTED` |
| The CLI, the browser, the validator, or the specification is wrong | File the issue there, and note the effect on readers in `known_issues` |
