# Publish to your own bucket

For Source Cooperative, use the [`sourcecoop`](../../sourcecoop/SKILL.md) skill. This page covers a bucket that you run on another host.

## What the host must do

A published catalog needs three things from the host, and storage providers do not turn them all on by default:

- Range requests, so that a reader can open part of a large file (PORTO-CORE-043).
- CORS headers, so that a browser can read the files (PORTO-CORE-045).
- An anonymous listing of the bucket, if the catalog has partitioned data. A `partition:glob` pattern works only when the reader's tool can list the files (PORTO-FMT-064).

Check the first two on the published address with `portolan check --live --url <public base>`. Check the listing with `aws s3 ls s3://<bucket>/<prefix>/ --no-sign-request --endpoint-url <endpoint>`.

## Cache headers

A host with a cache in front, such as Cloudflare or CloudFront, keeps a copy of each file for the time that the `Cache-Control` header gives. After an update, readers then get old metadata with new data, or the reverse. Set the header for each kind of file:

| Files | `Cache-Control` |
|---|---|
| `catalog.json`, `collection.json`, READMEs, and small state files | `public, max-age=300` |
| Data that you replace at the same address, such as `latest/` | `public, max-age=300` |
| A version that never changes, in a folder with its date | `public, max-age=31536000, immutable` |
| Files that wait for a check before they go public | `no-store` |

After each publish, look at the header of one file of each kind:

```bash
for path in catalog.json latest/roads.parquet versions/2026-07/roads.parquet; do
  echo "$path: $(curl -fsSI "https://data.example.org/$path" | grep -i '^cache-control')"
done
```

Two habits of upload tools leave the wrong header in place:

- **They skip files that did not change.** rclone and `aws s3 sync` compare the content or the size and date, and not the header. A new header for an old file is never sent. Upload the file again with `rclone copyto --ignore-times`.
- **A copy inside the bucket keeps the old header.** A file copied from a staging folder brings `no-store` with it. With rclone, add `--metadata --metadata-set cache-control="public, max-age=300"`. Version 1.60 ignores this setting for copies inside the bucket, so check the result.

## Cloudflare R2

- **Give the bucket its own domain.** The `r2.dev` address is limited in speed, and Cloudflare offers it for tests only. Set the CORS policy on the bucket.
- **A token for objects only.** Such a token cannot create buckets, and rclone tries to do that when a file is new. The upload fails with 403, while an upload that replaces a file works. Set `no_check_bucket = true` in the rclone configuration, or `RCLONE_CONFIG_R2_NO_CHECK_BUCKET=true` in CI. Replace `R2` with the name of your remote in upper case.
- **Name what you upload.** Use `rclone copy` with the files or `--include` patterns that belong to the job. `rclone sync` deletes everything at the target that is not in the local folder, and a CI job rarely has the whole catalog.
- **Save the log of a long job.** When a build runs for hours, copy its log and a file with the current time to a private bucket every few minutes. After a runner dies, GitHub often has no log.

### Listing a public R2 bucket

An R2 bucket with a public domain does not answer listings, so a `partition:glob` pattern finds nothing. Choose one of these:

- Publish single files, or one STAC item for each file, and no pattern.
- Put a small Cloudflare Worker in front that answers the S3 `ListObjectsV2` request from the bucket. The [osm-geoparquet Worker](https://github.com/gsueur/osm-geoparquet/blob/main/api/src/index.js) is a working example that DuckDB can query.

A Worker of this kind must do the following:

- Answer `GET`, `HEAD`, and `OPTIONS`, and refuse everything that writes.
- Pass on `Range`, `If-None-Match`, and `If-Modified-Since`, and send the CORS headers with every answer, also with errors.
- Follow the listing to its end. R2 looks at no more than 1,000 files in one call, also when you ask only for folder names. A Worker that makes one call leaves folders out without an error. Repeat the call with the `cursor` while `truncated` is true.
