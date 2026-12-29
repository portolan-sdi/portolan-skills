# Survey estimates and comparisons over time

The examples use the US Census mirror at `https://data.source.coop/portolan-mirrors/us-census-catalog/`. The counts in the comments are from December 2026.

## Read a margin of error

In that catalog, `pct_commute_transit` is an estimate from a survey, `pct_commute_transit_moe` is its margin of error, and `pct_commute_transit_cv` is its coefficient of variation. The true value is probably between the estimate minus the margin and the estimate plus the margin. "Probably" here means 90 percent for the US Census. Other publishers use 95 percent, so check the column description.

## Compare with a threshold

An estimate above a threshold does not show that the true value is above it. Test the low end of the range:

```sql
SELECT count(*) FILTER (WHERE pct_commute_transit > 5) AS estimate_above,
       count(*) FILTER (WHERE pct_commute_transit - pct_commute_transit_moe > 5) AS clearly_above
FROM read_parquet('https://.../county-connectivity.parquet');
-- 54 counties have an estimate above 5 percent. 41 are clearly above it.
```

Report both numbers. The other 13 counties can be above or below.

## Compare two estimates

Two ranges that do not overlap are clearly different. Two ranges that overlap can still be different, so test the difference itself. For two independent estimates `a` and `b` with margins at the same confidence level, the difference is significant at that level when:

```sql
SELECT abs(a - b) > sqrt(a_moe ^ 2 + b_moe ^ 2) AS different
FROM (VALUES (10.0, 2.0, 13.0, 2.0)) t(a, a_moe, b, b_moe);
-- true, although the ranges 8 to 12 and 11 to 15 overlap
```

In a ranking, neighbours are often too close to tell apart. Say so, or show the margins next to the ranks.

## Add margins up

The margin of a sum is about the square root of the sum of the squared margins. `sum()` skips nulls, so a missing margin makes the result too small and gives no warning. Count the margins first:

```sql
SELECT count(population) AS counties, count(population_moe) AS with_margin,
       sum(population) AS population, round(sqrt(sum(population_moe ^ 2))) AS moe
FROM read_parquet('https://.../counties.parquet')
WHERE state = 'CO';
-- 64 counties, 7 with a margin, 5,862,189 people, margin 321
```

The margin of 321 covers 7 of the 64 counties, so do not report it for the state. Look for the total that the publisher gives for the larger area. Medians and percentages cannot be added or averaged. Compute a percentage again from the counts behind it.

A missing margin does not mean a margin of zero. The publisher may have controlled the value to another source, or may not have computed the margin.

## Filter on reliability

A coefficient of variation is the standard error divided by the estimate. It does not exist for an estimate of zero, so a filter on it drops every measured zero:

```sql
SELECT count(pct_commute_transit) AS estimates,
       count(*) FILTER (WHERE pct_commute_transit = 0) AS zeros,
       count(*) FILTER (WHERE pct_commute_transit = 0 AND pct_commute_transit_cv IS NULL) AS zeros_without_cv,
       count(*) FILTER (WHERE pct_commute_transit_cv < 0.3) AS kept
FROM read_parquet('https://.../zcta-connectivity.parquet');
-- 32,798 estimates, 19,420 zeros, all of them without a cv, and only 2,739 kept
```

A map of the 2,739 areas shows only places where people use public transport. Handle the zeros as a separate group, and report how many areas the filter removed.

Small areas have fewer usable values than large ones. Count the areas with every column that you need before you choose between counties, tracts, and block groups. Write that count next to the result.

## Compare two editions

Before you subtract one year from another, check that both editions measure the same thing:

- **Columns.** List the columns of each edition. The same name can have a new definition, and the same measure can have a new name.
- **Definition and coverage.** Compare who or what is counted, the unit, and the program that collected it.
- **Period.** Two five-year averages that share years are not independent.
- **Money.** Check that both editions use the prices of the same year. The dollar columns in the county trends table do not.
- **Boundaries.** An area can be split or merged and keep its name. The year of the values and the year of the boundaries can differ.
- **Join.** Count the areas that match, as in [joins.md](joins.md).

Some publishers mark the rows that you cannot compare. In the county trends table, `geo_change` does this:

```sql
SELECT geo_change, count(*) AS row_count, count(chg_pct_below_poverty) AS with_change
FROM read_parquet('https://.../county-trends.parquet')
GROUP BY geo_change ORDER BY row_count DESC;
-- identical 6,422 and 3,211. no_acs_data 26 and 0. mixed 14 and 0. subdivided 8 and 4.
```

The 4 `subdivided` rows with a change have the rate of the area they were split from. That is not a measurement of the new area. Keep only `identical` rows for a statement about change, and report how many you left out.

When the publisher gives a column with the change, use it instead of your own subtraction. When it is null, do not fill it in.

## Combine several collections

When you read several collections or editions in one query, keep their name and year in the result. `filename = true` in `read_parquet` does this. Check that the dates, the units, and the CRS agree first. A folder of "latest" files can hold a different year for each region.

A ratio of columns from two collections is your own measure. Name both parts and who they count. "Workers who commute by bus" and "all workers" can come from tables that count different workers.
