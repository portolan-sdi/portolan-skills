"""Text copied between skills is found, and an exemption needs a reason."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "check_copies.py"
TWELVE = "a mirror needs one link to the page of the original data"
ELEVEN = "a mirror needs one link to the page of the original"


@pytest.fixture(scope="module")
def copies():
    spec = importlib.util.spec_from_file_location("check_copies", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules["check_copies"] = module
    spec.loader.exec_module(module)
    return module


def skills(tmp_path: Path, **pages: str) -> Path:
    for name, text in pages.items():
        path = tmp_path / "skills" / name / "SKILL.md"
        path.parent.mkdir(parents=True)
        path.write_text(text)
    return tmp_path / "skills"


def test_twelve_shared_words_across_lines(copies, tmp_path):
    assert len(TWELVE.split()) == 12
    folder = skills(tmp_path, one=f"Intro.\n{TWELVE.capitalize()}, then stop.\n", two=f"Here {TWELVE.replace(' to ', chr(10) + 'to ')}. End.\n")
    [found] = copies.find_copies(folder)
    assert found.startswith("one/SKILL.md:2 = two/SKILL.md:1: 12 words")


def test_eleven_shared_words_pass(copies, tmp_path):
    folder = skills(tmp_path, one=f"First {ELEVEN} here.\n", two=f"Second {ELEVEN} there.\n")
    assert copies.find_copies(folder) == []


def test_copies_inside_one_skill_pass(copies, tmp_path):
    folder = skills(tmp_path, one=TWELVE)
    (folder / "one" / "reference.md").write_text(TWELVE)
    assert copies.find_copies(folder) == []


@pytest.mark.parametrize("comment,count", [("<!-- copy-ok: both need the safety warning -->", 0), ("<!-- copy-ok: yes -->", 1)])
def test_exemption_needs_a_reason(copies, tmp_path, comment, count):
    folder = skills(tmp_path, one=f"{comment}\n{TWELVE}\n", two=TWELVE)
    assert len(copies.find_copies(folder)) == count


def test_exemption_in_the_second_file(copies, tmp_path):
    folder = skills(tmp_path, one=TWELVE, two=f"<!-- copy-ok: both need the safety warning -->\n{TWELVE}\n")
    assert copies.find_copies(folder) == []


@pytest.mark.parametrize("comment", ["<!-- one line -->", "<!--\n{0}\n-->", "<!-- first\nsecond --> {0}\n<!--\nthird -->"])
def test_words_in_a_comment_are_not_skill_text(copies, tmp_path, comment):
    hidden = comment.split("-->")[0].format(TWELVE) + "-->\n"
    page = f"Title\n{hidden}short text\n"
    assert copies.find_copies(skills(tmp_path, one=page, two=TWELVE)) == []


def test_line_numbers_after_a_long_comment(copies, tmp_path):
    [found] = copies.find_copies(skills(tmp_path, one=f"<!-- a\nb\nc --> text\n\n{TWELVE}\n", two=f"x\n<!-- d\n--> {TWELVE}\n"))
    assert found.startswith("one/SKILL.md:5 = two/SKILL.md:3: 12 words")


def test_exemption_over_several_lines(copies, tmp_path):
    page = f"<!-- copy-ok: both skills need\nthe safety warning -->\n{TWELVE}\n"
    assert copies.find_copies(skills(tmp_path, one=page, two=TWELVE)) == []
    later = page.replace("-->\n", "-->\n\n")
    assert len(copies.find_copies(skills(tmp_path / "later", one=later, two=TWELVE))) == 1


def test_punctuation_does_not_hide_a_copy(copies, tmp_path):
    folder = skills(tmp_path, one=f"- {TWELVE.replace(' link ', ' link - ')}\n", two=TWELVE.replace(" page ", " page -- "))
    [found] = copies.find_copies(folder)
    assert ": 12 words" in found


def test_a_long_copy_is_one_finding(copies, tmp_path):
    long = " ".join(f"word{n}" for n in range(40))
    [found] = copies.find_copies(skills(tmp_path, one=long, two=long))
    assert ": 40 words" in found


def test_cited_ids(copies, tmp_path):
    folder = skills(tmp_path, one="PORTO-CORE-001 PORTO-CORE-002", two="(PORTO-CORE-001)")
    assert copies.cited_ids(folder) == {"PORTO-CORE-001": {"one", "two"}}


def test_exemption_does_not_hide_following_copied_text(copies, tmp_path):
    other = "another paragraph has enough shared words to be reported by the checker"
    page = f"<!-- copy-ok: both need the safety warning -->\n{TWELVE}\n{other}\n"
    [found] = copies.find_copies(skills(tmp_path, one=page, two=f"{TWELVE}\n{other}\n"))
    assert found.startswith("one/SKILL.md:3 = two/SKILL.md:2:")
