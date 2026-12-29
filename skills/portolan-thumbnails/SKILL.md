---
name: portolan-thumbnails
description: Generate framed, checked thumbnails for Portolan collections from PMTiles, COG, or GeoParquet. Searches for a 3:2 frame that shows the data, renders the default style over a basemap with chiitiler, measures how much of the image the data covers, and records each frame for a visual review. Use when a thumbnail is blank, cropped badly, or does not match the map in the browser. Requires uv, and Node.js 24.22.1 or newer for PMTiles.
---

<!-- drift: depends-on: portolan-cli, portolan-spec, portolan-browser -->

# Framed thumbnails

`portolan add` draws a basic thumbnail for every collection. Use this skill for a collection whose thumbnail people will look at. It draws the default style of the collection, in the shape of the card in portolan-browser.

Most bad thumbnails have a bad frame: tall data in a wide card, points so far away that they are one blob, or data as a speck in an empty ocean. `render.py` searches for a good frame and measures the result. You look at the image and decide.

## Requirements

- [uv](https://docs.astral.sh/uv/), which installs what the Python scripts import.
- For PMTiles, Node.js 24.22.1 or newer, and npm. [chiitiler](https://github.com/Kanahiro/chiitiler) draws the tiles. It fails at startup with `ERR_UNKNOWN_BUILTIN_MODULE` on an old Node.
- A local copy of the collection, with a thumbnail asset. `portolan add` writes that asset.
- An agent that can look at images. [Step 3](#step-3-look-at-the-image) needs one.

Set `SKILL` to the directory of this file. The commands below use it to find `scripts/`. To find missing tools, run `uv run "$SKILL/../portolan-cli/scripts/preflight.py" --skill portolan-thumbnails`.

The style belongs to `portolan-styles`. Run [its checker](../portolan-styles/SKILL.md#check-the-style) before you render, because a style defect looks like a bad thumbnail.

## Step 1: Start the renderer

```bash
bash "$SKILL/scripts/start_server.sh"
# health=200 pid=4242 port=13579 log=/tmp/chiitiler-13579.log
```

The script installs chiitiler from npm once, and starts it in the background. To use another port, export `PORT` for this script and for `render.py`. Stop the server with `kill <pid>` when you finish. It answers this machine only, because chiitiler can read any local file that a style names.

Without the server, `render.py` still draws COG and GeoParquet files, on a white background. Only the basemap needs chiitiler then. This also helps where Node.js or npm is not available: add `--data parcels/parcels.parquet` to draw the GeoParquet of a collection that has PMTiles.

## Step 2: Render one collection

```bash
uv run "$SKILL/scripts/render.py" parcels/
# {"gate": "PASS", "changed": 0.0683, "frame": "trimmed", "bbox": "-71.21,42.24,-70.90,42.39",
#  "zoom": 12.15, "basemap": "portolan-paper", "credit": "© OpenStreetMap contributors, Protomaps", ...}
```

The script reads the thumbnail path, the default style, and the data from `collection.json`. It tries the full extent, then the extent without the outliers, then the densest places, and stops when data covers 5% of the image. It leaves out a frame that is almost all data, because that is the inside of one feature. It writes the image to the path of the thumbnail asset. When a render fails, the old thumbnail stays.

`gate` is the first of two gates. It compares the image with the same basemap without data, at the final size. For a COG, it counts the valid pixels of the raster instead (`coverage`), because a raster can have the colors of the basemap:

| Gate | Meaning | What to do |
|---|---|---|
| `PASS` | Data covers 2% of the image or more | Look at the image |
| `SPARSE` | Data covers less than 2% | Look closely. A few points on a world map can be correct |
| `FAIL` | No pixel changed, and no file was written | See [When a render goes wrong](#when-a-render-goes-wrong) |

The number does not say that a frame is good. Choose the frame yourself when the search chooses badly:

| Option | Use it for |
|---|---|
| `--full` | Boundaries, districts, and other layers that a reader knows by their outline |
| `--window` | Parcels, buildings, addresses, and trees. It starts at the zoom that shows single features |
| `--rank 1` | The next densest place, when two collections show the same neighborhood |
| `--exclude W,S,E,N` | Far islands, or a cluster that is an error in the data |
| `--center LON,LAT --zoom Z` | A place that you know |
| `--bbox W,S,E,N` | An exact area, with no margin. The script widens it to 3:2. The `bbox` of the record gives the same frame again |
| `--density` | A GeoParquet file with so many points that they cover each other |
| `--scale 1` | Dense points. The default of 2 draws labels, lines, and points twice as large, so that they show on a small card |

`uv run "$SKILL/scripts/render.py" --help` lists the rest.

### Rasters and collections of many files

The script draws a COG in the colors that portolan-browser uses, with one exception. When no metadata sets the colors, it uses the color table in the file, which the browser does not read. It says so in `note`. Add the classes to the metadata, and render again. [Rasters](../portolan-styles/SKILL.md#rasters) explains where those come from.

- **Many images in one collection.** The script draws the overview of the collection when it has one. Otherwise, name one item: `--data scenes/scene-12/scene-12.tif`.
- **Images on other servers, or far from each other.** Draw their footprints: `--data scenes/items.parquet`. Say in the title of the thumbnail that it shows footprints.
- **A partitioned collection.** Draw one partition, and say in the title which one.
- **A thumbnail for each of thousands of items.** Render five items first at two widths, and multiply the bytes by the number of items before you choose. Render in fixed groups of items, and skip an item that has its image, so that a stopped run continues.

## Step 3: Look at the image

### Gate 2, visual

Open every image. `PASS` means that pixels changed, and not that the map is good. Each answer must be yes:

1. Is the data the subject of the image, and not the basemap?
2. Is the image landscape, and near 3:2? The card cuts off the rest of any other shape.
3. Does the image look right at 350 by 230 pixels? Light colors on a light basemap become gray.
4. Do parcels and other continuous layers have no holes? Holes mean that the zoom is below the zoom at which the tiles hold every feature.
5. Do the labels help? Use `--no-labels` when they hide the data.
6. Can you tell this image from the other thumbnails of the catalog?

### Look at the catalog as a set

Make one sheet with all thumbnails of the catalog, in the size of the cards, and look at them together:

```bash
uv run "$SKILL/scripts/contact_sheet.py" . sheet.png
```

Mix full extents and close views. Try three times at most for one collection. Some collections cannot have a good thumbnail: two points are a map of two points. Say so and continue.

### The record

`render.py` writes one row for each collection to `.portolan/framing.tsv` in the catalog, with the frame and its rank, the center, the zoom, the share of data, the basemap, and `review` = `pending`. Change `pending` to `pass` after you look at the image. Commit the file with the catalog. The next refresh can then use the same frame with `--bbox`, and a row that still says `pending` shows that nobody looked. `portolan push` does not upload it.

## Step 4: Refresh the metadata and publish

A new image has a new size and a new checksum, and the asset must state them (PORTO-CORE-030):

```bash
portolan check --fix
portolan check
```

Put the credit of the basemap in the `title` of the thumbnail asset. `render.py` prints it as `credit`, from the basemap that it used. An example is "Parcels in Boston. Basemap © OpenStreetMap contributors, Protomaps".

Then publish as the `AGENTS.md` of the catalog says. A catalog in Git often uses [its own publish script](../git-backed-catalog/SKILL.md#mode-b-maintain-an-existing-catalog), and not `portolan push`.

- **To change the image format**, change `href` and `type` of the asset together, and delete the old file. PORTO-CORE-026 lists the types.
- **To keep a file small**, use a `.webp` thumbnail and `--max-bytes 100000`. The script searches for the highest quality that fits.
- **`portolan add` keeps a registered thumbnail.** `portolan add --force-thumbnails` draws its own over it, unless the file has the name `thumbnail.<ext>` or `preview.<ext>`.

## Basemap and fonts

The default basemap is `portolan-paper` from the [Portolan tile service](https://tiles.portolan-sdi.org/basemaps/), because portolan-browser opens its maps on it, so the card and the map look the same. It needs no key. Its labels are drawn above the data, so a solid fill does not hide them.

Give another style of the service by its name, such as `--basemap portolan-positron`, a quieter light gray for pale data, or `--basemap portolan-dark` for very light colors. [llms.txt](https://tiles.portolan-sdi.org/llms.txt) lists the styles. Avoid a basemap with green parks and blue water under a layer that uses those colors.

- **The service does not answer.** The script draws the data on white and says so in `note`. Render again later if you want a basemap.
- **`--basemap none`** gives the white background on purpose.
- **Another provider.** Use one only when the user names it, because each has its own terms. `--basemap` takes the URL of a MapLibre style, or a raster URL with `{z}`, `{x}`, and `{y}`. Give `--basemap-maxzoom` for a raster source that stops early. Esri's gray canvas stops at zoom 15, and sends a picture that says "Map data not yet available" after that. The tile servers of OpenStreetMap [do not allow bulk use](https://operations.osmfoundation.org/policies/tiles/), and a catalog is bulk use.
- **A provider that now needs a key** often answers with a picture that says so, and with the status 200. The script compares two places that must look different, and refuses the basemap when they are the same.

Labels of the collection's own style show when the style has a `glyphs` URL. [Labels and fonts](../portolan-styles/SKILL.md#labels-and-fonts) says which one to use. When a font server does not answer, the script draws the map without those labels, and says so in `note`.

## When a render goes wrong

| Symptom | Cause and fix |
|---|---|
| `FAIL`, or only basemap | The style draws nothing. Run the checker of `portolan-styles`. If it finds nothing, compare the frame with the extent of the data |
| Black features | The features have no value in the column of the style. The checker finds this |
| Dots on every outline | A circle layer draws the vertices. The checker finds this |
| Data is a small patch | One far feature stretches the extent. Use `--window` or `--exclude` |
| One solid blob | Too many features at this zoom. Use `--window`, `--density`, or `--scale 1` |
| Holes in a continuous layer | Use `--window`. If the holes stay, [the tiles dropped features](../portolan-styles/reference/tiles.md#count-features-per-zoom) |
| `no answer from chiitiler` | Start the server, and use the same `PORT` for both scripts |
| The server does not start | Read the log that the script names. An old Node and a used port are the usual causes |
| `render.py` refuses an expression | It draws a part of the MapLibre expressions for GeoParquet. Use PMTiles, or a simpler style with `--style` |
| The browser shows the old image | The `href` of the asset names the old file, or the publish step did not run |
