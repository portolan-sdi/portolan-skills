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
def steps():
    text = re.search(r"```yaml\n(.*?)```", PAGE.read_text(), re.S)[1]
    return yaml.safe_load(text)["jobs"]["check"]["steps"]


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
    log = tmp_path / "calls"
    gh = tmp_path / "gh"
    gh.write_text(f'#!/bin/sh\necho "$*" >> "{log}"\n[ "$2" != list ] || echo "{open_issue}"\n')
    gh.chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "CODE": code}
    subprocess.run(["bash", "-e", "-c", steps[-1]["run"]], env=env, cwd=tmp_path, check=True)
    calls = [
        line for line in log.read_text().splitlines() if not line.startswith(("label", "issue list"))
    ]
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
