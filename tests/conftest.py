"""Fixtures for scripts/check_drift.py. No network, no installed CLI."""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

import click
import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "check_drift.py"


@pytest.fixture(scope="session")
def drift():
    spec = importlib.util.spec_from_file_location("check_drift", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules["check_drift"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def fake_cli() -> click.Group:
    """A Click tree shaped like the parts of portolan-cli the tests need."""

    @click.group()
    def cli():
        pass

    @cli.command()
    @click.argument("path", required=False)
    @click.option("--auto", is_flag=True)
    @click.option("--license")
    @click.option("--title")
    def init(path, auto, license, title):
        pass

    @cli.command()
    @click.argument("path")
    @click.option("--pmtiles", is_flag=True)
    @click.option("--collection", "-c")
    def add(path, pmtiles, collection):
        pass

    @cli.command()
    @click.argument("destination")
    @click.option("--collection", "-c", required=True)
    def sync(destination, collection):
        pass

    @cli.group()
    def metadata():
        pass

    @metadata.command()
    def validate():
        pass

    return cli


@pytest.fixture
def fixtures() -> Path:
    return Path(__file__).parent / "fixtures"


def pytest_sessionfinish(session: pytest.Session) -> None:
    """Fail a CI run that skips a test.

    A test skips when a package is missing. In CI that hides that nothing ran,
    so add the package to requirements.txt.
    """
    reporter = session.config.pluginmanager.get_plugin("terminalreporter")
    if os.environ.get("CI") and reporter and reporter.stats.get("skipped") and session.exitstatus == pytest.ExitCode.OK:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


def pytest_terminal_summary(terminalreporter) -> None:
    skipped = terminalreporter.stats.get("skipped", [])
    if os.environ.get("CI") and skipped:
        terminalreporter.section(f"{len(skipped)} skipped in CI")
        for report in skipped:
            terminalreporter.line(f"{report.nodeid}: {report.longrepr[2]}")
