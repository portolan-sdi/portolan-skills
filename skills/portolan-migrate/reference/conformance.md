# Check partitions before you publish

A published catalog names its partitions with a bucket address such as `s3://` (PORTO-FMT-064). Before the upload there is nothing at that address, so the validator cannot read the partitions. It can read them from your disk when the pattern is a relative path. Do not use a `file://` pattern for this. rashid then leaves the partitions unread, and the report has no error about the data.

[`tools/validate_with_data.py`](tools/validate_with_data.py) makes a temporary copy of the catalog with relative paths, links the partition files into it, and runs rashid with all the data checks. The checksums still match, because the links lead to the same files. Two results need an explanation:

- `PTL-PRT-002` at `/partition:glob` always appears, because the pattern in the temporary copy is relative. Ignore it there. Never add it to `ACCEPTED`, because in the published catalog it is a real fault.
- Any other error is a real one, and the `PTL-DAT-*` rules are about the data.

Test the check itself once. Put a partition with a row group of more than 150,000 rows (PORTO-FMT-009) into the temporary copy, and confirm that `PTL-DAT-008` appears.

Everything below this line is text for `docs/conformance.md` in the catalog's repository.

<!--
The catalog template ships docs/conformance.md. It records the rashid version
floor and the empty ACCEPTED set. Start from that
file. Add the section below only when the catalog has a partitioned collection
whose `partition:glob` is remote or absolute. Replace every <PLACEHOLDER>.
-->

## Checks the CI Gate Omits

`tests/test_conformance.py` runs rashid with `--no-data`. The
`<PLACEHOLDER: collection>` publishes its partitions through
`<PLACEHOLDER: s3://... glob>` (PORTO-FMT-064).

`tools/validate_with_data.py` runs the data checks before every publish. It
rewrites the glob to a local relative pattern in a throwaway tree. There it
expects `PTL-PRT-002` and fails on any other error.

After publishing, run `rashid check "$CATALOG_URL" --data-scope all` to list
the bucket glob anonymously and sample the partition footers.

Last run on <PLACEHOLDER: YYYY-MM-DD> against rashid
<PLACEHOLDER: version>: <PLACEHOLDER: N> partitions, one schema, largest row
group <PLACEHOLDER: N> rows, no data errors.

A negative control on the same date, a partition with a row group over the
150,000-row cap (PORTO-FMT-009), made `PTL-DAT-008` fire at
`/partition:glob`.

<!--
When you accept a deviation, add a row and a section explaining it, like this:

| Rule | Where | Why accepted | Tracking |
|---|---|---|---|
| <PTL rule id> | <where it fires> | <why the catalog cannot satisfy it yet> | <org/repo#N> |

Then add the rule id to ACCEPTED in tests/test_conformance.py. Both, or
neither.
-->
