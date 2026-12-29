#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.11"
# dependencies = ["pillow>=11"]
# ///
"""Put a catalog's thumbnails side by side, cropped as the browser card crops them.

    uv run contact_sheet.py CATALOG_DIR OUT.png [--columns 4] [--page 1]

One page holds 24 cards. A card without an image is red.
"""
import argparse, json, os, sys

from PIL import Image, ImageDraw, ImageOps

CARD, CAPTION, PER_PAGE = (350, 230), 18, 24


def thumbnails(root):
    """(collection path, image path or None) for each collection, in path order."""
    out = []
    for d, dirs, files in os.walk(root):
        dirs[:] = sorted(x for x in dirs if not x.startswith("."))
        if "collection.json" not in files:
            continue
        with open(os.path.join(d, "collection.json"), encoding="utf-8") as f:
            assets = json.load(f).get("assets", {})
        href = next((a["href"] for a in assets.values() if "thumbnail" in (a.get("roles") or [])), None)
        path = os.path.normpath(os.path.join(d, href)) if href and "://" not in href else None
        out.append((os.path.relpath(d, root), path if path and os.path.exists(path) else None))
    return out


def sheet(items, columns):
    w, h = CARD[0] + 8, CARD[1] + CAPTION + 8
    rows = -(-len(items) // columns)
    out = Image.new("RGB", (w * columns, h * rows), "#ffffff")
    pen = ImageDraw.Draw(out)
    for i, (name, path) in enumerate(items):
        x, y = i % columns * w + 4, i // columns * h + 4
        if path:
            with Image.open(path) as im:
                out.paste(ImageOps.fit(im.convert("RGB"), CARD), (x, y))
        else:
            pen.rectangle((x, y, x + CARD[0], y + CARD[1]), fill="#d62728")
        pen.text((x, y + CARD[1] + 3), name[-58:], fill="#000000")
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("catalog")
    p.add_argument("out")
    p.add_argument("--columns", type=int, default=4)
    p.add_argument("--page", type=int, default=1)
    a = p.parse_args()
    items = thumbnails(a.catalog)
    pages = -(-len(items) // PER_PAGE)
    if not 1 <= a.page <= pages:
        raise SystemExit("%d collections, %d pages" % (len(items), pages))
    sheet(items[(a.page - 1) * PER_PAGE:a.page * PER_PAGE], a.columns).save(a.out)
    print("page %d of %d, %d collections, %d without an image: %s"
          % (a.page, pages, len(items), sum(1 for _, x in items if x is None), a.out))


if __name__ == "__main__":
    sys.exit(main())
