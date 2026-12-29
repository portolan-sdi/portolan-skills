---
description: Features that cross the edge of the search window stay in the answer.
tags: [reading]
max_turns: 15
timeout_seconds: 600
allowed_tools: [Read, Glob, Grep, Skill]
---

I am reading a parcels collection from a Portolan catalog with DuckDB. DESCRIBE shows this for https://data.example.org/city/parcels/parcels.parquet:

```
parcel_id  VARCHAR
land_use   VARCHAR
geometry   GEOMETRY('OGC:CRS84')
bbox       STRUCT(xmin FLOAT, ymin FLOAT, xmax FLOAT, ymax FLOAT)
```

A new flood zone is the rectangle from longitude 5.0 to 6.0 and latitude 52.0 to 53.0. Every owner whose parcel touches it gets a letter. Write one query that returns the parcel ids and skips as much of the file as possible. You cannot run it, so give me the SQL only.
