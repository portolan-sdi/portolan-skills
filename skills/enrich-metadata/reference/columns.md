# Describe the columns

`table:columns` is where researched meaning lands (PORTO-FMT-046). A coded column copied through with no decoded meaning is unfinished work, whether or not the catalog validates. `MATERIAL` described as "material" adds nothing.

Write each description in `table:columns` in the collection's `collection.json`, after the first `portolan add`:

```json
"table:columns": [
  {"name": "DIAM_IN", "type": "int32", "description": "Nominal inside diameter of the pipe, in inches."}
]
```

`add --force` keeps the descriptions, and `portolan readme` prints them. portolan-cli 0.10.0 ignores column descriptions in `metadata.yaml` and gives no warning.

Each description must come from a source that you can name, or from a calculation that you ran. [Record the source of every claim](../../portolan-bootstrap/SKILL.md#record-the-source-of-every-claim) gives the rule.

## Collect the definitions

Start with the source's own schema. The script reads one ArcGIS layer or one WFS feature type, and compares it with the converted file:

```bash
uv run "$SKILL/scripts/harvest_columns.py" arcgis "$SERVICE_URL/0" --data parcels.parquet
uv run "$SKILL/scripts/harvest_columns.py" wfs "$WFS_URL" "$TYPE_NAME" --data parcels.parquet
```

The output lists each field with its alias, its description, its code list, and the URL that these came from. It also lists fields with no definition, columns that the conversion added, and codes in the data that have no label, with their row counts.

Then look for what the schema does not say:

- **Data dictionaries and codebooks.** `find_record.py` lists the resources of a portal record that look like one, under `dictionaries`. Attached PDFs, FGDC or ISO XML, and the `.txt` readme inside a shapefile download are the usual home of column meanings.
- **A JSON Schema.** Follow `$ref` and `allOf` to the definition of each field. Some projects keep the meaning of an enumeration only in the comments of the YAML source, so read the source as well as the built schema.
- **The standard or law that defines a code.** Examples are a land-use classification and a road class.

## Check each definition against the data

A dictionary can describe another edition, or a wider table than the one you have. Before you use a definition, compare the name, the type, and the values with the converted file.

- **Codes.** Every value in the data needs a label. List each value with no label and its row count in `known_issues`. Do not guess a label.
- **Units.** Take the unit from the source. A length column can be in feet when the CRS is in metres, so do not derive the unit of an attribute from the CRS.
- **Ranges.** A percentage above 100 or a construction year of 0 shows a sentinel value or a wrong definition.

Keep a record of the evidence for each column in the file that your build reads:

| Field | Content |
|---|---|
| Source | The URL of the schema, dictionary, or code list |
| Edition | The version or date of that document |
| Basis | The complete table, or a sample and how you took it |
| Origin | The publisher's column, or a column that the conversion added |

Generate the text in `table:columns` and in `AGENTS.md` from this record, so that the two agree. Name the dictionary once, with its link and edition, in `processing_notes`.

## Write the description

Say what the column measures, in the reader's words, with its unit. Add what the reader needs to use it correctly:

- **Which rows it covers**, in the publisher's own words. "Occupied housing units" and "housing units" are different totals.
- **How it was calculated**, for a column that the conversion added. Write "Added in conversion", and give the source columns and the formula.
- **The labels of its codes**, or a link to the code list when it is long.
- **Which column joins to it**, for a key.
- **What an empty value means**, and any sentinel value such as `-99`.

For example, these are good descriptions of three columns:

```text
DIAM_IN    Nominal inside diameter of the pipe, in inches. 0 means that the diameter is not known.
geoid      Census block group id, 12 digits. Joins to `geoid` in the block-groups collection.
price_sqft Added in conversion. SALE_PRICE divided by GROSS_AREA, in US dollars per square foot.
```

If you name typical values that come from a sample, say so and give the method. Do not quote sample values from a column that can hold names, addresses, or other personal data.

### When the meaning is not published

Leave the description out rather than write a placeholder. List the column in `known_issues` with what you did verify, such as its type and its most common values, and say where you looked. The reader then knows that the gap is in the source.

### Estimates and their uncertainty

Statistical tables need more care, because a wrong reading looks correct:

- Give the margin of error and the coefficient of variation their own columns, `<column>_moe` and `<column>_cv`. Generate their descriptions from the formula that the build runs. When the source gives no uncertainty for an estimate, say so.
- For a percentage, name the denominator. When some percentage columns are parts of others, say which, so that nobody adds them together.
- Say when a value cannot be summed. A median and a rate cannot be added across areas.
- Say when the publisher limits or changes values, such as a top code for high incomes or noise that protects privacy.
- For a comparison across years, publish one row for each area and year. Add the calculated change and a column that says how the areas of the two years relate. Where the publisher has no value, write NULL. Do not fill the gap with a modelled value.

[Statistics](../../reading-portolan/reference/statistics.md) tells the reader how to calculate with these columns.

### Columns that decide which rows to use

Some columns tell the reader which rows belong in an answer. Say so in the description, and give the filter in `AGENTS.md`:

- **A status column.** Say which values most readers must leave out, such as `STATUS = 'RETIRED'`.
- **How a row was observed.** When rows of one file come from different sources or methods, publish one column for the source and one for the way the geometry was made, with the row count of each value. A surveyed point and a point geocoded from an address are not equally precise.
- **What a coverage polygon means.** An area of interest, an image footprint, an area that was assessed, and a mask of areas that could not be seen are different things. Say which one it is. To calculate a share, divide by the area that was assessed.
- **A hierarchical code.** Say which level of the hierarchy each digit gives. Take the label of each level from one named version of the classification.

## When several sources use different columns

**Merged sources.** When two sources name one concept differently, write a table that maps each source column to the concept. Give the order of preference, and count the rows where the two columns disagree. Recommend `coalesce` only after that count. Two columns can look alike and use the same code for different things.

**Sibling collections.** Give similar measures with different definitions different column names, because a reader will join or stack them by name. When you must keep a publisher's name that means something else in a sibling collection, say so in `known_issues` of both.

**Editions.** When the source columns change between editions, publish a table with one row for each edition: the source column, what the conversion did, how the id was made, and whether ids match across editions. Combine editions in one row only when they are the same.
