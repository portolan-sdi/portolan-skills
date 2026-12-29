# Sources that publish fixed releases

The publisher puts out a finished set of files, such as `roads_2026-07.zip`, and later puts out a new set. The files of one release should not change. A full rebuild on a schedule is a waste here. Record what you downloaded, and let a scheduled job tell you when the source no longer matches the record.

The job publishes nothing. A new release can bring a new schema, a new licence, or new terms, so a person decides what to do with it. The job only compares, and copies nothing from the source, so it is not a sync. It leaves `updated` at the time of the last sync.

[global-surface-water](https://github.com/portolan-mirrors/global-surface-water) and [wb-fwi](https://github.com/nlebovits/wb-fwi) follow this design.

## Record the release

Commit a manifest that lists every file you downloaded from the source. [`scripts/check_upstream.py`](../scripts/check_upstream.py) fills it in. Copy the script to `tools/` in the catalog's repository, and start the manifest by hand with the URLs and the collections built from each file:

```json
{
  "release": "2026-07",
  "doi": "10.5281/zenodo.123",
  "listing": {"url": "https://example.org/downloads/", "pattern": "roads_.*[.]zip"},
  "files": [
    {"url": "https://example.org/downloads/roads_a.zip", "collections": ["roads"]}
  ]
}
```

Then record the size, the ETag, the date, and the sha256 of each file:

```bash
uv run tools/check_upstream.py record upstream.json --downloads downloads/
```

With `--downloads`, the script compares each downloaded file with the source first, and writes nothing when one does not match. It names each file whose content it could not verify, because some servers give no checksum. Run it before you convert anything. Keep the manifest when you delete the downloads.

| Field | Meaning |
|---|---|
| `release`, `doi` | What the publisher calls this release |
| `listing` | Optional. A page or API answer that links to the files, and a pattern for the links that belong to this dataset. It lets the check find new files |
| `files[].url` | Where the file came from |
| `files[].collections` | The collections to rebuild when the file changes |
| `files[].size`, `etag`, `last_modified` | What the source said on the day of the download |
| `files[].sha256` | The checksum of your download. Compare it with the publisher's checksum when there is one. A later `record` without `--downloads` removes it when the file changed |

An ETag is not always a checksum. On S3 it is the MD5 of a file only when it has no `-` in it. A value such as `7a01...314f-2` belongs to a file uploaded in two parts, and it changes when somebody uploads the same bytes with other part sizes. The script knows the common part sizes. When it reports a new ETag with the same size, download the file and compare the sha256 before you rebuild.

## Check it on a schedule

```bash
uv run tools/check_upstream.py check upstream.json
```

| Exit code | Meaning |
|---|---|
| 0 | Every file matches |
| 3 | A file changed, appeared, or went away. The report names each one |
| 4 | The check failed, or there was nothing to compare, for example because the server stopped sending an ETag. Also when more than half of the files are gone and the listing names no new file, or when the listing omits files that match its pattern and are still available |

Keep code 4 apart from code 3. A source that is down for a day has not changed, and a broken page must not look like a release with fewer files. One case is hard to tell apart: a server that answers every address with the same maintenance page and status 200 gives code 3. When all files changed at once, open one before you believe the report.

This workflow keeps one open issue. The issue closes when the source matches the manifest again. A failed check goes into the same issue, because nobody notices a check that stopped working.

```yaml
name: Upstream check
on:
  schedule:
    - cron: "17 5 * * 1"
  workflow_dispatch:
permissions:
  contents: read
concurrency:
  group: upstream-check
jobs:
  check:
    runs-on: ubuntu-latest
    timeout-minutes: 20
    permissions:
      contents: read
      issues: write
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7
        with:
          persist-credentials: false
      - uses: astral-sh/setup-uv@36300bab3f61b84e19f32b6bd26b7897f3c7e951 # v10
      - name: Compare the source with the manifest
        id: check
        # Less than the limit of the job, so that the next step still runs.
        timeout-minutes: 12
        run: |
          code=0
          uv run tools/check_upstream.py check upstream.json > report.md || code=$?
          echo "code=$code" >> "$GITHUB_OUTPUT"
          cat report.md >> "$GITHUB_STEP_SUMMARY"
      - name: Open, update, or close the issue
        if: always()
        env:
          GH_TOKEN: ${{ github.token }}
          GH_REPO: ${{ github.repository }}
          CODE: ${{ steps.check.outputs.code }}
          RUN: ${{ github.server_url }}/${{ github.repository }}/actions/runs/${{ github.run_id }}
        run: |
          case "$CODE" in
            0) title="" ;;
            3) title="The source changed" ;;
            *) title="The check of the source failed" ;;
          esac
          [ -s report.md ] || echo "The check stopped before it wrote a report." > report.md
          # GitHub refuses an issue with more than 65,536 characters.
          if [ "$(wc -c < report.md)" -gt 60000 ]; then
            head -c 60000 report.md | sed '$d' > issue.md
            echo "- The list is longer than an issue can be." >> issue.md
          else
            cp report.md issue.md
          fi
          printf '\nThe full report is in the summary of [this run](%s).\n' "$RUN" >> issue.md
          gh label create upstream-check --force
          number=$(gh issue list --label upstream-check --state open --json number --jq '.[0].number // empty')
          if [ -z "$title" ]; then
            [ -z "$number" ] || gh issue close "$number" --comment "The source matches the manifest again."
          elif [ -n "$number" ]; then
            gh issue edit "$number" --title "$title" --body-file issue.md
          else
            gh issue create --title "$title" --label upstream-check --body-file issue.md
          fi
```

The check step has its own time limit, because one server that does not answer can take minutes. When the step runs out of time, the issue still appears and the job fails.

Pick a minute that is not on the hour, because many jobs start then. This job commits nothing, so GitHub turns the schedule off after 60 days without activity in the repository. [Compute for the job](../SKILL.md#compute-for-the-job) explains that rule.

## When a new release comes out

1. Compare the schema, the licence, and the row counts with the current release.
2. Download the files, and record them in the manifest.
3. Rebuild only the collections that the manifest names for the changed files. A cached download or conversion is valid only for the same URL, the same checksum, and the same conversion settings. The same file name and size prove nothing.
4. When one download fails, stop, and leave the published catalog as it is.
5. Publish, and commit the manifest in the same change.

Three cases need more care:

- **The build runs on a workstation.** When the source blocks CI or the files are too large for it, run the build and the upload by hand. The scheduled check and the metadata checks still run in CI.
- **You rebuild from your own published file.** When the source cannot be downloaded again, keep one untouched copy, for example under `_source/`, before you replace the file.
- **The release comes from several copies.** When you collect the parts from more than one mirror, take the list of parts from the publisher. Compare a sample of the parts between the mirrors before the full run, and record in the manifest which mirror supplied each part.

When a link such as `latest.zip` breaks, use the file with the date in its name, and check its checksum. When the source offers a file with only the changes, use that instead of the whole release.

When the source blocks you or goes away, read [disappearing-sources.md](disappearing-sources.md).
