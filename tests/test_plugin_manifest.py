"""The plugin manifests must not declare a version."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

MANIFESTS = Path(__file__).resolve().parent.parent / ".claude-plugin"


def version_keys(value, path="") -> list[str]:
    if isinstance(value, dict):
        found = [f"{path}/version"] if "version" in value else []
        return found + [k for key, child in value.items() for k in version_keys(child, f"{path}/{key}")]
    if isinstance(value, list):
        return [k for i, child in enumerate(value) for k in version_keys(child, f"{path}/{i}")]
    return []


@pytest.mark.parametrize("name", ["plugin.json", "marketplace.json"])
def test_manifest_declares_no_version(name):
    """Claude Code installs no new commit while a declared version stays the same."""
    assert version_keys(json.loads((MANIFESTS / name).read_text())) == []
