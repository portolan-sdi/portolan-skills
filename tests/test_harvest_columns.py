"""skills/enrich-metadata/scripts/harvest_columns.py against saved responses.

Both fixtures are written by hand in the shape of the ArcGIS REST layer
resource and of a WFS DescribeFeatureType response.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import duckdb
import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills/enrich-metadata/scripts/harvest_columns.py"
FIXTURES = ROOT / "tests/fixtures/enrich-metadata"
ARCGIS = str(FIXTURES / "arcgis-layer.json")
WFS = str(FIXTURES / "wfs-describe-feature-type.xml")

spec = importlib.util.spec_from_file_location("harvest_columns", SCRIPT)
hc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hc)


def run(capsys, *argv: str) -> tuple[int, dict]:
    code = hc.main(list(argv))
    return code, json.loads(capsys.readouterr().out)


def by_name(result: dict) -> dict:
    return {f["name"]: f for f in result["fields"]}


def test_arcgis_aliases_descriptions_and_codes(capsys):
    _, result = run(capsys, "arcgis", ARCGIS)
    fields = by_name(result)
    assert fields["MATERIAL"]["alias"] == "Pipe material"
    assert fields["MATERIAL"]["codes"] == {"101": "Ductile iron", "109": "PVC"}
    assert fields["DIAM_IN"]["description"] == "Nominal inside diameter, inches"
    assert fields["DIAM_IN"]["range"] == [1, 96]
    assert fields["SUBTYPE"]["codes"] == {"1": "Main", "2": "Lateral"}
    assert fields["STATUS"]["codes_by_type"] == {"Main": {"A": "In service"}}


def test_an_alias_that_repeats_the_name_is_not_a_definition(capsys):
    code, result = run(capsys, "arcgis", ARCGIS)
    assert "alias" not in by_name(result)["ZN_CD"]
    assert result["undocumented"] == ["OBJECTID", "ZN_CD"]
    assert code == 1


def test_wfs_documentation_and_enumerations(capsys):
    _, result = run(capsys, "wfs", WFS, "app:roads")
    fields = by_name(result)
    assert fields["lanes"]["description"] == "Number of lanes in both directions"
    assert fields["class"]["codes"] == {"1": "National road", "2": ""}
    assert result["undocumented"] == ["O_ST_CH"]


@pytest.fixture
def data(tmp_path):
    path = tmp_path / "mains.parquet"
    duckdb.sql(
        "SELECT * FROM (VALUES (101.0, 'A', 4.0, 1), (101.0, 'A', 6.0, 2), (114.0, 'X', 6.0, 1),"
        " (114.0, 'A', 6.0, 1), (NULL, 'A', 6.0, 1)) t(material, STATUS, DIAM_IN, SUBTYPE)"
    ).project("*, 2.5 AS length_m").write_parquet(str(path))
    return str(path)


def test_observed_values_without_a_label_are_counted(capsys, data):
    code, result = run(capsys, "arcgis", ARCGIS, "--data", data)
    assert result["unmatched_codes"] == {
        "material": [{"value": "114", "rows": 2}],
        "STATUS": [{"value": "X", "rows": 1}],
    }
    assert code == 1


def test_conversion_columns_are_kept_apart(capsys, data):
    _, result = run(capsys, "arcgis", ARCGIS, "--data", data)
    assert result["added_by_conversion"] == ["length_m"]
    assert result["missing_from_data"] == ["OBJECTID", "ZN_CD"]


def test_an_enumeration_value_with_no_text_counts_as_unmatched(capsys, tmp_path):
    path = tmp_path / "roads.parquet"
    duckdb.sql("SELECT * FROM (VALUES ('1', 2), ('2', 2)) t(class, lanes)").write_parquet(str(path))
    _, result = run(capsys, "wfs", WFS, "app:roads", "--data", str(path))
    assert result["unmatched_codes"] == {"class": [{"value": "2", "rows": 1}]}


@pytest.mark.parametrize("body", ['{"error": {"message": "Token Required"}}', '{"layers": []}', "<html>"])
def test_an_unusable_answer_exits_2(tmp_path, body):
    path = tmp_path / "answer.json"
    path.write_text(body)
    assert hc.main(["arcgis", str(path)]) == 2


@pytest.mark.parametrize("content", [None, b"not parquet"])
def test_an_unreadable_data_file_exits_2(capsys, tmp_path, content):
    path = tmp_path / "missing.parquet"
    if content:
        path.write_bytes(content)
    assert hc.main(["arcgis", ARCGIS, "--data", str(path)]) == 2
    assert "cannot read the data" in capsys.readouterr().err


def test_the_request_keeps_the_query_of_the_service():
    url = hc.with_query("https://example.org/ows?map=a", service="WFS")
    assert url == "https://example.org/ows?map=a&service=WFS"
