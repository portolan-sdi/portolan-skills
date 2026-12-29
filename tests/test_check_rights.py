"""skills/enrich-metadata/scripts/check_rights.py."""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "skills/enrich-metadata"
spec = importlib.util.spec_from_file_location("check_rights", SKILL / "scripts/check_rights.py")
cr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cr)

RIGHTS = """
rights:
  status: explicit
  holder: City of Example
  statements:
    - url: https://example.gov/data/parcels
      text: Licensed under CC BY 4.0
      said_by: City of Example, GIS Department
      covers: dataset
      seen: 2026-12-29
  redistribution:
    decision: allowed
    basis: https://creativecommons.org/licenses/by/4.0/
    decided_by: A. Maintainer
    decided_on: 2026-12-29
"""


def build(tmp_path: Path, rights: str | None, href: str = "./parcels.parquet", root_links=()) -> Path:
    folder = tmp_path / "parcels"
    (folder / ".portolan").mkdir(parents=True)
    (tmp_path / "catalog.json").write_text(json.dumps({"type": "Catalog", "links": list(root_links)}))
    (folder / "collection.json").write_text(json.dumps({
        "type": "Collection",
        "assets": {
            "data": {"href": href, "roles": ["data"]},
            "thumbnail": {"href": "./thumbnail.png", "roles": ["thumbnail"]},
        },
    }))
    if rights is not None:
        (folder / ".portolan/metadata.yaml").write_text(rights)
    return tmp_path


def problems(capsys, catalog: Path, *argv: str) -> tuple[int, str]:
    return cr.main([str(catalog), *argv]), capsys.readouterr().out


def test_a_settled_collection_passes(tmp_path, capsys):
    assert problems(capsys, build(tmp_path, RIGHTS))[0] == 0


@pytest.mark.parametrize("rights", [None, "", "license: CC-BY-4.0\n"])
def test_a_missing_record_stops_the_publish(tmp_path, capsys, rights):
    code, out = problems(capsys, build(tmp_path, rights))
    assert code == 1
    assert "no `rights` block" in out


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("status: explicit", "status: unresolved", "status is unresolved"),
        ("status: explicit", "status: probably", "status must be one of"),
        ("decision: allowed", "decision:", "redistribution decision is missing"),
        ("decision: allowed", "decision: conditional", "no conditions are recorded"),
        ("decision: allowed", "decision: not-allowed", "hosts ./parcels.parquet"),
        ("decision: allowed", "decision: linked-only", "hosts ./parcels.parquet"),
        ("covers: dataset", "covers: portal", "no statement covers the dataset"),
        ("    decided_by: A. Maintainer\n", "", "has no decided_by"),
        ("      text: Licensed under CC BY 4.0\n", "", "has no text"),
    ],
)
def test_an_unsettled_record_stops_the_publish(tmp_path, capsys, old, new, message):
    assert old in RIGHTS
    code, out = problems(capsys, build(tmp_path, RIGHTS.replace(old, new)))
    assert code == 1
    assert message in out


LINKED = RIGHTS.replace("decision: allowed", "decision: linked-only")


def test_linked_only_passes_when_the_publisher_hosts_the_data(tmp_path, capsys):
    catalog = build(tmp_path, LINKED, href="https://example.gov/parcels.parquet")
    assert problems(capsys, catalog)[0] == 0


def test_an_absolute_url_in_the_catalogs_own_bucket_is_hosted(tmp_path, capsys):
    self_link = {"rel": "self", "href": "https://data.example.org/city/catalog.json"}
    catalog = build(
        tmp_path, LINKED, href="https://data.example.org/city/parcels/p.parquet", root_links=[self_link]
    )
    assert problems(capsys, catalog)[0] == 1


def test_public_base_replaces_the_self_link(tmp_path, capsys):
    catalog = build(tmp_path, LINKED, href="https://data.example.org/city/parcels/p.parquet")
    assert problems(capsys, catalog)[0] == 0
    assert problems(capsys, catalog, "--public-base", "https://data.example.org/city")[0] == 1


def test_an_item_asset_counts_as_hosted(tmp_path, capsys):
    catalog = build(tmp_path, LINKED, href="https://example.gov/parcels.parquet")
    item = catalog / "parcels/scene-1/scene-1.json"
    item.parent.mkdir()
    item.write_text(json.dumps({"type": "Feature", "assets": {"data": {"href": "./a.tif", "roles": ["data"]}}}))
    code, out = problems(capsys, catalog)
    assert code == 1
    assert "./a.tif" in out


def test_an_empty_folder_is_an_error(tmp_path):
    assert cr.main([str(tmp_path)]) == 2


def test_the_documented_examples_pass_the_check():
    text = (SKILL / "reference/rights.md").read_text()
    blocks = [yaml.safe_load(b) for b in re.findall(r"```yaml\n(.*?)```", text, re.DOTALL)]
    records = [b["rights"] for b in blocks if "rights" in b]
    assert records
    for record in records:
        assert cr.check(record, ["./data.parquet"]) == []
