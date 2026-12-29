# Changelog

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
The plugin has no version number. Each commit on `main` is an update, and
Claude Code shows the commit as the version. The numbered sections below
describe the releases that had a version number.

## Changes since 0.5.0

### Added

- `portolan-bootstrap` adds RGB imagery and collection overview checks.
- `sourcecoop` documents GitHub OIDC setup for CI publishing.
- [`automated-catalog-updates`](skills/automated-catalog-updates/SKILL.md) sets
  up automated updates of a mirror on a schedule in CI or cron. Each run
  re-extracts only the collections whose source changed. The skill is a
  work in progress. It replaces the proposed upstream sync commands
  (portolan-cli #492 and #546).
- `git-backed-catalog` adds CI checks for documented queries and claims (#33).
- [`catalog-grader`](skills/catalog-grader/SKILL.md) grades catalog quality
  with evidence. Its [rubric](skills/catalog-grader/reference/rubric.md)
  replaces the specification's grader page.
- The [catalog-grader evaluation](evals/catalog-grader/README.md) tests the
  skill against saved catalog data. Pull requests test the scorer, and
  maintainers can start a full evaluation from a workflow.
- `portolan-styles` is a new skill. It measures the data, writes and checks map
  styles, and keeps one class table for a classified raster (#98, #106, #122,
  #131, #132).
- `portolan-thumbnails` draws COG and GeoParquet files without chiitiler. It
  searches for a frame, records it, and makes a contact sheet (#98, #115, #118,
  #129).
- `catalog-grader` can grade a local catalog before you publish it, with
  `--base-url` (#104). It also reports styles that the tiles cannot draw, legend
  gaps, shared thumbnails, unlikely metadata, and distant features (#155).
- A preflight script lists missing tools, versions that differ from `pins.toml`,
  and an old copy of the skills (#109).
- `portolan-bootstrap` has reference pages for mirrors, collection layout,
  rasters, build checks, large builds, and `AGENTS.md`.
- `enrich-metadata` covers licence evidence and the decision to republish,
  provider roles, column descriptions, known issues, dates, and processing notes.
  Its new scripts check rights, find personal email addresses, and collect column
  descriptions.
- `reading-portolan` has reference pages for joins, spatial queries, rasters, and
  survey statistics (#112, #119, #126, #128, #136).
- `automated-catalog-updates` covers fixed releases, with `check_upstream.py` and
  an example workflow, and sources that keep no history or stop working (#107,
  #113, #130).
- `register-catalog` covers removal and deprecation (#88).
- `portolan-migrate` explains how to keep old data addresses working, with
  `check_urls.py` (#125).
- `sourcecoop` covers product creation, reader addresses for partitions, and bulk
  uploads. `portolan-cli` covers other hosts, such as Cloudflare R2 (#108, #116,
  #123).
- Evaluation suites for `portolan-bootstrap` and `reading-portolan`.
- `pins.toml` also pins gpio, tylertoo, tippecanoe, duckdb, chiitiler, and
  Node.js. `scripts/fill_versions.py` writes the versions into the skills, and
  `scripts/check_copies.py` finds text that two skills share word for word.

### Changed

- A new catalog keeps its metadata in a git repository unless the user declines
  (#151).
- `portolan-bootstrap` is a guide to the steps, approvals, and handoffs. Style
  text is in `portolan-styles`.
- `portolan-thumbnails` uses the Portolan tile service for basemaps and fonts,
  with `portolan-paper` as the default (#66, #149). It installs a pinned
  chiitiler from npm and needs uv. `render.py` replaces `render_one.sh` and
  `pick_basemap.sh` (#103).
- `customize-portolan-browser` describes portolan-browser 03b6b88.
- The grader report states conformance, content, and coverage separately. The
  overall grade is calculated as before. The schema is
  `catalog-grader-report/2` (#127). Tools that read the report must use
  `conformance.limit` and `conformance.reason` in place of `ceiling.grade` and
  `ceiling.reason`. Read `complete`, `incomplete_reasons`, and the contents of
  the former `checked` object under `coverage`.
- An update job publishes a new `updated` date for each collection that it
  checked, even when nothing changed.
- The weekly drift check watches only the files that the skills describe, and
  closes its issue after a clean run (#144).
- `reading-portolan` starts cross-catalog inventories from versioned registry exports and scopes catalog traversal to the question.
- The plugin and marketplace manifests no longer declare a version. Claude Code
  then treats each commit as an update, so a fix reaches installed copies without
  a release (#102).
- `sourcecoop` signs in with `source-coop auth login`, looks up the product
  and the user's role with `product view` and `member list`, and matches the
  0.4 error messages.
- `portolan-cli` and `portolan-migrate` state that portolan-cli 0.10.0 stamps
  the v0.3.0 schema URI and checks with rashid 0.5, and that `add` fails on a
  CRS it cannot transform.
- `portolan-bootstrap` warns that the browser now recovers from some broken
  links, so a generated link must load without a recovery notice.
- `portolan-bootstrap` grades the catalog with `catalog-grader` instead of
  the specification's grader page.
- `portolan-bootstrap` sets CORS and asks about access logging
  before the first push to a bucket the user controls. It offers
  a CDN when large PMTiles stay slow. The provider's documentation
  covers each setup. This replaces the proposed `portolan cors`,
  `portolan cdn`, and `portolan stats` commands (portolan-cli #634,
  #422, and #395).

### Removed

- `fix_styles.py`. `lint_style.py` in `portolan-styles` replaces it.
- The ai-tells Vale gate: `.vale.ini`, the `ai-tells` workflow, its script,
  and its pre-commit hook. The portolan-ops lychee pre-commit hook also goes.

### Fixed

- The bbox filter in `reading-portolan` keeps features that cross the edge of the
  search window (#117).
- The fact collector no longer hangs on a large catalog (#100).
- The catalog grader uses a documented URL prefix for relative SQL paths below
  the instruction, including when it runs claim checks or retries SQL blocks
  (#104).
- The rights checker finds hosted partitioned and alternate data, including
  storage addresses that use different URL schemes.
- The style linter leaves conflicting class colors for the author to resolve.
- The upstream checker reports incomplete listings and invalid range responses.
- Raster thumbnails select a stored overview for the frame. Detail frames keep
  the resolution they need.
- The grader runs documented code against an independent copy of a local catalog.
  If the catalog cannot be copied within the disk budget, the grader skips the
  documented code and reports the reason.
- Claim checks that use spatial functions or `IS DISTINCT FROM` run, and a check
  that cannot run does not count as a failure (#147).
- `report-catalog-issue` stops for a catalog that the registry removed (#88).
- A converted SLD no longer draws missing values in black (#122).
- `probe-upstream.sh` reports a missing capability in its exit code and follows
  redirects.
- The bootstrap commands for `portolan init` and `portolan metadata init` run
  without a prompt and in an order that works.
- Skills no longer link to specification pages that were deleted (#110).
- `portolan-thumbnails` follows the catalog's publishing method.
- `git-backed-catalog` preserves the `@AGENTS.md` import outside the organization.
- The `sourcecoop` skill follows the portolan-cli 0.10.0 push address guidance
  (#158). Set `PORTOLAN_REMOTE` to `s3://{product}/` and `PORTOLAN_S3_ENDPOINT`
  to `https://data.source.coop/{org}`. The skill also explains how to check for
  leftover push backups. The AWS CLI and boto3 continue to use the organization
  as the bucket, with the endpoint `https://data.source.coop`.
- The fact collector now reads registry links correctly, resolves relative
  SQL paths, reuses earlier SQL setup, installs Python dependencies, and
  gives rashid a separate timeout.
- The weekly drift check passes again (#140). The skills track portolan-cli
  0.10.0, rashid 0.5.2, source-coop-cli 0.4.1, and the current template,
  registry, and browser commits. The checker imports rashid as `rashid_core`,
  the module name since rashid 0.5.0. A pinned rashid that it cannot import
  is now a finding instead of a skipped check.

## 0.5.0 - 2026-10-06

This release moves the four pins that lagged their upstreams. It fixes the
skills that the moves made wrong (#56).

### Changed

- `pins.toml` moves portolan-catalog-template to `fecf42b`, portolan-registry
  to `9308655`, portolan-browser to `9fdf9cb`, and source-coop-cli to `v0.3.0`.
  The template and registry changes alter no fact that a skill states.
- `customize-portolan-browser` follows portolan-browser `9fdf9cb`. The browser
  now reads styles on an item as well as on a collection. A legend comes from a
  `fill` or a `circle` layer, at the current zoom. The COG overlay cap is 16, not
  8. A new "Rasters" section in `reference/catalog-ui-contract.md` gives the
  color precedence for a COG and classifies a raster defect. The verification
  set adds item styles, a categorical raster, and a multi-band scene.
- `customize-portolan-browser` corrects two statements that were wrong at the
  old pin too. The browser `README.md` says pnpm, not npm. The
  `runtime-style.css` reference is a comment in `page.scss`, not in the README.
- `sourcecoop` follows source-coop-cli 0.3.0. `source-coop creds` refreshes
  expired credentials from a cached refresh token, so an `AccessDenied` needs
  only the `eval` line again. The skill adds `source-coop login --port` over an
  SSH port forward for a machine with no browser.

### Fixed

- `customize-portolan-browser` passes the ai-tells style. The skill merged with
  35 errors, so the `ai-tells` workflow failed on `main`.

## 0.4.0 - 2026-10-06

### Added

- `customize-portolan-browser` adapts a portolan-browser checkout into a
  publisher-branded interface for one existing Portolan catalog. The skill
  inspects the catalog, the browser, and the publisher site, presents a design
  proposal, and stops for approval. It then implements the proposal through the
  browser's own configuration, locale, widget, and theme layers before it writes
  a site-local component. It keeps the catalog immutable, and it sorts every
  finding into the custom browser, the catalog, or upstream portolan-browser.
- `pins.toml` pins portolan-browser, and `scripts/check_drift.py` tracks it.
- `.vale.ini` checks `skills/`, `README.md`, and `AGENTS.md` against the
  ai-tells Vale style v1.33.0. The `ai-tells` workflow and a pre-commit hook run
  it (#53).
- `portolan-thumbnails` adds `scripts/pick_basemap.sh`. It requests two tiles
  on opposite sides of the world and rejects a basemap that returns the same
  bytes for both. `render_one.sh` calls it when `BASEMAP_URL` is unset (#60).

### Changed

- Every skill passes the ai-tells style. The rewrite removes idioms, metaphors,
  hype words, and filler (#53).
- `sourcecoop` uploads through the Source Cooperative data proxy at
  `data.source.coop`. The `source-coop` CLI issues the credentials, and the
  remote takes the form `s3://{org}/{product}/`. `pins.toml` pins
  source-coop-cli.
- `portolan-thumbnails` drops the Carto basemaps, which now return an
  "API KEY REQUIRED" tile. The default is Esri World Light Gray (#60).
- `README.md` installs the plugin on claude.ai through the plugin marketplace.

## 0.3.0 - 2026-09-07

This release rewrites every skill against specification v0.2.0, portolan-cli
0.8.0, and rashid 0.1.8. It adds a checker that keeps them there.

### Added

- `pins.toml` names the upstream versions the skills describe: portolan-cli,
  rashid, the specification tag, the catalog template, and the registry.
- `scripts/check_drift.py` checks every `portolan`, `rashid`, and `gh` command
  in the skills against the pinned tools, every `PORTO-*` id against the spec
  manifest, every `PTL-*` id against the rashid registry, every cited spec
  path against the spec tree, and every sample issue or PR body against the
  writing check. It runs in pre-commit, on every pull request, and weekly.
  The weekly run also fails when a pin lags its upstream.
- `tests/` covers the checker without network access.

### Changed

- Every skill carries a `drift: depends-on` header instead of a hand-typed
  `last-verified` date.
- `portolan-cli` drops its command reference. Agents run `portolan <cmd>
  --help`. The skill keeps the layout the CLI writes, the command to reach for,
  and the facts that trip agents (#44).
- `sourcecoop` drops its generated command reference and its styles section.
  Every `init` carries `--license`. Mirrors carry `via` and `updated` (#42).
- `reading-portolan` absorbs `portolan-consume`. It reads `AGENTS.md`, finds
  assets by role, reads the `rel: pmtiles` link, and copies `partition:glob`
  as written (#39, #40).
- `portolan-bootstrap` names `providers`, `via`, and `updated` for mirrors,
  drops `llms.txt`, and adds the multi-scene raster layout (#43, #26).
- `git-backed-catalog` points at the template's `upload_data.py` and
  `CI_LIGHT`, tells the reader to declare the v0.2.0 schema URI and raise the
  gate's rashid floor, and states the item rule (#46, #26).
- `portolan-migrate` puts the spec above rashid and drops three warnings that
  rashid 0.1.7 and portolan-cli 0.8.0 made false. `apply_metadata.py` keeps
  the root `self` link and stops re-stamping `updated` (#45).
- `portolan-thumbnails` finds the style by role and the PMTiles by link,
  refreshes `file:checksum` after a render, and states the Node 22.5
  requirement with portable commands (#41, #32).
- `register-catalog` and `report-catalog-issue` write bodies in Simplified
  Technical English that pass the org checks. The fork command runs (#47,
  #48).

### Removed

- `portolan-consume`. Its content lives in `reading-portolan`.

## 0.2.1 - 2026-08-28

The skills now track Portolan specification v0.2.0 and rashid 0.1.8.

### Changed

- Link guidance follows spec v0.2.0. The specification retired
  `PORTO-CORE-034`, which had required every structural link to be relative and
  had forbidden a `self` link. It added `PORTO-CORE-081`, a SHOULD for an
  absolute `self` link on the root catalog of a catalog served from a single
  fixed URL. `git-backed-catalog`, `portolan-migrate`, and `portolan-cli` said
  Portolan forbids a `self` link. They no longer do.
- `git-backed-catalog` gains a "Links and the Publish Step" section. It keeps
  structural links relative in the tracked tree. It tells the agent to add a
  publish-step rewrite for the absolute `self` link. The current template does
  not supply that rewrite. The section also names the trap: a validator cannot
  resolve an absolute structural link without a root `self` link, and reports
  nothing for it.
- `git-backed-catalog` asks for `rashid>=0.1.8,<0.2.0` rather than
  `rashid==0.1.6`. Releases 0.1.5 through 0.1.7 report an error for a `self`
  link and for an absolute structural `href`, both of which spec v0.2.0 allows.
- `git-backed-catalog` and `portolan-migrate` described a conformance gate that
  prints `SKIP: rashid is not installed` and exits 0. The catalog template fails
  instead, both when rashid is absent and when its version falls outside the
  required range.
- The `portolan-migrate` reference tools stamp
  `https://schemas.portolan-sdi.org/portolan/v0.2.0/schema.json`.
  `apply_metadata.py` carried v0.1.1 and `build_collection.py` carried v0.1.0,
  which is the root-versus-child mismatch the skill itself warns about.
- `portolan-migrate` reference `conformance.md` cited `PTL-LNK-005`, which
  rashid removed in 0.1.8.
- `portolan-cli` states the relative-link behavior as CLI behavior rather than
  as a specification rule. It records that v1.0.0a0 `init` writes a relative
  root `self` link. The file also gains a release-specific freshness marker.

## 0.2.0 - 2026-08-20

This release adds eight skills. The plugin now covers the whole catalog
lifecycle. It builds a catalog, repairs an old one, publishes it, registers it,
and reports problems with it.

### Upgrade From 0.1.0

Version 0.1.0 shipped in May 2026. The version string never changed after that.
`claude plugin update` compares version strings. It therefore reports "already
at the latest version" to every user on 0.1.0. Those users still run the
two-skill May release. Run these commands once to get this release:

```bash
claude plugin marketplace update portolan-skills
claude plugin uninstall portolan@portolan-skills
claude plugin install portolan@portolan-skills
```

This release bumps the version string, so `claude plugin update` finds the next
release.

### Added

- `portolan-bootstrap`. Build a complete catalog from a data source. The skill
  researches the data and the publisher. It converts the data to cloud-native
  formats, writes the documentation and the styles, then publishes the result.
- `portolan-migrate`. Bring an existing catalog into compliance without a
  rebuild. The skill audits the catalog, then repairs the metadata, the styles,
  and the data. It ships six reference tools and a conformance guide.
- `portolan-thumbnails`. Render thumbnails from the `styles/default.json` file
  that the collection publishes. The skill uses chiitiler and MapLibre GL
  Native. It frames every bbox to the 3:2 shape of the browser card. Each image
  passes a blank probe and a visual review. The skill needs Node.js 18 or later.
- `portolan-consume`. Query and explore a catalog through its GeoParquet and COG
  assets.
- `git-backed-catalog`. Keep the catalog metadata in a git repository. CI
  validates every change. Use the skill to publish a catalog you can roll back,
  or to correct the metadata in a catalog that another person owns.
- `register-catalog`. Register a catalog in the Portolan registry through a pull
  request.
- `report-catalog-issue`. Report a problem with a registered catalog as a
  catalog feedback issue.
- `sourcecoop`. Upload data to Source Cooperative with the metadata and the
  README files that the platform needs.

### Changed

- `portolan-cli`. The skill documents `check --no-data`, `check --live`, and
  `check --fix --dry-run`. It documents `add --datetime`, `add --workers`,
  `add --pmtiles`, and `add --stac-geoparquet`. It explains the three
  `--merge-strategy` values.
- `portolan-cli`. The `extract` section names the three subcommands `arcgis`,
  `wfs`, and `carto`. Each one takes a positional output directory. There is no
  `--output` flag.
- `portolan-cli`. The `metadata` and `readme` commands walk the whole catalog by
  default. The `--no-recursive` flag limits them to one path.
- `reading-portolan`. The skill finds the style JSON that a collection
  publishes. An agent reads that style before it writes map code. The skill
  covers relative PMTiles URLs and a style switcher.

### Repository

- `AGENTS.md` carries the org agent norms. `CLAUDE.md` imports them.
- `repo-checks.yml` runs the org repo checks on every pull request.
- A pre-commit hook runs `scripts/generate-readme.py`. The hook writes the
  skills section of `README.md`.
- The repo adds the Apache-2.0 `LICENSE` file.
- The repo drops `sync-cli-skill.yml`. The `portolan-cli` skill lives here now.

## 0.1.0 - 2026-05-07

The first release. It contains two skills, `portolan-cli` and
`reading-portolan`.
