---
name: portolan-cli
description: Use when publishing, managing, or converting cloud-native geospatial data catalogs with the Portolan CLI. Covers init, add, check, push, pull, sync, partitioning, and format conversion workflows.
---

<!-- drift: depends-on: portolan-cli, portolan-spec, rashid -->

# Portolan CLI

Portolan is a specification for cloud-native geospatial data catalogs, built on STAC. `portolan-cli` implements it. The [portolan-spec](https://github.com/portolan-sdi/portolan-spec) repository is ground truth. Read `specs/portolan/core.md` and `specs/portolan/formats.md` there when a requirement is in doubt. The CLI converts data to GeoParquet, COG, and PMTiles. It then writes the STAC tree and validates it. `portolan push` syncs the result to object storage. There is no server. A catalog is static files.

This skill tracks the PyPI release named in `pins.toml`. Run `portolan <command> --help` for the options of any command. The help text is the reference. This skill only says which command to reach for and in what order.

## Installation

```bash
uv tool install portolan-cli
portolan --version
uv run "$SKILL/scripts/preflight.py"
```

The last command compares every tool that the skills use with the version that they describe. It changes nothing. `SKILL` is the directory of this skill.

## Files the CLI writes

<!-- keep-version: 0.9.0 - what older releases wrote -->
`portolan init` writes a root `catalog.json`, `AGENTS.md`, `README.md`, `versions.json`, and `.portolan/config.yaml` plus `.portolan/metadata.yaml`. The root declares the Portolan v0.3.0 schema URI in `stac_extensions`, the newest profile its rashid dependency bundles. portolan-cli 0.9.0 and earlier wrote v0.2.0. The URI is the only signal of the spec version (PORTO-CORE-006). Its links are `root`, `agents`, and `describedby`. It writes no `self` link. Add an absolute `self` link at publish time (PORTO-CORE-081).

`portolan add <dir>` turns a directory into a collection. For one GeoParquet file, with `--pmtiles`, it writes:

```
demo/
├── collection.json
├── AGENTS.md
├── README.md
├── versions.json
├── data.parquet          asset role: data
├── data.pmtiles          asset role: visual, plus a rel: pmtiles link
├── data.thumb.jpg        asset role: thumbnail
└── styles/default.json   asset roles: style, default
```

Without `--pmtiles` there is no PMTiles file and no `styles/` directory, so a vector collection has no render path (PORTO-CORE-065). Pass `--pmtiles` for vector data.

`AGENTS.md` and `README.md` beside every `catalog.json` and `collection.json` are spec requirements (PORTO-CORE-005). `versions.json` is a CLI artifact that tracks sync state and checksums. It is not part of the spec. Dataset versioning uses the STAC version extension (PORTO-CORE-008).

One file is a collection-level asset with no item (PORTO-CORE-017). A partitioned collection uses the partition extension and its `partition:glob` (PORTO-FMT-017). Items for opaque partition schemes are not created (PORTO-FMT-022). Many raster scenes in one collection get one item each (PORTO-CORE-071), and `portolan stac-geoparquet` writes the `items.parquet` mirror for it.

Structural links stay relative, so the catalog is portable.

## Which command

| Task | Command |
|---|---|
| Start a catalog | `portolan init --license <SPDX>` |
| See what a directory contains before you add it | `portolan scan <dir>` |
| Add or update a collection | `portolan add <dir>` |
| Register remote data without copying it | `portolan add-external` |
| Validate against the spec | `portolan check` |
| Convert non-cloud-native files in place | `portolan check --fix` |
| Probe the published host for range requests and CORS | `portolan check --live --url <public base>` |
| Split a large GeoParquet file | `portolan partition` |
| Upload | `portolan push <remote>` |
| Download a remote catalog | `portolan pull <remote>` or `portolan clone <remote>` |
| Pull, check, and push one collection | `portolan sync <remote> -c <collection>` |
| Edit the metadata behind the READMEs | `portolan metadata init`, `portolan metadata validate` |
| Regenerate READMEs | `portolan readme` |
| Publish a logo | `portolan logo <file>` |
| Manage collection versions | `portolan version` |
| Read a skill from this repository | `portolan skills list`, `portolan skills show` |

Facts that trip agents:

- `init` needs `--license` whenever `--auto` or `--json` is passed. Without them it prompts.
- `sync` requires `-c`. It runs on one collection, never catalog-wide.
- `check` reads remote assets over range requests in its data pass. Pass `--data-scope local` to read only assets inside the tree, or `--no-data` to skip the pass.
- `check --fix` removes `portolan:datetime_provisional` from items. The item then has no provisional marker.
- `--force-pmtiles` implies `--pmtiles`.
- Files must sit in the folder of a collection. `add` skips files at the root of the catalog.
- `portolan --format json <command>` gives JSON for a script. `partition` accepts no JSON flag.
- `metadata validate` requires only `contact.name`, `contact.email`, and `license`. The specification requires more, so a pass does not mean that the metadata is complete.
- `readme` writes the READMEs from `.portolan/metadata.yaml` and replaces what you typed into them. Edit the YAML file and run it again. `AGENTS.md` is different. The CLI writes a stub once, and you write the content.
- A default date for items goes under `defaults.temporal` in `.portolan/metadata.yaml`. There is no `temporal_extent` key.
- Some fields come from neither the data nor `metadata.yaml`, such as a `canonical` link. Write them into `collection.json` after `add`. In a test with portolan-cli 0.10.0, a later `add --force` kept a link, an asset, and a field that were added by hand. For many collections, use a script that can run after every `add`, as [portolan-migrate](../portolan-migrate/SKILL.md#apply-what-add-cannot-derive) describes.
- `check` uses the rashid that portolan-cli installs, which can be another version than your standalone rashid. Use standalone `rashid check` for a published URL. Where the two disagree, the spec decides, and the disagreement is a bug to report.
- `add` fails on a CRS that it cannot read or transform to WGS84. portolan-cli 0.9.0 published the untransformed bbox instead. Fix or assign the source CRS, then add again. <!-- keep-version: 0.9.0 - an older release behaved differently -->

## Workflows

Publish a new catalog:

```bash
portolan init --auto --license CC-BY-4.0 --title "My Geospatial Data"
portolan scan /data/geospatial
portolan add demographics/ --pmtiles
portolan check
portolan push s3://mybucket/my-catalog -c demographics
```

Update one collection end to end:

```bash
portolan sync s3://mybucket/my-catalog -c demographics --fix
```

## Where to push

For Source Cooperative, follow the [`sourcecoop`](../sourcecoop/SKILL.md) skill, because its addresses differ from those of a normal bucket. For your own bucket, such as Cloudflare R2, read [other-hosts.md](reference/other-hosts.md).

In portolan-cli 0.10.0, the variable `AWS_ENDPOINT_URL_S3` replaces the endpoint in `PORTOLAN_S3_ENDPOINT`, and `portolan config list` does not show that. Unset it before a push to another host.

## Troubleshooting

| Error | Solution |
|-------|----------|
| "Not inside a Portolan catalog" | Run `portolan init` or move into the catalog. |
| `PRTLN-VAL004` | `init` or `add-external` ran with `--auto` and no `--license`. |
| "Push conflict: remote has newer version" | Run `portolan pull` first, or pass `--force` to overwrite. |
| Shapefile missing components | Provide `.shp`, `.shx`, and `.dbf` together. |
| Non-cloud-native files | Run `portolan check --fix` to convert vectors to GeoParquet and rasters to COG. |
