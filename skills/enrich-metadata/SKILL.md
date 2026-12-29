---
name: enrich-metadata
description: Write a collection's .portolan/metadata.yaml from evidence. Covers licence evidence and the decision to republish, provider roles for official catalogs and mirrors, column descriptions, known issues, dates, and processing notes. Scripts find the matching record in a JKAN, CKAN, HDX, or Socrata portal, collect column definitions from ArcGIS and WFS, block a publish with no licence decision, and list email addresses. Use when metadata is missing or thin, when the data came from a file or table with no metadata of its own, or when someone asks what a column means or whether a dataset may be republished.
---

<!-- drift: depends-on: portolan-cli, portolan-spec -->

# Enrich metadata

Each collection keeps its human-written metadata in `.portolan/metadata.yaml`. This skill says how to fill that file with facts that someone else can check. [Record the source of every claim](../portolan-bootstrap/SKILL.md#record-the-source-of-every-claim) applies to every value.

| To write | Read |
|---|---|
| Title, description, and keywords from a portal record | Steps 1 to 3 below |
| `license` and `rights` | [reference/rights.md](reference/rights.md) |
| `providers`, `source_url`, and links to the source | [Providers and sources](#providers-and-sources) |
| Column descriptions, which go in `table:columns` in `collection.json` and not in this file | [reference/columns.md](reference/columns.md) |
| `known_issues` | [Known issues](#known-issues) |
| Dates | [Dates](#dates) |
| `processing_notes` | [Processing notes](#processing-notes) |

If the service already supplied a title and a description, start at the row that you need.

`portolan extract arcgis` and `portolan extract wfs` read metadata from the service. A Carto table, a file URL, or a Socrata dataset has no such metadata. The description, license, and producer are in a portal record somewhere else. This skill finds that record and maps its values to the collection's `.portolan/metadata.yaml`.

Set `SKILL` to this skill's directory once per session. To see which tools are missing, run `uv run "$SKILL/../portolan-cli/scripts/preflight.py" --skill enrich-metadata`.

## Step 1: Get the portal's records

| Portal | How to tell | What the script reads |
|---|---|---|
| JKAN | A Jekyll site. The site serves `/datasets.json`. | The site's git repository, cloned |
| CKAN, including HDX | `$BASE/api/3/action/status_show` returns a CKAN version | The CKAN API |
| Socrata | Data URLs look like `/resource/abcd-1234.json` | The views API |

A JKAN site is built from a GitHub repository, and the repository has a `CNAME` file that holds the site's domain. Clone it. The site's `/datasets.json` has no resource URLs, so it cannot match a table.

| JKAN portal | Repository | Record shape |
|---|---|---|
| OpenDataPhilly | `opendataphilly/opendataphilly-jkan` | JKAN default |
| Risk Data Library (`catalog.riskdatalibrary.org`) | `GFDRR/rdl-jkan` | RDLS (`schema: rdls-10`) |

```bash
git clone --depth 1 https://github.com/opendataphilly/opendataphilly-jkan
```

## Step 2: Find the record

Pass a table name for Carto. Pass the exact file URL for a download.

```bash
uv run "$SKILL/scripts/find_record.py" jkan opendataphilly-jkan opa_properties_public
uv run "$SKILL/scripts/find_record.py" jkan rdl-jkan https://data.worldpop.org/GIS/Population/Global_2000_2020/2019/ATA/ata_ppp_2019.tif
uv run "$SKILL/scripts/find_record.py" ckan https://data.humdata.org "$HDX_FILE_URL"
uv run "$SKILL/scripts/find_record.py" ckan "$CKAN_BASE" opa_properties_public
uv run "$SKILL/scripts/find_record.py" socrata data.example.gov abcd-1234
```

An HDX file URL has the form `https://data.humdata.org/dataset/<id>/resource/<id>/download/<file>`. The script reads that dataset directly.

A table matches only where a resource URL names it as a table. That is a Carto SQL `FROM` or `JOIN`, the Carto API explorer anchor, a `filename=` parameter, or a file name such as `opa_properties_public.csv`. A word in a page slug does not match. Exit 0 is one record, 1 is none, 2 is several.

On exit 1, stop and tell the user. Do not fall back to a title search. On exit 2, list the records for the user, who picks one.

## Step 3: Map the record to metadata.yaml

The script returns the record as published. These decisions are yours.

### One record, many tables

When `bundle` is true, the record describes several tables. On OpenDataPhilly, 84 of the 131 Carto tables share a record. "Philadelphia Properties and Assessment History" covers both `opa_properties_public` and `assessments`. The record's title and description name the bundle, not the collection.

Title the collection from `matched_resources`. Take its description from the per-table metadata page when one exists. OpenDataPhilly links one per table, in the resource named "(Metadata)" on `metadata.phila.gov`. Use the record's description only for facts that are true of every table in it.

### Producer, uploader, and maintainer

| Portal | Producer (`providers`, role `producer`) | Not the producer |
|---|---|---|
| JKAN default | `organization` | `maintainer`, which often holds an email address |
| HDX | `dataset_source` | `organization`, which uploaded the data. `maintainer`, which is an HDX user id. |
| RDLS | `creator` | `publisher`, which is the catalog. `contact_point`. |
| Socrata | `attribution` | The dataset owner |

In the HDX Zimbabwe education record, `organization` is "UNESCO" and `dataset_source` is "UNESCO Institute for Statistics (UIS)". The second is the producer. Never write a portal contact into `contact`. `contact` names whoever maintains this catalog.

### Copies of other records

Most Risk Data Library records are copies. 8,312 of 9,666 have `catalog: Humanitarian Data Exchange` and say "automatically extracted from the Humanitarian Data Exchange". Their `links` hold the HDX dataset URL. Read the HDX record and take the description, license, and producer from it:

```bash
curl -fsSL "https://data.humdata.org/api/3/action/package_show?id=worldpop-population-counts-for-antarctica" \
  | jq '.result | {title, dataset_source, license_id, license_url, dataset_date}'
```

Keep from the copy only what the source lacks: `risk_data_type` and the `hazard`, `exposure`, `vulnerability`, or `loss` block. Put those in `processing_notes` or `keywords`.

### Licenses

The license string of a portal record is a claim to check, not a value to copy. [Choose the `license` value](reference/rights.md#choose-the-license-value) maps the strings that real portals use.

### Notices in descriptions

Portals put page notices into the description. OpenDataPhilly records open with text such as "Please ignore the 'created by' date below". A notice about the web page is not about the data. Drop it. A notice about the data, such as "values may not reflect the most recent tax year", goes in `known_issues`. Strip HTML and keep the rest as written.

A record can also hold the story of an event or the statistics of a report. Quote such text as an excerpt, with its source link, its date, and what it covers. Do not mix its numbers with the counts of the files that you publish.

### Other fields

| metadata.yaml | JKAN default | HDX or CKAN | RDLS | Socrata |
|---|---|---|---|---|
| `keywords` | `tags` | `tags` | (none) | `tags` |
| `source_url` | the record page | `path` | the source record in `links` | `path` |
| `processing_notes` | (none) | `methodology`, `methodology_other` | `details` | (none) |
| `known_issues` | notices about the data | `caveats` | (none) | (none) |
| `citations` | (none) | (none) | `referenced_by` | (none) |
| `attribution` | (none) | (none) | `attributions` | `attribution` |

HDX `groups` are ISO 3166 alpha-3 country codes, such as `zwe`. They are not keywords.

## Step 4: Get approval and write the file

Show the user the record URL. Then show one table row per field, with the current value, the proposed value, and the record field it came from. Mark each field that a person already wrote as a conflict. Write nothing until the user approves.

Validate the file, and then apply it with `portolan add --force`, as the [build step of `portolan-bootstrap`](../portolan-bootstrap/SKILL.md#step-4-build) describes:

```bash
portolan metadata validate parcels --no-recursive
```

`portolan metadata init` writes `contact` and `license` with empty values, and the validation fails on them. A collection inherits only the keys that its own file does not have. Delete each empty key that has a value in a parent's `metadata.yaml`.

**Never edit a README by hand.** `portolan readme` generates it from this file and replaces your changes. Edit `metadata.yaml`, and then run the command again. A README must state where the data came from (PORTO-CORE-063). That section comes from `source_url` and `processing_notes`, so fill in both.

In the root README, portolan-cli 0.10.0 puts the name of the catalog's own directory in front of each link to a collection, so the links do not work. Correct them after each run, in the script that builds the catalog. For a catalog in a directory named `catalog`:

```bash
perl -pi -e 's|\]\(catalog/|](|' README.md
```

## Providers and sources

The spec derives whether a catalog is official or a mirror from `providers`. Every collection MUST list `providers` with at least one `producer` and exactly one `host`, listed last (PORTO-CORE-046, PORTO-CORE-047). The host MUST have a `url` or an `email` (PORTO-CORE-051). When producer and host differ, the collection is a mirror. A mirror MUST have a `via` link of type `text/html` to the original source (PORTO-CORE-053) and a top-level `updated` field set to the time of the sync (PORTO-CORE-057).

Declare the providers and the source in `.portolan/metadata.yaml`. The CLI writes the `via` link from `source_url` and sets `updated` when the providers make the collection a mirror. `portolan extract` also writes a `via` link on each collection it creates.

| Role | Give it to | Common mistake |
|---|---|---|
| `producer` | The organization that captured or created the data | The portal, or the office that uploaded the file |
| `licensor` | The organization that sets the licence. This is often the producer. | Leaving it out when it is not the producer |
| `processor` | Each organization that changed the data. This includes you, when you converted it. | Adding the converter's name to the producer's name |
| `host` | Whoever runs this catalog, as [core.md](https://github.com/portolan-sdi/portolan-spec/blob/v0.3.0/specs/portolan/core.md#providers) defines it | The storage company, or the third-party bucket that the assets point to |

STAC has no role for a distributor. When an organization such as Zenodo or a national geoportal passed the data on, make it a `processor` if it changed the data. Otherwise name it in `processing_notes` and link to it.

**When research does not name the producer, ask the user.** Do not guess, and do not put the portal in its place.

Give each organization one entry and one link, and spell its name the same way in every collection. Validators compare names to decide whether a catalog is a mirror. When only the assets point to the publisher's bucket, the host is still whoever runs this catalog. Ask the user who that is. Do not infer it from the bucket's address.

This example follows the [South Tyrol mirror](https://github.com/cayetanobv/south-tyrol-geodata-portolan-mirror). The province produces and licenses the data, and another group converts and hosts it:

```yaml
title: "Boundaries, mirror of Limiti amministrativi (Provincia Autonoma di Bolzano)"
providers:
  - name: "Provincia Autonoma di Bolzano - Alto Adige"
    roles: ["producer", "licensor"]
    url: "https://data.civis.bz.it"
  - name: "Example Mirror Group"
    roles: ["processor", "host"]
    url: "https://example.org/contact"
source_url: "https://data.civis.bz.it/dataset/limiti-amministrativi"
attribution: "Provincia Autonoma di Bolzano - Alto Adige, CC0 1.0"
processing_notes: >
  Extracted on 2026-09-03 from the WFS layer
  p_bz-AdministrativeUnits:Boundaries. See
  AGENTS.md for the request.
```

Its `collection.json` has two `via` links. The first goes to the dataset's page on the portal, with type `text/html`. The second goes to the WFS layer that supplied the data. Its `AGENTS.md` starts with a notice that the catalog is a mirror, and it asks the reader to credit the province.

When the source publishes its own STAC catalog, add a `canonical` link to that STAC root (PORTO-CORE-054). `portolan check` cannot know whether such a catalog exists, so this is your research finding, not a validator result.

- **Write `via` for each collection from its own source.** Do not copy the link from a sibling. A census collection once claimed a file from a different survey as its source, because every collection used one template.
- **Credit collaborators.** When the source names partners for a product, put the credit in each collection that comes from that product, and only there.
- **Say which products you include.** A release can bundle data, code, and models. Describe the files that this catalog has, and link to the rest at the source.

### Personal contact details

Copied metadata can carry the email addresses of people who did not agree to appear in your catalog. `portolan readme` also prints the name and address in `contact` in every README, so use a team address there. Before you publish, list every address in the catalog, and allow only the ones that you publish on purpose:

```bash
python3 "$SKILL/scripts/scan_emails.py" ./catalog --allow gis@example.org
```

Remove each address that the scan finds, and say in `processing_notes` that you removed contact details. Run the scan again on the files that you will upload. The scan reads text files only. [Check for personal data](../portolan-bootstrap/reference/build-checks.md#check-for-personal-data) covers the columns of the data.

### Files from the source

A reader who wants the authoritative original should not have to leave the catalog and search for it. A reader checking your work needs to see what you started from. Each carried asset has a role that says what it is:

* The upstream download you converted from has the `source` role when it is directly downloadable (PORTO-FMT-002). Link it at its original location. You do not need to rehost it, and its format is exempt from the format rules (PORTO-FMT-045).
* Sidecar metadata such as FGDC XML or a data dictionary PDF has the `metadata` role. An ISO 19115 file has the `iso-19115` role (PORTO-CORE-027, PORTO-FMT-003).

Give each carried asset a title that says what it is and where it came from. The asset list then reads as a provenance record rather than a list of filenames.

When the source is a feature service or a WFS endpoint rather than a file, the `via` link covers the endpoint. Layer selection, pagination, and any bbox filter belong in `processing_notes`.

The extraction date is written to `updated` on each mirrored catalog and collection (PORTO-CORE-057). Confirm it after `add` and after every refresh. A mirror without a date cannot be compared to the live service.

## Known issues

A warning helps only when the reader can tell whether it affects them. Write `known_issues` as one Markdown string, because `portolan readme` prints it as it is. Give each issue this shape:

| Part | Content |
|---|---|
| Kind | A fault in the source, or a fault in a tool that you used |
| Scope | The files, columns, and rows that it affects |
| Size | How many rows, measured on the published file |
| Query | A query that returns the affected rows |
| Workaround | What the reader can do |
| Link | The issue that you filed, when the fault is in a tool or in the source |

```yaml
known_issues: |
  **Unknown pipe materials (source).** 37 of 23,389
  rows in `mains.parquet` have `MATERIAL = 114`,
  which the utility's code list does not define.
  Leave them out of counts by material. To find them:
  `SELECT * FROM 'mains.parquet' WHERE MATERIAL = 114`
```

- Write an issue only in the collections that it affects. Do not copy an issue to a collection whose table does not have the column it names.
- When the count is zero, there is no issue. Delete the text.
- When the source and the data disagree, give both values and say how you decided.
- Put a warning that changes an answer beside the query it affects in `AGENTS.md` too.
- At each new edition, run the queries again. Carry over only the issues that remain.
- For derived data, say what the build filtered out and what it did not.
- For modelled data, give the model, its version, the scenario or return period, the scale of any score, and the population it was tested on. Before you say that one scenario contains another, test it.
- When the data is fit only for screening, say so, and link to the record that governs official use, such as the legal zoning map.

## Dates

Take the dates that describe the data from the source, not from the build. When a source has its own data timestamp, such as the replication timestamp of an OpenStreetMap extract, use it for the temporal extent. Use the build date only when the source gives no date, and say so.

- **Dates in file or layer names** are often nominal. Compare them with the date columns in the data and with the product's page. Report a range whose end is before its start.
- **Releases with a time window** need a rule for what is in them. Say whether an image belongs to the window by its start, by any overlap, or by its nominal date. Count the images at the edges that the rule left out.
- **A portal record's range.** HDX `dataset_date` is a range: `[1970-01-01T00:00:00 TO 2019-12-31T23:59:59]`. RDLS has `temporal.start` and `temporal.end`. portolan-cli 0.10.0 has no `metadata.yaml` key for a range. `defaults.temporal` sets one datetime on items that have none. Report the range to the user. Write `defaults.temporal` only for items with no datetime.

## Processing notes

`processing_notes` tells the reader what happened between the source and the published file. Generate it from a log that the build writes, not from memory. For each file, record the step, the tool and its version, and the row count before and after.

- Keep a new CRS label apart from a change to coordinates. Assigning a missing CRS moves nothing. Reprojection changes every vertex.
- Name each step that changed geometry, such as repair, simplification, or snapping, and count the features that it changed.
- When a step was not recorded, say so.
- When collections were built with different versions of a converter, record the version in `processing:software` on each item or asset, so that a reader can see the difference.

Name each document that supplied a fact, with its link:

```yaml
processing_notes: >
  Extracted from the ArcGIS FeatureServer on
  2026-08-12. MATERIAL codes decoded from
  https://example.gov/water/pipe-codes.pdf.
  Price per square foot derived from SALE_PRICE
  and SHAPE_Area. See AGENTS.md for the query.
```
