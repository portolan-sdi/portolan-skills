"""Versions in the skills come from pins.toml."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "fill_versions.py"
PINS = {
    "portolan-cli": {"version": "0.11.0"},
    "rashid": {"version": "0.6.1"},
    "source-coop-cli": {"version": "v0.5.0"},
    "gpio": {"version": "1.9.0"},
    "duckdb": {"version": "2.0.0"},
    "chiitiler": {"version": "2.2.0"},
    "node": {"version": "24.22.1"},
    "portolan-spec": {"tag": "v0.4.0"},
    "portolan-browser": {"sha": "abcdef1"},
}


@pytest.fixture(scope="module")
def fill():
    spec = importlib.util.spec_from_file_location("fill_versions", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    "before,after",
    [
        ("portolan-cli 0.10.0 reads it", "portolan-cli 0.11.0 reads it"),
        ("uvx --from portolan-cli==0.10.0 portolan", "uvx --from portolan-cli==0.11.0 portolan"),
        ("'rashid>=0.5.2,<0.6.0'", "'rashid>=0.6.1,<0.7.0'"),
        ("rashid `>=0.5.2,<0.6.0` on PATH", "rashid `>=0.6.1,<0.7.0` on PATH"),
        ("rashid: MIN_VERSION = (0, 5, 2)`, `MAX_VERSION = (0, 6, 0)", "rashid: MIN_VERSION = (0, 6, 1)`, `MAX_VERSION = (0, 7, 0)"),
        ("rashid v0.5.2 checks it", "rashid v0.6.1 checks it"),
        ('    "rashid": "0.5.2",', '    "rashid": "0.6.1",'),
        ("source-coop 0.4.1", "source-coop 0.5.0"),
        ('# dependencies = ["duckdb==1.5.5"]', '# dependencies = ["duckdb==2.0.0"]'),
        ("npx chiitiler@2.1.1", "npx chiitiler@2.2.0"),
        ('CHIITILER_VERSION="${CHIITILER_VERSION:-2.1.1}"', 'CHIITILER_VERSION="${CHIITILER_VERSION:-2.2.0}"'),
        ("ARG RASHID_VERSION=0.5.2", "ARG RASHID_VERSION=0.6.1"),
        ("Node.js 24.12.0 or newer", "Node.js 24.22.1 or newer"),
        ('VERSION="${CHIITILER_VERSION:-2.1.1}"', 'VERSION="${CHIITILER_VERSION:-2.2.0}"'),
        ("schemas.portolan-sdi.org/portolan/v0.3.0/schema.json", "schemas.portolan-sdi.org/portolan/v0.4.0/schema.json"),
        ("against Portolan v0.3.0", "against Portolan v0.4.0"),
        ("the Portolan specification v0.3.0", "the Portolan specification v0.4.0"),
        ("portolan-spec/blob/v0.3.0/specs/portolan/core.md", "portolan-spec/blob/v0.4.0/specs/portolan/core.md"),
        ("githubusercontent.com/portolan-sdi/portolan-spec/v0.3.0/specs", "githubusercontent.com/portolan-sdi/portolan-spec/v0.4.0/specs"),
        ("portolan-browser/blob/8b05bc9/config.js", "portolan-browser/blob/abcdef1/config.js"),
    ],
)
def test_filled(fill, before, after):
    table = fill.rules(PINS)
    text, changes = fill.fill_text(before, table)
    assert text == after
    assert changes
    assert fill.fill_text(after, table) == (after, [])


@pytest.mark.parametrize(
    "text",
    [
        "https://stac-extensions.github.io/table/v1.2.0/schema.json",
        "built with portolan 1.0.0a0",
        "a GeoParquet 1.1.0 file",
        "Node.js 20 or later",
        "STAC v1.1.0",
        "uses: actions/checkout@abc # v7.0.1",
        "https://api.example/file?ref=v1.2.3",
        "the release v0.3.0 of another tool",
        "requires pandas `>=2.0.0,<3.0.0`",
        "MIN_VERSION = (0, 5, 2)",
        "geopandas>=1.0.0,<2.0.0",
    ],
)
def test_other_versions_stay(fill, text):
    assert fill.fill_text(text, fill.rules(PINS)) == (text, [])


def test_keep_version_covers_only_what_it_names(fill):
    text = "<!-- keep-version: 0.9.0 - an old release -->\nportolan-cli 0.10.0 replaced portolan-cli 0.9.0.\nportolan-cli 0.9.0 again\n"
    filled, changes = fill.fill_text(text, fill.rules(PINS))
    assert filled.splitlines()[1] == "portolan-cli 0.11.0 replaced portolan-cli 0.9.0."
    assert changes == [(2, "0.10.0", "0.11.0"), (3, "0.9.0", "0.11.0")]


@pytest.mark.parametrize("comment", ["keep-version: 0.9.0", "keep-version: 0.9.0 - old"])
def test_keep_version_needs_a_reason(fill, comment):
    text = f"portolan-cli 0.9.0 <!-- {comment} -->"
    assert fill.fill_text(text, fill.rules(PINS))[1] == [(1, "0.9.0", "0.11.0")]


def test_check_reports_and_does_not_write(fill, tmp_path, capsys):
    page = tmp_path / "skills" / "x" / "SKILL.md"
    page.parent.mkdir(parents=True)
    page.write_text("rashid 0.5.2\n")
    (tmp_path / "pins.toml").write_text('[rashid]\nversion = "0.6.1"\n')
    args = ["--root", str(tmp_path)]
    assert fill.main(["--check", *args]) == 1
    assert "skills/x/SKILL.md:1: 0.5.2 -> 0.6.1" in capsys.readouterr().out
    assert page.read_text() == "rashid 0.5.2\n"
    assert fill.main(args) == 0
    assert page.read_text() == "rashid 0.6.1\n"
    assert fill.main(["--check", *args]) == 0


def test_line_endings_stay(fill, tmp_path):
    page = tmp_path / "skills" / "x" / "SKILL.md"
    page.parent.mkdir(parents=True)
    page.write_bytes(b"rashid 0.5.2\r\nsecond\r\n")
    (tmp_path / "pins.toml").write_text('[rashid]\nversion = "0.6.1"\n')
    assert fill.main(["--root", str(tmp_path)]) == 0
    assert page.read_bytes() == b"rashid 0.6.1\r\nsecond\r\n"


@pytest.mark.parametrize("name", ["README.md", "evals/catalog-grader/freeze/Dockerfile"])
def test_files_outside_skills(fill, tmp_path, name):
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("ARG RASHID_VERSION=0.5.2\n")
    (tmp_path / "pins.toml").write_text('[rashid]\nversion = "0.6.1"\n')
    assert fill.main(["--check", "--root", str(tmp_path)]) == 1


def test_keep_version_with_v_prefix(fill):
    text = "<!-- keep-version: v0.5.2 - the old release -->\nrashid v0.5.2 behaved differently.\n"
    assert fill.fill_text(text, fill.rules(PINS)) == (text, [])
