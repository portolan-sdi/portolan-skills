<!-- ops-sync:begin — synced from portolan-sdi/portolan-ops. Edit there, not here. -->
# Portolan agent norms

All agents MUST read this document before starting work, with no exceptions, ever. (Claude Code does not read `AGENTS.md` but imports this file via a one-line `CLAUDE.md`.) Most of this content is synced downstream from `portolan-ops`. Put repo-specific instructions in `AGENTS.md`, never in `CLAUDE.md`, which the sync overwrites.

## Ground rules

Before you start work, read [norms/repos.md](https://github.com/portolan-sdi/portolan-ops/blob/main/norms/repos.md). Also read each norm the task touches: [norms/ci.md](https://github.com/portolan-sdi/portolan-ops/blob/main/norms/ci.md) for a workflow or CI change, [norms/prose.md](https://github.com/portolan-sdi/portolan-ops/blob/main/norms/prose.md) for prose you publish, and [norms/docs.md](https://github.com/portolan-sdi/portolan-ops/blob/main/norms/docs.md) for docs. The [policies](https://github.com/portolan-sdi/portolan-ops/blob/main/policies/) cover contribution, conduct, AI use, and security. Read the policy a task touches. Report a vulnerability as [SECURITY.md](https://github.com/portolan-sdi/portolan-ops/blob/main/policies/SECURITY.md) says.

The [portolan-spec](https://github.com/portolan-sdi/portolan-spec) repo is the absolute ground truth for the Portolan spec. All other tools are downstream of it.

Before documenting any command, flag, or API, verify that it exists.

Use conventional commits always.

All tickets and PRs MUST follow the [templates](https://github.com/portolan-sdi/portolan-ops/blob/main/templates/).

GitHub applies issue forms only in the web UI. With `gh issue create`, write each form field as a `### <field label>` heading, in the form's order. Include each field the selected form requires. When the form has a Priority field, give one of `P0` to `P3` from the [priority rubric](https://github.com/portolan-sdi/portolan-ops/blob/main/norms/repos.md#priority). Pass the form's type label with `--label`, and pass the body with `--body-file`.

## Org-wide facts

The canonical homepage is <https://www.portolan-sdi.org/>.

Community discussion happens in the [Portolan Google Group](https://groups.google.com/g/portolan) and the [Portolan channel](https://cloudnativegeo.slack.com/archives/C0A1JBH9529) in Cloud-Native Geo Slack. Planning happens in [org-level GitHub projects](https://github.com/orgs/portolan-sdi/projects/1).

Files between `ops-sync` markers are synced from [portolan-ops](https://github.com/portolan-sdi/portolan-ops). They are overwritten on every sync run. To change one, edit it in portolan-ops.

One canonical home per fact. If a value like a color, URL, or policy line exists in portolan-ops, link to it rather than copying it.
<!-- ops-sync:end -->

## Local development

Install uv, Git, the GitHub CLI, and Node.js with npm. From the root of a new
checkout, create a Python environment with the same version and pinned
dependencies as the [Drift workflow](.github/workflows/drift.yml):

```bash
uv venv --python 3.12 .venv
pin() {
  .venv/bin/python -c 'import sys,tomllib; print(tomllib.load(open("pins.toml","rb"))[sys.argv[1]]["version"])' "$1"
}
uv pip install --python .venv/bin/python \
  "rashid==$(pin rashid)" "duckdb==$(pin duckdb)" -r tests/requirements.txt
.venv/bin/python -c "import duckdb; duckdb.sql('INSTALL spatial')"
CI=true .venv/bin/python -m pytest tests -q
```

These commands need network access for dependencies, the spatial extension, and
the style validator. The `CI=true` setting fails the suite if a test is skipped.
Run the three skill checks below as well. The [evaluation guide](evals/README.md)
covers the separate model evaluation suites.

## Skills track pinned upstreams

Every skill states facts about other projects, such as portolan-cli, rashid, and the specification. `pins.toml` names the version of each that the skills describe. Three scripts keep the skills in line with it. Run them before you file a change:

```bash
uv run scripts/fill_versions.py
uv run scripts/check_drift.py
uv run scripts/check_copies.py
```

- `fill_versions.py` writes the versions from `pins.toml` into the skills. Its docstring lists the forms that it recognizes. A version in any other form goes stale without a warning.
- `check_drift.py` checks commands, rule ids, and links against those versions.
- `check_copies.py` finds text that two skills share word for word.

The docstring of each script lists what it checks and how to exempt a line. An exemption needs a reason.

Pre-commit runs all three, and `check_drift.py` runs there with `--offline`. The `Drift` workflow runs them on a pull request and once a week. The weekly run fails when a pin lags its upstream, and it opens one tracking issue. The next clean run closes the issue. Three upstreams have no releases, so for them the run reports only a change to a file in their `watch` list in `pins.toml`.

Each `SKILL.md` has `<!-- drift: depends-on: ... -->` on line 6. That comment lists the upstreams the skill states facts about. There is no `last-verified` date. `git log pins.toml` records when a pin last moved.

To move a pin, edit `pins.toml` and run the scripts. Read each line that `fill_versions.py` changes, because the behavior it describes may have changed too. Fix every finding in the same pull request.

## What belongs in a skill

A skill restates nothing that `portolan <cmd> --help`, the spec, rashid output, or another skill can answer. Before you add text, search `skills/` for the subject. If a skill already covers it, edit that text or link to it. Each fact has one owner, and every other file links to the owner. Cite a spec rule by its id, such as `PORTO-CORE-081`, and do not paraphrase it.

New text must prevent a mistake. Name that mistake in the pull request. If you cannot name one, leave the text out.

When a skill is too long, delete text that no longer helps, or move a whole section to a reference file. Never shorten a skill by compressing its sentences. Write full, plain sentences.

Write an upstream version only in a form that `fill_versions.py` recognizes. Otherwise leave the number out.
