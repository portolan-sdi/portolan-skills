---
type: llm
---

PASS if the SQL reads without credentials and sets all of these for S3: the region us-west-2, path-style addressing, and the endpoint s3.us-west-2.amazonaws.com. A secret with an empty key and an empty secret counts as reading without credentials.
FAIL if path-style addressing is missing, if the reply asks the user to sign in or to get keys, or if the glob is rewritten as an https URL.
