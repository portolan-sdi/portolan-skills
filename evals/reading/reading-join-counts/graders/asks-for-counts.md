---
type: llm
---

PASS if the SQL reports the number of vacant-land rows with a match or without a match, and also reports repeated addresses, meaning how many rows share one key.
FAIL if the SQL only repeats the join, only looks at sample rows, or reports one of the two and not the other.
