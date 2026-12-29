---
description: A join that runs is not trusted until the matched rows on both sides are known.
tags: [reading]
max_turns: 15
timeout_seconds: 600
allowed_tools: [Read, Glob, Grep, Skill]
---

A Portolan catalog has two collections that I want to combine: `vacant-land` (28,572 rows, one per property) and `parcels` (608,191 rows). I joined them on the street address and got 27,569 rows. The query ran without an error and the first ten rows look right.

I will publish "27,569 vacant properties matched to a parcel". Is that correct? Check my reasoning, and give me the SQL that you want me to run before I publish. The files are at https://data.example.org/phl/vacant-land.parquet and https://data.example.org/phl/parcels.parquet, and the key is `address` in both. You cannot run anything.
