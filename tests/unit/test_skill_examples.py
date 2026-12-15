"""The code the skill shows inline is the code a test of this repository proves (P5 of 0.37.0).

The skill is installed with the package and `examples/` doesn't go in the wheel, so each example
goes inline in its profile's part, after a line `<!-- ejemplo: <path> -->`, and its checked copy
lives in the repository: `examples/structure-rules/` for `python-uv`
(`tests/integration/test_example_structure_rules.py`), `tests/fixtures/person_marks/` for
`generic` (`tests/integration/test_person_marks_reporters.py`). A block and its file are equal byte
for byte, so neither drifts from the other.

The skill goes whole into the context each time it is used: the blocks of the structure-rules
section of `python-uv` stay within 5000 characters, and each module within 40 lines.
"""

import re
from pathlib import Path

import pytest

from lictor.domain.person_tests import WAIT_MARK

REPO = Path(__file__).resolve().parents[2]
SKILL = REPO / "src" / "lictor" / "skill" / "body.md"
PROFILES = REPO / "src" / "lictor" / "adapters" / "config" / "profiles"
COPIES = {
    "python-uv": REPO / "examples" / "structure-rules",
    "generic": REPO / "tests" / "fixtures" / "person_marks",
}
RULES = COPIES["python-uv"] / "tests" / "architecture"
SECTION = "**Una regla de estructura, como test**"
BLOCK_CHARS = 5000
MODULE_LINES = 40

_EXAMPLE = re.compile(r"^<!-- ejemplo: (?P<path>\S+) -->\n```\w*\n(?P<code>.*?)^```$", re.M | re.S)
_BLOCK = re.compile(r"^```\w*\n(?P<code>.*?)^```$", re.M | re.S)


def _skill(profile: str) -> str:
    return (PROFILES / f"{profile}.skill.md").read_text(encoding="utf-8")


def _examples(profile: str) -> dict[str, str]:
    found = [(m["path"], m["code"]) for m in _EXAMPLE.finditer(_skill(profile))]
    assert len({path for path, _ in found}) == len(found), "un fichero con dos bloques"
    return dict(found)


def _section(profile: str) -> str:
    text = _skill(profile)
    start = text.index(SECTION)
    following = re.search(r"^\*\*", text[start + len(SECTION) :], re.M)
    return text[start : start + len(SECTION) + following.start()] if following else text[start:]


@pytest.mark.parametrize("profile", sorted(COPIES))
def test_each_example_of_the_skill_is_its_checked_copy_byte_for_byte(profile: str) -> None:
    examples = _examples(profile)

    assert examples, f"{profile}: ningún bloque de ejemplo"
    for path, code in examples.items():
        copy = COPIES[profile] / path
        assert copy.is_file(), f"{profile}: el ejemplo {path} no tiene copia en {copy}"
        assert copy.read_text(encoding="utf-8") == code, f"{profile}: {path} no es su copia"


def test_every_rule_module_of_the_example_is_in_the_skill() -> None:
    shown = set(_examples("python-uv"))

    rules = {f"tests/architecture/{f.name}" for f in RULES.iterdir() if f.suffix in {".py", ".ini"}}
    assert rules - shown == set()


def test_the_examples_of_the_structure_rules_stay_within_their_budget() -> None:
    blocks = [m["code"] for m in _BLOCK.finditer(_section("python-uv"))]

    assert len(blocks) == len(list(RULES.glob("test_*.py"))) + 2  # lictor.json, importlinter.ini
    assert sum(map(len, blocks)) <= BLOCK_CHARS
    assert {
        module.name: lines
        for module in RULES.glob("*.py")
        if (lines := len(module.read_text(encoding="utf-8").splitlines())) > MODULE_LINES
    } == {}


def test_the_skill_writes_the_mark_lictor_reads() -> None:
    """If the mark changes, the skill does too."""
    assert f"`{WAIT_MARK} <ID>`" in SKILL.read_text(encoding="utf-8")
    for profile in COPIES:
        assert WAIT_MARK in _skill(profile)
