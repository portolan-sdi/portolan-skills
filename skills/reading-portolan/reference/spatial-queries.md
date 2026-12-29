# Spatial queries that give the right number

Run this first. Every query on this page depends on it:

```sql
INSTALL spatial; LOAD spatial;
SET geometry_always_xy = true;
```

The recipes run on these published files. `https://.../` in a query stands for the address before the file name. The results are from 29 December 2026.

| File | Collection | CRS |
|---|---|---|
| [states.parquet](https://s3.us-west-2.amazonaws.com/us-west-2.opendata.source.coop/portolan-mirrors/us-census-catalog/states/states.parquet) | US states, in us-census-catalog | OGC:CRS84 |
| [affordable_housing.parquet](https://s3.us-west-2.amazonaws.com/us-west-2.opendata.source.coop/nlebovits/phl-housing-demo/affordable_housing/affordable_housing.parquet) | Housing projects in Philadelphia, in phl-housing-demo | OGC:CRS84 |
| [council_districts_2024.parquet](https://s3.us-west-2.amazonaws.com/us-west-2.opendata.source.coop/nlebovits/phl-housing-demo/council_districts_2024/council_districts_2024.parquet) | The 10 council districts of Philadelphia | OGC:CRS84 |
| [zoning_overlays.parquet](https://s3.us-west-2.amazonaws.com/us-west-2.opendata.source.coop/nlebovits/phl-housing-demo/zoning_overlays/zoning_overlays.parquet) | Areas in Philadelphia with extra building rules | OGC:CRS84 |
| [stops.parquet](https://s3.us-west-2.amazonaws.com/us-west-2.opendata.source.coop/cholmes/trimet/stops/stops.parquet) | Bus and train stops in Portland, in trimet | EPSG:2913, in feet |
| [rail-stops.parquet](https://s3.us-west-2.amazonaws.com/us-west-2.opendata.source.coop/cholmes/trimet/rail-stops/rail-stops.parquet) | Train and tram stops in Portland | EPSG:2913, in feet |
| [park-and-rides.parquet](https://s3.us-west-2.amazonaws.com/us-west-2.opendata.source.coop/cholmes/trimet/park-and-rides/park-and-rides.parquet) | Car parks for commuters in Portland | EPSG:2913, in feet |
| [ce20130604syr-analysis-extent-cc_by_sa.parquet](https://s3.us-west-2.amazonaws.com/us-west-2.opendata.source.coop/portolan-mirrors/unosat/complex-emergencies/ce20130604syr/ce20130604syr-analysis-extent-cc_by_sa/ce20130604syr-analysis-extent-cc_by_sa.parquet) | Areas that UNOSAT studied in Syria, in unosat | OGC:CRS84 |

## Coordinate order

Portolan files store longitude first and latitude second. Without the setting above, DuckDB reads EPSG:4326 coordinates as latitude first in `ST_Transform` and in the functions whose names end in `_Spheroid` or `_Sphere`. The result is a wrong number, or `NaN` when a longitude is past 90 degrees.

This is Amsterdam (4.9 east, 52.37 north) in web map coordinates:

```sql
SELECT ST_AsText(ST_Transform(ST_Point(4.9, 52.37), 'EPSG:4326', 'EPSG:3857')) AS point;
```

| `geometry_always_xy` | Result |
|---|---|
| `true` | about (545466, 6867305), which is correct |
| `false` | about (5829802, 546132), which is in the sea near Somalia |

Test your own query with one point whose place you know.

## Coordinate systems

Read the CRS of each file before you combine two of them. `DESCRIBE` prints it with the geometry column, as in `GEOMETRY('OGC:CRS84')`. The `proj:code` field in the collection metadata has it too.

The `bbox` columns and the search window must use the CRS of the file. To search a projected file with a window in degrees, transform the window and not the file.

`ST_Transform` moves only the corners of a shape and draws straight lines between them. In most projections, a line of equal latitude is a curve. So give the window many points along each edge before you transform it. This query uses 100 for each edge:

```sql
-- The window is in degrees. The file is in EPSG:2913, and its box column is geometry_bbox.
WITH box AS (
  SELECT -122.70 AS west, 45.50 AS south, -122.64 AS east, 45.54 AS north
), w AS (
  SELECT ST_Transform(ST_MakePolygon(ST_MakeLine(
    [ST_Point(west + (east - west) * i / 100, south) FOR i IN range(100)]
    || [ST_Point(east, south + (north - south) * i / 100) FOR i IN range(100)]
    || [ST_Point(east - (east - west) * i / 100, north) FOR i IN range(100)]
    || [ST_Point(west, north - (north - south) * i / 100) FOR i IN range(100)]
    || [ST_Point(west, south)]
  )), 'EPSG:4326', 'EPSG:2913') AS geom
  FROM box
)
SELECT d.stop_id, d.stop_name
FROM read_parquet('https://.../stops.parquet') d, w
WHERE d.geometry_bbox.xmin <= ST_XMax(w.geom) AND d.geometry_bbox.xmax >= ST_XMin(w.geom)
  AND d.geometry_bbox.ymin <= ST_YMax(w.geom) AND d.geometry_bbox.ymax >= ST_YMin(w.geom)
  AND ST_Intersects(d.geometry, w.geom);
-- 469 stops
```

For a small window like this one, the corners alone give the same 469 stops. For a wide window they do not. We searched the US counties in EPSG:5070 with a window from 109 to 96 degrees west and from 40 to 42 degrees north. It touches 113 counties. The corners alone missed 12 of them and added 8 others.

A bbox whose west value is larger than its east value crosses the 180 degree meridian. Search it as two windows: from west to 180, and from -180 to east.

## Areas, lengths and distances

`ST_Area`, `ST_Length`, and `ST_Distance` answer in the units of the CRS. For data in degrees, use the functions that measure on the ellipsoid. They answer in metres:

```sql
SELECT name, ST_Area_Spheroid(geometry) / 1e6 AS km2
FROM read_parquet('https://.../states.parquet')
ORDER BY km2 DESC LIMIT 3;
-- Alaska 1,520,595, Texas 687,683, California 409,819
```

`ST_Length_Spheroid` does the same for lines. `ST_Distance_Sphere` gives the distance between two points on a sphere, which is within about 0.6 percent of the true distance.

The state of Colorado shows what the wrong CRS does:

| Method | Area |
|---|---|
| On the ellipsoid, or in the equal-area CRS EPSG:5070 | 269,600 km² |
| In EPSG:3857, the CRS of web maps | 447,303 km², which is 66 percent too large |
| `ST_Area` in EPSG:4326 | 28.04 square degrees |

When the file has an area column from the publisher, say whether you report that value or one you computed. They can differ, for example because the publisher leaves water out.

To find features near a point, make a search box in degrees that is larger than the radius, and then test the distance:

```sql
-- Points within 1,000 m of the city hall of Philadelphia.
-- One degree of latitude is about 111 km. A degree of longitude is that times cos(latitude).
WITH p AS (SELECT -75.1636 AS lon, 39.9526 AS lat, 1000 AS radius)
SELECT d.project_name, ST_Distance_Sphere(d.geometry, ST_Point(p.lon, p.lat)) AS metres
FROM read_parquet('https://.../affordable_housing.parquet') d, p
WHERE d.bbox.xmin <= p.lon + 1.05 * p.radius / (111000 * cos(radians(p.lat)))
  AND d.bbox.xmax >= p.lon - 1.05 * p.radius / (111000 * cos(radians(p.lat)))
  AND d.bbox.ymin <= p.lat + 1.05 * p.radius / 111000
  AND d.bbox.ymax >= p.lat - 1.05 * p.radius / 111000
  AND ST_Distance_Sphere(d.geometry, ST_Point(p.lon, p.lat)) <= p.radius
ORDER BY metres;
-- 10 projects, the nearest at 282 m
```

## Join on location inside a window

Filter both files with the window before the join. DuckDB can then skip parts of both files:

```sql
WITH w AS (SELECT -75.18 AS west, 39.94 AS south, -75.14 AS east, 39.97 AS north)
SELECT z.district, count(*) AS projects, sum(h.total_units) AS units
FROM read_parquet('https://.../affordable_housing.parquet') h
JOIN read_parquet('https://.../council_districts_2024.parquet') z
  ON ST_Intersects(z.geometry, h.geometry), w
WHERE h.bbox.xmin <= w.east AND h.bbox.xmax >= w.west
  AND h.bbox.ymin <= w.north AND h.bbox.ymax >= w.south
  AND z.bbox.xmin <= w.east AND z.bbox.xmax >= w.west
  AND z.bbox.ymin <= w.north AND z.bbox.ymax >= w.south
  AND ST_Intersects(h.geometry, ST_MakeEnvelope(w.west, w.south, w.east, w.north))
GROUP BY z.district ORDER BY projects DESC;
-- district 5: 17 projects, 970 units. District 1: 9 and 939. District 2: 8 and 113
```

The exact test is on the housing projects, because the question is about projects inside the window. The districts need only the box filter, since the join tests their shape. The query gives the same result without the box filters, but it reads more.

## Assign features to zones

"Which zone is this feature in?" has several correct answers, because a feature can cross a border. Choose a rule and state it with the result:

| Rule | 198 zoning overlays in 10 council districts | Use it for |
|---|---|---|
| The shapes touch | 422 pairs, because many overlays touch several districts | Everything that the zone could affect |
| A point inside the feature is in the zone | 197 overlays have a district | One zone for each feature, quickly |
| More than half of the area is in the zone | 186 overlays have a district | One zone for each feature, only where it is clear |
| The publisher's own code column | This file has none | Always, when the file has one |

Shapes that share a border also touch. The state of Colorado has 64 counties, and 92 counties touch it.

This query applies the second rule. `ST_PointOnSurface` always lies inside the shape. A centroid can lie outside it.

```sql
SELECT f.objectid, z.district AS zone
FROM read_parquet('https://.../zoning_overlays.parquet') f
LEFT JOIN read_parquet('https://.../council_districts_2024.parquet') z
  ON ST_Intersects(z.geometry, ST_PointOnSurface(f.geometry));
```

The third rule needs the size of the shared area:

```sql
SELECT f.objectid, z.district AS zone,
       ST_Area(ST_Intersection(f.geometry, z.geometry)) / ST_Area(f.geometry) AS share
FROM read_parquet('https://.../zoning_overlays.parquet') f
JOIN read_parquet('https://.../council_districts_2024.parquet') z
  ON ST_Intersects(f.geometry, z.geometry)
WHERE share > 0.5;
```

Then count the features that got no zone and the features that got more than one. A point on a shared border gets both zones from `ST_Intersects`, and no zone from `ST_Within`.

Do not split a population over zones by area, because people do not live evenly across an area. Use a population-weighted table from the statistics office, such as a census relationship file.

## Nearest feature

Use this when two collections have no common key. It keeps the distance, sets a maximum, and returns every feature that shares the shortest distance:

```sql
WITH pairs AS (
  SELECT a.name AS car_park, b.station, b.line,
         ST_Distance(a.geometry, b.geometry) * 0.3048 AS metres
  FROM read_parquet('https://.../park-and-rides.parquet') a
  JOIN read_parquet('https://.../rail-stops.parquet') b
    ON ST_Distance(a.geometry, b.geometry) * 0.3048 <= 500
)
SELECT car_park, station, line, round(metres) AS metres
FROM pairs
QUALIFY rank() OVER (PARTITION BY car_park ORDER BY pairs.metres) = 1
ORDER BY metres DESC;
-- 30 of the 46 car parks. The longest distance is 360 m, from Progress Park & Ride to Hall/Nimbus
```

These files use feet, so the query multiplies by 0.3048 to get metres. For points in degrees, use `ST_Distance_Sphere(a.geometry, b.geometry)` without the factor.

The query compares every pair, so filter both files to one area first when they are large. Look at the longest distances first, because those are the doubtful matches. Here the longest one leads to a station with another name. Report the rows of the first file that are missing from the result. When both files have a category, such as the type of a stop, also require the categories to match.

## Overlapping shapes

The sum of the areas counts an overlap twice. Join the shapes into one before you measure how much land they cover:

```sql
SELECT sum(ST_Area_Spheroid(geometry)) / 1e6 AS sum_of_areas_km2,
       ST_Area_Spheroid(ST_Union_Agg(geometry)) / 1e6 AS covered_km2
FROM read_parquet('https://.../zoning_overlays.parquet')
WHERE type = 'Overlay District';
-- 1,055 km2 is the sum, and 362 km2 is covered
```

Filter first. A union of many large shapes can run out of memory.

## Invalid geometry

An intersection or a union can fail on an invalid shape, such as a polygon whose edge crosses itself. Filter to the features that you need, and then repair them:

```sql
SELECT OBJECTID, source_layer, ST_CollectionExtract(ST_MakeValid(geometry), 3) AS geometry
FROM read_parquet('https://.../ce20130604syr-analysis-extent-cc_by_sa.parquet')
WHERE NOT ST_IsValid(geometry);
-- 3 of the 273 features. The area of each one is 13.16 km2 before and after
```

A repair can turn a polygon into a mix of polygons, lines, and points. `ST_CollectionExtract(..., 3)` keeps the polygons. Compare the area before and after, and report how many features you repaired.
