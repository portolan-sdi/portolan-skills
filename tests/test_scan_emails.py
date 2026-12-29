"""skills/enrich-metadata/scripts/scan_emails.py."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "skills/enrich-metadata/scripts/scan_emails.py"


def scan(*argv: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, argv)], capture_output=True, text=True)


def test_each_address_has_a_path_and_a_line(tmp_path):
    (tmp_path / "collection.json").write_text('{\n "description": "Ask jane.doe@city.example.gov."\n}')
    run = scan(tmp_path)
    assert run.stdout == f"{tmp_path}/collection.json:2: jane.doe@city.example.gov\n"
    assert run.returncode == 1


def test_allowed_addresses_and_domains(tmp_path):
    (tmp_path / "README.md").write_text("gis@city.example and Bob@Host.example and x@other.example")
    run = scan(tmp_path, "--allow", "GIS@city.example", "--allow", "@host.example")
    assert [line.split()[-1] for line in run.stdout.splitlines()] == ["x@other.example"]


def test_text_that_is_not_an_address(tmp_path):
    (tmp_path / "AGENTS.md").write_text("git@github.com:org/repo.git, @portolan, pkg@1.2.3, a @ b.com")
    assert scan(tmp_path).returncode == 0


def test_hidden_metadata_is_read_and_git_is_not(tmp_path):
    for folder in (".portolan", ".git"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "metadata.yaml").write_text("contact: a@b.example")
    run = scan(tmp_path)
    assert len(run.stdout.splitlines()) == 1
    assert ".portolan" in run.stdout


def test_no_file_to_read_is_an_error(tmp_path):
    assert scan(tmp_path).returncode == 2
