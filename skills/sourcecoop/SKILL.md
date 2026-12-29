---
name: sourcecoop
description: Publish a Portolan catalog on Source Cooperative. Covers the product, sign-in, the addresses for pushing and for reading, uploads from CI, and the check after the upload. Use when a catalog goes to source.coop, or when a push, a sign-in, or a query against Source Cooperative fails.
---

<!-- drift: depends-on: portolan-cli, rashid, portolan-spec, source-coop-cli -->

# Source Cooperative Upload Skill

You are helping a user publish a Portolan catalog to [Source Cooperative](https://source.coop), an open data commons for geospatial data. This skill covers the upload path. To build the catalog from a data source, use the `portolan-bootstrap` skill first, then return here.

The [Portolan spec](https://github.com/portolan-sdi/portolan-spec) is ground truth. The CLI and the validator implement it. Run `portolan <cmd> --help` for the flags of any command below. Do not restate the help text in your answers.

## Prerequisites

To see which tools are missing, run `uv run "$SKILL/../portolan-cli/scripts/preflight.py" --skill sourcecoop`. `SKILL` is the directory of this skill.

Source Cooperative serves its object storage through a data proxy at `data.source.coop`. The [`source-coop` CLI](https://github.com/source-cooperative/source-coop-cli) authenticates you against the proxy and issues temporary S3 credentials. Check for it first:

```bash
source-coop --version
```

This skill describes source-coop 0.4.1. Version 0.4.0 moved sign-in under `source-coop auth` and does not find a login cached by an older version. After an upgrade, run `source-coop auth login` once. Install it with Homebrew, or with the installer script the CLI README documents:

```bash
brew install source-cooperative/tap/source-coop
```

You also need a Source Cooperative account with write access to the repository. The proxy accepts a write from a member of the product or of its organization with the role `write_data`, `maintainers`, or `owners`. The user without access requests it at hello@source.coop.

## Overview

1. Gather the organization and product names.
2. Sign in, check that the product exists, set the remote and the endpoint, and export the credentials.
3. Build and check the catalog.
4. Push.
5. Check the published catalog.

A catalog in a repository that publishes from CI skips the push. It needs steps 1, 2, and 5, and [CI publish via OIDC](#ci-publish-via-oidc).

## Step 1: Gather Information

Ask the user for:

1. The Source Cooperative organization slug (required). Examples: `nlebovits`, `radiant-mlhub`, `vida`.
2. The product name (optional). Defaults to the current directory name.

`portolan push` needs two values. The remote names the product as the bucket, and the endpoint carries the organization:

```
remote:    s3://{product}/
endpoint:  https://data.source.coop/{org}
```

Other S3 tools, such as the aws CLI, use a different form for the same place: `s3://{org}/{product}/` with the endpoint `https://data.source.coop`. Do not give that form to `portolan push`. When a push replaces files, it first copies the old ones to a backup folder in the product and deletes the copies at the end. Source Cooperative refuses that delete when the organization is the bucket, so the push fails. [Leftover push backups](#leftover-push-backups) explains how to clean up after such a push.

The same two values work for every storage region. Source Cooperative stores repositories in more than one region, such as `us-west-2`, `ca-central-1`, and an Azure region in West Europe. The proxy finds the region of the product. The remote contains no region.

Do not push to a regional bucket such as `s3://us-west-2.opendata.source.coop/{org}/{product}/`. The `source-coop` credentials are valid only at the proxy. AWS rejects them at a regional bucket with `InvalidAccessKeyId`. Readers do use the regional bucket, for [partitioned data](#addresses-for-readers).

Ask the user for one more decision when they publish several small datasets: one product for each dataset, or one product for all of them. A dataset with its own title, licence, and citation gets its own product, because the product page shows one README. In a product with a single collection, put the data files next to `collection.json`, without more folders. Add folders when the product holds several collections or many partitions.

## Step 2: Sign in and set the remote

`source-coop auth login` opens a browser for the OAuth2 authorization code flow. It keeps one session for the data proxy and the source.coop API in the OS keyring, or in a file when there is no keyring. `source-coop login` is the older name for the same command:

```bash
source-coop auth login
source-coop auth status
```

`auth login` receives the OAuth2 redirect on a local port. On a machine with no browser, forward a port over SSH and give the same port to `auth login`:

```bash
ssh -L 8400:127.0.0.1:8400 user@server
source-coop auth login --port 8400
```

Run the second command on the server. Open the URL that it prints in a local browser. The port in both commands must be the same, and the SSH connection must stay open until the sign-in ends.

On a server without a keyring, the CLI keeps the session in `~/.cache/source-coop/session.json`. Anyone who can read that file can write to your products. Run `source-coop auth logout` when you leave a shared machine.

### The product

The push writes into a product that already exists. Look it up, and check your role in it:

```bash
source-coop product view {org}/{product} --json
source-coop member list {org}/{product}
```

`product view --json` gives the product's `s3_uri` and `s3_endpoint` in the form for the aws CLI. Do not copy them into `.env`. Use the values from [Step 1](#step-1-gather-information). The product's member list leaves out members of the organization, so run `source-coop member list {org}` for them too.

When the product does not exist, the push fails with [`bucket not found`](#bucket-not-found). Create the product first:

```bash
source-coop product create {org}/{product}
```

The command asks for the title, the description, the data connection, and the visibility. Without a terminal, give them all as flags, or create the product on the website. Confirm the values with the user first:

- **Data connection.** This is the storage behind the product, and you cannot change it later. A read-only connection refuses every write.
- **Product name.** It becomes part of every URL. Use a short name in lower case with hyphens.
- **Visibility.** Choose `unlisted` for a new catalog when the data connection allows it. Then the product is not in the public lists while you check it. Do not count on `unlisted` to protect data that must stay secret. After the checks in [Step 5](#step-5-check-the-published-catalog) pass, run `source-coop product edit {org}/{product} --visibility public`.

You need the right to create products in the organization. If the command refuses, ask an owner of the organization to create the product and to give you write access.

### The remote

The remote is the destination that `portolan push` writes to. `portolan push` reads the destination from `PORTOLAN_REMOTE` when you give it no argument.

The CLI refuses to store `remote`, `profile`, `region`, and `s3_endpoint` in `.portolan/config.yaml`. That file is pushed with the catalog. Put the remote and the proxy endpoint in `.env` at the catalog root. `portolan push` excludes `.env` from the upload.

```bash
cat > .env << 'EOF'
PORTOLAN_REMOTE=s3://{product}/
PORTOLAN_S3_ENDPOINT=https://data.source.coop/{org}
EOF

unset AWS_ENDPOINT_URL_S3
portolan config list
```

`config list` shows `remote` and `s3_endpoint` with `(from env)`. Without the endpoint, the push goes to AWS and fails with `InvalidAccessKeyId`.

The `unset` line matters when your shell sets `AWS_ENDPOINT_URL_S3` for other tools. In portolan-cli 0.10.0, that variable replaces the endpoint in `.env`, although `config list` still shows the value from `.env`.

### The credentials

`portolan push` reads the credentials from the `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, and `AWS_SESSION_TOKEN` environment variables. Export them in the shell you push from:

```bash
eval "$(source-coop creds --format env)"
```

The credentials expire, and the shell keeps the old values. `source-coop creds` renews expired credentials with the cached session. When an upload fails with `AccessDenied` or `403 Forbidden`, run the `eval` line again.

### The AWS profile

portolan-cli 0.10.0 reads `endpoint_url` from an AWS profile. With the
`portolan-cli[aws]` extra installed, it also runs the profile's
`credential_process` through botocore and can refresh credentials during a
transfer. Select the profile with `portolan push --profile source-coop`, or
set `AWS_PROFILE=source-coop`. The environment export above also works.

Keep `PORTOLAN_S3_ENDPOINT` in `.env` when you push with this profile. The profile's `endpoint_url` below has no organization, because the other tools need it that way. The value in `.env` takes precedence over it.

The aws CLI, boto3, rclone, and DuckDB run `credential_process` from `~/.aws/config`. The [Source Cooperative docs](https://docs.source.coop/upload-with-the-cli) give this profile:

```ini
[profile source-coop]
credential_process = source-coop creds
endpoint_url = https://data.source.coop
```

Use the same profile to list the prefix and confirm what the push wrote:

```bash
aws s3 ls s3://{org}/{product}/ --profile source-coop --recursive
```

### CI publish via OIDC

Local publishing can use `AWS_PROFILE=source-coop` with the profile above. CI uses a service account and a GitHub OpenID Connect (OIDC) token. Follow Source Cooperative's [automated access guide](https://docs.source.coop/automated-access) for the current sign-in UI and credential exchange.

1. Look for an existing service account with `source-coop service-account list {org}`. Create one only when none fits. An account that exists already gets access with `source-coop service-account edit <id> --access {org}/{product}=write`. Give it write access to the products that this repository publishes and no others.
2. Create a GitHub environment named `source-coop`, and limit it to the branch that publishes.
3. Create the service account, and let it trust that environment:

```bash
source-coop service-account create {org}--{name} --name "{name}" --access {org}/{product}=write
source-coop service-account sign-in add {org}--{name} --github {owner}/{repo} --environment source-coop
```

4. Set the Actions variable `SOURCE_SA_ID` of the environment to the ID of the service account.
5. Look at the trusted subject with `source-coop service-account view {org}--{name}`. It must match the subject that GitHub sends for this repository, and end in `:environment:source-coop`:

```bash
gh api repos/{owner}/{repo}/actions/oidc/customization/sub
```

Some repositories have numeric ids in the subject, in the form `repo:<owner>@<owner-id>/<repo>@<repo-id>`. The CLI asks GitHub which form applies. For a private repository, it needs `GH_TOKEN` to do that. [GitHub's OIDC reference](https://docs.github.com/en/actions/reference/security/oidc) explains the forms.

Add the credential step to the existing publish job, with `environment: source-coop` and `id-token: write`:

```yaml
jobs:
  publish:
    runs-on: ubuntu-latest
    timeout-minutes: 15
    environment: source-coop
    permissions:
      contents: read
      id-token: write
    env:
      # For the aws CLI and boto3, which use s3://{org}/{product}/.
      # A step that runs portolan push needs https://data.source.coop/{org} here.
      AWS_ENDPOINT_URL_S3: https://data.source.coop
    steps:
      # Keep the repository's checkout and dependency setup steps here.
      - name: Sign in to Source Cooperative
        uses: aws-actions/configure-aws-credentials@a7f813323b74cca5ad725a7438839cc3654d731d # v6
        with:
          role-to-assume: arn:aws:iam::${{ vars.SOURCE_SA_ID }}:role/FullAccess
          audience: https://data.source.coop
          sts-endpoint: https://data.source.coop/.sts
          aws-region: us-west-2
      # Run the repository's publishing script after sign-in.
```

Keep the existing publishing script and concurrency group. Test authentication with a read-only listing of the granted prefix before uploading. For `AccessDenied`, check the account ID, product grant, and exact subject, including the environment suffix. Do not broaden trust to bypass a mismatch.

## Step 3: Build and check the catalog

Build the catalog with the [`portolan-bootstrap`](../portolan-bootstrap/SKILL.md) skill, or with the commands in the [`portolan-cli`](../portolan-cli/SKILL.md) skill. Styles belong to the `portolan-styles` skill. Most uploads are copies of data from another organization, so the publisher of the data and the host of the catalog differ. The host is whoever maintains the catalog, not AWS or Source Cooperative.

Run `portolan check` before every push, and fix every error.

## Step 4: Push

Push from a shell with fresh credentials:

```bash
eval "$(source-coop creds --format env)"
portolan push --dry-run
portolan push --verbose
```

For thousands of files, or for files larger than 5 GB, read [bulk-upload.md](reference/bulk-upload.md) first.

## Step 5: Check the published catalog

```bash
rashid check https://data.source.coop/{org}/{product}/catalog.json
```

This reads the published files and tests range requests and CORS headers (PORTO-CORE-043, PORTO-CORE-045).

Caches can serve an old `collection.json` or `catalog.json` for some minutes after a push. When the check reports something that you fixed, ask for a fresh copy and compare it with the local file before you push again:

```bash
curl -fsS -H 'Cache-Control: no-cache' \
  "https://data.source.coop/{org}/{product}/catalog.json?t=$(date +%s)" | diff - catalog.json
```

A script that runs after an upload and reads the same file needs this too. Otherwise it can work from the version before the upload.

Then open the catalog in the browser and confirm that the default style shows data: `https://browser.portolan-sdi.org/#/external/data.source.coop/{org}/{product}/catalog.json`.

## Addresses for readers

| Use | Address |
|---|---|
| A page for people | `https://source.coop/{org}/{product}` |
| One file, for a program | `https://data.source.coop/{org}/{product}/<path>` |
| A set of partition files, for `partition:glob` | `s3://<region>.opendata.source.coop/{org}/{product}/<path>/*.parquet` |
| `portolan push`, never for readers | `s3://{product}/` with the endpoint `https://data.source.coop/{org}`, as in [The remote](#the-remote) |

Use the first form in descriptions, READMEs, `metadata.yaml` links, issues, and pull requests. Use the second for the `href` of STAC assets, for `curl`, and for DuckDB queries on one file.

### Partitioned data

A pattern with `*` needs a listing of the folder, and plain HTTPS has none. DuckDB sends the `*` as part of the file name and gets 404. So `partition:glob` must name the bucket (PORTO-FMT-064).

The bucket depends on the data connection of the product. `us-west-2.opendata.source.coop` and `ca-central-1.opendata.source.coop` are two of them. Take the region from the product's data connection, and prove that the address works without credentials:

```bash
aws s3 ls s3://us-west-2.opendata.source.coop/{org}/{product}/ --no-sign-request --region us-west-2
```

A product on an Azure connection has no such S3 bucket. Test a listing before you publish a pattern for it.

The bucket name contains dots, and the usual S3 address then fails the TLS check. So readers need a setup for path addressing. [Read a public S3 glob](../reading-portolan/SKILL.md#read-a-public-s3-glob) has the DuckDB query. Copy it into the collection's `AGENTS.md` with the real region and the real glob, and run it before you publish. Say in the same place that one file needs no setup at all.

### Links in a README

Source Cooperative shows the README on the product page. Write full URLs in it. The page address has no slash at the end, so a relative link such as `AGENTS.md` opens a page outside the product.

Give each link a label that says what is behind it: the publisher's page, the original file, the schema documentation, or this catalog. Do not call every external page "source".

To test a link to `source.coop`, look at the page. The site answers 200 for every path, also for paths that do not exist, so the status code proves nothing.

## Troubleshooting

### InvalidAccessKeyId

AWS received the request, not the proxy. The URL in the error contains an `amazonaws.com` host.

1. Check that `.env` sets `PORTOLAN_S3_ENDPOINT=https://data.source.coop/{org}`.
2. Check that `PORTOLAN_REMOTE` takes the form `s3://{product}/`. A regional bucket such as `us-west-2.opendata.source.coop` sends the request to AWS.

### Access denied or 403 Forbidden

The credentials expired, or they do not cover the prefix.

1. Run `source-coop creds`. When its error includes `Run 'source-coop auth login'`, run `source-coop auth login`.
2. Run `eval "$(source-coop creds --format env)"` again in the shell you push from.
3. Check that `PORTOLAN_S3_ENDPOINT` names the organization and `PORTOLAN_REMOTE` names the product that you have write access to. `source-coop member list {org}/{product}` and `source-coop member list {org}` show your role.
4. Contact hello@source.coop for access to a different repository.

### Push stalls at 169.254.169.254

The push found no credentials and queried the instance metadata service. The error names `http://169.254.169.254/latest/api/token`.

1. If you use an AWS profile, check that portolan-cli has the `aws` extra and that the selected profile can return credentials.
2. Run `eval "$(source-coop creds --format env)"` in the shell you push from.

### Bucket not found

The proxy returns `NoSuchBucket: bucket not found: {name}` when the first path segment of the request is not an organization.

- When the name is your product, the request had no organization. Check that `PORTOLAN_S3_ENDPOINT` ends in `/{org}` and that `AWS_ENDPOINT_URL_S3` is not set.
- When the name is your organization, check its spelling in `PORTOLAN_S3_ENDPOINT`.
- When both are right, the product may not exist yet. Look it up and create it as in [The product](#the-product).

### Leftover push backups

A push that used `s3://{org}/{product}/` as the remote reports `Could not delete the backup ...` and exits with an error. The first push to an empty product succeeds, because it replaces nothing. A later push fails when it uploads a new version of the data.

The new data is live in spite of the error. The copies of the old files stay in the product under `.portolan/push-backup/`, where anyone can read them if the product is public. Later pushes do not remove them.

1. Correct `.env` as in [the remote](#the-remote), and run `portolan push` again. It must finish without an error.
2. Check the published catalog as in [Step 5](#step-5-check-the-published-catalog). Delete the backups only after this check passes and while no push is running. After an interrupted push, a backup can be the only copy of an old file.
3. List the backups, delete them, and list again. The second listing must be empty:

```bash
aws s3 ls s3://{org}/{product}/.portolan/push-backup/ --recursive --profile source-coop
aws s3 rm s3://{org}/{product}/.portolan/push-backup/ --recursive --profile source-coop
aws s3 ls s3://{org}/{product}/.portolan/push-backup/ --recursive --profile source-coop
```

### Push conflict

Someone else pushed since your last pull. `portolan pull` requires the remote URL as an argument:

```bash
portolan pull s3://{product}/
portolan push
```

### Slow uploads

`--concurrency` sets the uploads within one collection, and `--workers` the collections that upload at the same time. Raise `--concurrency` first. On a home network, leave `--adaptive` on and lower `--chunk-concurrency` instead.

### Live probe fails

A CORS or range finding from `rashid check` names a host you do not control. Report it to hello@source.coop with the failing URL and the rule id.
