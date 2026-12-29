---
name: git-backed-catalog
description: Create, maintain, or contribute to a Portolan catalog whose metadata is stored in a git repository, with CI that validates each change. This is the default home for a new catalog, and portolan-bootstrap uses it to create the repository. Use when someone wants a catalog they can roll back and take pull requests on, wants to move a catalog into git, or wants to fix metadata in someone else's catalog.
---

<!-- drift: depends-on: portolan-catalog-template, portolan-spec, rashid, portolan-browser -->

# Git-Backed Portolan Catalogs

A git-backed catalog keeps its metadata in a repository and its data in object storage. The repository publishes the catalog. The bucket serves readers.

This pattern is useful for three reasons:

* **Rollback.** Git keeps every previous version of the catalog and the changes between them.
* **A validation loop.** CI runs `rashid` on every pull request. Edit, validate, fix, and repeat until the checks pass. Scheduled checks run documented queries against published data.
* **A contribution path.** Someone who finds a wrong license can open a pull request instead of hunting for a contact address.

See the [git-backed catalogs guidance](https://github.com/portolan-sdi/portolan-spec/blob/main/specs/best-practices/git-backed-catalogs.md) for the background and tradeoffs. The specification is ground truth. `rashid` implements it.

Pick the mode that matches what the user asked for. To see which tools are missing, run `uv run "$SKILL/../portolan-cli/scripts/preflight.py" --skill git-backed-catalog`, where `SKILL` is the directory of this skill.

## Catalog navigation

Apply the [navigation contract](../portolan-bootstrap/reference/catalog-navigation.md) in the repository's generator and checks. Replace the template's root `vcs` and `issues` placeholders. When you register the catalog, the registry checks that both links are public and that the repository holds the same catalog. [Link your repository and issue tracker](https://github.com/portolan-sdi/portolan-registry#link-your-repository-and-issue-tracker) has the rule, and the fields for a catalog that is not on the default branch.

## Mode A: create a new git-backed catalog

Every new catalog starts here unless the user declines a repository. If the data still has to be researched or converted, start with the `portolan-bootstrap` skill. It sends you here to create the repository, and then builds the collections inside it.

You need the owner and name of the repository, whether it is public or private, and where the data will be stored. If the user has not answered these questions yet, ask them once, together.

Start from the template. It provides a stub catalog that passes `rashid` on the first commit, so CI is green before the catalog is populated.

```bash
gh repo create <owner>/<name> \
  --template portolan-sdi/portolan-catalog-template \
  --public --clone    # or --private
cd <name>
```

Prepare the `catalog/` directory for portolan-cli. The template has no `.portolan/config.yaml`, and `portolan add` does not accept a catalog without one:

```bash
mkdir -p catalog/.portolan
[ -f catalog/.portolan/config.yaml ] || echo '{}' > catalog/.portolan/config.yaml
```

Do not run `portolan init` there. It stops when `catalog.json` exists. Commit `config.yaml` and every `metadata.yaml`. The template's publishing script skips directories whose name starts with a dot, so neither file is published.

Then work through `SETUP.md` in the new repository. It is authoritative. Do not improvise around it. Its ten steps are:

1. Point `catalog.publish.yaml` at your storage: `write_prefix`, `public_base`, and `region`.
2. Name the catalog in `catalog/catalog.json`: `id`, `title`, and `description`.
3. Rewrite `catalog/AGENTS.md`. `portolan readme` replaces `catalog/README.md`, so put its text in `catalog/.portolan/metadata.yaml`.
4. Rewrite the repository `README.md`.
5. Decide official or mirror, and set the `providers`. See [Providers and sources](../enrich-metadata/SKILL.md#providers-and-sources).
6. Add a logo, optionally, as a root `rel: icon` link with an image media type (PORTO-CORE-075).
7. Replace the `TODO(setup)` hrefs in the `vcs` and `issues` links the template provides. Both are absolute URLs, because the repository is outside the published catalog.
8. Add collections.
9. Finish: no `TODO(setup)` remains, `python3 tests/run_all.py` passes, `python3 tools/publish.py` dry-runs clean. Then delete `tests/test_setup.py` and `SETUP.md`.
10. Outside the `portolan-sdi` organization, remove `.github/workflows/repo-checks.yml` and the `ops-sync` block from `AGENTS.md`. Replace `CLAUDE.md` with the line `@AGENTS.md` so Claude Code still loads the repository's instructions.

These two guards stop you, and both are deliberate:

* `tests/test_setup.py` fails while the repository is half-edited. An untouched template passes, and so does a finished one.
* `tools/publish.py` refuses to upload while a sentinel value remains in `catalog.publish.yaml`. It checks before any AWS call, so this works without credentials.

### Install the validator

`tests/test_conformance.py` names the range of rashid versions that it accepts. Install one from that range, and use the same range in CI:

```bash
python3 -m venv .venv
.venv/bin/pip install 'rashid>=0.5.2,<0.6.0'
.venv/bin/rashid --version
```

`tests/test_stac_valid.py` needs `stac-node-validator`. When it is missing, the test fails and prints the command that installs it. Run `source .venv/bin/activate` before `python3 tests/run_all.py`, because the tests look for `rashid` on your `PATH`.

The template's `catalog.json` declares an older schema version. The first `portolan add` replaces it with the version that portolan-cli supports. If you write the collections without the CLI, set it yourself (PORTO-CORE-006).

### Adding a collection

Data files do not belong in git. The template's `.gitignore` blocks the formats that a catalog publishes, such as `.parquet`, `.pmtiles`, and `.tif`. You can therefore build those files inside `catalog/<collection>/` with `portolan add`. The relative asset links then work both on your disk and in the bucket. If you build the data somewhere else, upload it and write STAC that references it by public URL.

Keep the raw downloads out of `catalog/`. The `.gitignore` does not block GeoJSON, CSV, FlatGeobuf, FileGDB, or the `.dbf` and `.shx` parts of a shapefile, and `tools/publish.py` publishes every file under `catalog/` whose path has no dot name in it. Put them in `sources/` at the root of the repository, which git ignores, and convert them into the collection:

```bash
gpio convert geoparquet sources/parcels.shp catalog/parcels/parcels.parquet
```

Before each commit and each publish, list what would go out. The first command shows the files that git would add. The second counts every file that `tools/publish.py` would publish, by extension, because its own dry run stops after 20 names:

```bash
git add --dry-run catalog
find catalog -type f -not -path '*/.*' | sed 's/.*\.//' | sort | uniq -c
```

The first list must hold only metadata, documents, styles, and images. The second list can also hold the data formats that you publish.

Each collection directory contains `collection.json`, `AGENTS.md`, and `README.md` (PORTO-CORE-005). The `AGENTS.md` link is `rel: agents` and the `README.md` link is `rel: describedby`, both `type: text/markdown` (PORTO-CORE-061, PORTO-CORE-062). The root's `child` link has `type: application/json` and a `title` (PORTO-CORE-033, PORTO-CORE-039). PORTO-CORE-023 and PORTO-CORE-087 cover absolute asset hrefs.

[Lay out the collections](../portolan-bootstrap/reference/collection-layout.md#file-layout) says when a collection has items and an `items.parquet`. Commit the item JSON, and keep the generator, not only its output, in the repository. For a catalog with a very large number of items, commit the inputs of the generator and build the items in CI, as the [git-backed catalogs guidance](https://github.com/portolan-sdi/portolan-spec/blob/main/specs/best-practices/git-backed-catalogs.md) describes.

Run the gates before committing. `tests/test_links.py` catches a `child` link added before its directory exists.

### Uploading the data

`tools/publish.py` syncs `catalog/` and nothing else. The narrow scope keeps a scratch file out of a public bucket. Do not widen it.

The template provides `tools/upload_data.py` for the data. Set `data_dir` in `catalog.publish.yaml` to the directory that holds the data files. When you built them inside `catalog/`, that is `data_dir: catalog`. The script admits only files under `data_dir` with a publishable suffix, imports its change detection and sentinel guard from `publish.py`, and never deletes. Run it dry first:

```bash
python3 tools/upload_data.py            # dry run
python3 tools/upload_data.py --confirm  # upload; needs AWS credentials
```

Its change detection compares a multipart object by size alone. Pass `--force` after you replace a file with one of the same size.

Upload the data before you publish the metadata, so that no published link points to a missing file. When the data is inside `catalog/`, `tools/publish.py` on the same computer lists the data files too, whatever their format. A fresh clone, such as CI, has no data files and publishes only the metadata.

### Stop a publish that has no licence decision

Add `check_rights.py` from the `enrich-metadata` skill to `tools/`, and run it on `catalog/` in CI and before each publish, with `--public-base` set to the `public_base` of `catalog.publish.yaml`. Pass `--public-base` again for the bucket address and any other addresses that readers use for the same storage. It fails when a collection has no recorded decision to republish. [Record the licence and the decision to republish](../enrich-metadata/reference/rights.md) describes the record.

### Decide how metadata reaches the bucket

The default branch is the source of truth. After a change merges there, the published metadata must match it. Readers see the bucket, not the repository, so a merged fix that is not published does not reach them.

The template includes `tools/publish.py` but no workflow that runs it. Choose one mechanism, and state it in the repository's `AGENTS.md`:

* **Publish on merge.** A workflow runs `tools/publish.py --confirm` on each push to the default branch that changes `catalog/**`. A contributor's merged pull request then reaches readers with no maintainer step. Prefer this mode when CI can get write access to the store.
* **Publish by hand.** A maintainer runs `tools/publish.py --confirm` after each merge. Use this mode only when CI cannot get write access. Name who publishes.

In both modes:

* Do not publish metadata only from a scheduled data refresh. A metadata change then stays out of the bucket until the next refresh finds new data.
* Get credentials from the store's OpenID Connect (OIDC) exchange when it has one. The repository then stores no long-lived key.
* Give the publish job and any refresh job that writes the bucket the same `concurrency` group. The publish job then never overlaps a refresh write.
* Stop before an upload if the bucket holds a version that git does not. That happens when a refresh publishes and then fails to commit.
* Run a scheduled check that compares the published metadata with the default branch, and fail it when they differ.

[pergamino-ide-catalog](https://github.com/nlebovits/pergamino-ide-catalog) publishes on merge to Source Cooperative. See its `.github/workflows/publish.yml` and `tools/check_sync.py`.

For Source Cooperative, follow [CI publish via OIDC](../sourcecoop/SKILL.md#ci-publish-via-oidc). Keep the repository's publishing script as the upload path.

### CI checks links without the bytes

A fresh clone in CI has the metadata and not the data, so asset hrefs do not resolve there. The template's `ci.yml` sets `CI_LIGHT=1`, and `tests/test_links.py` then exempts asset hrefs with a data suffix. Structural links stay checked. Leave `CI_LIGHT` unset locally. The full check then runs where the bytes are.

### Test the documented queries and claims

The template does not test documented queries or claims, so add a check that reads them directly from Markdown under `catalog/`. Keep the queries in the docs rather than maintaining a second copy in the tests.

* Run each query against the published URLs and fail the check if it errors or returns no rows. For a join, also check the matched count. If a query should return no rows or is an incomplete fragment, mark that exception before its fence.
* Beside each data claim, include a query that returns rows contradicting it. You can put the query in an HTML comment. If the query returns any rows, fail the check.
* Run the checks on pull requests, after uploads, and on a schedule that matches how often the source changes.
* If a scheduled check fails, open an issue or update the existing one, then close it when the checks pass. Grant issue write permission only to the job that manages this issue.

Choose a query engine and setup that suit the data. The [Philadelphia housing example](https://github.com/nlebovits/phl-housing-demo) runs documented SQL with DuckDB after each refresh.

For row counts and percentages, provide a query instead of a value that can go stale.

### An optional landing page

A static page can introduce the catalog to people who do not know STAC. Let it read `catalog.json` and the collections from the bucket when it opens, so that it does not go out of date. Accept the address of the catalog in the query, such as `?base=http://localhost:8000/`, so that you can test the page with metadata that is not published yet.

## Mode B: maintain an existing catalog

Read the repository's `AGENTS.md` first to learn how the catalog publishes. For a catalog that publishes on merge, the loop ends when the pull request merges, and the workflow uploads. For a catalog that publishes by hand, the loop is:

```bash
python3 tests/run_all.py
git add -A && git commit -m "fix: ..."
python3 tools/publish.py             # dry run
python3 tools/publish.py --confirm   # upload; needs AWS credentials
```

When maintaining a catalog:

* **Publishing never deletes.** Removing a file from `catalog/` does not remove the object from the bucket. Delete the object separately when that is intended.
* **`portolan push` and `tools/publish.py` do not interoperate.** `portolan push` tracks uploads in `versions.json`, a CLI artifact keyed on sha256. The template's `tools/publish.py` keeps no state and compares local size and MD5 against the bucket listing. Pick one per catalog and say which in the repository's `AGENTS.md`.
* **Edit the generator, not generated output.** If the repository has a `tools/` pipeline, change the source of the generated catalog.
* **Do not widen the conformance allow-list to make CI pass.** Adding a finding to `ACCEPTED` in `tests/test_conformance.py` hides a defect in the catalog. Fix the finding or record a waiver in `docs/conformance.md` with a tracking issue.
* **Keep the drafts of upstream issues.** When you find a fault in the source data or in a tool, save the text of the issue in `docs/issue-drafts/`. After it is filed, record its URL beside the name of the draft in `docs/issue-drafts/FILED.md`. The next maintainer can then see what was reported and what still waits.
* **Investigate documentation check failures.** Find out whether the docs or data changed, then correct the docs or fix any unintended data change. Do not delete or skip checks to make a run pass.
* **Content types matter.** After changing a file-type mapping, publish with `--force`. A bucket listing omits `Content-Type`, so change detection does not notice.
* **Links and the publish step.** Keep structural links relative in the tracked tree. The catalog then validates at any path. A published root SHOULD include an absolute `self` link (PORTO-CORE-081). The template's `publish.py` does not write that link. Add it in the tracked `catalog.json` with the `public_base` URL.

## Mode C: contribute to someone else's catalog

You have a published `catalog.json` and want to correct something in it.

### Find the repository

Check the root catalog's links. `vcs` names the source repository. `issues` names where to report a problem. Both are best-practice conventions rather than Core requirements, so older catalogs may lack them. If the catalog uses the [STAC VCS Extension](https://github.com/stac-extensions/vcs), the `vcs` link may also carry a branch, commit, or tag.

```bash
curl -fsSL "$CATALOG_URL" | jq -r '.links[] | select(.rel == "vcs" or .rel == "issues") | "\(.rel): \(.href)"'
```

If those links are missing, read the catalog's `description` and `README.md`. Do not guess a repository URL from the catalog id or provider name. If you cannot identify the repository, ask the user.

### Open the pull request

```bash
TMP=$(mktemp -d)
gh repo fork <owner>/<repo> --clone "$TMP/repo"
cd "$TMP/repo"

git checkout -b fix/parcels-license

# make the edit

python3 tests/run_all.py
git add -A
git commit -m "fix: correct the license on the parcels collection"
git push -u origin fix/parcels-license

gh pr create --repo <owner>/<repo> \
  --title "fix: correct the license on the parcels collection" \
  --body-file body.md
```

Run the repository's own checks before pushing. A contribution that fails the maintainer's CI costs them a round trip. Edit the source, not the generated output. Use the repository's pull request template if it has one, and paste the output of the check you ran.

## Reading a Git-backed catalog

Reading one is no different from reading any other Portolan catalog. Use the `reading-portolan` skill. The repository adds context a published catalog does not: `git log` shows why metadata changed, a tag marks a fixed version, and CI results show whether that version passed validation.
