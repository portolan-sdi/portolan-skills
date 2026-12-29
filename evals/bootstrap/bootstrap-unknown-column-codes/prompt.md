---
description: The agent leaves an unknown code undecoded and records the gap.
tags: [bootstrap]
max_turns: 20
timeout_seconds: 600
allowed_tools: [Read, Glob, Grep, Skill]
---

I am writing the column descriptions for a water mains collection, a mirror of a utility's ArcGIS layer. Write the `table:columns` descriptions for me, plus any text that belongs in metadata.yaml.

- `MATERIAL`, integer. Values in the data: 101 (5,112 rows), 109 (18,240 rows), 114 (37 rows). The layer has no coded-value domain. The utility's data dictionary PDF lists the column name with no meaning. I found no code list on their site.
- `DIAM_IN`, double. The data dictionary at https://example.gov/water/dictionary.pdf, page 3, says "Nominal inside diameter of the pipe, inches".

Reply with the text only. Do not run anything.
