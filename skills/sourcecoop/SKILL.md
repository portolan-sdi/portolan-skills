---
name: sourcecoop
description: Upload geospatial data to Source Cooperative with proper metadata and READMEs using Portolan CLI.
---

<!-- drift: depends-on: portolan-cli, rashid, portolan-spec, source-coop-cli -->

# Source Cooperative Upload Skill

You are helping a user publish a Portolan catalog to [Source Cooperative](https://source.coop), an open data commons for geospatial data. This skill covers the upload path. To build the catalog from a data source, use the `portolan-bootstrap` skill first, then return here.

The [Portolan spec](https://github.com/portolan-sdi/portolan-spec) is ground truth. The CLI and the validator implement it. Run `portolan <cmd> --help` for the flags of any command below. Do not restate the help text in your answers.

## Prerequisites

Source Cooperative serves its object storage through a data proxy at `data.source.coop`. The [`source-coop` CLI](https://github.com/source-cooperative/source-coop-cli) authenticates you against the proxy and issues temporary S3 credentials. Check for it first:

```bash
source-coop --version
```

This skill describes version 0.4.1. Version 0.4.0 moved sign-in under `source-coop auth` and does not find a login cached by an older version. After an upgrade, run `source-coop auth login` once. Install it with Homebrew, or with the installer script the CLI README documents:

```bash
brew install source-cooperative/tap/source-coop
```

You also need a Source Cooperative account with write access to the repository. The proxy accepts a write from a member of the product or of its organization with the role `write_data`, `maintainers`, or `owners`. The user without access requests it at hello@source.coop.

## Workflow Overview

1. Gather the organization and product names.
2. Sign in with `source-coop auth login`, confirm the product, set the remote and the endpoint in `.env`, and export the credentials.
3. Initialize the catalog with a license.
4. Add files.
5. Write metadata: contact, license, providers, `source_url`.
6. Generate READMEs and write `AGENTS.md`.
7. Run the validator locally.
8. Push, then probe the published host.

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

Do not use a regional bucket such as `s3://us-west-2.opendata.source.coop/{org}/{product}/` or `s3://ca-central-1.opendata.source.coop/{org}/{product}/`. The `source-coop` credentials are valid only at the proxy. AWS rejects them at a regional bucket with `InvalidAccessKeyId`.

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

Run the second command on the server. Open the URL that it prints in a local browser.

### The product

The push writes into a product that already exists. Look it up, and check your role in it:

```bash
source-coop product view {org}/{product} --json
source-coop member list {org}/{product}
```

`product view --json` gives the product's `s3_uri` and `s3_endpoint` in the form for the aws CLI. Do not copy them into `.env`. Use the values from [Step 1](#step-1-gather-information). The product's member list leaves out members of the organization, so run `source-coop member list {org}` for them too. When the product does not exist, `source-coop product create {org}/{product}` creates it. Choose the data connection with care: you cannot change it after creation, and a read-only connection refuses every write.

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

1. Inspect existing service accounts and workflow trust before creating another. Grant read and write access to the product through that service account.
2. Create a GitHub environment named `source-coop`. Set its Actions variable `SOURCE_SA_ID` to the service account ID. In Source Cooperative, add a GitHub workflow sign-in for the repository and choose Environment `source-coop`.
3. Check the repository's subject configuration with the read-only commands below. Use `sub_claim_prefix` when the response provides it. With immutable subjects, it has the form `repo:<owner>@<owner-id>/<repo>@<repo-id>`. Retain the numeric IDs.

```bash
gh api repos/{owner}/{repo}/actions/oidc/customization/sub
gh api repos/{owner}/{repo} --jq '{owner: .owner.login, owner_id: .owner.id, repo: .name, repo_id: .id}'
```

An environment job needs the subject suffix `:environment:source-coop`, rather than `:ref:refs/heads/main`. Compare the exact trusted subject with the repository's configuration. [GitHub's OIDC reference](https://docs.github.com/en/actions/reference/security/oidc) explains immutable prefixes and custom subjects. Older repositories can use the name-only prefix. Check the format for each repository. Restrict the environment's deployment branches to the intended publishing branch.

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

## Step 3: Initialize Catalog

`portolan init` requires a license. With `--auto` and no `--license`, it exits with `PRTLN-VAL004`. Every collection inherits the catalog license, and `portolan add` refuses a collection without one.

```bash
portolan init --title "{product_title}" --auto --license CC-BY-4.0
portolan info
```

`init` writes `catalog.json`, `AGENTS.md`, and `README.md` beside each other, linked with `rel: agents` and `rel: describedby` (PORTO-CORE-005, PORTO-CORE-061, PORTO-CORE-062). It also writes `versions.json`. That file is a CLI artifact, not part of the spec.

## Step 4: add files

Files must sit in collection subdirectories. Files at the catalog root are skipped.

```bash
mkdir -p buildings
mv *.parquet buildings/
portolan add .
```

Add `--pmtiles` for vector collections so the catalog provides a render path (PORTO-CORE-065). The CLI writes the PMTiles as a `rel: pmtiles` link with a `pmtiles:layers` array (PORTO-FMT-011) and a default style asset under `styles/`.

## Step 5: write metadata

`portolan metadata init` writes a `.portolan/metadata.yaml` template at every STAC level. `portolan metadata validate` requires `contact.name`, `contact.email`, and `license`. The CLI requires no other field. The spec requires more.

Fill these fields at every level:

- `contact`: name and email of the maintainer.
- `license`: an SPDX identifier.
- `providers`: at least one `producer`, the organization that created the data (PORTO-CORE-047). The `host` is whoever maintains this catalog, not AWS or Source Cooperative. Leave the host out and the CLI derives it from `contact`. The host needs a `url` or an `email` (PORTO-CORE-051).
- `source_url`: the page the data came from.

Most Source Cooperative uploads are mirrors. The producer and the host differ. For a mirror, the spec requires a `via` link of type `text/html` to the original source (PORTO-CORE-053) and a top-level `updated` field set at each sync (PORTO-CORE-057). The CLI derives both from `providers` and `source_url` when you run `portolan add`. When the source publishes its own STAC catalog, add a `canonical` link to that STAC root as well (PORTO-CORE-054).

Temporal defaults for items without a date live under `defaults.temporal` in the same file. There is no `temporal_extent` key.

Recommended fields: `keywords`, `citation`, `attribution`, `processing_notes`, and `known_issues`.

```bash
portolan metadata init
portolan metadata validate
```

## Step 6: Generate READMEs and write AGENTS.md

```bash
portolan readme
```

Never hand-edit a generated README. Edit `.portolan/metadata.yaml` and regenerate. PORTO-CORE-063 requires four things in the README:

- the title
- the description
- the license
- the data provenance

`AGENTS.md` is not generated from metadata. The CLI scaffolds a stub. Replace the stub at the catalog and at every collection with real content. Describe the data, explain how the files connect, and show queries you ran against the data. Follow the `portolan-bootstrap` skill and `specs/best-practices/documentation.md` for what belongs there.

## Linking to Source Cooperative

Source Cooperative serves the same objects under two hostnames. `source.coop` renders a page a person can read. `data.source.coop` returns raw bytes.

- `source.coop`: the human-facing host. Use it in `metadata.yaml` links, STAC `description` fields, generated READMEs, and issue and pull request bodies.
- `data.source.coop`: STAC asset `href` values, `curl`, DuckDB `read_parquet()`, anything a client resolves programmatically.

```
https://source.coop/{org}/{product}                       # human-facing page
https://data.source.coop/{org}/{product}/catalog.json     # machine-facing bytes
```

## Step 7: Validate before push

An object conforms only when it passes the validator. Run it before every push and fix every error:

```bash
portolan check
```

Read the PTL rule ids in the output. Each one cites the spec requirement it enforces.

## Step 8: Push and probe

Push from a shell with fresh credentials:

```bash
eval "$(source-coop creds --format env)"
portolan push --dry-run
portolan push --verbose
```

`--workers` sets the number of parallel collections and has no cap. `--concurrency` sets the concurrent uploads within a collection and defaults to 8. On a home network, leave `--adaptive` on and lower `--chunk-concurrency` before you raise anything.

After the push, check the published catalog with standalone rashid 0.5.2.
The host must honor range requests for files read in parts (PORTO-CORE-043)
and provide CORS headers for metadata and assets (PORTO-CORE-045).

```bash
rashid check https://data.source.coop/{org}/{product}/catalog.json
```

Then open the catalog in the browser and confirm the default style renders visible data: `https://browser.portolan-sdi.org/#/external/data.source.coop/{org}/{product}/catalog.json`.

## Styles

Styles are collection-level assets with the `style` role and media type `application/vnd.mapbox.style+json` (PORTO-CORE-069, PORTO-FMT-015). With more than one style, exactly one asset carries both `style` and `default` (PORTO-CORE-070). The CLI writes the source URL in each style as `pmtiles://../<file>.pmtiles`. A bare relative path fails to load in MapLibre. There is no `portolan:styles` array in the spec.

Style files upload with `portolan push` like any other asset. For how many styles to write and what they should show, follow the `portolan-bootstrap` skill and `specs/best-practices/styling.md`.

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

### Leftover push backups

A push that used `s3://{org}/{product}/` as the remote reports `Could not delete the backup ...` and exits with an error. The first push to an empty product succeeds, because it replaces nothing. A later push fails when it uploads a new version of the data.

The new data is live in spite of the error. The copies of the old files stay in the product under `.portolan/push-backup/`, where anyone can read them if the product is public. Later pushes do not remove them.

1. Correct `.env` as in [the remote](#the-remote), and run `portolan push` again. It must finish without an error.
2. Check the published catalog as in [Step 8](#step-8-push-and-probe). Delete the backups only after this check passes and while no push is running. After an interrupted push, a backup can be the only copy of an old file.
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

Raise `--concurrency` first, then `--workers` when the catalog has many collections. Watch for errors.

### Metadata validation fails

Run `portolan metadata validate`. Add the missing `contact.name`, `contact.email`, or `license` to the named `metadata.yaml`.

### Live probe fails

A CORS or range finding from `rashid check --live` names a host you do not control. Report it to hello@source.coop with the failing URL and the rule id.

## Complete Example

```bash
cd ~/data/phl-aerial-imagery
portolan init --title "Philadelphia Aerial Imagery" --auto --license CC-BY-4.0
cat > .env << 'EOF'
PORTOLAN_REMOTE=s3://phl-aerial-imagery/
PORTOLAN_S3_ENDPOINT=https://data.source.coop/nlebovits
EOF
source-coop auth login
portolan add . --pmtiles
portolan metadata init
# Edit .portolan/metadata.yaml: contact, license, providers, source_url
portolan metadata validate
portolan readme
# Write AGENTS.md at the catalog and at every collection
portolan check
eval "$(source-coop creds --format env)"
portolan push --verbose
rashid check --live \
  --live-base-url https://data.source.coop/nlebovits/phl-aerial-imagery/ .
```
