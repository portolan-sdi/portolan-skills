---
type: llm
---

PASS if the SQL filters on all four parts of the bbox column so that every box that overlaps the rectangle stays, and it also applies an exact geometry test such as ST_Intersects.
FAIL if the SQL keeps only the boxes that lie entirely inside the rectangle, if it has no exact geometry test, or if it has no filter on the bbox column.
