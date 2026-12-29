---
name: portolan-bootstrap
description: Build a complete, well-documented Portolan catalog from a data source. Research the data and its publisher, create the git repository that holds the metadata, convert to cloud-native formats, and guide the documentation, styles, checks, and publishing. Use when someone wants to publish, mirror, or 'portolan-ify' a dataset, an open data portal, an ArcGIS or WFS service, or a folder of geospatial files. For a catalog that already exists, use portolan-migrate.
---

<!-- drift: depends-on: portolan-cli, portolan-spec, portolan-browser -->

# Portolan bootstrap

This skill takes a data source to a published catalog. It gives the order of the steps, the points where the user decides, and the page or skill that covers each step.

If a catalog or a published dataset already exists and the job is to bring it into compliance, use the `portolan-migrate` skill. It audits what is there and repairs it in place.

Before you start, run `uv run "$SKILL/../portolan-cli/scripts/preflight.py" --skill portolan-bootstrap` to see which tools are missing. `SKILL` is the directory of this skill.

## The goal

A finished catalog meets three standards. Someone who has never seen the data can decide in one screen whether to trust it. An agent can write a correct query on the first try. Every collection renders a readable map the moment it opens.

Validation is the floor, not the goal. A catalog can pass every check and still tell a reader nothing. That catalog is not done.

Read an exemplar before you start. [portolan-nl](https://source.coop/cholmes/portolan-nl) is a published catalog that meets the three standards. The [portolan-reference catalog](https://github.com/portolan-sdi/portolan-spec/tree/main/examples/catalog/portolan-reference) in portolan-spec is the annotated minimum.

The [spec](https://github.com/portolan-sdi/portolan-spec) is the standard. The CLI implements it and is one way to get there, not the definition of done. Where a better tool fits a step, use it:

- [gpio](https://github.com/geoparquet-io/geoparquet-io) for conversion and spatial sorting
- [tylertoo](https://github.com/geoparquet-io/tylertoo) or [tippecanoe](https://github.com/felt/tippecanoe) for tiling options that the CLI does not expose
- DuckDB for profiling a column before you style it

Record what you ran in the collection's `AGENTS.md`.

## Where the catalog lives

By default, the metadata goes in a git repository and the data goes in object storage. The user can then undo a change, CI checks every change, and other people can propose a correction. Tell the user that this is what you will do. They do not have to know that they want it.

Use a bucket without a repository only when the user declines the repository or cannot use GitHub. Tell them what they give up: the history, the checks, the pull requests, and an A grade from `catalog-grader`.

## Working agreement

**Checkpoint when uncertain.** Asking costs a minute. Guessing costs a republish.

**Preview before anything expensive.** Use `--dry-run` where a command has it. `add --pmtiles` is the tiling path and has no dry run, so size the job from the extraction report before you tile. Report the numbers before you spend the time.

**Warn inline, summarize at the end.** A failed layer does not stop the run. It also does not disappear from the final report.

**Front-load research and quality control.** A rendering that lies costs more to fix than to prevent. The user finds it on a screenshot after publication.

**Fix upstream faults upstream.** When the browser, the CLI, or the spec is wrong, file the issue there, with the headings of that repository's own issue form. A workaround here becomes a defect every other catalog inherits.

**Reuse the publisher's vocabulary.** Their topics, tags, and department names are what the data's audience already searches for.

## Record the source of every claim

Research widely. Then make each claim traceable. A fact belongs in the catalog when it fits one of three tiers.

**Attested.** The source states it in its service metadata, a GetCapabilities document, the portal's dataset page, or a published data dictionary. Copy the wording for license, attribution, and legal statements. Record where it came from.

**Researched and cited.** The claim comes from outside the source's own metadata. Look in the publisher's data dictionary PDF, an agency program page, a standard's code list, or the ordinance that created the program. This tier is encouraged. The condition is a link. Record the URL in the collection's `processing_notes`, and as a markdown link in the description or `AGENTS.md` where a reader benefits.

**Derived.** The number comes from the published data. Examples are a row count, a value distribution, and a measure like sale price per square foot. Put the query in `AGENTS.md` so the reader can rerun it. Never state a derived number you did not compute.

Anything else is invention, including the plausible kind. Guessing that pipe-material code 109 means ductile iron is invention. Finding the utility's code list and citing it is research. Reporting that 109 is the most common value is derivation.

When research fails, say so. "The publisher has not released a code list for `MATERIAL`. The values are opaque integers" is accurate and useful. A column left undescribed is a smaller failure than a column described wrongly. Record such gaps in [`known_issues`](../enrich-metadata/SKILL.md#known-issues).

**The test.** Before publishing, take any sentence from a description, a README, or an `AGENTS.md` and answer two questions: which tier is this, and where is its source? Do not publish a sentence with no answer.

Title, license, and contact never come from research alone. They stay checkpointed. You may propose a license you found on the publisher's terms page. The user confirms it. [Record the licence and the decision to republish](../enrich-metadata/reference/rights.md) says what to collect.

Translation is checkpointed too. Do not translate a title or description unless the source publishes both languages or the user asks. The spec models a translation as a separate STAC tree per language, linked from the root with an `alternate` link (PORTO-CORE-079). A translated tree is never a `child`. Read [multilingual-catalogs.md](https://github.com/portolan-sdi/portolan-spec/blob/main/specs/best-practices/multilingual-catalogs.md) before you build one.

## Step 1: Research the data

Do this before extraction. What you learn here decides which datasets to mirror. It also decides which columns need decoding and which styles will say anything.

Work these targets in order.

**1. Existing copies.** Search the Portolan registry and Source Cooperative before you do anything else. [Look for an existing copy](reference/mirror-path.md#look-for-an-existing-copy) gives the search and the record to keep.

**2. The portal dataset page and its siblings.** Read the page for each candidate dataset, plus the portal's own topic and tag structure. Publishers explain a dataset in prose on the portal that the service metadata omits.

**3. The columns.** [Describe the columns](../enrich-metadata/reference/columns.md) says how to collect aliases, code lists, and data dictionaries. A script reads them from an ArcGIS or WFS service.

**4. The publishing department and the program.** Which office publishes a dataset explains update cadence, coverage gaps, and what the rows count. This is also where the `producer` provider comes from.

**5. The licensing terms page.** Find the terms that apply to this dataset, not the portal-wide default.

**6. Sibling portals.** Many agencies also run an ArcGIS Online gallery that holds layers the open data portal does not list. Check it for duplicates and additions, and say which is which.

**7. The publisher's cartography.** Save any SLD file, style JSON, or legend that you find now. `portolan-styles` says [how to use it](../portolan-styles/SKILL.md#find-the-publishers-cartography-first).

`portolan extract <arcgis|wfs|carto> <URL> --dry-run` lists layers or tables without downloading anything. Use it here to size the job.

Record findings per candidate as you go:

- what the dataset is
- who publishes it
- what each non-obvious column means, and where that meaning came from
- what remains unclear
- whether it duplicates another candidate

Then [choose the mirror path](reference/mirror-path.md): decide whether the catalog points to the publisher's files or holds its own copies, and probe the upstream files.

Stop at the **research findings** checkpoint.

## Step 2: Create the repository

Do this after the research and before the first `portolan add`. A catalog that is moved into a repository later has to be built again.

Ask once, in one message, for the owner of the repository, its name, whether it is public or private, and where the data files will be stored. Propose a value for each. `gh repo create --public` publishes something, so wait for the answer.

Then follow [Mode A of `git-backed-catalog`](../git-backed-catalog/SKILL.md#mode-a-create-a-new-git-backed-catalog) up to the point where it adds collections, and come back here. Build inside the `catalog/` directory of the repository.

If the user declined the repository, create the catalog in an empty directory:

```bash
portolan init --auto --title "<TITLE>" --license <LICENSE_ID>
```

`init` asks questions when `--auto` is missing, and an agent cannot answer them. Take the license from the research checkpoint.

## Step 3: Lay out the collections

The layout decision is the one the validator cannot make for you. A catalog with no item JSON at all can pass `portolan check`. A human found one such defect in a bucket listing, after a 619-scene collection was published as bare COGs under one directory with no items.

Read [Lay out the collections](reference/collection-layout.md) before you add a file. It covers single files, raster scenes, groups of collections, and layers that are slices of one dataset. For imagery, elevation, and other rasters, also read [Convert and check rasters](reference/rasters.md).

## Step 4: Build

The `portolan-cli` skill is the full reference. `portolan <cmd> --help` is the source for flags. When the data does not fit in memory, or the catalog has hundreds of collections, read [Build large catalogs](reference/large-builds.md) first.

**Set the defaults.** Fill in `contact`, `license`, and `providers` in the root `.portolan/metadata.yaml`. A collection inherits each value that its own file does not set, and `add` stops when it finds no license. `portolan init` already wrote the file. In a repository, create it:

```bash
portolan metadata init --no-recursive
```

**Create the collections from a remote service:**

```bash
portolan extract arcgis "<URL>" . --dry-run
```

Show the result at the **discovery** checkpoint. After the user agrees, run the extraction:

```bash
portolan extract arcgis "<URL>" . --auto --license <LICENSE_ID>
```

Without `--auto`, the command asks a question and stops when nobody can answer it. It does not read the license from `metadata.yaml`, so give the license here too.

**Or create them from files** that you already put in collection directories:

```bash
portolan scan --suggest-collections
portolan check --fix --dry-run
portolan check --fix
portolan add .
```

`add` refuses a table with no geometry until you change a setting, and portolan-cli 0.10.0 has a fault with such tables. Read [Tables with no geometry](reference/collection-layout.md#tables-with-no-geometry) before you add one.

When `add` finds a Parquet file larger than 2 GB and there is no terminal, it splits the file into partitions and does not ask. Set `partitioning.enabled: false` in `.portolan/config.yaml` when you do not want this.

**Then give each collection its own metadata.** The first command writes a `metadata.yaml` for each collection that has none. Fill it in as Step 5 describes before you run the others:

```bash
portolan metadata init
portolan add . --force --stac-geoparquet
portolan readme
```

Without `--force`, `add` skips unchanged files and does not apply your edits. Run the last two commands again each time you edit `metadata.yaml`. Do not make tiles yet, because the user approves the style plan first.

While you build, check the metadata without reading all the data again. Run the full check once before you publish. `git-backed-catalog` installs rashid in the repository. Without a repository, install it once with `uv tool install 'rashid>=0.5.2,<0.6.0'`:

```bash
portolan check --data-scope local
rashid check . --no-data
```

Keep GeoParquet in the source CRS. Reprojection belongs in the PMTiles, which need Web Mercator to render. A consumer who needs native coordinates cannot recover them from a reprojected file.

## Step 5: Write the metadata and documentation

Use the [`enrich-metadata`](../enrich-metadata/SKILL.md) skill for `metadata.yaml`: the licence and the decision to republish, the providers, the columns, the known issues, and the dates.

Then write each description and `AGENTS.md` with [Write descriptions and AGENTS.md](reference/writing-docs.md). An `AGENTS.md` that the CLI created and nobody edited is a published defect, and validation does not find it.

Add the links that let a reader open the data, find the repository, and report a problem. [Catalog navigation](reference/catalog-navigation.md) defines them. Keep link generation in the catalog project so rebuilds preserve it.

## Step 6: Make the styles, tiles, and thumbnails

1. Use the `portolan-styles` skill to measure the data and to write the [style plan](../portolan-styles/SKILL.md#checkpoint-style-plan). Stop at the **style plan** checkpoint. The plan comes before the tiles, because the tiles must hold the columns that the styles use.
2. Make the tiles after the user approves the plan. The command needs tippecanoe on your `PATH`, and stops with `PRTLN-PMT002` when it is missing:

   ```bash
   portolan add . --pmtiles
   ```

3. Write the styles into each collection's `styles/` directory. The tiling writes a one-color `styles/default.json`, so put your main style in its place. Check the styles with the `portolan-styles` skill. Then run `portolan add .` again to register them.

Then always use the `portolan-thumbnails` skill. The thumbnails that `portolan add` makes are placeholders.

Publish the logo with `portolan logo <file>`, which writes a root `rel: icon` link (PORTO-CORE-074). Only do this when the user confirms the catalog may show the publisher's branding.

## Step 7: Check the catalog

Open each collection in the data browser and look at it. Most defects in a new catalog are visible, and validation catches none of them.

1. **Compare the build with the source.** [Check the build before you upload](reference/build-checks.md) covers row counts, keys, totals, the extent, and personal data.
2. **Check the permission to publish.** `check_rights.py` in `enrich-metadata` must pass. Do not publish a collection whose licence is unresolved or whose decision is missing.
3. **Check the layout of rasters.** A multi-scene raster collection has one item directory per scene.
4. **Run the validator** on all the data:

   ```bash
   portolan check
   ```

5. **Grade the local catalog** with the `catalog-grader` skill. Its script compares every legend with the data and tests every link. Give the script the address that the catalog will have, as [Grade a catalog before you publish](../catalog-grader/SKILL.md#grade-a-catalog-before-you-publish) describes. For a git-backed catalog, add `--repo` with the root of the repository. `OUT` is a directory outside the repository:

   ```bash
   uv run "$SKILL/../catalog-grader/scripts/collect_facts.py" . \
     --base-url "<PUBLIC_BASE_URL>" --registry-submission --out "$OUT"
   ```

   In `facts.json`, look at three fields of each catalog and collection. `navigation_links_missing` must be empty, except for `vcs` and `issues` when there is no repository. `raw_host_links` must be empty. `items.agree` must not be `false`. Correct the catalog when they differ.

6. **Use the catalog as a reader would**, with the `reading-portolan` skill. Run the queries you wrote into `AGENTS.md`, and fix the documentation when one of them does not run.

Stop at the **quality control** checkpoint.

## Step 8: Publish

For a repository, follow [Uploading the data](../git-backed-catalog/SKILL.md#uploading-the-data). Upload the data first and the metadata after it, so that no link points to a file that is not there yet. Do not use `portolan push` in a repository that publishes with its own scripts.

For a bucket without a repository, run `portolan push <DESTINATION> --dry-run`, show the result, and then run the command without `--dry-run`. For Source Cooperative, use the `sourcecoop` skill in both cases.

Check two settings before the first push to a bucket the user controls. On Source Cooperative, follow the `sourcecoop` skill instead.

* **CORS.** Browsers cannot read the catalog without it. Set the bucket's CORS policy to meet PORTO-CORE-045. Follow the provider's CORS documentation.
* **Access logging.** Ask the user whether to turn it on. Logs record only the reads made after logging starts, and a publisher who waits loses the launch traffic. Logging needs a separate bucket for the logs, and its storage costs money. Follow the provider's documentation for server access logs.

After the upload, run the validator on the published address, and grade the published catalog:

```bash
portolan check --live --url "<PUBLIC_BASE_URL>"
```

The address starts with `https` and has no `catalog.json` at the end. When the probe cannot reach the host, the command prints `PTL-LIV-000` as a warning and exits with 0, so read the output.

The probe covers your host and skips upstream hosts you do not control. A range or CORS finding on a host the user controls is a setting on that host. Fix it from the provider's documentation, then run the live check again.

Then use the `register-catalog` skill to add the catalog to the registry. When the source changes after publication, use the `automated-catalog-updates` skill to update the catalog automatically in CI.

## Checkpoints

Stop at each of these. Show what the second column lists, and wait for the answer.

| Checkpoint | Present | Ask |
|---|---|---|
| Research findings | The result of the search for existing copies, with its date and the hash of the list that you searched. The candidates, one line each, and which ones you would drop as duplicative or low-value. Columns you decoded, with the source for each, and columns that remain opaque. Estimated feature counts, size, and time. The mirror path, the probe evidence, and the expected maintenance cost. The optional `upstream-gaps.md` report. | Proceed with this set? |
| License and contact | What the source states, and where it says it. The proposed decision to republish, the producer, and the attribution. | May we republish this? Confirm the license, host name, and url or email |
| Repository and destination | Proposed owner, name, and visibility of the repository. Storage options, CORS state, access-logging state. | Create the repository? Where should the data go? Turn on access logging? |
| Discovery | Layer or file count, feature estimates, size, time, warnings | Proceed with extraction? |
| Extraction complete | Success count, failures with reasons, total size | Continue? |
| Style plan | Styles per collection, columns, distributions, legend viability | Approve before tiling? |
| Quality control | Results of the build checks, overall and area grades, and what you saw in the browser | Fix now, or publish? |
| Publish | File count, size, destination, overall and area grades, accumulated warnings | Upload? |

## When something goes wrong

| Situation | Action |
|---|---|
| Layer fails extraction | Warn inline, continue, summarize at end |
| Collection of more than 100,000 features | Warn the user about the time and memory before you convert or tile it |
| Missing CRS | Flag it, ask the user whether it is critical |
| Credentials invalid | Stop and help the user fix it |
| Mixed languages in source metadata | Checkpoint and ask which is primary |
| Field exists in source but was not extracted | Checkpoint with the exact source text |
| Required field missing from source | Checkpoint and ask the user to provide it |
| Source file cannot be carried as an asset | Keep the `via` link and record why in `processing_notes` |
| Browser, CLI, or spec behaves wrongly | File the issue upstream. Note the workaround in `known_issues` |
| Large PMTiles pan slowly after tile tuning | Each tile is a range request to the bucket. Offer the user a CDN in front of the bucket, set up from the provider's documentation. The CDN must honor `Range` requests (PORTO-CORE-043) and must not compress or transform the responses |
