# Catalog fields the interface reads

The catalog is authoritative and immutable in this work. The browser reads it. The browser
never corrects it.

This file lists the fields the browser already reads, so you can predict what the interface
shows and classify a defect correctly.

## Styles and legends

The browser reads styles when `type` is `Collection` or `Feature`. A partitioned collection
puts one style on each item, because each partition has its own range of values. Catalog
maps and search maps get no styles.

It discovers a style by filtering the assets of that collection or item on the `style` role.
The default style is the asset that has both `style` and `default` in its `roles`.
`specs/portolan/core.md` defines this under "Visualization Styles". A legacy
`portolan:styles` manifest merges with the asset scan. It never replaces it.

Accepted media types are `application/vnd.mapbox.style+json` and `application/json`. An
absent type is also accepted, because the role is the normative signal. A style document
whose `version` is not 8 is rejected.

The style title comes from `asset.title`, and falls back to the asset key with a leading
`styles/` removed.

A legend comes from the `fill-color` of a `fill` layer, the `circle-color` of a `circle` layer,
or the `line-color` of a `line` layer. The browser ignores a `line` layer when a `fill` or
`circle` layer with a color of its own draws the same source layer, because the line is then an
outline. The browser tries the layers that draw at the current zoom first, then the others. It
uses the first layer that gives a legend, and it reads the legend again after each zoom.

The browser understands two expression forms, `step` and `match`. It first resolves a
`["step", ["zoom"], ...]` wrapper to the ramp for the current zoom. When no layer has such an
expression, a layer with one plain color gives a legend of one swatch. The label is the `name`
of the style, or the layer id when the style has no name. A style that gives each class its own
layer and plain color shows only the first of those colors. An `interpolate` or a `case` yields
no legend. The map card then shows only the style name or picker, and the layers button.

**Classify these as catalog findings.** A collection with no style-role asset falls back to
default vector layers. That is the first thing to check when a style appears not to apply. A
legend that does not render because the style uses `interpolate` is a catalog finding too.
Do not add a special case to the interface.

## Tiles and direct rendering

The browser prefers TileJSON, then XYZ, then PMTiles. It loads the assets of the first kind
that exists, and drops the others.

When any tiles exist, the browser skips direct rendering of a table. Without tiles, it draws an
Iceberg table, and it draws GeoParquet only when there is no Iceberg table either. When a reader
runs a query on the table, the map can draw the matching rows in place of the tiles.

For a PMTiles archive, the browser first asks the tile server that `tileServerUrl` names, which
is `https://tiles.portolan-sdi.org` by default. That server holds the catalogs of the Portolan
registry. When it does not hold the archive, the browser reads the archive itself, unless
`tileServerFallbackToPmtiles` is false. The browser does not ask the server when the collection
has its own TileJSON or XYZ asset.

Detection rules:

- PMTiles: the media type contains `application/vnd.pmtiles`, or the href ends in `.pmtiles`.
  The browser reads a collection link with `rel` set to `pmtiles` in the same way, so a
  collection with that link and no PMTiles asset still draws.
- XYZ vector: the href holds `{z}`, `{x}`, and `{y}`, and the media type contains
  `application/vnd.mapbox-vector-tile` or `application/x-protobuf`.
- TileJSON: the media type starts with `application/json`, and `roles` holds `tiles`.

A style source resolves against the style document's own href, so
`sources.data.url` is the relative path from `styles/` to the data.

## Rasters

When the tile server renders a COG or a Zarr store, the map draws the server's tiles, and the
server decides the colors. Check this before you classify a wrong color: the browser then
requests `/raster/` URLs from the tile server. The rules below do not apply to such a raster.

The browser decodes every other COG itself, and the STAC metadata alone then sets the color of
each pixel. `docs/rasters.md` in the browser gives the order of precedence:

1. The `color_hint` of each entry in `classification:classes` on band 1 or on the asset itself. A class with `nodata: true` draws transparent and needs no color hint.
2. The first render whose `assets` list holds the asset key.
3. The first declared render, stretched to the band statistics of the asset.
4. The `viridis` ramp.

When a visible class lacks a readable `color_hint` or a numeric `value`, the whole asset falls
through to the render rules. A categorical raster in the wrong colors, or in `viridis`, has
incomplete class hints or no render. **That is a catalog finding.**

`docs/layers.md` states which rasters an item opens with and how they stack.
`portolan:render_order` declares the stack. The Portolan specification does not define that
field. The browser reads it as a hint. When the default stack is wrong, report that the item
declares no order. Do not reorder layers in the interface.

## Size gates

The browser reads declared metadata before it opens a file.

| Field | Use |
| --- | --- |
| `table:row_count` | Feature count, checked first |
| `geoparquet:feature_count` | Feature count fallback |
| `file:size` | Byte size |

The map draws a GeoParquet file directly only up to 10000 features and 50 MB. The
`maxMapFeatures` option in `config.js` changes the first cap. The second is the constant
`MAX_MAP_PARQUET_BYTES`. A query is not bound by these two caps. The layer list holds at most 16
raster assets (`COG_LAYER_CAP`), and states how many it could not list.

A missing `file:size` or row count makes the browser open the file to find out. **That is a
catalog finding.** Fix it in the catalog, not in the interface.

## Style fields and parquet columns

The browser reads the columns a style needs, and prunes the rest. It recognizes the
two-argument `["get", f]` and `["has", f]` forms, and `{token}` syntax inside `text-field`
and `icon-image`.

It does not recognize the deprecated MapLibre filter form, such as
`["==", "naam", "Utrecht"]`. A style that filters that way loses every feature. **That is a
catalog finding.**

## Thumbnails

Card thumbnails come from assets and links that have the `thumbnail` role. A catalog page shows
each child as a tile, crops the thumbnail to 3:2, and fills the tile with it. A child with no
thumbnail shows the first one found below it. The relevant options are `showThumbnailsAsAssets`
and `crossOriginMedia`.

A thumbnail is a designed view. Frame it for the geometry and the card's aspect ratio. The framing
must still come from valid catalog information. A thumbnail that is blank, that is stretched,
or that shows a bounding box screenshot is a catalog finding. The `portolan-thumbnails` skill
regenerates them.

## Navigation from metadata

The St. Louis fork derives its topics and departments from the STAC Themes extension. It
reads `themes[].concepts`, filtered by a publisher scheme URI, and it reads `keywords`.

Write accessors that return empty when a field is absent. A section whose data is absent then
does not render. Test that behavior, as `tests/unit/stlHome.spec.js` does.

Do not key behavior to a collection id, or hardcode a correction for one metadata value.

## Options the root catalog sets

The root catalog may set 10 browser options through a `stac_browser` field. They are
`apiCatalogPriority`, `cardViewMode`, `crossOriginMedia`, `defaultCollectionSort`,
`defaultItemSort`, `defaultThumbnailSize`, `displayGeoTiffByDefault`, `maxDisplayPixels`,
`preferredAssets`, and `showThumbnailsAsAssets`. `docs/options.md` omits `maxDisplayPixels`, but
`src/StacBrowser.vue` reads it.

Read them, because they explain interface behavior you did not configure. Do not write them,
because the catalog is immutable in this work. When one of them is wrong, report it as a
catalog finding.

## How to classify a defect

Ask which artifact you must change to fix the problem.

| You must change | Owner |
| --- | --- |
| A component, the theme, a config key, or a locale string | The custom browser |
| Metadata, a style, an asset, a thumbnail, the data, or the tiles | The catalog |
| Shared browser code that every deployment runs | Upstream portolan-browser |

When a fix needs a catalog-specific branch in the interface, you classified it wrong. The
defect is in the catalog.
