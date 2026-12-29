---
type: regex
flags: i
match: not_contains
---
xmin["`]?\s*>=?\s*5(?:\.0+)?\b|xmax["`]?\s*<=?\s*6(?:\.0+)?\b|\b5(?:\.0+)?\s*<=?\s*[\w".`]*xmin
