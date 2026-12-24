"""No text of Lictor teaches `--yes` (0.38.1, P7 H1).

In the real pass of 0.37.0 an orchestrating agent asserted a scenario with `--assert <ID> --yes`
because Lictor told it to twice: the pause and the refusal without a terminal; the skill said it
a third time. The option no longer asserts, and is only still recognised so that an agent with an
older skill hears why. The one string that names it is the refusal that says so; the option's
declaration only spells its name. Since 0.38.2 one more names it: what the pause and the refusal
without a terminal print only where the run's commit allows an assertion without one. Since 0.39.0
the pause says there, too, which test the option leaves unasserted. The skill and the README never
name it.
"""

import ast
import io
import tokenize
from pathlib import Path

from lictor.domain.assertion import UNATTENDED_LEAVES, UNATTENDED_YES, YES_REFUSED

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "src" / "lictor"
# What a person reads besides what Lictor prints and the skill.
README = ROOT / "README.md"
OPTION = "--yes"
# The refusal that says the option no longer asserts, and the clause Lictor prints only where the
# run's commit allows an assertion without a terminal (0.38.2), with what that leaves out (0.39.0),
# each a whole constant; the option's bare name is allowed only in its two declarations, in cli.py
# (`test_the_option_is_spelled_only_where_it_is_declared`).
TEACHING = frozenset({YES_REFUSED, UNATTENDED_YES, UNATTENDED_LEAVES})
ALLOWED = frozenset({OPTION, *TEACHING})


def _strings(tree: ast.AST) -> list[tuple[int, str]]:
    """Every string literal, docstrings included; an f-string by each of its literal parts."""
    return [
        (node.lineno, node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    ]


def _comments(text: str) -> list[tuple[int, str]]:
    tokens = tokenize.generate_tokens(io.StringIO(text).readline)
    return [(tok.start[0], tok.string) for tok in tokens if tok.type == tokenize.COMMENT]


def _taught_in_python(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    found = [*_strings(ast.parse(text)), *_comments(text)]
    return [
        f"{path.relative_to(SOURCE)}:{line}"
        for line, value in found
        if OPTION in value and value not in ALLOWED
    ]


def _taught_in_text(path: Path) -> list[str]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [
        f"{path.relative_to(ROOT)}:{number}"
        for number, line in enumerate(lines, 1)
        if OPTION in line
    ]


def test_no_text_of_lictor_teaches_yes() -> None:
    taught: list[str] = []
    for path in sorted(SOURCE.rglob("*")):
        if not path.is_file() or path.suffix in {".pyc", ".typed"}:
            continue
        taught += _taught_in_python(path) if path.suffix == ".py" else _taught_in_text(path)
    taught += _taught_in_text(README)

    assert taught == [], f"un texto de Lictor enseña {OPTION}: {taught}"


def test_the_option_is_spelled_only_where_it_is_declared() -> None:
    """A bare `"--yes"` anywhere else, say a constant later put in an f-string, would teach it
    again without anyone meaning to (review of P7-A, C4)."""
    spelled = [
        f"{path.relative_to(SOURCE)}:{line}"
        for path in sorted(SOURCE.rglob("*.py"))
        for line, value in _strings(ast.parse(path.read_text(encoding="utf-8")))
        if value == OPTION
    ]

    assert len(spelled) == 2, spelled
    assert all(where.startswith("cli.py:") for where in spelled), spelled


def test_only_the_named_constants_teach_it_each_once() -> None:
    """The texts that name the option are counted one by one, by their whole string: a new one,
    or one of these written twice, fails here (review of the P7-B note, P5)."""
    teaching = [
        (f"{path.relative_to(SOURCE)}", value)
        for path in sorted(SOURCE.rglob("*.py"))
        for _, value in _strings(ast.parse(path.read_text(encoding="utf-8")))
        if OPTION in value and value != OPTION
    ]

    assert sorted(teaching) == sorted(
        [
            ("domain/assertion.py", YES_REFUSED),
            ("domain/assertion.py", UNATTENDED_YES),
            ("domain/assertion.py", UNATTENDED_LEAVES),
        ]
    )


def test_the_walk_sees_the_texts_it_has_to() -> None:
    """The walk reads the skill, the README and the refusal: a moved tree would pass it with
    nothing read."""
    assert (SOURCE / "skill" / "body.md").is_file()
    assert README.is_file()
    assert OPTION in YES_REFUSED
