#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = ["pyyaml>=6", "httpx>=0.27", "click>=8"]
# ///
"""Check every file under skills/ against the tools and the spec it depends on.

The skills restate nothing that the CLI, the validator, or the spec can
answer. What they do state, this script checks against the pinned versions
in pins.toml:

- cli-command, cli-flag, cli-required: every `portolan ...` line in a bash
  fence names a command and flags that the pinned portolan-cli accepts.
- rashid-flag: same for `rashid ...` lines against the pinned rashid.
  rashid-environment blocks when the bootstrapped rashid cannot be imported.
- gh-flag: every `gh ...` line uses flags that `gh <cmd> --help` lists.
- porto-id: every PORTO-CORE-NNN or PORTO-FMT-NNN id exists in the spec
  manifest at the pinned tag.
- ptl-id: every PTL-XXX-NNN id exists in the pinned rashid registry.
- spec-path: every `specs/.../*.md` path exists in the spec tree at the tag.
- spec-link: every link to a portolan-spec page exists on the branch or tag that
  the link names, and so does its `#anchor`.
- local-link: every relative link to another file, and its `#anchor`, exists.
- spec-fetch: the checks above could not read the spec. Pass --offline to skip
  them on purpose.
- pin-currency: the pins match the latest release of each upstream. This
  check reports on a pull request and blocks on the weekly cron. A failed
  lookup is a finding too, because it checks nothing. A pin with a `hold`
  reason may lag. A pin with a `watch` list follows a branch, so it may lag
  until one of the watched files changes.

The command checks read Markdown files. The id and path checks also read the
scripts.

Usage:
    uv run scripts/check_drift.py [--offline] [--mode pr|cron] [--root DIR]

Exit 1 on any blocking finding. Each finding prints as
`<path>:<line>: <check-id> <message>`.

Exempt one fenced block from the command checks with a comment on the line
before the fence: `<!-- drift-skip: <reason of 8 or more characters> -->`.
"""

from __future__ import annotations

import argparse
import functools
import importlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

import click
import httpx
import yaml

FENCE_RE = re.compile(r"^(\s*)```([A-Za-z0-9_-]*)\s*$")
SKIP_RE = re.compile(r"<!--\s*drift-skip:\s*(.{8,}?)\s*-->")
DEPENDS_RE = re.compile(r"<!--\s*drift:\s*depends-on:\s*([a-z0-9, -]+?)\s*-->")
PORTO_RE = re.compile(r"\bPORTO-(?:CORE|FMT)-\d{3}\b")
PTL_RE = re.compile(r"\bPTL-[A-Z]{3}-\d{3}\b")
SPEC_PATH_RE = re.compile(r"\bspecs/[A-Za-z0-9_./-]+\.md\b")
SPEC_LINK_RE = re.compile(
    r"https://github\.com/portolan-sdi/portolan-spec/(?:blob|tree)/([^/\s)]+)/([^\s)#\"'`>]+)(?:#([^\s)\"'`>]+))?"
)
LOCAL_LINK_RE = re.compile(r"\]\((?![a-z][a-z0-9+.-]*:)([^)\s#]*)(?:#([^)\s]+))?\)")
HEADING_RE = re.compile(r"^#{1,6}\s+(.*?)\s*#*\s*$")
SCRIPT_SUFFIXES = {".py", ".sh", ".mjs", ".js", ".html"}
FLAG_RE = re.compile(r"^--?[A-Za-z]")
PLACEHOLDER_RE = re.compile(r"<[^<>\s]+>|\{[^{}\s]+\}|\$\{[^}]*\}|\$[A-Za-z_][A-Za-z0-9_]*")
GH_FLAG_RE = re.compile(r"(?m)^\s+(?:-[A-Za-z], )?(--[a-z][a-z0-9-]*)")

SHELL_LANGS = {"bash", "sh", "shell", "zsh", ""}
TARGET_COMMANDS = {"portolan", "rashid", "gh"}
# rashid 0.5 ships the `rashid` command from the `rashid` metapackage, but the
# importable module is `rashid_core`.
RASHID_MODULE = "rashid_core"
CLICK_ROOTS = {"portolan": "portolan_cli:cli", "rashid": f"{RASHID_MODULE}.cli:main"}

# Options the CLI enforces at runtime rather than through Click's
# `required`. portolan init prompts for a license unless --auto or --json
# is passed, then exits with PRTLN-VAL004 when it is missing.
RUNTIME_REQUIRED = {
    ("portolan", "init"): ({"--auto", "--json"}, {"--license"}),
}


@dataclass
class Finding:
    path: Path
    line: int
    check: str
    message: str
    blocking: bool = True

    def render(self, root: Path) -> str:
        rel = self.path.relative_to(root) if self.path.is_absolute() else self.path
        level = "" if self.blocking else " (warning)"
        return f"{rel}:{self.line}: {self.check}{level} {self.message}"


@dataclass
class Block:
    path: Path
    line: int
    lang: str
    lines: list[str]
    skipped: str | None = None


@dataclass
class Command:
    path: Path
    line: int
    argv: list[str]

    @property
    def name(self) -> str:
        return self.argv[0]


@dataclass
class Skill:
    path: Path
    text: str
    depends_on: set[str] = field(default_factory=set)
    blocks: list[Block] = field(default_factory=list)


# --------------------------------------------------------------- extraction


def parse_skill(path: Path) -> Skill:
    text = path.read_text(encoding="utf-8")
    skill = Skill(path=path, text=text)
    m = DEPENDS_RE.search(text)
    if m:
        skill.depends_on = {d.strip() for d in m.group(1).split(",") if d.strip()}
    skill.blocks = extract_blocks(path, text.splitlines())
    return skill


def extract_blocks(path: Path, lines: list[str]) -> list[Block]:
    blocks: list[Block] = []
    current: Block | None = None
    pending_skip: str | None = None
    for idx, raw in enumerate(lines, start=1):
        m = FENCE_RE.match(raw)
        if current is None:
            if m:
                current = Block(path, idx, m.group(2).lower(), [])
                current.skipped = pending_skip
                pending_skip = None
                continue
            stripped = raw.strip()
            if not stripped:
                continue
            sm = SKIP_RE.search(raw)
            if sm:
                pending_skip = sm.group(1)
                continue
            pending_skip = None
        else:
            if m and m.group(2) == "":
                blocks.append(current)
                current = None
            else:
                current.lines.append(raw)
    return blocks


def logical_lines(lines: list[str]) -> list[tuple[int, str]]:
    """Join backslash continuations and drop full-line comments.

    Returns (offset, text) pairs, where offset counts from the first body
    line of the block.
    """
    out: list[tuple[int, str]] = []
    buf: list[str] = []
    start = 0
    for i, raw in enumerate(lines):
        if not buf and raw.lstrip().startswith("#"):
            continue
        if not buf:
            start = i
        if raw.rstrip().endswith("\\"):
            buf.append(raw.rstrip()[:-1])
            continue
        buf.append(raw)
        out.append((start, " ".join(part.strip() for part in buf)))
        buf = []
    if buf:
        out.append((start, " ".join(part.strip() for part in buf)))
    return out


def mask_substitutions(text: str) -> str:
    """Replace every `$( ... )`, nested or not, with PLACEHOLDER."""
    out: list[str] = []
    i = 0
    while i < len(text):
        if text.startswith("$(", i):
            depth = 0
            j = i
            while j < len(text):
                if text.startswith("$(", j):
                    depth += 1
                    j += 2
                    continue
                if text[j] == "(":
                    depth += 1
                elif text[j] == ")":
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            if depth != 0:
                # Unclosed on this line. Leave it so the quote check can
                # absorb the following lines, then mask on the retry.
                out.append(text[i:])
                break
            out.append("PLACEHOLDER")
            i = j + 1
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


def split_commands(text: str) -> list[list[str]]:
    """Tokenize one logical shell line into simple commands."""
    text = PLACEHOLDER_RE.sub("PLACEHOLDER", mask_substitutions(text))
    lexer = shlex.shlex(text, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = "#"
    tokens = list(lexer)
    commands: list[list[str]] = []
    current: list[str] = []
    for tok in tokens:
        if tok in {"&&", "||", ";", "|", ";;", "&"}:
            if current:
                commands.append(current)
            current = []
        elif tok in {"(", ")", "<", ">", ">>", "<<", "2>", "&>"}:
            continue
        else:
            current.append(tok)
    if current:
        commands.append(current)
    return commands


def extract_commands(block: Block) -> tuple[list[Command], list[Finding]]:
    commands: list[Command] = []
    findings: list[Finding] = []
    if block.lang not in SHELL_LANGS:
        return commands, findings
    pending: list[tuple[int, str]] = list(logical_lines(block.lines))
    while pending:
        offset, text = pending.pop(0)
        line = block.line + 1 + offset
        parts: list[list[str]] | None = None
        # A quoted string may span lines (python -c "..."). Absorb following
        # logical lines until the quote closes.
        for _ in range(40):
            try:
                parts = split_commands(text)
                break
            except ValueError as exc:
                if "No closing quotation" in str(exc) and pending:
                    text = text + "\n" + pending.pop(0)[1]
                    continue
                findings.append(Finding(block.path, line, "parse-error", f"{exc}: {text[:60]}"))
                break
        if parts is None:
            continue
        for argv in parts:
            argv = [a for a in argv if a]
            if not argv:
                continue
            # Strip leading env assignments such as FOO=bar cmd.
            while argv and "=" in argv[0] and not argv[0].startswith("-"):
                argv = argv[1:]
            if not argv or argv[0] not in TARGET_COMMANDS:
                continue
            if "--help" in argv or "-h" in argv:
                continue
            commands.append(Command(block.path, line, argv))
    return commands, findings


def split_flags(argv: list[str], value_flags: set[str] = frozenset()) -> tuple[list[str], list[str]]:
    """Return (positionals, flags). `--x=v` yields `--x`.

    A flag in `value_flags` consumes the next token as its value, so that
    value is not mistaken for a positional (`portolan --format json check`).
    """
    positionals: list[str] = []
    flags: list[str] = []
    skip = False
    for tok in argv[1:]:
        if skip:
            skip = False
            continue
        if tok == "--":
            break
        if FLAG_RE.match(tok):
            name = tok.split("=", 1)[0]
            flags.append(name)
            skip = name in value_flags and "=" not in tok
        else:
            positionals.append(tok)
    return positionals, flags


def value_options(cmd: click.Command) -> set[str]:
    """Options of `cmd` that take a value (not flags)."""
    out: set[str] = set()
    for param in cmd.params:
        if isinstance(param, click.Option) and not param.is_flag:
            out.update(param.opts)
            out.update(param.secondary_opts)
    return out


# ----------------------------------------------------------- click checks


def load_click_root(spec: str) -> click.Command:
    module_name, attr = spec.split(":")
    module = importlib.import_module(module_name)
    return getattr(module, attr)


def resolve_command(root: click.Command, positionals: list[str]) -> tuple[click.Command, list[str], list[str]]:
    """Walk groups greedily. Returns (command, path, remaining positionals)."""
    cmd = root
    path: list[str] = []
    rest = list(positionals)
    while isinstance(cmd, click.Group) and rest:
        child = cmd.get_command(click.Context(cmd), rest[0])
        if child is None:
            break
        path.append(rest.pop(0))
        cmd = child
    return cmd, path, rest


def accepted_flags(cmd: click.Command) -> set[str]:
    flags: set[str] = {"--help"}
    for param in cmd.params:
        if isinstance(param, click.Option):
            flags.update(param.opts)
            flags.update(param.secondary_opts)
    return flags


def required_flags(cmd: click.Command) -> list[set[str]]:
    out: list[set[str]] = []
    for param in cmd.params:
        if isinstance(param, click.Option) and param.required:
            out.append(set(param.opts) | set(param.secondary_opts))
    return out


def collect_value_options(root: click.Command) -> set[str]:
    out = value_options(root)
    if isinstance(root, click.Group):
        ctx = click.Context(root)
        for name in root.list_commands(ctx):
            sub = root.get_command(ctx, name)
            if sub is not None:
                out |= collect_value_options(sub)
    return out


def check_click_command(command: Command, root: click.Command, prefix: str) -> list[Finding]:
    findings: list[Finding] = []
    positionals, flags = split_flags(command.argv, collect_value_options(root))
    cmd, path, rest = resolve_command(root, positionals)
    shown = " ".join([command.name, *path])
    if isinstance(cmd, click.Group):
        if not rest and cmd is root and flags:
            # `portolan --version` or `portolan --format json`: root only.
            pass
        else:
            candidate = rest[0] if rest else "(none)"
            findings.append(
                Finding(command.path, command.line, f"{prefix}-command", f"{shown}: no subcommand named {candidate}")
            )
            return findings
    allowed = accepted_flags(cmd)
    # Options of the groups on the path are accepted anywhere on the line.
    node = root
    allowed |= accepted_flags(node)
    for name in path:
        node = node.get_command(click.Context(node), name)
        allowed |= accepted_flags(node)
    for flag in flags:
        if flag not in allowed:
            findings.append(Finding(command.path, command.line, f"{prefix}-flag", f"{shown}: unknown option {flag}"))
    present = set(flags)
    for group in required_flags(cmd):
        if not present & group:
            findings.append(
                Finding(command.path, command.line, f"{prefix}-required", f"{shown}: missing required {sorted(group)[0]}")
            )
    when, need = RUNTIME_REQUIRED.get((command.name, *path), (set(), set()))
    if when & present and not need & present:
        findings.append(
            Finding(command.path, command.line, f"{prefix}-required", f"{shown}: missing required {sorted(need)[0]}")
        )
    return findings


# --------------------------------------------------------------- gh check


class GhHelp:
    def __init__(self) -> None:
        self.cache: dict[tuple[str, ...], set[str] | None] = {}
        self.available = shutil.which("gh") is not None

    def flags(self, path: tuple[str, ...]) -> set[str] | None:
        if path in self.cache:
            return self.cache[path]
        try:
            proc = subprocess.run(["gh", *path, "--help"], capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            self.cache[path] = None
            return None
        if proc.returncode != 0:
            self.cache[path] = None
            return None
        found = set(GH_FLAG_RE.findall(proc.stdout)) | {"--help"}
        self.cache[path] = found
        return found


def check_gh_command(command: Command, helper: GhHelp) -> list[Finding]:
    if not helper.available:
        return []
    positionals, flags = split_flags(command.argv)
    # gh <group> <cmd>: the first two positionals name the command.
    path = tuple(p for p in positionals[:2] if p != "PLACEHOLDER")
    if not path:
        return []
    known = helper.flags(path)
    if known is None and len(path) == 2:
        known = helper.flags(path[:1])
    if known is None:
        return [Finding(command.path, command.line, "gh-command", f"gh {' '.join(path)}: no such command")]
    shown = " ".join(["gh", *path])
    return [
        Finding(command.path, command.line, "gh-flag", f"{shown}: unknown option {f}")
        for f in flags
        if f not in known and f.startswith("--")
    ]


# ------------------------------------------------------------ id checks


def check_ids(skill: Skill, porto_ids: set[str] | None, ptl_ids: set[str] | None) -> list[Finding]:
    findings: list[Finding] = []
    for idx, line in enumerate(skill.text.splitlines(), start=1):
        if porto_ids is not None:
            for rid in PORTO_RE.findall(line):
                if rid not in porto_ids:
                    findings.append(Finding(skill.path, idx, "porto-id", f"{rid} not in the spec manifest"))
        if ptl_ids is not None:
            for rid in PTL_RE.findall(line):
                if rid not in ptl_ids:
                    findings.append(Finding(skill.path, idx, "ptl-id", f"{rid} not in the rashid registry"))
    return findings


def check_spec_paths(skill: Skill, spec_paths: set[str]) -> list[Finding]:
    findings: list[Finding] = []
    for idx, line in enumerate(skill.text.splitlines(), start=1):
        for p in SPEC_PATH_RE.findall(line):
            if p not in spec_paths:
                findings.append(Finding(skill.path, idx, "spec-path", f"{p} not in the spec tree"))
    return findings


# --------------------------------------------------------------- links


def prose_lines(text: str) -> list[str]:
    """Return the lines of a page, with fenced lines blank."""
    out: list[str] = []
    fence = ""
    for line in text.splitlines():
        match = re.match(r"\s*(`{3,}|~{3,})", line)
        if match and not fence:
            fence = match.group(1)
            out.append("")
        elif match and match.group(1).startswith(fence):
            fence = ""
            out.append("")
        else:
            out.append("" if fence else line)
    return out


def heading_slugs(text: str) -> set[str]:
    """Return the anchors GitHub gives to the headings of a page."""
    slugs: set[str] = set()
    counts: dict[str, int] = {}
    for line in prose_lines(text):
        match = HEADING_RE.match(line)
        if not match:
            continue
        title = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", match.group(1))
        slug = re.sub(r"[^\w\- ]", "", title.lower()).replace(" ", "-")
        seen = counts.get(slug, 0)
        counts[slug] = seen + 1
        slugs.add(f"{slug}-{seen}" if seen else slug)
    return slugs


def check_spec_links(skill: Skill, tree, page) -> list[Finding]:
    """Check links to spec pages.

    `tree(ref)` returns the file paths at a branch or tag. `page(ref, path)`
    returns the text of one file.
    """
    findings: list[Finding] = []
    for idx, line in enumerate(skill.text.splitlines(), start=1):
        for ref, target, anchor in SPEC_LINK_RE.findall(line):
            target = target.rstrip("/.,")
            paths = tree(ref)
            if target not in paths:
                if not any(p.startswith(target + "/") for p in paths):
                    findings.append(Finding(skill.path, idx, "spec-link", f"{target} is not on {ref}"))
            elif anchor and anchor not in heading_slugs(page(ref, target)):
                findings.append(Finding(skill.path, idx, "spec-link", f"{target} on {ref} has no heading #{anchor}"))
    return findings


def check_local_links(skill: Skill) -> list[Finding]:
    findings: list[Finding] = []
    for idx, line in enumerate(prose_lines(skill.text), start=1):
        for target, anchor in LOCAL_LINK_RE.findall(re.sub(r"`[^`]*`", "", line)):
            path = (skill.path.parent / target) if target else skill.path
            if not path.exists():
                findings.append(Finding(skill.path, idx, "local-link", f"{target} does not exist"))
            elif anchor and path.suffix == ".md" and anchor not in heading_slugs(path.read_text(encoding="utf-8")):
                findings.append(Finding(skill.path, idx, "local-link", f"{target or 'this file'} has no heading #{anchor}"))
    return findings


# ------------------------------------------------------------- network


def fetch_json(client: httpx.Client, url: str) -> dict:
    headers = {}
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token and "api.github.com" in url:
        headers["Authorization"] = f"Bearer {token}"
    resp = client.get(url, headers=headers, follow_redirects=True, timeout=30)
    resp.raise_for_status()
    return resp.json()


def cached(cache_dir: Path, key: str, loader) -> object:
    cache_dir.mkdir(exist_ok=True)
    path = cache_dir / f"{key}.json"
    if path.exists():
        return json.loads(path.read_text())
    value = loader()
    path.write_text(json.dumps(value))
    return value


def spec_manifest_ids(client: httpx.Client, tag: str) -> list[str]:
    url = f"https://raw.githubusercontent.com/portolan-sdi/portolan-spec/{tag}/specs/portolan/requirements.yaml"
    resp = client.get(url, timeout=30)
    resp.raise_for_status()
    data = yaml.safe_load(resp.text)
    return [entry["id"] for entry in data.get("requirements", [])]


def spec_tree_paths(client: httpx.Client, tag: str) -> list[str]:
    data = fetch_json(client, f"https://api.github.com/repos/portolan-sdi/portolan-spec/git/trees/{tag}?recursive=1")
    return [e["path"] for e in data.get("tree", []) if e["type"] == "blob"]


def spec_page(client: httpx.Client, ref: str, path: str) -> str:
    resp = client.get(f"https://raw.githubusercontent.com/portolan-sdi/portolan-spec/{ref}/{path}", timeout=30)
    resp.raise_for_status()
    return resp.text


def latest_version(client: httpx.Client, kind: str, ref: str) -> str:
    if kind == "pypi":
        return fetch_json(client, f"https://pypi.org/pypi/{ref}/json")["info"]["version"]
    if kind == "npm":
        return fetch_json(client, f"https://registry.npmjs.org/{ref}/latest")["version"]
    if kind == "release":
        return fetch_json(client, f"https://api.github.com/repos/{ref}/releases/latest")["tag_name"]
    raise ValueError(f"unknown source {kind}")


GITHUB = "https://github.com/"


def watched_changes(repo: str, pinned: str, watch: list[str]) -> tuple[str, list[str], list[str]]:
    """Compare the watched files at the pinned commit and on `main`.

    Return the newest commit, the files that changed, and the watched paths
    that the pinned commit does not have.
    """
    with tempfile.TemporaryDirectory() as folder:

        def git(*args: str) -> str:
            env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
            return subprocess.run(["git", "-C", folder, *args], check=True, capture_output=True, text=True, timeout=300, env=env).stdout.strip()

        # The commits and trees are enough to compare files, so fetch no contents.
        git("clone", "--quiet", "--bare", "--filter=blob:none", "--single-branch", "--branch=main", GITHUB + repo, ".")
        missing = [path for path in watch if not git("ls-tree", "--name-only", pinned, "--", path)]
        changed = git("diff", "--no-renames", "--name-only", pinned, "main", "--", *watch).splitlines()
        return git("rev-parse", "--short=7", "main"), changed, missing


# What a lookup can raise: no answer, an answer that is not JSON or YAML, an
# answer with another shape, or a git command that fails.
LOOKUP_ERRORS = (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError, yaml.YAMLError, subprocess.SubprocessError, OSError)


def error_text(exc: Exception) -> str:
    """Return one line about an error. Some errors have an empty message."""
    text = getattr(exc, "stderr", None) or str(exc)
    return next(iter(text.strip().splitlines()), type(exc).__name__)


def check_pins(pins: dict, client: httpx.Client, blocking: bool) -> tuple[list[Finding], list[str]]:
    findings: list[Finding] = []
    rows = ["| Upstream | Pinned | Latest |", "|---|---|---|"]
    for name, entry in pins.items():
        source = entry.get("source")
        if not source:
            continue
        kind, ref = source.split(":", 1)
        pinned = entry.get("version") or entry.get("tag") or entry["sha"]

        def report(message: str, name: str = name) -> None:
            findings.append(Finding(Path("pins.toml"), 1, "pin-currency", f"{name}: {message}", blocking))

        try:
            if kind == "watch":
                latest, changed, missing = watched_changes(ref, pinned, entry["watch"])
            else:
                latest = latest_version(client, kind, ref)
        except LOOKUP_ERRORS as exc:
            rows.append(f"| {name} | {pinned} | lookup failed |")
            report(f"lookup failed ({error_text(exc)})")
            continue
        if kind == "watch":
            for path in missing:
                report(f"{path} does not exist at the pinned commit, so nothing watches it")
            if changed:
                report(f"watched files changed since the pin: {', '.join(changed)}. See https://github.com/{ref}/compare/{pinned}...{latest}")
            rows.append(f"| {name} | {pinned} | {latest}{'' if changed or latest == pinned else ' (watched files unchanged)'} |")
            continue
        lag = latest.removeprefix("v") != pinned.removeprefix("v")
        held = lag and bool(entry.get("hold"))
        rows.append(f"| {name} | {pinned} | {latest}{' (held)' if held else ''} |")
        if lag and not held:
            report(f"pinned {pinned}, latest {latest}")
    return findings, rows


# ----------------------------------------------------------------- main


def load_ptl_ids() -> set[str] | None:
    try:
        registry = importlib.import_module(f"{RASHID_MODULE}.registry")
    except ImportError:
        return None
    return set(registry.CHECKS)


def check_cli_isolated(root: Path, version: str) -> list[Finding]:
    """Check the CLI with compatible dependencies."""
    result = subprocess.run([
        "uv", "run", "--quiet", "--with", f"portolan-cli=={version}",
        "--script", str(Path(__file__).resolve()), "--no-bootstrap",
        "--cli-only", "--root", str(root),
    ], capture_output=True, text=True)
    if result.returncode:
        return [Finding(root / "pins.toml", 1, "cli-environment", result.stderr.strip())]
    return [Finding(root / row["path"], row["line"], row["check"], row["message"])
            for row in json.loads(result.stdout)]


def load_files(root: Path) -> tuple[list[Skill], list[Skill]]:
    """Return the Markdown files under skills/, then the scripts."""
    paths = [p for p in sorted((root / "skills").rglob("*")) if p.is_file()]
    pages = [parse_skill(p) for p in paths if p.suffix == ".md"]
    scripts = [Skill(p, p.read_text(encoding="utf-8")) for p in paths if p.suffix in SCRIPT_SUFFIXES]
    return pages, scripts


def cli_findings(root: Path) -> list[Finding]:
    cli = load_click_root(CLICK_ROOTS["portolan"])
    findings = []
    for page in load_files(root)[0]:
        for block in page.blocks:
            commands, _ = extract_commands(block)
            if block.skipped:
                continue
            for command in commands:
                if command.name == "portolan":
                    findings.extend(check_click_command(command, cli, "cli"))
    return findings


def run(root: Path, offline: bool, mode: str) -> int:
    pins = tomllib.loads((root / "pins.toml").read_text())
    pages, scripts = load_files(root)
    cache_dir = root / ".drift-cache"
    findings: list[Finding] = []
    notes: list[str] = []

    roots: dict[str, click.Command] = {}
    for name, spec in CLICK_ROOTS.items():
        try:
            roots[name] = load_click_root(spec)
        except ImportError:
            if name == "portolan" and shutil.which("uv"):
                findings.extend(check_cli_isolated(root, pins["portolan-cli"]["version"]))
            elif name == "rashid" and os.environ.get("CHECK_DRIFT_BOOTSTRAPPED"):
                # The bootstrap installed the pinned rashid, so a failed import
                # means the package layout moved. Skipping would pass silently.
                findings.append(Finding(
                    root / "pins.toml", 1, "rashid-environment",
                    f"rashid {pins['rashid']['version']} has no module {spec.split(':')[0]}",
                ))
            else:
                notes.append(f"{name} is not installed, command checks skipped")
    gh = GhHelp()
    if not gh.available:
        notes.append("gh is not installed, gh checks skipped")
    ptl_ids = load_ptl_ids()
    if ptl_ids is None:
        notes.append("rashid is not installed, ptl-id check skipped")

    porto_ids: set[str] | None = None
    spec_paths: set[str] | None = None
    pin_rows: list[str] = []
    tag = pins["portolan-spec"]["tag"]
    with httpx.Client() as client:
        try:
            if offline and not (cache_dir / f"manifest-{tag}.json").exists():
                notes.append("offline and no cache, porto-id and spec-path skipped")
            else:
                porto_ids = set(cached(cache_dir, f"manifest-{tag}", lambda: spec_manifest_ids(client, tag)))
                spec_paths = set(cached(cache_dir, f"tree-{tag}", lambda: spec_tree_paths(client, tag)))
            if offline:
                notes.append("offline, spec-link skipped")
            else:
                # A branch moves, so its tree and pages are not cached on disk.
                tree = functools.cache(lambda ref: frozenset(spec_tree_paths(client, ref)))
                page = functools.cache(lambda ref, path: spec_page(client, ref, path))
                for skill in [*pages, *scripts]:
                    findings.extend(check_spec_links(skill, tree, page))
        except LOOKUP_ERRORS as exc:
            findings.append(Finding(Path("pins.toml"), 1, "spec-fetch", error_text(exc)))
        if not offline:
            pin_findings, pin_rows = check_pins(pins, client, blocking=(mode == "cron"))
            findings.extend(pin_findings)

    for skill in pages:
        for block in skill.blocks:
            commands, parse_findings = extract_commands(block)
            findings.extend(parse_findings)
            if block.skipped:
                continue
            for command in commands:
                if command.name in roots:
                    findings.extend(check_click_command(command, roots[command.name], command.name if command.name == "rashid" else "cli"))
                elif command.name == "gh":
                    findings.extend(check_gh_command(command, gh))
        findings.extend(check_local_links(skill))
    for skill in [*pages, *scripts]:
        findings.extend(check_ids(skill, porto_ids, ptl_ids))
        if spec_paths is not None:
            findings.extend(check_spec_paths(skill, spec_paths))

    for f in findings:
        print(f.render(root))
    for note in notes:
        print(f"note: {note}")
    if pin_rows:
        print()
        print("\n".join(pin_rows))
    blocking = [f for f in findings if f.blocking]
    warnings = len(findings) - len(blocking)
    print()
    print(f"check_drift: {len(pages)} pages, {len(scripts)} scripts, {len(blocking)} findings, {warnings} warnings")
    return 1 if blocking else 0


def bootstrap(root: Path, argv: list[str]) -> None:
    """Re-run with the pinned rashid if absent.

    Check the CLI separately because its dependencies can exclude that pin.
    """
    if os.environ.get("CHECK_DRIFT_BOOTSTRAPPED") or shutil.which("uv") is None:
        return
    try:
        importlib.import_module(f"{RASHID_MODULE}.registry")
        return
    except ImportError:
        pass
    pins = tomllib.loads((root / "pins.toml").read_text())
    rashid = pins["rashid"]["version"]
    env = dict(os.environ, CHECK_DRIFT_BOOTSTRAPPED="1")
    cmd = [
        "uv", "run", "--quiet",
        "--with", f"rashid=={rashid}",
        "--script", str(Path(__file__).resolve()),
        *argv,
    ]
    os.execvpe("uv", cmd, env)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--offline", action="store_true", help="skip network checks; use the cache when present")
    parser.add_argument("--mode", choices=["pr", "cron"], default="pr", help="cron makes pin-currency blocking")
    parser.add_argument("--cli-only", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--no-bootstrap", action="store_true", help="do not re-run under uv with the pinned tools")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    args = parser.parse_args(argv)
    root = args.root.resolve()
    if args.cli_only:
        print(json.dumps([{"path": str(f.path.relative_to(root)), "line": f.line,
                           "check": f.check, "message": f.message}
                          for f in cli_findings(root)]))
        return 0
    if not args.no_bootstrap:
        bootstrap(root, sys.argv[1:] if argv is None else argv)
    return run(root, args.offline, args.mode)


if __name__ == "__main__":
    sys.exit(main())
