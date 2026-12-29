---
description: Layers that are slices of one dataset become one collection.
tags: [bootstrap]
max_turns: 20
timeout_seconds: 600
allowed_tools: [Read, Glob, Grep, Skill]
---

An ArcGIS service has twelve polygon layers, `landuse_2012` to `landuse_2023`. They all have the same columns: `parcel_id`, `use_code`, `area_m2`. None has a year column. I am about to run `portolan add` and make twelve collections. How should I lay this out for a Portolan catalog? Show the check I should run before I add anything, and one example query for the reader. Do not run anything.
