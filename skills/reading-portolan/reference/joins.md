# Check a join before you use it

A join can run without an error and still be wrong. It can match nothing, or it can match one row several times and count it more than once. Count the matches on both sides first.

Put your two files and their key columns in `a` and `b`. Leave the rest as it is:

```sql
WITH a AS (SELECT stop_id AS k FROM read_parquet('https://.../stops.parquet')),
     b AS (SELECT stop_id AS k FROM read_parquet('https://.../route-stops.parquet')),
     a_keys AS (SELECT k, count(*) AS n FROM a WHERE k IS NOT NULL GROUP BY k),
     b_keys AS (SELECT k, count(*) AS n FROM b WHERE k IS NOT NULL GROUP BY k)
SELECT
  (SELECT count(*) FROM a) AS a_rows,
  (SELECT count(*) FROM a WHERE k IS NULL) AS a_null_keys,
  (SELECT count(*) FROM a SEMI JOIN b USING (k)) AS a_matched,
  (SELECT max(n) FROM a_keys) AS a_rows_per_key,
  (SELECT count(*) FROM b) AS b_rows,
  (SELECT count(*) FROM b WHERE k IS NULL) AS b_null_keys,
  (SELECT count(*) FROM b SEMI JOIN a USING (k)) AS b_matched,
  (SELECT max(n) FROM b_keys) AS b_rows_per_key,
  (SELECT coalesce(sum(a_keys.n * b_keys.n), 0) FROM a_keys JOIN b_keys USING (k)) AS joined_rows;
```

Read the result like this:

- `a_matched` and `b_matched` say how many rows have a partner. The rest get lost in an inner join. Report them.
- `a_rows_per_key` and `b_rows_per_key` say how many rows share one key at most. When a side has 1, each of its keys is unique. When both sides have more than 1, the join can make extra rows. It does so when a key repeats on both sides, and then every pair of those rows is in the result.
- `joined_rows` is the size of the result. When it is larger than `a_matched`, some rows of `a` appear more than once. When it is larger than `b_matched`, some rows of `b` do. A `count(*)` or a `sum()` over the result then counts those rows again.

## Three real results

| Join | a rows, matched | b rows, matched | Rows per key, a and b | Joined rows |
|---|---|---|---|---|
| TriMet stops to route stops, on the stop id | 5,947 / 5,947 | 7,728 / 7,728 | 1, 18 | 7,728 |
| Philadelphia vacant land to parcels, on the address | 28,572 / 26,760 | 608,191 / 27,350 | 58, 120 | 27,569 |
| Philadelphia vacant land to parcels, on the parcel id | 28,572 / 0 | 608,191 / 0 | 2, 4 | 0 |

The first join is complete, and one stop belongs to as many as 18 routes. To count stops after that join, use `count(DISTINCT stop_id)`.

The second join looks fine in the first ten rows. It loses 1,812 properties and repeats others, so 27,569 is not a number of properties.

The third join uses two columns that both look like a parcel id but come from different numbering systems. It returns no rows and no error.

## When the match is poor

- **Text keys.** Trim them and use one letter case on both sides, such as `upper(trim(address))`. When `AGENTS.md` describes how the publisher built a key, repeat the same steps.
- **Codes with leading zeros.** `08001` in one file can be the number `8001` in the other. Compare them as text, with `lpad(code::VARCHAR, 5, '0')`.
- **Different years.** Codes change when boundaries change. Check the edition of both files.
- **Ids that are unique in one place only.** An id can repeat in another municipality or another file. Join on both the id and the place.
- **Null keys.** `=` never matches a null with a null. When a null on both sides means the same thing, use `IS NOT DISTINCT FROM`. To list rows with no partner, use `ANTI JOIN`. `NOT IN` returns no rows at all when its list contains a null.

When no column matches well, join on location instead. [spatial-queries.md](spatial-queries.md) has a nearest-feature query that keeps the distance, so that you can judge each match.
