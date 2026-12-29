"""In CI, a skipped test fails the run."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

CONFTEST = Path(__file__).resolve().parent / "conftest.py"
MODULE_SKIP = "import pytest\npytest.importorskip('no_such_package')\ndef test_a(): pass\n"
TEST_SKIP = "import pytest\ndef test_a(): pytest.skip('no reason')\n"


@pytest.mark.parametrize(
    "test,ci,code",
    [
        (MODULE_SKIP, "true", 1),
        (TEST_SKIP, "true", 1),
        ("def test_a(): pass\n", "true", 0),
        (TEST_SKIP, "", 0),
    ],
)
def test_exit_code(tmp_path, test, ci, code):
    shutil.copy(CONFTEST, tmp_path)
    (tmp_path / "test_x.py").write_text(test + "def test_b(): pass\n" if test is TEST_SKIP else test)
    (tmp_path / "test_y.py").write_text("def test_c(): pass\n")
    run = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(tmp_path)], capture_output=True, text=True, cwd=tmp_path, env={**os.environ, "CI": ci})
    assert run.returncode == code, run.stdout
    assert ("skipped in CI" in run.stdout) == bool(code)
