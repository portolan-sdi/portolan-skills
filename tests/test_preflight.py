"""Test the preflight report with fake tools on PATH. No network."""

from __future__ import annotations

import importlib.util
import os
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "portolan-cli" / "scripts" / "preflight.py"


@pytest.fixture(scope="module")
def preflight():
    spec = importlib.util.spec_from_file_location("preflight", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def tools(tmp_path, monkeypatch):
    """Put only fake tools on PATH. Each prints one line."""
    folder = tmp_path / "bin"
    folder.mkdir()
    monkeypatch.setenv("PATH", str(folder))

    def add(name, output):
        path = folder / name
        path.write_text(f"#!/bin/sh\necho '{output}'\n")
        path.chmod(0o755)

    return add


def report(preflight, capsys, *args) -> str:
    assert preflight.main([*args, "--offline"]) == 0
    return capsys.readouterr().out


def test_old_and_missing_tools(preflight, tools, capsys):
    tools("portolan", "portolan, version 0.8.0")
    tools("rashid", f"rashid, version {preflight.PINS['rashid']}")
    out = report(preflight, capsys, "--skill", "sourcecoop")
    assert f"OLD      portolan 0.8.0: the skill describes {preflight.PINS['portolan-cli']}" in out
    assert re.search(r"^OK +rashid", out, re.M)
    assert re.search(r"^MISSING +source-coop", out, re.M)
    assert "tippecanoe" not in out


def test_newer_tool_means_the_skill_can_be_old(preflight, tools, capsys):
    tools("portolan", "portolan, version 99.0.0")
    out = report(preflight, capsys, "--skill", "portolan-cli")
    assert "NEWER    portolan 99.0.0" in out
    assert "--help" in out


def test_versions_compare_as_numbers(preflight):
    assert preflight.compare("0.10.0", "0.9.2") == "NEWER"
    assert preflight.compare("0.9.2", "0.10.0") == "OLD"
    assert preflight.compare("0.10.0", "0.10.0") == "OK"


def test_newer_node_is_fine(preflight, tools, capsys):
    tools("node", "v99.1.0")
    out = report(preflight, capsys, "--skill", "portolan-thumbnails")
    assert re.search(r"^OK +node 99\.1\.0", out, re.M)


def test_unreadable_version(preflight, tools, capsys):
    tools("portolan", "hello")
    assert re.search(r"^UNKNOWN +portolan", report(preflight, capsys, "--skill", "portolan-cli"), re.M)


def test_a_tool_that_hangs(preflight, tools, capsys, monkeypatch, tmp_path):
    (tmp_path / "bin" / "portolan").write_text("#!/bin/sh\nexec /bin/sleep 20\n")
    (tmp_path / "bin" / "portolan").chmod(0o755)
    monkeypatch.setattr(preflight, "WAIT", 1)
    out = report(preflight, capsys, "--skill", "portolan-cli")
    assert re.search(r"^UNKNOWN +portolan: .*did not answer", out, re.M)
    assert "printed no version" not in out


def test_an_old_tool_gets_a_command(preflight, tools, capsys):
    tools("portolan", "portolan, version 0.1.0")
    tools("node", "v1.0.0")
    out = report(preflight, capsys)
    assert f"run `uv tool install portolan-cli=={preflight.PINS['portolan-cli']}`" in out
    assert "To upgrade, see https://nodejs.org" in out


def test_the_grader_reports_an_installed_rashid(preflight, tools, capsys):
    assert "rashid" not in report(preflight, capsys, "--skill", "catalog-grader")
    tools("rashid", "rashid, version 0.1.0")
    assert re.search(r"^OLD +rashid 0\.1\.0", report(preflight, capsys, "--skill", "catalog-grader"), re.M)


def test_every_skill_and_pin_is_known(preflight):
    assert set(preflight.SKILLS) >= {p.parent.name for p in (ROOT / "skills").glob("*/SKILL.md")}
    assert {t for needed in preflight.SKILLS.values() for t in needed} <= set(preflight.TOOLS)
    assert {pin for _, pin, _ in preflight.TOOLS.values() if pin} <= set(preflight.PINS)


def test_unknown_skill_checks_every_tool(preflight, tools, capsys):
    out = report(preflight, capsys)
    assert all(f" {tool}" in out for tool in preflight.TOOLS)


@pytest.mark.parametrize(
    "folder,expected",
    [
        ("cache/portolan-skills/portolan/6fc2ebe01234/skills/portolan-cli/scripts", "6fc2ebe01234"),
        ("cache/portolan-skills/portolan/0.4.0/skills/portolan-cli/scripts", None),
    ],
)
def test_commit_from_the_install_path(preflight, tmp_path, folder, expected):
    path = tmp_path / folder / "preflight.py"
    path.parent.mkdir(parents=True)
    path.touch()
    assert preflight.plugin_commit(path) == expected


def test_commit_of_another_repository_is_not_used(preflight, tmp_path):
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull}
    git = lambda *a: subprocess.run(["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True, capture_output=True, text=True, env=env)
    path = tmp_path / "skills" / "portolan-cli" / "scripts" / "preflight.py"
    path.parent.mkdir(parents=True)
    path.touch()
    git("init", "-q")
    git("commit", "-q", "--allow-empty", "-m", "x")
    assert preflight.plugin_commit(path) is None
    (tmp_path / ".claude-plugin").mkdir()
    (tmp_path / ".claude-plugin" / "plugin.json").write_text('{"name": "portolan"}')
    head = git("rev-parse", "HEAD").stdout.strip()
    assert preflight.plugin_commit(path) == head


@pytest.mark.parametrize("installed,state", [("6fc2ebe01234", "OK"), ("0000000", "DIFFERS"), (None, "UNKNOWN")])
def test_plugin_against_main(preflight, installed, state):
    assert preflight.plugin_line(installed, "6fc2ebe01234567890").startswith(state)
