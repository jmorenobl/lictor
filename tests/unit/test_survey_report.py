"""The survey's report read into facts: what each command and CI step says, and why a report is
refused, naming the field that can't be what the survey wrote."""

from dataclasses import replace
from typing import Any

import pytest

from lictor.domain.reports import InvalidReport
from lictor.domain.survey import (
    CodeUser,
    DeclaredCommand,
    LaunchedProgram,
    ProjectImport,
    SurveyedCi,
    SurveyedCommand,
    SurveyedTests,
    SurveyReport,
    declared_reach,
    survey_report,
)

BASE: dict[str, Any] = {
    "code": {"dirs": ["src"], "modules": ["pkg"]},
    "commands": [],
    "tests": [],
    "loaded": [],
    "code_users": [],
    "skipped": {"projects": [], "unreadable": []},
}
LINT: dict[str, Any] = {
    "id": "lint",
    "status": "understood",
    "tests": False,
    "paths": [],
    "selects": False,
    "tool": "linter check",
    "covers": ["src/pkg"],
}
STEP: dict[str, Any] = {
    "file": ".github/workflows/ci.yml",
    "line": 1,
    "run": "make test",
    "origin": "jobs.test.steps[0]",
    "status": "understood",
    "tests": True,
    "covers": ["src"],
}
GATE: dict[str, Any] = {"cov": "pkg", "addopts": "setup.cfg", "threshold": "90", "source": "src"}


def _read(**changes: Any) -> SurveyReport:
    report = survey_report({**BASE, **changes})
    assert isinstance(report, SurveyReport)
    return report


def test_a_command_that_runs_no_tests_says_the_code_it_reads() -> None:
    (command,) = _read(commands=[LINT]).commands

    assert command == SurveyedCommand(
        "lint", understood=True, tool="linter check", covers=("src/pkg",)
    )


def test_a_ci_step_from_the_first_line_says_whether_it_runs_tests_and_what_it_reads() -> None:
    (step,) = _read(ci=[STEP]).ci

    assert step == SurveyedCi(
        file=".github/workflows/ci.yml",
        line=1,
        run="make test",
        origin="jobs.test.steps[0]",
        understood=True,
        tests=True,
        covers=("src",),
    )


def test_a_ci_step_that_doesnt_say_runs_no_tests() -> None:
    step = {key: value for key, value in STEP.items() if key != "tests"}

    assert _read(ci=[step]).ci[0].tests is False


def test_a_test_file_may_be_run_by_the_first_ci_step() -> None:
    test_file = {"path": "tests/test_a.py", "tests": 1, "run_by": [], "ci_run_by": [0]}

    (read,) = _read(ci=[STEP], tests=[test_file]).tests

    assert read.ci_run_by == (0,)


@pytest.mark.parametrize(
    ("command", "reason"),
    [
        ({**LINT, "tool": 3}, "el comando 0.tool no es un texto"),
        ({**LINT, "covers": "src"}, "el comando 0.covers no es una lista"),
        ({**LINT, "config": "/etc/x"}, "el comando 0.config sale del árbol: '/etc/x'"),
        ({**LINT, "eaten": "../x"}, "el comando 0.eaten sale del árbol: '../x'"),
        ({**LINT, "gate": []}, "el comando 0.gate no es un objeto"),
        ({**LINT, "gate": {**GATE, "cov": ""}}, "el comando 0.gate.cov no es un texto"),
        (
            {**LINT, "gate": {**GATE, "threshold": 90}},
            "el comando 0.gate.threshold no es un texto",
        ),
        (
            {**LINT, "gate": {**GATE, "source": "/s"}},
            "el comando 0.gate.source sale del árbol: '/s'",
        ),
    ],
)
def test_a_command_that_cant_be_one_names_its_field(command: object, reason: str) -> None:
    assert survey_report({**BASE, "commands": [command]}) == InvalidReport(reason)


@pytest.mark.parametrize(
    ("step", "reason"),
    [
        ("make", "el paso de la CI 0 no es un objeto"),
        ({**STEP, "line": 0}, "el paso de la CI 0.line no es un número válido: 0"),
        ({**STEP, "run": ""}, "el paso de la CI 0.run no es un texto"),
        ({**STEP, "origin": None}, "el paso de la CI 0.origin no es un texto"),
        ({**STEP, "tool": 1}, "el paso de la CI 0.tool no es un texto"),
        ({**STEP, "tests": "sí"}, "el paso de la CI 0.tests no es verdadero ni falso"),
    ],
)
def test_a_ci_step_that_cant_be_one_names_its_field(step: object, reason: str) -> None:
    assert survey_report({**BASE, "ci": [step]}) == InvalidReport(reason)


@pytest.mark.parametrize(
    ("ci_run_by", "reason"),
    [
        (0, "el fichero de tests 0.ci_run_by no es una lista"),
        ([-1], "el fichero de tests 0.ci_run_by no es un número válido: -1"),
    ],
)
def test_ci_steps_that_cant_run_a_test_file_name_its_field(ci_run_by: object, reason: str) -> None:
    test_file = {"path": "tests/test_a.py", "tests": 1, "run_by": [], "ci_run_by": ci_run_by}

    assert survey_report({**BASE, "ci": [STEP], "tests": [test_file]}) == InvalidReport(reason)


def test_a_file_named_twice_is_refused_naming_each_repeated_path() -> None:
    files = [
        {"path": path, "tests": 1, "run_by": []}
        for path in ("tests/b.py", "tests/a.py", "tests/b.py", "tests/a.py")
    ]

    assert survey_report({**BASE, "tests": files}) == InvalidReport(
        "el informe repite tests/a.py, tests/b.py"
    )


# What `lictor.json` declares a command executes, laid over the survey (`executes`, 0.38.2).

_PROGRAM = LaunchedProgram("python", "/env/bin/python", in_env=True)
_MUTATION = SurveyedCommand(
    "mutation", False, reason="python ejecuta otro programa", program=_PROGRAM
)
_UNIT = SurveyedCommand("unit", True, tests=True, paths=("tests/unit",))
_USER = CodeUser("tests/unit/bench.py", (), (ProjectImport(1, "pkg"),))


def _surveyed() -> SurveyReport:
    return SurveyReport(
        code_dirs=("src",),
        modules=("pkg",),
        commands=(_UNIT, _MUTATION),
        tests=(
            SurveyedTests("tests/unit/test_a.py", 2, ("unit",)),
            SurveyedTests("tests/unit/deep/test_b.py", 1, ("unit",)),
            SurveyedTests("tests/slow/test_c.py", 1),
        ),
        code_users=(_USER,),
    )


@pytest.mark.parametrize(
    ("declared", "mutation", "run_by", "facts", "contradicted"),
    [
        # Nothing declared: the report as the survey wrote it.
        ({}, _MUTATION, [("unit",), ("unit",), ()], (), ()),
        (
            {"mutation": ["tests/unit"]},
            SurveyedCommand("mutation", True, tests=True, paths=("tests/unit",), program=_PROGRAM),
            [("unit", "mutation"), ("unit", "mutation"), ()],
            (DeclaredCommand("mutation", ("tests/unit",)),),
            (),
        ),
        (
            {"mutation": ["tests/slow", "tests/nada"]},
            SurveyedCommand(
                "mutation", True, tests=True, paths=("tests/slow", "tests/nada"), program=_PROGRAM
            ),
            [("unit",), ("unit",), ("mutation",)],
            (DeclaredCommand("mutation", ("tests/slow", "tests/nada"), ("tests/nada",)),),
            (),
        ),
        # `[]`: it runs no tests, so it only adds what it ran to «no control runs it».
        (
            {"mutation": []},
            SurveyedCommand("mutation", True, program=_PROGRAM),
            [("unit",), ("unit",), ()],
            (DeclaredCommand("mutation", ()),),
            (),
        ),
        # `"."`, written on purpose: every test.
        (
            {"mutation": ["."]},
            SurveyedCommand("mutation", True, tests=True, paths=(".",), program=_PROGRAM),
            [("unit", "mutation"), ("unit", "mutation"), ("mutation",)],
            (DeclaredCommand("mutation", (".",)),),
            (),
        ),
        # The survey reads `unit`: its reading wins, untouched, and the id is told.
        ({"unit": ["tests/slow"]}, _MUTATION, [("unit",), ("unit",), ()], (), ("unit",)),
        # An id the survey wasn't asked about: ignored.
        ({"otro": ["tests"]}, _MUTATION, [("unit",), ("unit",), ()], (), ()),
    ],
)
def test_what_lictor_json_declares_completes_only_what_the_survey_couldnt_read(
    declared: dict[str, list[str]],
    mutation: SurveyedCommand,
    run_by: list[tuple[str, ...]],
    facts: tuple[DeclaredCommand, ...],
    contradicted: tuple[str, ...],
) -> None:
    report = declared_reach(_surveyed(), declared)

    assert report.commands == (_UNIT, mutation)
    assert [t.run_by for t in report.tests] == run_by
    assert report.declared == facts
    assert report.contradicted == contradicted
    # A command of tests reads no file that uses the code: a declaration never silences one.
    assert report.code_users == (_USER,)


def test_a_declaration_never_names_a_command_twice() -> None:
    surveyed = _surveyed()
    named = replace(surveyed, tests=(SurveyedTests("tests/unit/test_a.py", 1, ("mutation",)),))

    report = declared_reach(named, {"mutation": ["tests"]})

    assert [t.run_by for t in report.tests] == [("mutation",)]
    assert declared_reach(surveyed, {}) is surveyed
