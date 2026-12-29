# Record the licence and the decision to republish

A licence on a portal page does not always apply to the dataset, and permission to use a dataset is not always permission to republish it. Record what the source says, who said it, and what it covers. Then record whether this catalog may host a copy, and who decided that.

## The three questions

Answer each one separately. An answer to one does not answer the others.

1. **Access.** May the public use the service or download the file? A WFS that declares `Fees: NONE` answers only this question.
2. **Licence.** Under which terms may people use this dataset? Look for the terms of the dataset itself. A licence in the footer of a portal can cover only the pages of the portal.
3. **Republication.** May this catalog host and serve a converted copy? Some terms allow use but restrict copies, such as humanitarian use only or no commercial use.

The `LICENSE` file of a git repository covers the code and text in the repository. It says nothing about the data.

Look in these places for the terms: the dataset's page, the publisher's terms page, `copyrightText` and `licenseInfo` in ArcGIS JSON, `AccessConstraints` and `Fees` in a WFS or WMS capabilities document, the use constraints in ISO or FGDC XML, and the `.shp.xml` file in a zipped shapefile. The text in a `.shp.xml` can contain HTML that is escaped twice.

## The record

Write a `rights` block in the collection's `.portolan/metadata.yaml`. portolan-cli 0.10.0 ignores this key and does not publish it. This example has two statements with different scopes. The city's portal has a general notice, and the page of the parcels dataset names a licence:

```yaml
license: CC-BY-4.0
license_url: https://creativecommons.org/licenses/by/4.0/
rights:
  status: explicit
  holder: "City of Example, Assessor's Office"
  statements:
    - url: "https://data.example.gov/about"
      text: "Data on this site is free to use."
      said_by: "City of Example, Open Data Team"
      covers: portal
      seen: 2026-12-29
    - url: "https://data.example.gov/dataset/parcels"
      text: "This dataset is licensed under CC BY 4.0. Credit the Assessor's Office."
      said_by: "City of Example, Assessor's Office"
      covers: dataset
      seen: 2026-12-29
  redistribution:
    decision: allowed
    conditions: "Credit the Assessor's Office. State that the files were converted."
    basis: "https://creativecommons.org/licenses/by/4.0/"
    decided_by: "Name of the person who runs this catalog"
    decided_on: 2026-12-29
```

`status` says how well the licence of the dataset is known:

| Status | Use it when |
|---|---|
| `explicit` | The rights holder names the terms for this dataset. At least one statement has `covers: dataset`. |
| `inferred` | You derived the terms from something wider, such as a portal-wide licence, a statute, or a regulation. |
| `unresolved` | You found no terms, or the statements contradict each other. |
| `publisher-confirmed` | The publisher answered your question. Record the date and the wording in a statement. Leave out the name and address of the person who replied. |

`covers` is `portal`, `dataset`, or `service`. `text` is the publisher's own wording. `seen` is the date on which you read the page.

`decision` says what this catalog may do:

| Decision | Meaning |
|---|---|
| `allowed` | The catalog may host a copy. |
| `conditional` | The catalog may host a copy when it meets the terms in `conditions`. |
| `not-allowed` | The catalog must not host a copy. |
| `linked-only` | The catalog hosts no copy. Its assets point to the publisher's files. |

You collect the statements and propose a status and a decision. The person who runs the catalog makes the decision, and their name goes in `decided_by`.

## Stop the publish when the decision is missing

Run the check before every publish. In a git-backed catalog, run it in CI too:

```bash
uv run "$SKILL/scripts/check_rights.py" ./catalog \
  --public-base "https://data.example.org/city"
```

`--public-base` is the address that the catalog will have. The script uses it to tell your files from the publisher's. You can leave it out when the root `catalog.json` has an absolute `self` link. Give it once more for each other address of your storage, such as the `s3://` form. If a link-only collection refers to data with an absolute address, the check needs a base for that address scheme. If your catalog has no storage of that scheme, declare it with `--no-storage s3` (replace `s3` with the scheme in the data address).

It fails when a collection has no record, when the status is `unresolved`, when the decision is missing, or when a `not-allowed` or `linked-only` collection hosts data files. A blank value, a placeholder such as `TODO`, and a date that is not a date count as missing. 

The script knows a data file by its extension or media type, whatever role it has. Tiles behind a `rel: pmtiles` link and files named by `partition:glob` count too. Styles, thumbnails, documents, and the `collection-mirror` index do not. A data dictionary in CSV or Excel form counts as data, so publish it as Markdown or PDF in a collection that may only link.

Each collection needs its own record. A record in a parent directory does not count, because a wrong licence usually comes from terms that were copied to every collection. Do not publish until the check passes.

To leave a collection out, remove it from the catalog and record the reason with the decision in your notes. Ask the user before you publish a list of layers that you left out, because the names of restricted layers can be sensitive.

## Choose the `license` value

Portal license strings are often wrong. Write one only after `portolan metadata validate` accepts it. These are values from real records:

| Record says | Write |
|---|---|
| RDLS `CC-BY-4.0`, `CC0-1.0` | That id |
| RDLS `ODbL-1.0/` (1,006 records) | `ODbL-1.0` |
| RDLS `https://example.org/license/unknown`, `Custom`, `GPL` | Nothing. Ask the user. |
| HDX `cc-by-igo` with `license_url` `.../by/3.0/igo/legalcode` | `CC-BY-3.0-IGO` |
| HDX or CKAN `cc-by`, `cc-by-sa` with an unversioned URL | `other` and the URL |
| OpenDataPhilly "Creative Commons 4.0" (URL `/licenses/by/4.0/`) | `CC-BY-4.0` |
| OpenDataPhilly "City of Philadelphia License" | `other` and the terms URL the script returns |
| OpenDataPhilly "License Not Specified" | Nothing. Its URL points to a liability disclaimer. Ask the user. |
| A statute puts the data in the public domain or sets its terms | `other` and the URL of the statute. Status `inferred`, unless the publisher names the statute on the dataset's page. |
| A regulation requires the publisher to open the data, but the publisher names no licence | Nothing yet. Set the status to `unresolved`, cite the regulation in a statement, and ask the publisher. |

Take the version from the license URL when the id has none. Never guess a version.

## Tell the reader

The `rights` block is not published, so put what the reader needs where the reader looks:

- **`processing_notes`**, which `portolan readme` prints in the README: one sentence with the decision, its conditions, and a link to the terms.
- **`AGENTS.md`**, beside the download example: the same sentence.
- **`attribution`**: the exact credit line that the licence requires. When the licence requires credit wherever the data is shown, as ODbL does, put the same line in the PMTiles metadata and in the `attribution` of each style source.
- **`citation`**: the citation that the publisher asks for. A requested citation is not a licence condition unless the terms say so. When the terms prescribe a citation with an access date, take the date from `seen` so that every copy of the citation agrees.
- **A licence file in the source archive**: publish it and link it with `rel: license`.

## Items with different licences

When the items of one collection have different licences, work out the licence of each item from its own metadata before you group them. Stop the build on a licence that you cannot map. Do not give such an item the licence of the collection.

When readers query several collections through one `items.parquet` index, add a column with the resolved licence of each row. Use it as a filter in the example queries.
