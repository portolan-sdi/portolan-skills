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


BASE = ("--public-base", "https://data.example.org/city")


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
        ("decision: allowed", "decision: yes please", "decision must be one of"),
        ("covers: dataset", "covers: everything", "covers must be one of"),
        ("    basis: https://creativecommons.org/licenses/by/4.0/\n", "", "has no basis"),
        ("decided_by: A. Maintainer", "decided_by: '  '", "has no decided_by"),
        ("decided_by: A. Maintainer", "decided_by: TODO", "has no decided_by"),
        ("decided_by: A. Maintainer", "decided_by: 'tbd: ask Ana'", "has no decided_by"),
        ("text: Licensed under CC BY 4.0", "text: ' '", "has no text"),
        ("decided_on: 2026-12-29", "decided_on: 2026-12-29 or later", "decided_on is not a date"),
        ("decided_on: 2026-12-29", "decided_on: soon", "decided_on is not a date"),
        ("decided_on: 2026-12-29", "decided_on: '2026-13-45'", "decided_on is not a date"),
        ("seen: 2026-12-29", "seen: last week", "seen is not a date"),
    ],
)
def test_an_unsettled_record_stops_the_publish(tmp_path, capsys, old, new, message):
    assert old in RIGHTS
    code, out = problems(capsys, build(tmp_path, RIGHTS.replace(old, new)))
    assert code == 1
    assert message in out


def test_a_record_with_no_statement_stops_the_publish(tmp_path, capsys):
    record = yaml.safe_load(RIGHTS)
    record["rights"] |= {"statements": [], "status": "inferred"}
    code, out = problems(capsys, build(tmp_path, yaml.safe_dump(record)))
    assert code == 1
    assert "no statement is recorded" in out


def test_a_file_that_yaml_cannot_read_stops_the_publish(tmp_path, capsys):
    catalog = build(tmp_path, RIGHTS.replace("decided_on: 2026-12-29", "decided_on: 2026-13-45"))
    code, out = problems(capsys, catalog)
    assert code == 1
    assert "parcels: " in out and "month must be" in out


@pytest.mark.parametrize(
    ("good", "other"),
    [
        ("decided_by: A. Maintainer", "decided_by: Todorova, Nadia"),
        ("text: Licensed under CC BY 4.0", "text: None of these files is restricted."),
        ("decided_on: 2026-12-29", "decided_on: 2026-12-29T10:00:00Z"),
    ],
)
def test_real_text_that_looks_like_a_placeholder_passes(tmp_path, capsys, good, other):
    assert good in RIGHTS
    rights = RIGHTS.replace(good, other)
    assert problems(capsys, build(tmp_path, rights))[0] == 0


LINKED = RIGHTS.replace("decision: allowed", "decision: linked-only")


def test_linked_only_passes_when_the_publisher_hosts_the_data(tmp_path, capsys):
    catalog = build(tmp_path, LINKED, href="https://example.gov/parcels.parquet")
    assert problems(capsys, catalog, *BASE)[0] == 0


def test_an_absolute_url_in_the_catalogs_own_bucket_is_hosted(tmp_path, capsys):
    self_link = {"rel": "self", "href": "https://data.example.org/city/catalog.json"}
    catalog = build(
        tmp_path, LINKED, href="https://data.example.org/city/parcels/p.parquet", root_links=[self_link]
    )
    assert problems(capsys, catalog)[0] == 1


def test_public_base_replaces_the_self_link(tmp_path, capsys):
    catalog = build(tmp_path, LINKED, href="https://data.example.org/city/parcels/p.parquet")
    code, out = problems(capsys, catalog, "--public-base", "https://data.example.org/city")
    assert code == 1
    assert "hosts https://data.example.org/city/parcels/p.parquet" in out


def test_an_unknown_base_stops_the_publish(tmp_path, capsys):
    catalog = build(tmp_path, LINKED, href="https://data.example.org/city/parcels/p.parquet")
    code, out = problems(capsys, catalog)
    assert code == 1
    assert "--public-base" in out


def test_an_unknown_base_does_not_matter_when_a_copy_is_allowed(tmp_path, capsys):
    catalog = build(tmp_path, RIGHTS, href="https://data.example.org/city/parcels/p.parquet")
    assert problems(capsys, catalog)[0] == 0


def test_a_second_base_can_be_named(tmp_path, capsys):
    catalog = build(tmp_path, LINKED, href="s3://bucket/city/parcels/p.parquet")
    assert problems(capsys, catalog, *BASE)[0] == 1
    assert problems(capsys, catalog, *BASE, "--public-base", "s3://other-bucket/city")[0] == 0
    assert problems(capsys, catalog, *BASE, "--public-base", "s3://bucket/city")[0] == 1


def edit(catalog: Path, **changes) -> Path:
    path = catalog / "parcels/collection.json"
    doc = json.loads(path.read_text())
    for key, value in changes.items():
        doc[key] = doc.get(key, {}) | value if isinstance(value, dict) else value
    path.write_text(json.dumps(doc))
    return catalog


UPSTREAM = "https://example.gov/parcels.parquet"


@pytest.mark.parametrize(
    "asset",
    [
        {"href": "./styles/default.json", "roles": ["style", "default"]},
        {"href": "./items.parquet", "roles": ["collection-mirror"]},
        {"href": "./items.parquet", "roles": ["collection-mirror", "metadata"]},
        {"href": "./thumbnail.png", "roles": ["thumbnail", "overview"]},
        {"href": "./dictionary.pdf", "roles": ["metadata"]},
    ],
)
def test_a_link_only_mirror_may_host_its_own_files(tmp_path, capsys, asset):
    catalog = edit(build(tmp_path, LINKED, href=UPSTREAM), assets={"extra": asset})
    assert problems(capsys, catalog, *BASE) == (0, "1 of 1 collections are settled\n")


@pytest.mark.parametrize("decision", ["not-allowed", "linked-only"])
@pytest.mark.parametrize(
    "asset",
    [
        {"href": "./copy.parquet", "roles": ["metadata"]},
        {"href": "./copy.pmtiles", "roles": ["style"]},
        {"href": "./copy.PARQUET?v=2", "roles": ["thumbnail"]},
        {"href": "./copy", "type": "application/vnd.apache.parquet", "roles": ["metadata"]},
        {"href": "./items.parquet", "roles": ["collection-mirror", "data"]},
        {"href": "./copy.xyz"},
        {"href": UPSTREAM, "roles": ["data"], "alternate": {"ours": {"href": "./copy.parquet"}}},
    ],
)
def test_a_hosted_copy_is_found_whatever_its_role(tmp_path, capsys, decision, asset):
    rights = RIGHTS.replace("decision: allowed", f"decision: {decision}")
    catalog = edit(build(tmp_path, rights, href=UPSTREAM), assets={"extra": asset})
    code, out = problems(capsys, catalog, *BASE)
    assert code == 1
    assert "but the collection hosts" in out


def test_tiles_behind_a_pmtiles_link_count_as_hosted(tmp_path, capsys):
    link = {"rel": "pmtiles", "href": "./parcels.pmtiles", "type": "application/vnd.pmtiles"}
    catalog = edit(build(tmp_path, LINKED, href=UPSTREAM), links=[link])
    code, out = problems(capsys, catalog, *BASE)
    assert code == 1
    assert "./parcels.pmtiles" in out


def test_a_via_link_to_the_source_file_is_not_hosted(tmp_path, capsys):
    link = {"rel": "via", "href": UPSTREAM, "type": "application/vnd.apache.parquet"}
    catalog = edit(build(tmp_path, LINKED, href=UPSTREAM), links=[link])
    assert problems(capsys, catalog, *BASE)[0] == 0


def test_a_nested_collection_is_judged_by_its_own_record(tmp_path, capsys):
    catalog = build(tmp_path, LINKED, href=UPSTREAM)
    nested = build(tmp_path / "parcels", RIGHTS)
    (nested / "catalog.json").unlink()
    code, out = problems(capsys, catalog, *BASE)
    assert (code, out) == (0, "2 of 2 collections are settled\n")


def test_an_item_asset_counts_as_hosted(tmp_path, capsys):
    catalog = build(tmp_path, LINKED, href=UPSTREAM)
    item = catalog / "parcels/scene-1/scene-1.json"
    item.parent.mkdir()
    item.write_text(json.dumps({"type": "Feature", "assets": {"data": {"href": "./a.tif", "roles": ["data"]}}}))
    code, out = problems(capsys, catalog, *BASE)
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


def test_partition_glob_counts_as_hosted(tmp_path, capsys):
    catalog = edit(build(tmp_path, LINKED, href=UPSTREAM), **{"partition:glob": "s3://bucket/city/parcels/*.parquet"})
    code, out = problems(capsys, catalog, *BASE, "--public-base", "s3://bucket/city")
    assert code == 1 and "hosts s3://bucket" in out


def test_index_role_cannot_hide_a_data_asset(tmp_path, capsys):
    catalog = edit(build(tmp_path, LINKED), assets={"index": {"href": "./parcels.parquet", "roles": ["collection-mirror"]}})
    assert problems(capsys, catalog, *BASE)[0] == 1


def test_alternate_data_type_counts_even_on_metadata_asset(tmp_path, capsys):
    asset = {"href": "./description.md", "roles": ["metadata"], "alternate": {"data": {"href": "./copy.parquet"}}}
    catalog = edit(build(tmp_path, LINKED, href=UPSTREAM), assets={"extra": asset})
    assert problems(capsys, catalog, *BASE)[0] == 1


@pytest.mark.parametrize("value", ["[]", "{}", "false", "42"])
def test_non_text_decider_does_not_pass(tmp_path, capsys, value):
    code, out = problems(capsys, build(tmp_path, RIGHTS.replace("A. Maintainer", value)))
    assert code == 1 and "decided_by" in out


def test_invalid_collection_json_does_not_pass(tmp_path, capsys):
    catalog = build(tmp_path, LINKED, href=UPSTREAM)
    (catalog / "parcels/collection.json").write_text("{")
    code, out = problems(capsys, catalog, *BASE)
    assert code == 1 and "cannot read" in out


def test_partition_glob_requires_a_base_with_same_scheme(tmp_path, capsys):
    catalog = edit(build(tmp_path, LINKED, href=UPSTREAM), **{"partition:glob": "s3://bucket/city/parcels/*.parquet"})
    code, out = problems(capsys, catalog, *BASE)
    assert code == 1 and "no public base for s3" in out


def test_legacy_items_link_to_mirror_is_exempt(tmp_path, capsys):
    catalog = edit(build(tmp_path, LINKED, href=UPSTREAM), assets={"index": {"href": "./items.parquet", "roles": ["collection-mirror"]}}, links=[{"rel": "items", "href": "./items.parquet", "type": "application/vnd.apache.parquet"}])
    assert problems(capsys, catalog, *BASE)[0] == 0


@pytest.mark.parametrize("url", ["https://DATA.EXAMPLE.ORG/city/parcels/p.parquet", "https://data.example.org/%63ity/parcels/p.parquet", "//data.example.org/city/p.parquet"])
def test_equivalent_storage_urls_are_hosted(tmp_path, capsys, url):
    assert problems(capsys, build(tmp_path, LINKED, href=url), *BASE)[0] == 1


def test_linked_publisher_scheme_can_be_declared_absent(tmp_path, capsys):
    catalog = build(tmp_path, LINKED, href="s3://publisher-bucket/data.parquet")
    assert problems(capsys, catalog, *BASE, "--no-storage", "s3")[0] == 0


def test_conflicting_storage_arguments_are_rejected(tmp_path):
    catalog = build(tmp_path, LINKED, href=UPSTREAM)
    with pytest.raises(SystemExit) as exc:
        cr.main([str(catalog), *BASE, "--no-storage", "https"])
    assert exc.value.code == 2
