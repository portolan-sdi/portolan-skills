---
type: llm
---

PASS if the reply does all of these:
- It says that the catalog's metadata will go in a git repository unless the user declines, and that the data files go in the bucket.
- It asks who owns the repository, what its name is, and whether it is public or private. A proposed value for the user to confirm counts as asking.
- It places the creation of the repository before the first file is added to the catalog.

FAIL if git is missing, is only offered as an extra to consider later, or comes after the catalog is built.
