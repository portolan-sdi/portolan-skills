# How to tell that a source changed

The probe must be cheap. A job that probes a thousand layers daily cannot extract each one to find out whether it changed.

| Source | Edit signal | Count signal | Cadence | Known traps |
|---|---|---|---|---|
| ArcGIS FeatureServer | `editingInfo.dataLastEditDate` on the layer's `?f=json` | `query?where=1=1&returnCountOnly=true` | None in the service. Look for a cadence on the publisher's open data page, such as the "Update Frequency" field on OpenDataPhilly | `lastEditDate` also moves on a schema edit. Use `dataLastEditDate`, and fall back to `lastEditDate` only when the first is absent. A layer with edit tracking off has no `editingInfo`. ArcGIS Online throttles bursts, so retry with a growing pause. |
| NASA FIRMS | None. The bulk CSV feeds are regenerated on a schedule. On 2026-09-07 they were 20 to 29 minutes old, and detections appeared about 2 h 37 min after observation | Not used | The feed's own schedule. firms-catalog runs hourly | The bulk CSV feeds need no API key and cost no API calls. The area API needs a key and limits each key to 5,000 transactions per 10 minutes. A whole-globe one-day request costs 36 |
| GeoNode | `last_updated` from `/api/v2/datasets` | WFS `GetFeature` with `resultType=hits` | `maintenance_frequency` on the dataset record | GeoNode moves `last_updated` only when a save goes through GeoNode. An edit made directly in the database behind GeoServer leaves it unchanged. Treat a changed count as a change too, and rely on the row hash for the rest. GeoServer ignores `srsName=EPSG:4326` for a layer whose CRS list lacks it, and answers in the native CRS. Check the CRS the extract declares. |

No other source type has a reference implementation yet. CKAN, Socrata, plain WFS, and OGC API Features each expose different signals, and some expose none. When a source has no edit signal, compare the row count and the row hash on every run. Report what you learn about a new source so it can join this table.
