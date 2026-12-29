# Upload many files or very large files to Source Cooperative

`portolan push` is the right tool for most catalogs. Use the tools on this page when the data is not in the folder of the catalog, when a script writes the files one by one, or when the upload has thousands of files that need their own order and record. Upload the data first and the metadata last, so that no link points to a file that is missing.

## Address and credentials

The aws CLI and boto3 use the organization as the bucket and the plain proxy address. `portolan push` uses [another form](../SKILL.md#step-1-gather-information).

```bash
eval "$(source-coop creds --format env)"
export AWS_ENDPOINT_URL_S3=https://data.source.coop
env -u AWS_PROFILE uv run publish.py
```

`env -u AWS_PROFILE` starts the script without your `AWS_PROFILE` setting. When that variable names a profile that this machine does not have, boto3 stops with `ProfileNotFound`, although the credentials are exported.

Unset `AWS_ENDPOINT_URL_S3` before you run `portolan push` in the same shell.

The exported credentials expire. For a long upload, use the [AWS profile](../SKILL.md#the-aws-profile) instead, because boto3 then asks for new credentials by itself.

## Before the full run

1. List the product with `aws s3 ls s3://{org}/{product}/`. This shows that the credentials and the address are right before you send any data.
2. Write two files, one small and one of the usual size. Read both back without credentials, and compare the checksums.
3. Write a list of every file with its size and sha256. Upload from this list, and mark each file that is done, so that a second run continues where the first stopped.
4. Give each run its own id, and never use an id twice. Otherwise the record of a new run hides what an old one did.
5. For paid machines, calculate the cost of the full run from the test, and make the script stop when the cost passes the limit that the user set.

Keep these lists and logs out of the public product.

## What the proxy does not support

The people who published large rasters on Source Cooperative in November 2026 found these limits. Test them again when you depend on one.

| Operation | Result | What to do |
|---|---|---|
| `UploadPartCopy`, which copies or renames a file larger than 5 GB on the server | 501 | Download the file and upload it again under the new name |
| `AbortMultipartUpload`, which cleans up after a stopped upload | Can fail | Let the upload finish. Do not use failed uploads as a routine |
| `ListParts`, which lists the parts of an unfinished upload | 404 | Keep your own record of the parts |

The credentials from `source-coop creds` work only at the proxy. A job that runs on AWS in the region of the product can write to the regional bucket directly, but only with access that Source Cooperative gives you. Ask at hello@source.coop.

## Icechunk stores

No catalog has published an Icechunk store through the proxy yet. Icechunk needs conditional writes, which refuse to replace a file that changed in the meantime. Before you build on it, write a small test store to `https://data.source.coop`, commit two changes, and read it back without credentials. When you link to a store from STAC, write its address without a slash at the end.
