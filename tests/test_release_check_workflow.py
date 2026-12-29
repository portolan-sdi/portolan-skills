"""The example workflow in automated-catalog-updates/reference/fixed-releases.md."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml

PAGE = (
    Path(__file__).resolve().parent.parent
    / "skills/automated-catalog-updates/reference/fixed-releases.md"
)


@pytest.fixture(scope="module")
def job():
    text = re.search(r"```yaml\n(.*?)```", PAGE.read_text(), re.S)[1]
    return yaml.safe_load(text)["jobs"]["check"]


@pytest.fixture(scope="module")
def steps(job):
    return job["steps"]


def run_issue_step(steps, folder, code, open_issue=""):
    """Run the last step with a stand-in for gh. Return the calls that change an issue."""
    log = folder / "calls"
    gh = folder / "gh"
    gh.write_text(f'#!/bin/sh\necho "$*" >> "{log}"\n[ "$2" != list ] || echo "{open_issue}"\n')
    gh.chmod(0o755)
    env = {**os.environ, "PATH": f"{folder}:{os.environ['PATH']}", "CODE": code, "RUN": "https://run"}
    subprocess.run(["bash", "-e", "-c", steps[-1]["run"]], env=env, cwd=folder, check=True)
    lines = log.read_text().splitlines()
    return [line for line in lines if not line.startswith(("label", "issue list"))]


def test_a_slow_check_does_not_stop_the_issue(job, steps):
    check = next(step for step in steps if step.get("id") == "check")
    assert check["timeout-minutes"] <= job["timeout-minutes"] - 5
    assert steps[-1]["if"] == "always()"


@pytest.mark.parametrize("report", [None, ""])
def test_a_check_that_stopped_early_opens_an_issue(steps, tmp_path, report):
    # A step that runs out of time sets no output, and can leave an empty report.
    if report is not None:
        (tmp_path / "report.md").write_text(report)
    calls = run_issue_step(steps, tmp_path, "")
    assert [call[:52] for call in calls] == ["issue create --title The check of the source failed "[:52]]
    assert "stopped before" in (tmp_path / "issue.md").read_text()


def test_a_long_report_fits_in_an_issue(steps, tmp_path):
    line = "- https://example.org/caf\u00e9/{}.zip: the file is no longer there.\n"
    (tmp_path / "report.md").write_text("".join(line.format(n) for n in range(5000)))
    assert run_issue_step(steps, tmp_path, "3")[0].endswith("--body-file issue.md")
    body = (tmp_path / "issue.md").read_text()
    assert len(body) < 65536
    lines = body.splitlines()
    assert lines[0] == line.format(0).strip() and "https://run" in lines[-1]
    # No address is cut in the middle.
    assert all(text.endswith("there.") for text in lines[:-3])


def test_a_short_report_is_whole(steps, tmp_path):
    (tmp_path / "report.md").write_text("- a.zip: this file is new.\n")
    run_issue_step(steps, tmp_path, "3")
    assert (tmp_path / "issue.md").read_text().startswith("- a.zip: this file is new.\n\nThe full")


def test_actions_are_pinned_to_a_commit(steps):
    actions = [step["uses"] for step in steps if "uses" in step]
    assert actions
    assert all(re.search(r"@[0-9a-f]{40}$", action) for action in actions)


@pytest.mark.parametrize(
    ("code", "open_issue", "call"),
    [
        ("0", "", None),
        ("0", "7", "issue close 7"),
        ("3", "", "issue create --title The source changed"),
        ("3", "7", "issue edit 7 --title The source changed"),
        ("4", "", "issue create --title The check of the source failed"),
        ("1", "7", "issue edit 7 --title The check of the source failed"),
    ],
)
def test_one_issue_follows_the_exit_code(steps, tmp_path, code, open_issue, call):
    (tmp_path / "report.md").write_text("report\n")
    calls = run_issue_step(steps, tmp_path, code, open_issue)
    assert len(calls) == (1 if call else 0)
    if call:
        assert calls[0].startswith(call)


@pytest.mark.parametrize("code", [0, 3, 4])
def test_check_step_keeps_the_exit_code(steps, tmp_path, code):
    uv = tmp_path / "uv"
    uv.write_text(f"#!/bin/sh\necho report\nexit {code}\n")
    uv.chmod(0o755)
    out = tmp_path / "out"
    env = {
        **os.environ,
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "GITHUB_OUTPUT": str(out),
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
    }
    step = next(step for step in steps if step.get("id") == "check")
    subprocess.run(["bash", "-e", "-c", step["run"]], env=env, cwd=tmp_path, check=True)
    assert out.read_text() == f"code={code}\n"
    assert (tmp_path / "report.md").read_text() == "report\n"
