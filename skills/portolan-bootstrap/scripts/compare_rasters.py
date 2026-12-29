#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["rasterio>=1.4", "numpy>=2"]
# ///
"""Check that a converted raster holds the same pixels as its source.

usage: compare_rasters.py SOURCE CONVERTED [--histogram]

Compares size, transform, CRS, band count, data types, nodata, color tables,
scales, and offsets. Band names and units that SOURCE has must also be in
CONVERTED. Then reads both files window by window and counts the pixels that
differ in each band, and the equal pixels whose mask differs. Also reads each overview level of CONVERTED, and reports
a level that is empty or has values outside the range of the full raster.
Cubic and Lanczos resampling can cause such values in a correct file.

Prints a JSON record. Save it and commit it as the evidence for the claim
that values are unchanged. --histogram adds the pixel count of each value
to the record, for integer bands with at most 256 values.

exit: 0 same, 1 a difference was found, 2 a file could not be read
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter

import numpy as np
import rasterio
from rasterio.windows import Window

STEP = 2048


def colormap(ds, band: int):
    try:
        return ds.colormap(band)
    except ValueError:
        return None


def grid(ds) -> dict:
    return {
        "size": [ds.width, ds.height],
        "transform": list(ds.transform)[:6],
        "crs": ds.crs.to_string() if ds.crs else None,
        "bands": ds.count,
        "dtypes": list(ds.dtypes),
        "nodata": [None if n is None else str(n) for n in ds.nodatavals],
        "color_tables": [colormap(ds, b) for b in ds.indexes],
        "scales": list(ds.scales),
        "offsets": list(ds.offsets),
    }


def lost_labels(source, converted) -> list[str]:
    """Names and units that the source has and the converted file changed."""
    return [
        f"{key} differs"
        for key in ("descriptions", "units")
        if any(a and a != b for a, b in zip(getattr(source, key), getattr(converted, key)))
    ]


def windows(ds):
    for row in range(0, ds.height, STEP):
        for col in range(0, ds.width, STEP):
            yield Window(col, row, min(STEP, ds.width - col), min(STEP, ds.height - row))


def valid(values: np.ndarray, nodata) -> np.ndarray:
    ok = ~np.isnan(values) if values.dtype.kind == "f" else np.ones(values.shape, bool)
    return ok if nodata is None or nodata != nodata else ok & (values != nodata)


def compare_band(source, converted, band: int, histogram: bool) -> dict:
    nodata = converted.nodatavals[band - 1]
    differ = masked = kept = 0
    low, high = None, None
    counts: Counter | None = Counter() if histogram and converted.dtypes[band - 1][0] in "iu" else None
    for window in windows(source):
        a, b = source.read(band, window=window), converted.read(band, window=window)
        same = a == b
        if a.dtype.kind == "f" and b.dtype.kind == "f":
            same |= np.isnan(a) & np.isnan(b)
        differ += int((~same).sum())
        masks = [ds.read_masks(band, window=window) for ds in (source, converted)]
        masked += int((same & (masks[0] != masks[1])).sum())
        ok = b[valid(b, nodata)]
        kept += ok.size
        if ok.size:
            low = ok.min().item() if low is None else min(low, ok.min().item())
            high = ok.max().item() if high is None else max(high, ok.max().item())
        if counts is not None:
            counts.update(dict(zip(*(x.tolist() for x in np.unique(b, return_counts=True)))))
            if len(counts) > 256:
                counts = None
    result = {
        "band": band,
        "differing_pixels": differ,
        "differing_mask_pixels": masked,
        "gdal_checksum": {"source": source.checksum(band), "converted": converted.checksum(band)},
        "valid_pixels": kept,
        "min": low,
        "max": high,
    }
    if counts is not None:
        result["histogram"] = {str(k): v for k, v in sorted(counts.items())}
    return result


def check_overviews(path: str, bands: list[dict], factors: list[int]) -> tuple[list[dict], list[str]]:
    levels, problems = [], []
    for level, factor in enumerate(factors):
        with rasterio.open(path, overview_level=level) as ds:
            for band in bands:
                index = band["band"]
                kept, low, high = 0, None, None
                for window in windows(ds):
                    values = ds.read(index, window=window)
                    ok = values[valid(values, ds.nodatavals[index - 1])]
                    kept += ok.size
                    if ok.size:
                        low = ok.min().item() if low is None else min(low, ok.min().item())
                        high = ok.max().item() if high is None else max(high, ok.max().item())
                levels.append({
                    "factor": factor, "band": index, "min": low, "max": high,
                    "valid_share": round(kept / (ds.width * ds.height), 4),
                })
                if band["valid_pixels"] and not kept:
                    problems.append(f"overview 1:{factor}, band {index}: no valid pixel")
                elif kept and (low < band["min"] or high > band["max"]):
                    problems.append(f"overview 1:{factor}, band {index}: values outside the range of the full raster")
    return levels, problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("source")
    parser.add_argument("converted")
    parser.add_argument("--histogram", action="store_true")
    args = parser.parse_args(argv)
    try:
        with rasterio.open(args.source) as source, rasterio.open(args.converted) as converted:
            before, after = grid(source), grid(converted)
            problems = [f"{key} differs" for key in before if before[key] != after[key]]
            bands, levels = [], []
            if before["size"] == after["size"] and before["bands"] == after["bands"]:
                bands = [compare_band(source, converted, b, args.histogram) for b in source.indexes]
                problems += [
                    f"band {b['band']}: {b['differing_pixels']} pixels differ"
                    for b in bands if b["differing_pixels"]
                ]
                if before["nodata"] == after["nodata"]:
                    problems += [
                        f"band {b['band']}: the mask differs at {b['differing_mask_pixels']} pixels"
                        for b in bands if b["differing_mask_pixels"]
                    ]
                problems += lost_labels(source, converted)
                factors = converted.overviews(1) if converted.count else []
                levels, found = check_overviews(args.converted, bands, factors)
                problems += found
    except rasterio.errors.RasterioError as exc:
        print(f"cannot read the raster: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({
        "source": args.source, "converted": args.converted,
        "gdal": rasterio.__gdal_version__,
        "source_grid": before, "converted_grid": after,
        "bands": bands, "overviews": levels, "problems": problems,
    }, indent=2))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
