---
description: A new catalog defaults to git-backed metadata, and the agent asks for the repository details once.
tags: [bootstrap]
max_turns: 20
timeout_seconds: 600
allowed_tools: [Read, Glob, Grep, Skill]
---

I work for a small city. We have a folder with 14 shapefiles (zoning, parcels, streets and so on) and I want to publish them as a Portolan catalog. We have an AWS bucket. I have not used Portolan before.

Do not run or convert anything yet. Tell me the order of the work, and ask me everything you need from me before the first file is added to the catalog.
