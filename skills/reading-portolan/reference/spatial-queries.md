# Spatial queries that give the right number

Run this first. Every query on this page depends on it:

```sql
INSTALL spatial; LOAD spatial;
SET geometry_always_xy = true;
```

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

The `bbox` columns and the search window must use the CRS of the file. To search a projected file with a window in degrees, transform the window and not the file:

```sql
-- The window is in degrees. The file is in EPSG:28992.
WITH w AS (
  SELECT ST_Transform(ST_MakeEnvelope(4.8, 52.3, 5.0, 52.4), 'EPSG:4326', 'EPSG:28992') AS geom
)
SELECT d.*
FROM read_parquet('https://.../data.parquet') d, w
WHERE d.bbox.xmin <= ST_XMax(w.geom) AND d.bbox.xmax >= ST_XMin(w.geom)
  AND d.bbox.ymin <= ST_YMax(w.geom) AND d.bbox.ymax >= ST_YMin(w.geom)
  AND ST_Intersects(d.geometry, w.geom);
```

A bbox whose west value is larger than its east value crosses the 180 degree meridian. Search it as two windows: from west to 180, and from -180 to east.

## Areas, lengths and distances

`ST_Area`, `ST_Length`, and `ST_Distance` answer in the units of the CRS. For data in degrees, use the functions that measure on the ellipsoid. They answer in metres:

```sql
SELECT name, ST_Area_Spheroid(geometry) / 1e6 AS km2
FROM read_parquet('https://.../states.parquet')
ORDER BY km2 DESC LIMIT 10;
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
-- Points within 1,000 m of 4.9 east, 52.37 north.
-- One degree of latitude is about 111 km. A degree of longitude is that times cos(latitude).
WITH p AS (SELECT 4.9 AS lon, 52.37 AS lat, 1000 AS radius)
SELECT d.name, ST_Distance_Sphere(d.geometry, ST_Point(p.lon, p.lat)) AS metres
FROM read_parquet('https://.../points.parquet') d, p
WHERE d.bbox.xmin <= p.lon + 1.05 * p.radius / (111000 * cos(radians(p.lat)))
  AND d.bbox.xmax >= p.lon - 1.05 * p.radius / (111000 * cos(radians(p.lat)))
  AND d.bbox.ymin <= p.lat + 1.05 * p.radius / 111000
  AND d.bbox.ymax >= p.lat - 1.05 * p.radius / 111000
  AND ST_Distance_Sphere(d.geometry, ST_Point(p.lon, p.lat)) <= p.radius
ORDER BY metres;
```

## Assign features to zones

"Which zone is this feature in?" has several correct answers, because a feature can cross a border. Choose a rule and state it with the result:

| Rule | Counties of Colorado | Use it for |
|---|---|---|
| The shapes touch | 92 | Everything that the zone could affect |
| A point inside the feature is in the zone | 64 | One zone for each feature, quickly |
| More than half of the area is in the zone | 64 | One zone for each feature |
| The publisher's own code column | 64 | Always, when the file has one |

The first rule adds 28 counties of neighbouring states that only share the border. The other three rules agree here, because counties do not cross state borders. They differ for shapes that do, such as postal areas.

This query applies the second rule. `ST_PointOnSurface` always lies inside the shape. A centroid can lie outside it.

```sql
SELECT f.id, z.name AS zone
FROM read_parquet('https://.../features.parquet') f
LEFT JOIN read_parquet('https://.../zones.parquet') z
  ON ST_Intersects(z.geometry, ST_PointOnSurface(f.geometry));
```

This query applies the third rule:

```sql
SELECT f.id, z.name AS zone,
       ST_Area(ST_Intersection(f.geometry, z.geometry)) / ST_Area(f.geometry) AS share
FROM read_parquet('https://.../features.parquet') f
JOIN read_parquet('https://.../zones.parquet') z
  ON ST_Intersects(f.geometry, z.geometry)
WHERE share > 0.5;
```

Then count the features that got no zone and the features that got more than one. A point on a shared border gets both zones from `ST_Intersects`, and no zone from `ST_Within`.

Do not split a population over zones by area, because people do not live evenly across an area. Use a population-weighted table from the statistics office, such as a census relationship file.

## Nearest feature

Use this when two collections have no common key. It keeps the distance, sets a maximum, and returns every feature that shares the shortest distance:

```sql
WITH pairs AS (
  SELECT a.id AS a_id, b.id AS b_id,
         ST_Distance_Sphere(a.geometry, b.geometry) AS distance
  FROM read_parquet('https://.../a.parquet') a
  JOIN read_parquet('https://.../b.parquet') b
    ON ST_Distance_Sphere(a.geometry, b.geometry) <= 500
)
SELECT a_id, b_id, round(distance) AS metres
FROM pairs
QUALIFY rank() OVER (PARTITION BY a_id ORDER BY distance) = 1
ORDER BY metres DESC;
```

Both files hold points in this example. The query compares every pair, so filter both files to one area first when they are large. Look at the longest distances first, because those are the doubtful matches. Report the rows of `a` that are missing from the result. When both files have a category, such as the type of a stop, also require the categories to match.

## Overlapping shapes

The sum of the areas counts an overlap twice. Join the shapes into one before you measure how much land they cover:

```sql
SELECT sum(ST_Area_Spheroid(geometry)) / 1e6 AS sum_of_areas_km2,
       ST_Area_Spheroid(ST_Union_Agg(geometry)) / 1e6 AS covered_km2
FROM read_parquet('https://.../zones.parquet')
WHERE region = 'north';
```

Filter first. A union of many large shapes can run out of memory.

## Invalid geometry

An intersection or a union can fail on an invalid shape, such as a polygon whose edge crosses itself. Filter to the features that you need, and then repair them:

```sql
SELECT id, ST_CollectionExtract(ST_MakeValid(geometry), 3) AS geometry
FROM read_parquet('https://.../zones.parquet')
WHERE region = 'north' AND NOT ST_IsValid(geometry);
```

A repair can turn a polygon into a mix of polygons, lines, and points. `ST_CollectionExtract(..., 3)` keeps the polygons. Compare the area before and after, and report how many features you repaired.
