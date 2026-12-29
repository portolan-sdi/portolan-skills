---
name: automated-catalog-updates
description: Set up automated updates for a Portolan catalog that mirrors a source that changes. Covers live services that the publisher edits, streams that only grow, fixed releases such as yearly archives, and sources that keep no history or stop working. CI or cron runs the scripts on a schedule, and no agent takes part after setup. Use when someone wants a mirror to update itself, wants to know when the source of a mirror has a new release, or finds that a source disappeared.
---

<!-- drift: depends-on: portolan-cli, portolan-spec -->

# Automated catalog updates

> **This skill is a work in progress.** Each kind of source here has only one or two reference catalogs behind it. When a step fails for your source, open a pull request or an [issue](https://github.com/portolan-sdi/portolan-skills/issues).

A mirror matches its source on the day of the extract, and the source changes after that. This skill sets up a scheduled job that notices the change. For most sources, the job also extracts and publishes the changed collections, and no agent or person takes part.

To see which tools are missing, run `uv run "$SKILL/../portolan-cli/scripts/preflight.py" --skill automated-catalog-updates`. `SKILL` is the directory of this skill.

Build the catalog first. The `portolan-bootstrap` skill builds it, and the `git-backed-catalog` skill puts its metadata in a repository with CI. The scheduled job runs in that repository and commits each new version to git.

## Find the kind of source

Read the page for your source before you write code. A catalog can use more than one.

| The publisher | What the job does | Read | Reference catalogs |
|---|---|---|---|
| Edits rows in a live service, such as ArcGIS or GeoNode | Extracts the changed collections, and publishes each change as a new version | [edited-in-place.md](reference/edited-in-place.md) and [source-signals.md](reference/source-signals.md) | [phl-housing-demo](https://github.com/nlebovits/phl-housing-demo), daily. [pergamino-ide-catalog](https://github.com/nlebovits/pergamino-ide-catalog), weekly |
| Only adds rows, such as sensor readings | Appends the new rows to the current partition | [append-only.md](reference/append-only.md) | [firms-catalog](https://github.com/portolan-mirrors/firms-catalog), hourly |
| Puts out finished files, such as a yearly archive | Reports a new or changed file, and publishes nothing | [fixed-releases.md](reference/fixed-releases.md) | [global-surface-water](https://github.com/portolan-mirrors/global-surface-water), [wb-fwi](https://github.com/nlebovits/wb-fwi) |
| Keeps only the latest release, or stopped working | Saves each release before it is replaced | [disappearing-sources.md](reference/disappearing-sources.md) | None yet |

The scripts in the reference catalogs are plain Python under `tools/`. Copy what fits. The rest of this page applies to every kind of source.

## Compute for the job

The update jobs of phl-housing-demo, pergamino-ide-catalog, and firms-catalog run on free GitHub-hosted runners. That works while the largest unit of work fits on one runner in one job.

| Option | Status | Fits |
|---|---|---|
| [GitHub-hosted runner](https://docs.github.com/en/actions/reference/runners/github-hosted-runners), public repository | Used by these three catalogs | One collection's source download, GeoParquet, PMTiles, and archived version fit in 14 GB of disk and 16 GB of memory, within the [job time limit](https://docs.github.com/en/actions/reference/limits). A private repository gets 2 CPUs and 8 GB of memory |
| Larger GitHub runner | Not tried | More disk, memory, and CPU on the same workflow. Paid |
| Self-hosted runner | Not tried | The same workflow on a machine you control. You maintain the machine |
| Cloud batch job, started by a cloud scheduler | Not tried | Large extracts. The job can run in the bucket's region and avoid egress charges. The workflow logic moves out of GitHub Actions |

When a collection is too large for one job, divide it into units that each fit. firms-catalog builds one year at a time, which is about 1 GB of GeoParquet and 1.3 GB of PMTiles, and peaks at about 3 GB of disk. Later jobs read the published data back from the bucket, one year at a time. [When a layer does not fit](../portolan-bootstrap/reference/large-builds.md#when-a-layer-does-not-fit) has settings to try first.

Measure before you choose. Run the extract of the largest collection by hand, and record the time, the peak disk use, and the peak memory. Tippecanoe and the archive download often need more disk than the extract itself.

A source with millions of rows may be too slow to extract in full on every change. Some ArcGIS layers have a per-row edit date field, and a query on that field returns only the changed rows. No reference catalog does incremental extraction yet. A merge of changed rows into the current GeoParquet needs a stable row key from the source.

GitHub turns off a scheduled workflow in a public repository after 60 days with no activity in the repository. A job that commits its results keeps the schedule active. A job that commits nothing does not, so check from time to time that it still runs.

## Dates in the metadata

Each run of a job that keeps the mirror in sync sets `updated` to the time of the run on every catalog and collection that it checked, also when the source had not changed (PORTO-CORE-057). Publish that change as metadata, without a new version of the data. A reader can then tell a mirror that is checked every day from one that nobody maintains. Leave `updated` alone on a collection that the run skipped or failed to check.

Put the source's own edit date in a separate field on each version asset and on the collection. phl-housing-demo and pergamino-ide-catalog use a prefixed field, `phl:source_updated` and `pergamino:source_updated`. Until the spec defines a common field for this date, choose a name for your catalog and document it.

## Numbers and dates in the documentation

Each re-extraction changes the data, but nothing rewrites the prose. A phrase such as "29,198 parcels" or "extracted 2026-08-26" in a README is wrong after the next version.

* Quote no numbers measured from the data. Point to `table:row_count` in `collection.json` and give a query.
* Name no extraction date. Point to the version list in `collection.json`. A sentence about the first version may keep its date, because the first version never changes.

Put the date of the data in the title of the thumbnail, such as "as of 2026-12-29". Render it again only when the map changes visibly.

Enforce both rules for the text with tests that run before every upload. phl-housing-demo and pergamino-ide-catalog have `tests/test_no_data_numbers.py` and `tests/test_no_stale_dates.py`.

## The scheduled workflow

The reference catalogs run the scripts as a GitHub Actions workflow. A job that publishes needs these rules. A job that only reports a new release needs the workflow in [fixed-releases.md](reference/fixed-releases.md) instead.

* **Schedule** the run after the publisher's working day, so it sees the full previous day of edits. Check when edits arrive before you pick a time. Pick a minute that is not on the hour, because many jobs start then.
* **Allow one writer.** The scheduled job and the metadata publish workflow share a concurrency group, so they never run at once.
* **Request credentials late.** Sign in after the extract. The short-lived token then covers only the upload. Store no key. For Source Cooperative, follow [CI publish via OIDC](../sourcecoop/SKILL.md#ci-publish-via-oidc).
* **Separate the commit.** A second job with `contents: write` and no cloud credentials commits the published metadata. A run that published and then failed to commit leaves the bucket ahead of git. The publish workflow must detect that and stop.
* **Report failures.** A third job opens one issue for a failed run, or comments on the open one.
* **Offer manual inputs.** Accept a list of collections and a force flag. Add a dry run that prints what is due and why.

## New and removed datasets

Never add a dataset to the catalog because it appeared at the source. A public portal can hold records about private people, and every layer needs a data review before it is mirrored. Report a new dataset as a notice in the refresh issue. A dataset that the source removes stays in the catalog at its last version, and the notice says so.

## Failure handling

| Situation | Action |
|---|---|
| The source does not answer | Skip the collection, and leave its `updated` as it is. The next run tries again |
| The source answers with far fewer rows or files than last time | Publish nothing, and report it. A broken answer looks like a mass deletion |
| One collection fails | Restore its files, and publish the others. Then fail the job, so that somebody looks |
| An archived file does not match its checksum | Stop. Something outside the scheduled job wrote to the bucket |
| The bucket holds a version that is missing from git | A run published and then failed to commit. Commit the metadata that the run saved, then run again |
