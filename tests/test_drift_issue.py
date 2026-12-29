"""The weekly drift check keeps one tracking issue."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "drift_issue.py"


@pytest.fixture(scope="module")
def issue():
    spec = importlib.util.spec_from_file_location("drift_issue", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def calls(issue, open_issues, failed):
    seen = []

    def gh(*args):
        seen.append(args)
        return json.dumps(open_issues) if args[:2] == ("issue", "list") else ""

    issue.sync("the report", failed, gh)
    return [args for args in seen if args[1] != "list"]


def test_a_finding_opens_an_issue(issue):
    [args] = calls(issue, [], failed=True)
    assert args[:2] == ("issue", "create")
    body = args[args.index("--body") + 1]
    assert "the report" in body
    assert [args[i + 1] for i, arg in enumerate(args) if arg == "--label"] == ["bug", "automated", "P2"]
    assert [line for line in body.splitlines() if line.startswith("### ")] == [
        "### What happened?", "### Why it matters", "### Priority", "### How to reproduce",
        "### Implementation notes", "### How to confirm the fix", "### Version",
    ]


def test_a_finding_updates_the_open_issue(issue):
    [args] = calls(issue, [{"number": 7, "title": issue.TITLE}], failed=True)
    assert args[:3] == ("issue", "edit", "7")


def test_a_clean_run_closes_the_open_issue(issue):
    [args] = calls(issue, [{"number": 7, "title": issue.TITLE}], failed=False)
    assert args[:3] == ("issue", "close", "7")


def test_a_clean_run_without_an_issue_does_nothing(issue):
    assert calls(issue, [], failed=False) == []


def test_an_issue_with_another_title_is_left_alone(issue):
    other = [{"number": 9, "title": issue.TITLE + " again"}]
    assert calls(issue, other, failed=False) == []
    assert calls(issue, other, failed=True)[0][:2] == ("issue", "create")
