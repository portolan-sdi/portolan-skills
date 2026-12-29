#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# ///
"""Keep one tracking issue for the weekly drift check.

    drift_issue.py <report file> <exit code of check_drift.py>

A run with findings opens the issue or updates it. A clean run closes it.
Needs `gh` and GH_TOKEN.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

TITLE = "drift: skills differ from the pinned upstreams"
BODY = """### What happened?

The weekly drift check found a difference between the skills and the pinned upstreams.

### Why it matters

The skills may describe commands or behavior that an updated tool no longer supports.

### Priority

P2

### How to reproduce

Run `uv run scripts/check_drift.py --mode cron`.

```
{report}
```

### Implementation notes

For each finding, read what changed upstream and fix the skills that describe it. Then move the pin in `pins.toml` and run `uv run scripts/fill_versions.py`.

### How to confirm the fix

`uv run scripts/check_drift.py --mode cron` exits 0. The next clean run closes this issue.

### Version

See `pins.toml` on `main`.
"""


def run_gh(*args: str) -> str:
    return subprocess.run(["gh", *args], check=True, stdout=subprocess.PIPE, text=True).stdout


def sync(report: str, failed: bool, gh=run_gh) -> None:
    listed = gh("issue", "list", "--state", "open", "--json", "number,title", "--search", f'in:title "{TITLE}"')
    # The search also returns similar titles.
    number = next((str(i["number"]) for i in json.loads(listed or "[]") if i["title"] == TITLE), None)
    body = BODY.format(report=report.rstrip())
    if failed and number:
        gh("issue", "edit", number, "--body", body)
    elif failed:
        gh("issue", "create", "--title", TITLE, "--label", "bug", "--label", "automated", "--label", "P2", "--body", body)
    elif number:
        gh("issue", "close", number, "--comment", "The latest drift check found no difference.")


if __name__ == "__main__":
    sync(Path(sys.argv[1]).read_text(encoding="utf-8"), sys.argv[2] != "0")
