#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# ///
"""Compare this machine with the versions that the Portolan skills describe.

    uv run preflight.py --skill portolan-bootstrap   the tools of one skill
    uv run preflight.py                              every tool
    uv run preflight.py --offline                    do not ask for the newest plugin

The script reports and changes nothing. It always exits 0, because some tasks
do not need every tool.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
from pathlib import Path

# scripts/fill_versions.py writes these from pins.toml.
PINS = {
    "portolan-cli": "0.10.0",
    "rashid": "0.5.2",
    "source-coop-cli": "0.4.1",
    "gpio": "1.8.0",
    "tylertoo": "0.9.2",
    "tippecanoe": "2.79.0",
    "duckdb": "2.0.0",
    "node": "24.22.1",
}
SPEC = "https://github.com/portolan-sdi/portolan-spec/tree/v0.3.0/specs/portolan"
REPOSITORY = "https://github.com/portolan-sdi/portolan-skills"

# command: (how to install it, pin, whether the pin is a minimum)
TOOLS = {
    "portolan": ("uv tool install portolan-cli", "portolan-cli", False),
    "rashid": ("uv tool install rashid", "rashid", False),
    "source-coop": ("see https://github.com/source-cooperative/source-coop-cli", "source-coop-cli", False),
    "gpio": ("uv tool install geoparquet-io", "gpio", False),
    "tylertoo": ("uv tool install tylertoo", "tylertoo", False),
    "tippecanoe": ("see https://github.com/felt/tippecanoe#installation", "tippecanoe", False),
    "duckdb": ("see https://duckdb.org/install/", "duckdb", False),
    "node": ("see https://nodejs.org/en/download", "node", True),
    "aws": ("see https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html", None, False),
    "gdalinfo": ("see https://gdal.org/en/stable/download.html", None, False),
    "npm": ("comes with Node.js", None, False),
    "uv": ("see https://docs.astral.sh/uv/", None, False),
    "gh": ("see https://cli.github.com/", None, False),
    "git": ("see https://git-scm.com/downloads", None, False),
    "curl": ("use the package manager of the system", None, False),
    "jq": ("use the package manager of the system", None, False),
}

SKILLS = {
    "automated-catalog-updates": ["portolan", "rashid", "uv", "git", "gh"],
    "catalog-grader": ["uv", "git"],
    "customize-portolan-browser": ["node", "npm", "git"],
    "enrich-metadata": ["portolan", "uv", "git", "curl", "jq"],
    "git-backed-catalog": ["portolan", "rashid", "gpio", "git", "gh", "curl", "jq"],
    "portolan-bootstrap": ["portolan", "rashid", "gpio", "tylertoo", "tippecanoe", "duckdb", "gdalinfo", "uv", "git", "gh", "curl", "jq"],
    "portolan-cli": ["portolan", "rashid", "uv"],
    "portolan-migrate": ["portolan", "rashid", "tippecanoe", "duckdb", "uv"],
    "portolan-styles": ["portolan", "tylertoo", "tippecanoe", "uv"],
    "portolan-thumbnails": ["portolan", "uv", "node", "npm", "curl"],
    "reading-portolan": ["duckdb", "curl", "jq"],
    "register-catalog": ["rashid", "git", "gh"],
    "report-catalog-issue": ["uv", "gh", "curl", "jq"],
    "sourcecoop": ["portolan", "rashid", "source-coop", "aws", "gh", "curl"],
}

# These skills can run without the tool, but use the installed copy when there is one.
OPTIONAL = {"catalog-grader": ["rashid"]}
WAIT = 30


def output(argv: list[str]) -> str | None:
    """Return what a command prints, or None when it does not answer in time."""
    try:
        run = subprocess.run(argv, capture_output=True, text=True, timeout=WAIT)
    except subprocess.TimeoutExpired:
        return None
    except OSError:
        return ""
    return run.stdout + run.stderr if run.returncode == 0 else ""


def compare(installed: str, pinned: str) -> str:
    have, want = (tuple(map(int, v.split("."))) for v in (installed, pinned))
    return "OK" if have == want else "OLD" if have < want else "NEWER"


def tool_line(tool: str) -> str:
    install, pin, minimum = TOOLS[tool]
    if not shutil.which(tool):
        return f"{'MISSING':8} {tool}: to install it, {install if install.startswith(('see', 'use')) else f'run `{install}`'}"
    if not pin:
        return f"{'OK':8} {tool}"
    printed = output([tool, "--version"])
    if printed is None:
        return f"{'UNKNOWN':8} {tool}: `{tool} --version` did not answer in {WAIT} seconds. The skill describes {PINS[pin]}."
    found = re.search(r"\d+\.\d+\.\d+", printed)
    if not found:
        return f"{'UNKNOWN':8} {tool}: `{tool} --version` printed no version. The skill describes {PINS[pin]}."
    version = found.group(0)
    state = compare(version, PINS[pin])
    if state == "OK" or (minimum and state == "NEWER"):
        return f"{'OK':8} {tool} {version}"
    upgrade = f"run `{install}=={PINS[pin]}`" if install.startswith("uv tool install") else install
    advice = f"To upgrade, {upgrade}." if state == "OLD" else f"The skill can be out of date. Check `{tool} --help` before you use a command."
    return f"{state:8} {tool} {version}: the skill describes {PINS[pin]}{' or later' if minimum else ''}. {advice}"


def plugin_commit(script: Path) -> str | None:
    """Find the commit of this copy of the skills."""
    root = script.resolve().parents[3]
    # Claude Code installs each commit in a folder with the commit as its name.
    if re.fullmatch(r"[0-9a-f]{7,40}", root.name):
        return root.name
    # Copied skills can be inside another repository. Do not report its commit.
    try:
        ours = json.loads((root / ".claude-plugin" / "plugin.json").read_text())["name"] == "portolan"
    except (OSError, ValueError, KeyError):
        return None
    return (output(["git", "-C", str(root), "rev-parse", "HEAD"]) or "").strip() or None if ours else None


def plugin_line(installed: str | None, latest: str | None) -> str:
    update = "To update, run `claude plugin marketplace update portolan-skills` and `claude plugin update portolan@portolan-skills`, then restart."
    if not installed:
        return f"{'UNKNOWN':8} skills: this copy does not name its commit. {update}"
    if not latest:
        return f"{'UNKNOWN':8} skills {installed[:7]}: the newest commit is not known"
    if latest.startswith(installed) or installed.startswith(latest):
        return f"{'OK':8} skills {installed[:7]}"
    return f"{'DIFFERS':8} skills {installed[:7]}: main is at {latest[:7]}. {update}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--skill", choices=sorted(SKILLS), help="check only the tools of this skill")
    parser.add_argument("--offline", action="store_true", help="do not ask GitHub for the newest commit")
    args = parser.parse_args(argv)
    latest = None if args.offline else (output(["git", "ls-remote", REPOSITORY, "refs/heads/main"]) or "").split("\t")[0] or None
    print(plugin_line(plugin_commit(Path(__file__)), latest))
    for tool in SKILLS[args.skill] if args.skill else TOOLS:
        print(tool_line(tool))
    for tool in OPTIONAL.get(args.skill, []):
        if shutil.which(tool):
            print(tool_line(tool))
    print(f"The skills describe the specification at {SPEC}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
