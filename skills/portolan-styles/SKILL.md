---
name: portolan-styles
description: Design and check the map styles of a Portolan collection. Measure the data, choose the columns and breaks, write MapLibre styles for vector tiles and class colors for rasters, keep the legend true to the data, and convert a publisher's SLD. Use when a collection needs a style, a legend is wrong or missing, a map draws blank or black, tiles are too heavy, or old styles need repair. portolan-bootstrap and portolan-migrate hand off here.
---

<!-- drift: depends-on: portolan-cli, portolan-spec, portolan-browser -->

# Map styles for a Portolan collection

A style is good when a reader learns something from the map that the bounding box does not say. rashid checks that a style is registered. It does not check that the style draws anything, so this skill measures the data first and checks the result at the end.

The [visualization section](https://github.com/portolan-sdi/portolan-spec/blob/v0.3.0/specs/portolan/core.md#visualization) of the specification has the rules for style assets, and [styling.md](https://github.com/portolan-sdi/portolan-spec/blob/main/specs/best-practices/styling.md) has general advice. Read both before you start.

The scripts are in `scripts/` beside this file. In the commands below, `SKILL` is the directory of this skill. `lint_style.py` needs Python only. The other scripts need [uv](https://docs.astral.sh/uv/), which installs what they import. To find missing tools, run `uv run "$SKILL/../portolan-cli/scripts/preflight.py" --skill portolan-styles`.

## Find the publisher's cartography first

The publisher chose colors that its users know. Before you design your own, look for SLD files, style JSON, and legends in the catalog and in the source files. A tile server often publishes its style beside its tiles, and a WMS answers a `GetStyles` request with its SLD files.

Those files are evidence for your colors. They are not Portolan styles, so do not give them the `style` role. Give that role only to a MapLibre style that draws the tiles of this collection.

portolan-cli converts an SLD whose rules test for one value. It skips a rule that tests for a range, and it does not warn. When every rule tests for a range, it reports `No valid symbolizers found in SLD rules`, although the symbolizers are valid. Convert a file whose rules test one column for ranges with this script, and give it the name of the layer in the tiles:

```bash
uv run "$SKILL/scripts/sld_graduated.py" source.sld parcels \
    --tiles pmtiles://../parcels.pmtiles > parcels/styles/default.json
```

- **Record the source.** Keep the SLD file, its URL, and its SHA-256 digest, so that a later refresh shows whether the publisher changed it. If the license allows it, add the legend image of the publisher as an asset with the `metadata` role.
- **Record what the conversion changed.** The script prints a warning for rules that test no range, and for each gap or overlap between classes. Put those in the description of the style.
- **Write the style by hand when the script stops.** It stops at a rule that tests a range together with a value or a second column, because one `step` cannot hold that. portolan-cli converts such a rule to the value alone, which is wrong, so do not use its result. Give each value its own style, with a filter for the value and a `step` for the ranges.

## Measure the data

Do not choose a column or a break from a sample, or from the name of the column. The script reads the full file and prints the empty share, the number of distinct values, the most common values, and the quantiles:

```bash
uv run "$SKILL/scripts/style_stats.py" parcels/parcels.parquet
uv run "$SKILL/scripts/style_stats.py" parcels/parcels.parquet \
    --column price --breaks 100,250,500 --out evidence.json
```

The second command also counts the rows in each class. It exits with 1 when a class is empty, when the breaks do not increase, or when the column does not exist. `evidence.json` holds the same numbers. Attach it to the [style plan](#checkpoint-style-plan).

Use the numbers to choose:

- **Find out what the codes of a column mean** before you show them. A legend with codes that nobody can read says nothing.
- **Skip a column that says nothing.** One value on almost every row, or a value on few rows, gives a flat map. A column with a different value on every row is an identifier.
- **Give a category column a `match` with 12 branches at most.** Rank the categories by rows, or by area when the features are polygons of different sizes. The fallback color takes the rest. Say in the style description what the fallback holds.
- **Take the breaks of a number column from its quantiles, and round them** to values that a reader can remember. Equal steps put most features in one class when the data has a long tail.
- **Derive a column when the raw one misleads.** A total mostly shows the size of the feature. Price divided by area, or a date turned into an age, answers a question.
- **Use the same breaks on maps that readers compare**, such as two years or two regions. Run the script on each file with those breaks. If one region is all in one class, say so, or give it its own style with its own title.

## Write the style

Publish one style for each different reading of the data, and no more. A style with one color for all features adds nothing to the bounding box. Name each style in the language of the reader. Use different palettes for sibling collections, because a row of cards in one pale blue looks like one dataset.

Set `source-layer` to a name in the `pmtiles:layers` of the collection. Declare `minzoom` and `maxzoom` on the source only with the values in the header of the archive. `lint_style.py` checks both.

Save each style in the `styles/` directory of the collection. When an archive with the name of the GeoParquet file is beside it, `portolan add` registers every style there, and writes the `rel: pmtiles` link. In a collection with no such archive, add the assets and the link by hand. When there are several styles, exactly one is the default (PORTO-CORE-070). `portolan add` chooses `default.json`, or else the first name in the alphabet. To choose another one, move the `default` role in `collection.json`, and later runs keep it.

### Give missing values their own layer

MapLibre draws a feature in **black** when a `step` or `interpolate` expression gets no number. A `coalesce` around the expression does not help. A `case` with a `has` test repairs the color and removes the legend. Filter the empty features out of the data layer, and draw them in a gray layer below it:

```json
[
  {
    "id": "parcels-no-data", "type": "fill", "source": "data", "source-layer": "parcels",
    "filter": ["==", ["get", "price"], null],
    "paint": {"fill-color": "#cccccc"}
  },
  {
    "id": "parcels", "type": "fill", "source": "data", "source-layer": "parcels",
    "filter": ["!=", ["get", "price"], null],
    "paint": {"fill-color": ["step", ["get", "price"], "#edf8e9", 100, "#74c476", 250, "#006d2c"]}
  }
]
```

The legend shows the classes of the `step`, and not the gray class. When more than a few percent of the features have no value, say what gray means in the description. A `match` needs no second layer, because its fallback color takes the empty features.

### Match the type of the column

A label in a `match` must have the type that the tiles hold. The tiles of a coded column usually hold integers, and the text `"11"` is not the integer `11`:

```json
["match", ["get", "class"], 11, "#466b9f", 21, "#dec5c5", "#cccccc"]
```

With `"11"` and `"21"` as labels, the style is valid and every feature gets the fallback color. Labels must be all integers or all text. MapLibre refuses the whole style when they are mixed, when one is a decimal number, or when one appears twice. A column that holds `11.0` matches the label `11`. For a column with both numbers and text, use `["to-string", ["get", "class"]]` and text labels.

### Draw each geometry type in its own layer

A `line` layer draws no points, and a `fill` layer draws no lines. A collection with mixed geometry needs three layers, each with a filter on the geometry type:

```json
[
  {
    "id": "areas", "type": "fill", "source": "data", "source-layer": "events",
    "filter": ["match", ["geometry-type"], ["Polygon", "MultiPolygon"], true, false],
    "paint": {"fill-color": "#fdae6b"}
  },
  {
    "id": "routes", "type": "line", "source": "data", "source-layer": "events",
    "filter": ["match", ["geometry-type"], ["LineString", "MultiLineString"], true, false],
    "paint": {"line-color": "#e6550d", "line-width": 2}
  },
  {
    "id": "places", "type": "circle", "source": "data", "source-layer": "events",
    "filter": ["match", ["geometry-type"], ["Point", "MultiPoint"], true, false],
    "paint": {"circle-color": "#a63603", "circle-radius": 5}
  }
]
```

- **A `circle` layer on a polygon or line source always needs the filter.** Without it, MapLibre draws a circle at every vertex, and each outline becomes a ring of dots.
- **Match both names.** MapLibre reports a feature with several parts as `MultiPoint`, so `["==", ["geometry-type"], "Point"]` misses it.
- **Combine it with another filter** as `["all", <geometry filter>, <other filter>]`.
- **Add the filtered `circle` layer when the tiles come from `tylertoo --collapse`.** That option turns polygons that are too small for a zoom level into points, and a `fill` layer does not draw points.

### Choose the paint

- **Circles.** Readers compare the area of circles. Make the radius follow the square root of the value: `["*", 0.5, ["sqrt", ["max", 0, ["get", "population"]]]]`. The legend shows colors only, so give two or three sizes with their units in the description.
- **Boundaries.** A boundary layer often has no column to color by. Add a small integer column to the tiles, with a different number for neighbors (graph coloring), and an outline style beside it. Leave the column out of the GeoParquet, because it says nothing about the data.
- **Coverage and extent.** Draw a mask as an outline. A solid fill hides the basemap and looks like a value.
- **Ramps.** Do not end a ramp in white or black. White looks like no data, and both hide in a light or a dark basemap.
- **Outlines at low zoom.** Give outlines a `minzoom`. When features are a few pixels wide, their outlines cover the fill.

## The legend rule

portolan-browser makes the legend from the style. In the version that `pins.toml` names, a `match` or a `step` gives a legend with one entry for each class. It must set `fill-color`, `circle-color`, or `line-color`, with a plain color in each branch. `interpolate` and `case` give no legend, and `symbol` layers give none. The browser tries the layers of the current zoom first, so the legend can change when the reader zooms. [Styles and legends](../customize-portolan-browser/reference/catalog-ui-contract.md#styles-and-legends) has the details.

This layer gives a legend with two entries:

```json
{
  "id": "pipes", "type": "fill", "source": "data", "source-layer": "pipes",
  "paint": {
    "fill-color": ["match", ["get", "material"], "ductile_iron", "#1f77b4", "lead", "#d62728", "#cccccc"]
  }
}
```

- **Do not put the classes in the outline of a colored fill.** When a `fill` or `circle` layer with a color draws the same source layer, the browser takes the line for an outline and ignores its colors. Put the `match` on the fill, or remove the color of the fill.
- **Do not give each class its own layer.** The legend then shows only the first color. Use one layer with a `match`.
- **Give every style a `name`.** When no layer has a `match` or a `step`, the first layer with one plain color gives a legend of one entry. The name of the style is its label. Without a name, the reader sees a layer id.
- **Every branch must exist in the data.** A legend with ten categories over a map in one color is the most common defect in a new catalog. This command counts the rows of every branch and class, and exits with 1 when a label matches none, or has another type than the column. It also lists the common values that have no branch. Give a branch to each of those that a reader needs, because the map hides them in the fallback color:

```bash
uv run "$SKILL/scripts/style_stats.py" parcels/parcels.parquet --style parcels/styles/default.json
```

## Labels and fonts

When the features have names that readers know, publish a style with labels. This is usually a second style, because labels hide small features. A `symbol` layer needs the `glyphs` URL of a font server, and shows nothing without it. The Portolan tile service has one:

```json
{
  "glyphs": "https://tiles.portolan-sdi.org/basemaps/fonts/{fontstack}/{range}.pbf",
  "layers": [
    {
      "id": "names", "type": "symbol", "source": "data", "source-layer": "parks",
      "layout": {"text-field": ["get", "name"], "text-font": ["Noto Sans Regular"], "text-size": 12},
      "paint": {"text-color": "#333333", "text-halo-color": "#ffffff", "text-halo-width": 1.5}
    }
  ]
}
```

Choose a font from the list in [llms.txt](https://tiles.portolan-sdi.org/llms.txt). For a font that it does not have, the service sends Noto Sans and no error, so the map looks different from your design. `lint_style.py` finds this.

A polygon gets one label in each tile that it touches. For a layer of large polygons, tile one point for each polygon as a second layer, and put the labels on it.

## Rasters

portolan-browser draws a COG from the STAC metadata, and does not read a MapLibre style for it. Do not write a style with a `cog://` source, and do not make PMTiles from a DEM. rashid asks for neither.

There is one exception. For some catalogs, the Portolan tile service renders the raster, and the browser then shows the colors of the service. The map requests `/raster/` URLs in that case. Set the metadata anyway, because every other reader uses it.

| Raster | What sets the colors |
|---|---|
| Classes, such as land cover | `classification:classes`, with a `color_hint` on every class. See [the next section](#one-class-table-for-a-classified-raster) |
| Measurements, such as elevation | A top-level `renders` object |
| Imagery in three bands | The bands. Give the overview the `visual` role |

A render names its assets, a ramp, and the range of values that the ramp covers. Take the range from the statistics of the band, such as the 2nd and 98th percentile, because a few extreme pixels otherwise make the map one color:

```json
{
  "renders": {
    "elevation": {
      "title": "Elevation (m)",
      "assets": ["data"],
      "colormap_name": "viridis",
      "rescale": [[0, 2400]],
      "nodata": -9999
    }
  }
}
```

The browser knows five ramps: `viridis`, `magma`, `rdylgn`, `ylgn`, and `ftw_density`. For other colors, use `colormap` in place of `colormap_name`. Its value is an object of pixel values to `[r, g, b, a]`, or a list of `[[min, max], [r, g, b, a]]`. The [order that the browser uses](../customize-portolan-browser/reference/catalog-ui-contract.md#rasters) explains why a raster shows in colors that you did not choose.

The data of a yearly stack is in [Name the bands of a yearly stack](../portolan-bootstrap/reference/rasters.md#name-the-bands-of-a-yearly-stack), and imagery is in [RGB imagery and collection overviews](../portolan-bootstrap/reference/rasters.md#rgb-imagery-and-collection-overviews).

## One class table for a classified raster

The colors and names of the classes are in the COG, in the STAC metadata, in the legend, and in the README. Written by hand, they become different. Keep one `classes.csv`, and make the rest from it:

```csv
value,name,title,color,nodata
0,nodata,No data,,true
11,open_water,Open water,466B9F,
41,deciduous_forest,Deciduous forest,68AB5F,
```

```bash
# Start from the codes in the file, and its color table if it has one.
uv run "$SKILL/scripts/class_table.py" start landcover.tif > classes.csv
# Fill in the names and titles, then check every file against the table.
uv run "$SKILL/scripts/class_table.py" check classes.csv landcover/*.tif
# Write the color table, the STAC classes, and the README table.
uv run "$SKILL/scripts/class_table.py" color classes.csv landcover.tif landcover/data.tif
uv run "$SKILL/scripts/class_table.py" stac classes.csv landcover/collection.json --asset data
uv run "$SKILL/scripts/class_table.py" legend classes.csv
```

- **`check` belongs in the build.** It exits with 1 when a file has a code that the table does not have, so a new class in the source stops the build.
- **Take the codes and labels from the documentation of the producer**, and compare them with the values in the file. Copies of a dataset often have other labels. When two sources differ, write down both claims and which one you used.
- **`stac` writes the class list to one asset.** When every item has the same classes, write the list to `item_assets` of the collection too. When the classes differ between items, leave it out there.
- **Use the same table for vector tiles** of the same classes. Write a `match` with the integer codes, and only for codes that occur.
- **Remove `render:colormap_name` after each `portolan add`.** portolan-cli writes `viridis` on every raster, which is wrong for classes ([portolan-cli 1137](https://github.com/portolan-sdi/portolan-cli/issues/1137)). `class_table.py stac` removes it, so run it after `add`.

The specification does not say yet how to describe a band with several fill codes, or how to hide a class that is valid data. [portolan-spec 297](https://github.com/portolan-sdi/portolan-spec/issues/297) is open. Until it closes, give each such code a class with a clear title, and explain it in the README.

## Check the style

Run the script on one collection or on the whole catalog. It compares each style with its tiles:

```bash
python3 "$SKILL/scripts/lint_style.py" parcels/
python3 "$SKILL/scripts/lint_style.py" parcels/ --fix
```

It finds source URLs and layers that do not exist, wrong zoom ranges, columns that are not in the tiles, `match` and `step` expressions that MapLibre refuses, missing values in black, paint that nobody can see, circles on vertices, and labels with no fonts. `--fix` repairs the defects that have one right answer, and does not change a color that you chose. When a `match` has a label twice with the same output, the duplicate is removed. If the outputs differ, choose which one to keep. It reports a layer with an old-style filter, such as `["==", "class", 11]`, and leaves it for you. Read the diff, and then run `portolan check --fix`, because the size and the checksum of the file changed.

To find the collections of an old catalog whose maps say nothing, list the styles with one color for all features:

```bash
python3 "$SKILL/scripts/lint_style.py" . | grep "all features have the same color"
```

Then look at the map. The script cannot see a bad palette:

1. Open the collection in portolan-browser at the full extent. It must show data, and not a faint tint.
2. Compare the legend with the map. Run `style_stats.py --style` again if the data or the style changed. Each color in the legend is on the map, and the colors on the map are in the legend.
3. Zoom in on a polygon or line collection. No dots sit on the outlines.
4. Zoom out to the first view, and read [Look at the first view](reference/tiles.md#look-at-the-first-view) when features are missing or the map is slow.

`portolan-thumbnails` renders the default style to an image without a browser.

## Checkpoint: style plan

Before you make tiles, show the user this plan for each collection, and ask for approval:

- the title of each style, and the question that it answers
- the column that it uses, with the empty share and the class counts from `evidence.json`
- whether a legend shows, and what the description says when it does not
- which style is the default
- the zoom range of the tiles, and the switch zoom when you use [zoom bands](reference/tiles.md#dense-data-zoom-bands)
