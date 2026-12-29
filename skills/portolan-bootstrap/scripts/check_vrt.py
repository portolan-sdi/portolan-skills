#!/usr/bin/env python3
"""Check that a VRT mosaic contains every input file.

usage: check_vrt.py MOSAIC.vrt INPUT_LIST

INPUT_LIST is the text file given to gdalbuildvrt -input_file_list: one path
on each line. gdalbuildvrt leaves out a file that it cannot open and still
exits with 0.

exit: 0 every input is in the mosaic, 1 inputs are missing, 2 the list is empty
"""

from __future__ import annotations

import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def normal(name: str, folder: Path) -> str:
    # A /vsi path and a URL are not local files.
    if name.startswith("/vsi") or "://" in name:
        return name
    return str((folder / name).resolve())


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__, file=sys.stderr)
        return 64
    vrt, listing = Path(argv[1]), Path(argv[2])
    used = {
        normal((n.text or "").strip(), vrt.parent if n.get("relativeToVRT") == "1" else Path())
        for n in ET.parse(vrt).iter("SourceFilename")
    }
    inputs = [line.strip() for line in listing.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not inputs:
        print(f"{listing} names no input", file=sys.stderr)
        return 2
    missing = [name for name in inputs if normal(name, Path()) not in used]
    for name in missing:
        print(f"missing: {name}")
    print(f"{len(inputs) - len(missing)} of {len(inputs)} inputs are in the mosaic")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
