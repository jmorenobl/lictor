"""What a run changed that no control executed (H2 of 0.20.0): the rule, case by case."""

from dataclasses import replace

import pytest

from lictor.domain.blind_spots import BlindSpot, BlindSpots, StartRules
from lictor.domain.survey import (
    CodeUser,
    DeclaredCommand,
    LoadedFile,
    SurveyedCommand,
    SurveyedTests,
    SurveyReport,
)
from lictor.domain.unexecuted import (
    CODE_NOTE,
    FinalTree,
    Unexecuted,
    UnexecutedChanges,
    dotted_test_module,
    files_with_cases,
    unexecuted_changes,
    unexecuted_from_record,
    unexecuted_lines,
    unexecuted_record,
    unran_note,
    unvouched_note,
)

_REPORT = SurveyReport(
    code_dirs=("src",),
    modules=("pkg",),
    commands=(
        SurveyedCommand("unit", True, tests=True, paths=("tests",), selects=True),
        SurveyedCommand("lint", True, covers=("src/pkg/a.py", "scripts/visto.py")),
        SurveyedCommand("raro", True, tests=True, paths=("tests/otros",)),
    ),
    tests=(
        SurveyedTests("tests/unit/test_a.py", 3, run_by=("unit",)),
        SurveyedTests("tests/integration/test_marcado.py", 2, run_by=("unit",)),
        SurveyedTests("tests/otros/test_c.py", 1, run_by=("raro",)),
        SurveyedTests("tests/fuera/test_d.py", 1),
    ),
    loaded=(LoadedFile("tests/conftest.py", "conftest", ("unit",)),),
    code_users=(CodeUser("examples/uso.py", (), ()),),
)
_SPOTS = BlindSpots(
    spots=(
        BlindSpot("sin_control", ("tests/fuera/test_d.py",), "m"),
        BlindSpot("cargado", ("tests/conftest.py",), "m"),
        BlindSpot("sin_lector", ("examples/uso.py",), "m"),
        BlindSpot("sin_cambiar", ("tests/unit/test_a.py",), "m"),
    )
)
_RULES = StartRules(
    writable=("src/", "tests/"), driver=("tests/acceptance/",), accepted=("docs/aceptado/",)
)
_PRESENT = frozenset(
    {
        "src/pkg/a.py",
        "tests/unit/test_a.py",
        "tests/integration/test_marcado.py",
        "tests/otros/test_c.py",
        "tests/fuera/test_d.py",
        "tests/conftest.py",
        "examples/uso.py",
        "scripts/visto.py",
        "scripts/suelto.py",
        "README.md",
        "docs/aceptado/a.md",
        "features/iva.feature",
        "tests/acceptance/test_iva.py",
    }
)
# `unit` ran cases of test_a only; `raro` and `lint` leave no JUnit to read.
_RAN = {"unit": frozenset({"tests/unit/test_a.py"}), "raro": None, "lint": None}


def _kinds(changed: list[str], report: SurveyReport = _REPORT) -> dict[str, str]:
    found = unexecuted_changes(changed, FinalTree(report, _SPOTS, _PRESENT), _RULES, _RAN)
    return {f.path: f.kind for f in found.files}


@pytest.mark.parametrize(
    ("path", "kind"),
    [
        # R1: named by `unit`, which runs `-m "not integration"`, and no case of it ran.
        ("tests/integration/test_marcado.py", "sin_ejecutar"),
        ("tests/unit/test_a.py", None),  # ran; out of reach, but executed
        ("tests/otros/test_c.py", None),  # no JUnit to read: the survey is trusted
        ("tests/fuera/test_d.py", "sin_control"),
        ("tests/conftest.py", None),  # loaded by the tests: it runs, out of the agent's reach
        ("features/iva.feature", None),  # the acceptance runs the scenarios
        ("tests/acceptance/test_iva.py", None),  # and the driver
        ("examples/uso.py", "sin_lector"),
        ("scripts/visto.py", None),  # a static check reads it
        ("scripts/suelto.py", "sin_leer"),
        ("README.md", "no_es_codigo"),
        ("src/pkg/a.py", None),
    ],
)
def test_each_changed_file_is_judged_by_the_start_contracts_rule(
    path: str, kind: str | None
) -> None:
    assert _kinds([path]).get(path) == kind


def test_deleted_and_accepted_go_apart_and_code_is_said_once() -> None:
    found = unexecuted_changes(
        ["src/pkg/a.py", "src/pkg/borrado.py", "docs/aceptado/a.md"],
        FinalTree(_REPORT, _SPOTS, _PRESENT),
        _RULES,
        _RAN,
    )

    assert found == UnexecutedChanges(
        files=(), deleted=("src/pkg/borrado.py",), accepted=1, notes=(CODE_NOTE,)
    )


def test_with_a_command_nobody_understands_no_test_is_judged_unexecuted() -> None:
    report = SurveyReport(
        code_dirs=("src",),
        modules=("pkg",),
        commands=(*_REPORT.commands, SurveyedCommand("make", False, reason="make")),
        tests=_REPORT.tests,
    )

    found = unexecuted_changes(
        ["tests/integration/test_marcado.py"],
        FinalTree(report, _SPOTS, _PRESENT),
        _RULES,
        {**_RAN, "make": None},
    )

    assert found.files == ()
    assert "no se sabe qué ejecutan" in found.notes[-1]


def test_a_command_nobody_understands_that_didnt_run_judges_nothing() -> None:
    report = SurveyReport(
        code_dirs=("src",),
        modules=("pkg",),
        commands=(*_REPORT.commands, SurveyedCommand("make", False, reason="make")),
        tests=_REPORT.tests,
    )

    found = unexecuted_changes(
        ["tests/integration/test_marcado.py"], FinalTree(report, _SPOTS, _PRESENT), _RULES, _RAN
    )

    assert found.files == (Unexecuted("tests/integration/test_marcado.py", "sin_ejecutar"),)


# `suite` (a `check` control) names every test and loads every helper; in a run it never ran.
_WITH_SUITE = SurveyReport(
    code_dirs=("src",),
    modules=("pkg",),
    commands=(
        *_REPORT.commands,
        SurveyedCommand("suite", True, tests=True, paths=("tests",), covers=("scripts/suite.py",)),
    ),
    tests=(
        SurveyedTests("tests/unit/test_a.py", 3, run_by=("unit", "suite")),
        SurveyedTests("tests/integration/test_marcado.py", 2, run_by=("unit", "suite")),
    ),
    loaded=(LoadedFile("tests/support/ayuda.py", "module", ("suite",)),),
    code_users=(CodeUser("examples/uso.py", ("suite",), ()),),
)


@pytest.mark.parametrize(
    ("path", "kind"),
    [
        ("tests/integration/test_marcado.py", "sin_ejecutar"),
        ("tests/support/ayuda.py", "sin_leer"),
        ("examples/uso.py", "sin_leer"),
        ("scripts/suite.py", "sin_leer"),
    ],
)
def test_a_command_that_didnt_run_vouches_for_nothing(path: str, kind: str) -> None:
    """H2 with `suite`: a `check` control has no report in a run, and isn't the survey's word."""
    tree = FinalTree(_WITH_SUITE, BlindSpots(), _PRESENT | {path})

    found = unexecuted_changes([path], tree, _RULES, _RAN)

    assert found.files == (Unexecuted(path, kind),)


def test_a_test_check_ran_is_no_blind_spot_of_check() -> None:
    """`check --base` with `suite`: it ran what a run leaves to `check`, so it isn't told."""
    spots = BlindSpots(spots=(BlindSpot("solo_check", ("tests/otros/test_e.py",), "m"),))
    report = SurveyReport(
        code_dirs=("src",),
        modules=("pkg",),
        commands=_WITH_SUITE.commands,
        tests=(
            SurveyedTests("tests/otros/test_e.py", 1, run_by=("suite",)),
            SurveyedTests("tests/otros/test_f.py", 1, run_by=("suite",)),
        ),
    )
    tree = FinalTree(report, spots, _PRESENT | {"tests/otros/test_e.py", "tests/otros/test_f.py"})
    changed = ["tests/otros/test_e.py", "tests/otros/test_f.py"]

    ran_it = unexecuted_changes(
        changed, tree, _RULES, {**_RAN, "suite": frozenset({"tests/otros/test_e.py"})}
    )
    left_it = unexecuted_changes(changed, tree, _RULES, _RAN)

    assert ran_it.files == (Unexecuted("tests/otros/test_f.py", "sin_ejecutar"),)
    assert left_it.files[0] == Unexecuted("tests/otros/test_e.py", "solo_check")


def test_the_commands_that_didnt_run_are_named_once_beside_their_tests() -> None:
    found = unexecuted_changes(
        ["tests/integration/test_marcado.py", "tests/unit/test_a.py"],
        FinalTree(_WITH_SUITE, BlindSpots(), _PRESENT),
        _RULES,
        {},
    )

    assert [f.kind for f in found.files] == ["sin_ejecutar", "sin_ejecutar"]
    assert found.notes[-1] == (
        "Esta verificación no ejecutó unit y suite, así que sus tests salen como no ejecutados "
        "si ningún otro control los ejecutó."
    )


def test_where_it_ran_without_a_junit_it_is_trusted() -> None:
    tree = FinalTree(_WITH_SUITE, BlindSpots(), _PRESENT | {"tests/support/ayuda.py"})
    changed = ["tests/integration/test_marcado.py", "tests/support/ayuda.py", "examples/uso.py"]

    found = unexecuted_changes(changed, tree, _RULES, {**_RAN, "suite": None})

    assert found.files == ()


@pytest.mark.parametrize(
    ("classnames", "expected"),
    [
        (["tests.unit.test_a"], {"tests/unit/test_a.py"}),
        (["tests.unit.test_a.TestClase"], {"tests/unit/test_a.py"}),
        (["tests.unit.test_ab"], set()),  # another module that starts alike
        ([], set()),
    ],
)
def test_a_junit_case_names_its_file_by_class(classnames: list[str], expected: set[str]) -> None:
    assert files_with_cases(classnames, ["tests/unit/test_a.py"]) == expected


def test_module_is_the_dotted_path() -> None:
    assert dotted_test_module("tests/unit/test_a.py") == "tests.unit.test_a"


def test_the_record_reads_back_and_the_lines_group_by_kind() -> None:
    found = UnexecutedChanges(
        files=(
            Unexecuted("README.md", "no_es_codigo"),
            Unexecuted("tests/integration/test_m.py", "sin_ejecutar"),
        ),
        deleted=("src/x.py",),
        accepted=2,
        notes=(CODE_NOTE,),
    )
    record = unexecuted_record(found, "a" * 40, "b" * 40)

    assert unexecuted_from_record(record) == found
    assert unexecuted_lines(found) == [
        "- Tests que un control nombra y no ejecutó: ningún caso suyo en su informe: "
        "`tests/integration/test_m.py`",
        "- No es Python: ningún control lo ejecuta: `README.md`",
        "- Borrados: `src/x.py`",
        "- Aceptados en blind_spots.accepted, solo contados: 2",
        f"- {CODE_NOTE}",
    ]


def test_a_problem_is_kept_as_such() -> None:
    record = unexecuted_record("el survey falló", "a" * 40, "b" * 40)

    assert unexecuted_from_record(record) == "el survey falló"
    assert unexecuted_from_record({"files": "x"}) is None
    assert unexecuted_from_record(None) is None


def test_nothing_unexecuted_says_so() -> None:
    assert unexecuted_lines(UnexecutedChanges()) == [
        "- Nada: cada fichero que cambió lo ejecuta o lo lee algún control."
    ]


def test_the_code_note_follows_every_code_dir_and_only_them() -> None:
    """With a workspace the code is in several roots (ADR-0027): a change in any is code."""
    report = SurveyReport(
        code_dirs=("cli/src", "portal/src"),
        modules=("pkg",),
        commands=_REPORT.commands,
        tests=_REPORT.tests,
    )
    present = _PRESENT | {"portal/src/pkg/b.py"}

    def notes(changed: list[str]) -> tuple[str, ...]:
        tree = FinalTree(report, _SPOTS, present)
        return unexecuted_changes(changed, tree, _RULES, _RAN).notes

    assert notes(["portal/src/pkg/b.py"]) == (CODE_NOTE,)
    assert notes(["tests/unit/test_a.py"]) == ()


def test_the_record_keeps_its_fields_by_name() -> None:
    found = UnexecutedChanges(
        files=(Unexecuted("README.md", "no_es_codigo"),), deleted=("a.py",), accepted=1
    )

    assert unexecuted_record(found, "s", "h") == {
        "started_at": "s",
        "head": "h",
        "files": [{"path": "README.md", "kind": "no_es_codigo"}],
        "deleted": ["a.py"],
        "accepted": 1,
        "notes": [],
        "problem": None,
    }
    assert unexecuted_record("falló", "s", "h") == {
        "started_at": "s",
        "head": "h",
        "problem": "falló",
    }


def test_a_record_read_back_drops_what_isnt_one_of_its_fields() -> None:
    record = {
        "files": [
            {"path": "README.md", "kind": "no_es_codigo"},
            {"path": "x.py", "kind": "inventado"},
            {"path": 1, "kind": "no_es_codigo"},
            "suelto",
        ],
        "deleted": "a.py",
        "accepted": True,
        "notes": ["n", 2],
        "problem": None,
    }

    assert unexecuted_from_record(record) == UnexecutedChanges(
        files=(Unexecuted("README.md", "no_es_codigo"),), deleted=(), accepted=0, notes=("n",)
    )


def test_several_files_of_one_kind_go_on_one_line() -> None:
    found = UnexecutedChanges(
        files=(Unexecuted("README.md", "no_es_codigo"), Unexecuted("b.txt", "no_es_codigo"))
    )

    assert unexecuted_lines(found) == [
        "- No es Python: ningún control lo ejecuta: `README.md`, `b.txt`"
    ]


# Each command a test names counts, in its order (mutation margin, 0.38.2).


def test_a_test_is_executed_by_any_command_that_ran_it_not_only_the_first() -> None:
    report = SurveyReport(
        code_dirs=("src",),
        modules=("pkg",),
        commands=_WITH_SUITE.commands,
        tests=(SurveyedTests("tests/unit/test_h.py", 1, run_by=("suite", "unit")),),
    )
    tree = FinalTree(report, BlindSpots(), _PRESENT | {"tests/unit/test_h.py"})

    found = unexecuted_changes(
        ["tests/unit/test_h.py"], tree, _RULES, {"unit": frozenset({"tests/unit/test_h.py"})}
    )

    assert found.files == ()


def test_only_the_tests_told_unexecuted_name_the_commands_that_didnt_run() -> None:
    spots = BlindSpots(spots=(BlindSpot("solo_check", ("tests/otros/test_e.py",), "m"),))
    report = SurveyReport(
        code_dirs=("src",),
        modules=("pkg",),
        commands=_WITH_SUITE.commands,
        tests=(
            SurveyedTests("tests/otros/test_e.py", 1, run_by=("suite",)),
            SurveyedTests("tests/integration/test_marcado.py", 2, run_by=("unit", "raro")),
        ),
    )
    tree = FinalTree(report, spots, _PRESENT | {"tests/otros/test_e.py"})

    found = unexecuted_changes(
        ["tests/otros/test_e.py", "tests/integration/test_marcado.py"],
        tree,
        _RULES,
        {"unit": frozenset()},
    )

    assert [f.kind for f in found.files] == ["solo_check", "sin_ejecutar"]
    assert found.notes == (
        "Esta verificación no ejecutó raro, así que sus tests salen como no ejecutados "
        "si ningún otro control los ejecutó.",
    )


def test_a_command_nobody_understands_is_told_in_its_own_note() -> None:
    report = SurveyReport(
        code_dirs=("src",),
        modules=("pkg",),
        commands=(*_REPORT.commands, SurveyedCommand("make", False, reason="make")),
        tests=_REPORT.tests,
    )

    found = unexecuted_changes(
        ["tests/integration/test_marcado.py"],
        FinalTree(report, _SPOTS, _PRESENT),
        _RULES,
        {**_RAN, "make": None},
    )

    assert found.notes == (
        "Hay comandos que no se sabe qué ejecutan: los tests que nombran no se juzgan aquí.",
    )


def test_a_record_read_back_skips_an_entry_that_isnt_one_and_reads_on() -> None:
    record = {"files": ["suelto", {"path": "README.md", "kind": "no_es_codigo"}], "problem": None}

    found = unexecuted_from_record(record)

    assert isinstance(found, UnexecutedChanges)
    assert found.files == (Unexecuted("README.md", "no_es_codigo"),)


# A command whose tests `lictor.json` declares (`executes`, 0.38.2) vouches only through a JUnit.

_MARKED = "tests/integration/test_marcado.py"
_DECLARED = replace(
    _REPORT,
    tests=tuple(
        replace(t, run_by=(*t.run_by, "mutation")) if t.path == _MARKED else t
        for t in _REPORT.tests
    ),
    declared=(DeclaredCommand("mutation", ("tests/integration",)),),
)
_UNVOUCHED = (
    "'mutation' ejecuta tests según lictor.json (`executes`) y no deja un informe que lo diga: sus "
    "tests salen como no ejecutados si ningún otro control los ejecutó."
)


@pytest.mark.parametrize(
    ("ran", "kind", "noted"),
    [
        # Declared, it ran, and nothing it left says any case of the file ran.
        ({**_RAN, "mutation": None}, "sin_ejecutar", True),
        # With a JUnit, the JUnit decides, as for any command.
        ({**_RAN, "mutation": frozenset({_MARKED})}, None, False),
        ({**_RAN, "mutation": frozenset()}, "sin_ejecutar", False),
        # It didn't run here: it vouches for nothing, and the note is the one of before.
        (_RAN, "sin_ejecutar", False),
    ],
)
def test_a_declared_command_without_a_report_vouches_for_nothing(
    ran: dict[str, frozenset[str] | None], kind: str | None, noted: bool
) -> None:
    found = unexecuted_changes([_MARKED], FinalTree(_DECLARED, _SPOTS, _PRESENT), _RULES, ran)

    assert {f.path: f.kind for f in found.files}.get(_MARKED) == kind
    assert (_UNVOUCHED in found.notes) is noted


def test_an_undeclared_command_without_a_report_is_still_trusted() -> None:
    """`raro` has no JUnit and the survey read it: the survey is trusted, as before."""
    report = replace(_REPORT, declared=(DeclaredCommand("mutation", ()),))
    found = unexecuted_changes(
        ["tests/otros/test_c.py"], FinalTree(report, _SPOTS, _PRESENT), _RULES, _RAN
    )

    assert found.files == ()


def test_a_declaration_the_survey_contradicts_is_told_ignored() -> None:
    report = replace(_REPORT, contradicted=("unit",))
    found = unexecuted_changes(["README.md"], FinalTree(report, _SPOTS, _PRESENT), _RULES, _RAN)

    assert found.notes == (
        "lictor.json declara `executes` en 'unit', y el análisis del perfil lee lo que ejecuta: "
        "la declaración se ignora.",
    )


def test_the_unvouched_note_names_each_command_in_its_number() -> None:
    assert unvouched_note(["mutation", "otro"]) == (
        "'mutation' y 'otro' ejecutan tests según lictor.json (`executes`) y no dejan un informe "
        "que lo diga: sus tests salen como no ejecutados si ningún otro control los ejecutó."
    )


def test_a_command_that_didnt_run_doesnt_hide_one_that_did() -> None:
    """The JUnit of a later command still vouches, past one that didn't run here."""
    test = SurveyedTests("tests/unit/test_a.py", 3, run_by=("lento", "unit"))
    report = replace(_REPORT, tests=(test,))

    assert _kinds(["tests/unit/test_a.py"], report) == {}


def test_only_tests_told_not_executed_name_the_commands_that_didnt_run() -> None:
    """A test told by a spot names no command that didn't run; one after it still does."""
    told = SurveyedTests("tests/fuera/test_d.py", 1, run_by=("lento",))
    marked = SurveyedTests(_MARKED, 2, run_by=("unit", "otro"))
    report = replace(_REPORT, tests=(told, marked))
    found = unexecuted_changes(
        ["tests/fuera/test_d.py", _MARKED], FinalTree(report, _SPOTS, _PRESENT), _RULES, _RAN
    )

    assert [f.kind for f in found.files] == ["sin_control", "sin_ejecutar"]
    assert found.notes == (unran_note(["otro"]),)


def test_an_unread_command_says_its_tests_arent_judged() -> None:
    report = replace(
        _REPORT, commands=(*_REPORT.commands, SurveyedCommand("lint2", False, reason="x"))
    )
    found = unexecuted_changes(
        ["README.md"], FinalTree(report, _SPOTS, _PRESENT), _RULES, {**_RAN, "lint2": None}
    )

    assert found.notes == (
        "Hay comandos que no se sabe qué ejecutan: los tests que nombran no se juzgan aquí.",
    )
