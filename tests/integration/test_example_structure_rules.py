"""The structure-rules example does what the skill's recipe promises (P5.2 of 0.37.0).

`examples/structure-rules/` is the checked copy of the code the skill's `python-uv` part shows
inline (`tests/unit/test_skill_examples.py` holds them equal). Here each of its four rule modules
is run with the suite's own pytest and import-linter, as the control `architecture` of its
`lictor.json` runs them, and read with Lictor's JUnit reader and `condense_error`, which writes
what the agent reads on its retry. No run: the mechanism of a person's test that waits is
`oracle/person-tests` (ADR-0026); what is new here is the recipe.

- Before its scenario is due, a rule that waits skips with the mark; the others run.
- Without the variable (the project's CI) the rules that wait fail on the first batch's code.
- Each rule fails once on code that breaks it, alone, with a message that says the rule and what
  to remove within the 300 characters Lictor keeps of it, and passes once that is undone.
- The control leaves the tree clean (import-linter runs with `cache_dir=None`), and the example
  passes the style of its profile.
"""

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

from lictor.adapters.config.loader import load_config
from lictor.adapters.readers.junit import JUnitReader
from lictor.adapters.spec.gherkin_source import GherkinSource
from lictor.domain.model import TestCaseResult
from lictor.domain.person_tests import DUE_VARIABLE, Waits, read_mark
from lictor.domain.reports import JUnitReport
from lictor.domain.rules import condense_error

REPO = Path(__file__).resolve().parents[2]
EXAMPLE = REPO / "examples" / "structure-rules"
# The two modules of the second batch's model, as GRP-001 would leave them.
DONE = REPO / "tests" / "fixtures" / "structure_rules_done"
VEHICLE = "GRP-001"
FIRST_BATCH = ("PIP-001", "PIP-002", "PIP-003")
WAITING = ("test_shape_by_result", "test_shape_by_introspection")
ALWAYS = ("test_layers", "test_place_and_names")
# What `condense_error` keeps of each case's message (`_MAX_MESSAGE_CHARS`).
MESSAGE_KEPT = 300


def _copy(where: Path, *, done: bool) -> Path:
    project = where / "project"
    shutil.copytree(EXAMPLE, project, ignore=shutil.ignore_patterns("__pycache__", ".*_cache"))
    if done:
        for module in DONE.glob("*.py"):
            shutil.copy(module, project / "src" / "pipeline" / module.name)
    return project


def _env(due: str | None) -> dict[str, str]:
    env = {
        name: value
        for name, value in os.environ.items()
        if name != DUE_VARIABLE and not name.startswith("COV_CORE_")
    }
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env if due is None else env | {DUE_VARIABLE: due}


def _control(project: Path, due: str | None) -> tuple[TestCaseResult, ...]:
    """The control `architecture` of the example, with the suite's interpreter."""
    report = project.parent / "architecture.xml"
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "tests/architecture", "-q", "--junitxml", str(report)],
        cwd=project,
        env=_env(due),
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert done.returncode in (0, 1), done.stdout + done.stderr
    read = JUnitReader().read(report)
    assert isinstance(read, JUnitReport), read
    return read.cases


def _module(case: TestCaseResult) -> str:
    return next(name for name in (*WAITING, *ALWAYS) if name in case.classname)


def _by_status(cases: tuple[TestCaseResult, ...], status: str) -> set[str]:
    return {_module(case) for case in cases if case.status == status}


def test_the_example_loads_with_its_profile_and_its_control() -> None:
    config = load_config(EXAMPLE)
    scenarios = GherkinSource().load(EXAMPLE / "features")

    (control,) = [c for c in config.controls if c.id == "architecture"]
    assert (control.report, control.mode, control.stage) == ("junit", "block", "attempt")
    assert "tests/architecture/" in config.paths.protected
    assert config.blind_spots.accepted == ["tests/architecture/"]
    assert sorted(s.id.value for s in scenarios) == [*sorted(("GRP-001", "GRP-002")), *FIRST_BATCH]


@pytest.mark.parametrize("due", ["", " ".join(FIRST_BATCH)], ids=["first-run", "first-batch"])
def test_the_rules_that_wait_skip_with_the_mark_until_their_scenario(
    tmp_path: Path, due: str
) -> None:
    cases = _control(_copy(tmp_path, done=False), due)

    skipped = [case for case in cases if case.status == "skipped"]
    assert {_module(case) for case in skipped} == set(WAITING)
    assert {read_mark(case) for case in skipped} == {Waits(VEHICLE)}
    assert _by_status(cases, "passed") == set(ALWAYS)


def test_without_the_variable_the_rules_that_wait_fail_on_the_first_batch(
    tmp_path: Path,
) -> None:
    cases = _control(_copy(tmp_path, done=False), None)

    assert _by_status(cases, "failure") == set(WAITING)
    assert _by_status(cases, "passed") == set(ALWAYS)
    assert all(read_mark(case) is None for case in cases)
    condensed = condense_error("L2 architecture", "", [c for c in cases if c.status == "failure"])
    assert "Regla: un grupo no es un alias de su primer paso" in condensed
    assert "retira Check.field, Check.operator, Check.value" in condensed


def test_every_rule_passes_once_its_scenario_brought_the_piece(tmp_path: Path) -> None:
    cases = _control(_copy(tmp_path, done=True), " ".join((*FIRST_BATCH, VEHICLE)))

    assert len(cases) == 4
    assert _by_status(cases, "passed") == {*WAITING, *ALWAYS}


@dataclass(frozen=True)
class Violation:
    """Code planted in the done tree that breaks one rule, and what its failure must say."""

    module: str
    file: str
    old: str
    new: str
    says: tuple[str, ...]


VIOLATIONS = [
    Violation(
        "test_shape_by_result",
        "parser.py",
        "    return Pipeline(",
        "    first = {group.name: group.steps[0] for group in groups}\n"
        "    steps = [Step(s.name, first.get(s.next_step, s.next_step)) for s in steps]\n"
        "    return Pipeline(",
        (
            "Regla: un grupo no es un alias de su primer paso",
            "quita la sustitución del nombre del grupo por su primer paso",
        ),
    ),
    Violation(
        "test_shape_by_introspection",
        "model.py",
        "    condition: Condition\n",
        '    condition: Condition\n    operator: str = ""\n',
        ("Regla: la condición va en su registro inmutable", "retira Check.operator"),
    ),
    Violation(
        "test_layers",
        "parser.py",
        "from pipeline.errors import PipelineError\n",
        "import subprocess\n\nfrom pipeline.errors import PipelineError\n",
        (
            "Regla: solo pipeline.adapters lanza procesos",
            "corta la importación",
            "pipeline.parser -> subprocess",
        ),
    ),
    Violation(
        "test_place_and_names",
        "parser.py",
        "def parse_pipeline(",
        'class UnknownStep(PipelineError):\n    """An unknown step."""\n\n\ndef parse_pipeline(',
        (
            "Regla: las excepciones viven en pipeline/errors.py y su nombre acaba en Error",
            "muévelas o renómbralas: parser.py:UnknownStep",
        ),
    ),
]


@pytest.mark.parametrize("violation", VIOLATIONS, ids=[v.module for v in VIOLATIONS])
def test_each_rule_fails_alone_on_code_that_breaks_it_and_says_what_to_remove(
    tmp_path: Path, violation: Violation
) -> None:
    project = _copy(tmp_path, done=True)
    source = project / "src" / "pipeline" / violation.file
    kept = source.read_text(encoding="utf-8")
    assert kept.count(violation.old) == 1
    source.write_text(kept.replace(violation.old, violation.new), encoding="utf-8")
    due = " ".join((*FIRST_BATCH, VEHICLE))

    broken = _control(project, due)

    failed = [case for case in broken if case.status == "failure"]
    assert {_module(case) for case in failed} == {violation.module}
    assert _by_status(broken, "passed") == {*WAITING, *ALWAYS} - {violation.module}
    assert all(len(case.message or "") <= MESSAGE_KEPT for case in failed), failed
    condensed = condense_error("L2 architecture", "", failed)
    assert all(said in condensed for said in violation.says), condensed

    source.write_text(kept, encoding="utf-8")
    assert _by_status(_control(project, due), "passed") == {*WAITING, *ALWAYS}


def test_the_control_leaves_the_tree_clean(tmp_path: Path) -> None:
    project = _copy(tmp_path, done=True)
    for command in (
        ["init", "-q", "-b", "master"],
        ["add", "-A"],
        ["-c", "user.name=T", "-c", "user.email=t@example.com", "commit", "-q", "-m", "init"],
    ):
        subprocess.run(["git", *command], cwd=project, check=True, capture_output=True)

    _control(project, VEHICLE)

    status = subprocess.run(
        ["git", "status", "--porcelain", "--ignored"],
        cwd=project,
        check=True,
        capture_output=True,
        text=True,
    )
    assert ".import_linter_cache" not in status.stdout
    assert [line for line in status.stdout.splitlines() if not line.startswith("!!")] == []


@pytest.mark.parametrize(
    "command",
    [["ruff", "check"], ["ruff", "format", "--check"], ["mypy", "--cache-dir=/dev/null", "src"]],
    ids=["lint", "format", "types"],
)
def test_the_example_passes_the_style_of_its_profile(tmp_path: Path, command: list[str]) -> None:
    project = _copy(tmp_path, done=False)

    done = subprocess.run(
        [sys.executable, "-m", *command],
        cwd=project,
        env=_env(None),
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )

    assert done.returncode == 0, done.stdout + done.stderr
