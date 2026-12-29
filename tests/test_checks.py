"""Each check against a fake Click tree and fixture ids. No network."""

import subprocess
from pathlib import Path

import click
import pytest

P = Path("skills/x/SKILL.md")


def cmd(drift, *argv):
    return drift.Command(P, 7, list(argv))


def checks(drift, fake_cli, *argv):
    return [(f.check, f.message) for f in drift.check_click_command(cmd(drift, *argv), fake_cli, "cli")]


def test_known_command_and_flags_pass(drift, fake_cli):
    assert checks(drift, fake_cli, "portolan", "add", ".", "--pmtiles", "-c", "x") == []


def test_unknown_subcommand(drift, fake_cli):
    [(check, msg)] = checks(drift, fake_cli, "portolan", "nope")
    assert check == "cli-command"
    assert "nope" in msg


def test_unknown_flag_and_equals_form(drift, fake_cli):
    [(check, msg)] = checks(drift, fake_cli, "portolan", "add", ".", "--depth=2")
    assert check == "cli-flag"
    assert msg.endswith("unknown option --depth")


def test_click_required_option(drift, fake_cli):
    [(check, msg)] = checks(drift, fake_cli, "portolan", "sync", "s3://b")
    assert check == "cli-required"
    assert "--collection" in msg
    assert checks(drift, fake_cli, "portolan", "sync", "s3://b", "-c", "x") == []


def test_runtime_required_license_with_auto(drift, fake_cli):
    [(check, msg)] = checks(drift, fake_cli, "portolan", "init", "--auto")
    assert check == "cli-required"
    assert "--license" in msg
    assert checks(drift, fake_cli, "portolan", "init", "--auto", "--license", "MIT") == []
    # Interactive init prompts for the license, so no flag is required.
    assert checks(drift, fake_cli, "portolan", "init") == []


def test_nested_group(drift, fake_cli):
    assert checks(drift, fake_cli, "portolan", "metadata", "validate") == []
    [(check, _)] = checks(drift, fake_cli, "portolan", "metadata", "init")
    assert check == "cli-command"


def test_id_checks(drift, tmp_path):
    path = tmp_path / "SKILL.md"
    path.write_text("PORTO-CORE-001 is fine. PORTO-FMT-999 is not.\nPTL-DAT-008 ok, PTL-LNK-005 gone.\n")
    skill = drift.parse_skill(path)
    found = drift.check_ids(skill, {"PORTO-CORE-001"}, {"PTL-DAT-008"})
    assert [(f.line, f.check) for f in found] == [(1, "porto-id"), (2, "ptl-id")]


def test_id_checks_skip_when_source_missing(drift, tmp_path):
    path = tmp_path / "SKILL.md"
    path.write_text("PORTO-FMT-999 PTL-LNK-005\n")
    assert drift.check_ids(drift.parse_skill(path), None, None) == []


def test_spec_paths(drift, tmp_path):
    path = tmp_path / "SKILL.md"
    path.write_text("See specs/portolan/core.md and specs/portolan/structure.md.\n")
    found = drift.check_spec_paths(drift.parse_skill(path), {"specs/portolan/core.md"})
    assert [f.message for f in found] == ["specs/portolan/structure.md not in the spec tree"]


SPEC_TREE = {"specs/portolan/core.md", "specs/portolan/formats.md"}
SPEC_PAGE = "# Core\n\n## Data Storage\n\n```bash\n# not a heading\n```\n\n## Links\n\n## Links\n"
BLOB = "https://github.com/portolan-sdi/portolan-spec/blob/main/specs"


def spec_links(drift, tmp_path, text):
    path = tmp_path / "SKILL.md"
    path.write_text(text)
    found = drift.check_spec_links(drift.parse_skill(path), lambda ref: SPEC_TREE, lambda ref, page: SPEC_PAGE)
    return [f.message for f in found]


def test_spec_link_to_a_deleted_page(drift, tmp_path):
    text = f"[a]({BLOB}/portolan/core.md) and [b]({BLOB}/best-practices/philosophy.md)\n"
    assert spec_links(drift, tmp_path, text) == ["specs/best-practices/philosophy.md is not on main"]


def test_spec_link_anchor(drift, tmp_path):
    good = f"[a]({BLOB}/portolan/core.md#data-storage) [b]({BLOB}/portolan/core.md#links-1)\n"
    assert spec_links(drift, tmp_path, good) == []
    bad = f"[a]({BLOB}/portolan/core.md#not-a-heading)\n"
    assert spec_links(drift, tmp_path, bad) == ["specs/portolan/core.md on main has no heading #not-a-heading"]


def test_spec_link_to_a_directory(drift, tmp_path):
    tree = BLOB.replace("/blob/", "/tree/")
    assert spec_links(drift, tmp_path, f"[a]({tree}/portolan) [b]({tree}/portolan/)\n") == []


def test_local_links(drift, tmp_path):
    (tmp_path / "other.md").write_text("## The *legend* rule\n")
    page = tmp_path / "SKILL.md"
    page.write_text(
        "## Start here\n[a](other.md#the-legend-rule) [b](#start-here) [c](https://example.org/x.md)\n"
        "`[example](AGENTS.md)`\n```markdown\n[example](README.md)\n```\n[d](gone.md) [e](other.md#gone)\n"
    )
    found = drift.check_local_links(drift.parse_skill(page))
    assert [(f.line, f.message) for f in found] == [
        (7, "gone.md does not exist"),
        (7, "other.md has no heading #gone"),
    ]


def currency(drift, monkeypatch, latest, entry, mode="cron"):
    monkeypatch.setattr(drift, "latest_version", latest)
    findings, rows = drift.check_pins({"tool": entry}, client=None, blocking=(mode == "cron"))
    return findings, rows[-1]


@pytest.mark.parametrize("mode,blocking", [("pr", False), ("cron", True)])
def test_pin_currency_blocking_by_mode(drift, mode, blocking, monkeypatch):
    entry = {"version": "0.8.0", "source": "pypi:tool"}
    findings, row = currency(drift, monkeypatch, lambda *a: "9.9.9", entry, mode)
    assert [f.blocking for f in findings] == [blocking]
    assert row == "| tool | 0.8.0 | 9.9.9 |"


def test_pin_currency_ignores_a_leading_v(drift, monkeypatch):
    assert currency(drift, monkeypatch, lambda *a: "v1.2.3", {"version": "1.2.3", "source": "release:a/b"})[0] == []


@pytest.mark.parametrize(
    "error,reason",
    [
        (lambda d: d.httpx.ConnectError("no route"), "no route"),
        (lambda d: d.httpx.ReadTimeout(""), "ReadTimeout"),
        (lambda d: d.json.JSONDecodeError("Expecting value", "<html>", 0), "Expecting value: line 1 column 1 (char 0)"),
        (lambda d: d.subprocess.CalledProcessError(128, ["git", "clone"], stderr="fatal: not found\n"), "fatal: not found"),
    ],
)
def test_pin_currency_failed_lookup_is_a_finding(drift, monkeypatch, error, reason):
    def fail(*args):
        raise error(drift)

    findings, row = currency(drift, monkeypatch, fail, {"version": "1.0.0", "source": "pypi:tool"})
    assert [f.message for f in findings] == [f"tool: lookup failed ({reason})"]
    assert row == "| tool | 1.0.0 | lookup failed |"


def test_pin_currency_hold_and_no_source(drift, monkeypatch):
    entry = {"version": "2.0.0", "source": "pypi:tool", "hold": "another tool needs it"}
    findings, row = currency(drift, monkeypatch, lambda *a: "2.0.1", entry)
    assert findings == []
    assert row == "| tool | 2.0.0 | 2.0.1 (held) |"
    assert drift.check_pins({"node": {"version": "24.0.0"}}, client=None, blocking=True)[0] == []


def git(folder, *args):
    subprocess.run(["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args], check=True, capture_output=True)


@pytest.fixture
def upstream(tmp_path):
    """A repository with one commit. `commit(path)` adds another."""
    repo = tmp_path / "upstream"
    (repo / "docs").mkdir(parents=True)
    git(tmp_path, "init", "-q", "-b", "main", str(repo))

    def commit(path):
        (repo / path).write_text(f"{(repo / path).exists()} {path}")
        git(repo, "add", ".")
        git(repo, "commit", "-qm", path)
        return subprocess.run(["git", "-C", str(repo), "rev-parse", "--short=7", "HEAD"], capture_output=True, text=True).stdout.strip()

    commit("docs/guide.md")
    return repo, commit


def watched(drift, monkeypatch, repo, sha, watch):
    monkeypatch.setattr(drift, "GITHUB", "file://")
    entry = {"sha": sha, "source": f"watch:{repo}", "watch": watch}
    findings, rows = drift.check_pins({"tool": entry}, client=None, blocking=True)
    return [f.message for f in findings], rows[-1]


def test_a_commit_outside_the_watched_files_is_no_finding(drift, monkeypatch, upstream):
    repo, commit = upstream
    pinned = commit("README.md")
    latest = commit("exports.json")
    messages, row = watched(drift, monkeypatch, repo, pinned, ["README.md", "docs"])
    assert messages == []
    assert row == f"| tool | {pinned} | {latest} (watched files unchanged) |"


def test_a_change_to_a_watched_file_is_a_finding(drift, monkeypatch, upstream):
    repo, commit = upstream
    pinned = commit("README.md")
    commit("docs/guide.md")
    latest = commit("exports.json")
    [message], _ = watched(drift, monkeypatch, repo, pinned, ["README.md", "docs"])
    assert message.startswith("tool: watched files changed since the pin: docs/guide.md. ")
    assert message.endswith(f"/compare/{pinned}...{latest}")


def test_a_watched_path_that_does_not_exist_is_a_finding(drift, monkeypatch, upstream):
    repo, commit = upstream
    [message], _ = watched(drift, monkeypatch, repo, commit("README.md"), ["README.md", "gone.md"])
    assert message == "tool: gone.md does not exist at the pinned commit, so nothing watches it"


def online_run(drift, monkeypatch, capsys, tmp_path, text, tree=lambda client, ref: sorted(SPEC_TREE)):
    """Run the whole check on one page, with the network replaced."""
    page = tmp_path / "skills" / "x" / "SKILL.md"
    page.parent.mkdir(parents=True)
    page.write_text(text)
    (tmp_path / "pins.toml").write_text('[portolan-cli]\nversion = "0.8.0"\n[rashid]\nversion = "0.1.8"\n[portolan-spec]\ntag = "v0.2.0"\n')
    monkeypatch.setattr(drift, "load_click_root", lambda spec: click.Group("root"))
    monkeypatch.setattr(drift, "load_ptl_ids", lambda: set())
    monkeypatch.setattr(drift, "spec_manifest_ids", lambda client, tag: [])
    monkeypatch.setattr(drift, "spec_tree_paths", tree)
    monkeypatch.setattr(drift, "spec_page", lambda client, ref, path: SPEC_PAGE)
    code = drift.run(tmp_path, offline=False, mode="pr")
    return code, capsys.readouterr().out


def test_run_checks_links(drift, monkeypatch, capsys, tmp_path):
    code, out = online_run(drift, monkeypatch, capsys, tmp_path, f"[a]({BLOB}/portolan/gone.md) [b](gone.md)\n")
    assert code == 1
    assert "skills/x/SKILL.md:1: spec-link specs/portolan/gone.md is not on main" in out
    assert "skills/x/SKILL.md:1: local-link gone.md does not exist" in out


def test_run_reports_a_failed_spec_fetch(drift, monkeypatch, capsys, tmp_path):
    def fail(client, ref):
        raise drift.httpx.ReadTimeout("")

    code, out = online_run(drift, monkeypatch, capsys, tmp_path, "text\n", tree=fail)
    assert code == 1
    assert "pins.toml:1: spec-fetch ReadTimeout" in out


def test_end_to_end_fixture(drift, fixtures, fake_cli, monkeypatch):
    """The fixture tree has one bad skill. run() must name each defect once."""
    monkeypatch.setattr(drift, "load_click_root", lambda spec: fake_cli)
    monkeypatch.setattr(drift, "load_ptl_ids", lambda: {"PTL-DAT-008"})
    monkeypatch.setattr(drift, "GhHelp", lambda: type("G", (), {"available": False})())
    import io
    import contextlib

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = drift.run(fixtures, offline=True, mode="pr")
    text = out.getvalue()
    assert code == 1
    assert "skills/bad/SKILL.md:9: cli-flag portolan add: unknown option --nope" in text
    assert "skills/bad/SKILL.md:10: cli-required portolan init: missing required --license" in text
    assert "skills/bad/SKILL.md:13: ptl-id PTL-LNK-005" in text
    assert "--also-nope" not in text
    assert "skills/good/SKILL.md" not in text
    assert "skills/bad/reference/more.md:4: cli-flag portolan add: unknown option --gone" in text
    assert "skills/bad/scripts/tool.py:1: ptl-id PTL-LNK-005" in text
    assert "5 findings" in text


def _run_without_rashid(drift, fixtures, fake_cli, monkeypatch):
    import contextlib
    import io

    def load(spec):
        if spec == drift.CLICK_ROOTS["rashid"]:
            raise ImportError(spec)
        return fake_cli

    monkeypatch.setattr(drift, "load_click_root", load)
    monkeypatch.setattr(drift, "load_ptl_ids", lambda: {"PTL-DAT-008"})
    monkeypatch.setattr(drift, "GhHelp", lambda: type("G", (), {"available": False})())
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        drift.run(fixtures, offline=True, mode="pr")
    return out.getvalue()


def test_missing_rashid_module_after_bootstrap_blocks(drift, fixtures, fake_cli, monkeypatch):
    """The bootstrap installed the pin, so a failed import is a finding, not a skip."""
    monkeypatch.setenv("CHECK_DRIFT_BOOTSTRAPPED", "1")
    text = _run_without_rashid(drift, fixtures, fake_cli, monkeypatch)
    assert "pins.toml:1: rashid-environment rashid 0.1.8 has no module rashid_core.cli" in text
    assert "6 findings" in text


def test_missing_rashid_without_bootstrap_is_a_note(drift, fixtures, fake_cli, monkeypatch):
    monkeypatch.delenv("CHECK_DRIFT_BOOTSTRAPPED", raising=False)
    text = _run_without_rashid(drift, fixtures, fake_cli, monkeypatch)
    assert "rashid-environment" not in text
    assert "note: rashid is not installed, command checks skipped" in text


def test_rashid_module_matches_the_installed_distribution(drift):
    """Catch a rename like rashid 0.5's move to rashid_core. CI installs the pin."""
    from importlib.metadata import PackageNotFoundError, version

    try:
        version("rashid")
    except PackageNotFoundError:
        pytest.skip("rashid is not installed")
    assert drift.load_click_root(drift.CLICK_ROOTS["rashid"]).name == "main"
    assert drift.load_ptl_ids()


def test_isolated_cli_reports_findings(drift, tmp_path, monkeypatch):
    import json
    import subprocess

    calls = []

    def run(argv, **kwargs):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, json.dumps([{
            "path": "skills/example/SKILL.md", "line": 12,
            "check": "cli-flag", "message": "--unknown is not accepted",
        }]), "")

    monkeypatch.setattr(drift.subprocess, "run", run)
    findings = drift.check_cli_isolated(tmp_path, "0.8.0")
    assert calls[0][calls[0].index("--with") + 1] == "portolan-cli==0.8.0"
    assert not any("rashid==" in arg for arg in calls[0])
    assert "--no-bootstrap" in calls[0]
    assert "--cli-only" in calls[0]
    assert findings[0].path == tmp_path / "skills/example/SKILL.md"
    assert findings[0].line == 12
    assert findings[0].check == "cli-flag"
    assert findings[0].blocking


def test_isolated_cli_failure_blocks(drift, tmp_path, monkeypatch):
    import subprocess

    monkeypatch.setattr(drift.subprocess, "run", lambda argv, **kwargs:
                        subprocess.CompletedProcess(argv, 1, "", "resolution failed"))
    findings = drift.check_cli_isolated(tmp_path, "0.8.0")
    assert findings[0].check == "cli-environment"
    assert findings[0].blocking
    assert findings[0].message == "resolution failed"


def test_plugin_subcommand(drift):
    import click

    @click.command()
    @click.option("--layers")
    def arcgis(layers):
        pass

    class ExtractGroup(click.Group):
        def list_commands(self, ctx):
            return ["arcgis"]

        def get_command(self, ctx, name):
            return arcgis if name == "arcgis" else None

    cli = click.Group(commands={"extract": ExtractGroup("extract")})
    assert checks(drift, cli, "portolan", "extract", "--layers", "buildings", "arcgis") == []
