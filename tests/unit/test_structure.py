"""Dead modules and scratch names (0.36.0, ADR-0010): the report, the verdict, the prompt."""

import pytest

from lictor.domain.code_measures import NAMED
from lictor.domain.controls import CommandControl
from lictor.domain.reports import DeadModule, InvalidReport, StructureReport, structure_report
from lictor.domain.results import (
    CommandEntry,
    Executed,
    Judged,
    Ran,
    RecordedExecuted,
    RecordedJudged,
    control_from_record,
    control_record,
)
from lictor.domain.scratch import ScratchArea, is_scratch, name_tokens, scratch_paths
from lictor.domain.structure import (
    Structure,
    describe_structure,
    named_modules,
    refactor_structure_text,
    structure_of,
    structure_reason,
)
from lictor.domain.verdicts import Execution, Failed, Passed, structure_verdict

_EMPTY = DeadModule("src/app/vacio.py", "empty")
_SHADOWED = DeadModule("src/app/adapters.py", "shadowed", "src/app/adapters/__init__.py")
_OK = Execution(0, 60)


# Scratch names: whole tokens of the stem, never a substring.


@pytest.mark.parametrize(
    "path",
    [
        "tests/unit/test_tmp_probe.py",
        "src/app/debug.py",
        "src/app/scratch-notes.py",
        "src/app/myProbe.py",
        "src/app/.tmp.py",
        "src/app/DEBUG_dump.py",
    ],
)
def test_a_scratch_word_as_a_token_of_the_stem_is_a_scratch_name(path: str) -> None:
    assert is_scratch(path)


@pytest.mark.parametrize(
    "path",
    [
        "src/app/template.py",  # «tmp» inside a word is no token
        "src/app/debugger.py",
        "src/app/probes.py",  # only the exact words: «probes» isn't «probe»
        "src/tmp/app.py",  # a directory's name is not the file's
        "src/app/main.tmp",  # the extension is not the stem
        "src/app/real.tmp.py",  # nor what follows the stem's first dot
        "src/app/XProbe.py",  # no camel-case boundary after a capital
    ],
)
def test_a_scratch_word_inside_another_or_outside_the_stem_is_not(path: str) -> None:
    assert not is_scratch(path)


def test_the_tokens_split_at_separators_and_camel_case() -> None:
    assert name_tokens("a/b/test_myProbe-file.v2.py") == ["test", "my", "probe", "file"]


def test_scratch_paths_are_sorted_once_each() -> None:
    paths = ["b/tmp.py", "a/debug.py", "b/tmp.py", "a/real.py"]

    assert scratch_paths(paths, ScratchArea(("a/", "b/"))) == ("a/debug.py", "b/tmp.py")


def test_a_scratch_name_counts_only_where_an_agent_may_rename_it() -> None:
    """A change since the base holds the driver's files, features and documents: no agent may
    rename them, so naming them would leave open what nobody can close (0.36.0)."""
    area = ScratchArea(
        ("src/", "tests/"),
        protected=("tests/acceptance/",),
        generated=("src/gen/*",),
        forbidden=("debug_hook.py",),
    )
    paths = [
        "features/debug_mode.feature",
        "tests/acceptance/test_debug_mode.py",
        "docs/probe.md",
        "src/gen/tmp_table.py",
        "tests/unit/test_tmp_probe.py",
        "src/app/scratch.py",
        "src/app/debug_hook.py",
    ]

    assert scratch_paths(paths, area) == ("src/app/scratch.py", "tests/unit/test_tmp_probe.py")
    assert not area.holds("tests/acceptance/x.py")
    assert not area.holds("src/gen/x.py")
    assert area.holds("src/gen.py")
    assert not area.holds("src/DEBUG_HOOK.py")


# The report.


def test_a_structure_report_reads_its_modules() -> None:
    data = {
        "modules": [
            {"file": "src/app/vacio.py", "kind": "empty"},
            {
                "file": "./src/app/adapters.py",
                "kind": "shadowed",
                "by": "src/app/adapters/__init__.py",
            },
        ]
    }

    assert structure_report(data) == StructureReport((_EMPTY, _SHADOWED))


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        ({}, "no tiene 'modules'"),
        (["modules"], "no tiene 'modules'"),
        ({"modules": ["x"]}, "el módulo 1 no es un objeto"),
        (
            {"modules": [{"file": "src/a.py", "kind": "empty"}, {"file": "/abs/x.py"}]},
            "el módulo 2 está fuera del árbol medido: '/abs/x.py'",
        ),
        (
            {"modules": [{"file": "src/x.txt", "kind": "empty"}]},
            "el módulo 1 está fuera del árbol medido: 'src/x.txt'",
        ),
        ({"modules": [{"kind": "empty"}]}, "el módulo 1 está fuera del árbol medido: None"),
        (
            {"modules": [{"file": "src/x.py", "kind": "raro"}]},
            "el módulo 1 no dice qué le pasa: 'raro'",
        ),
        (
            {"modules": [{"file": "src/x.py", "kind": "shadowed"}]},
            "el módulo 1 no nombra el paquete que lo tapa: None",
        ),
        (
            {"modules": [{"file": "src/x.py", "kind": "shadowed", "by": "src/y/__init__.py"}]},
            "el módulo 1 no nombra el paquete que lo tapa: 'src/y/__init__.py'",
        ),
    ],
)
def test_a_structure_report_that_cant_be_what_a_command_found_is_invalid(
    data: object, reason: str
) -> None:
    found = structure_report(data)

    assert isinstance(found, InvalidReport)
    assert found.reason == reason


def test_an_empty_module_names_no_package_whatever_its_report_says() -> None:
    data = {"modules": [{"file": "src/app/vacio.py", "kind": "empty", "by": "x/__init__.py"}]}

    assert structure_report(data) == StructureReport((_EMPTY,))


# The verdict.


def test_the_verdict_passes_with_no_dead_module() -> None:
    assert structure_verdict(StructureReport(()), _OK) == Passed()


def test_the_verdict_names_each_dead_module_and_why() -> None:
    verdict = structure_verdict(StructureReport((_SHADOWED, _EMPTY)), _OK)

    assert verdict == Failed(
        "2 módulos no tienen código que llegue a importarse:\n"
        "- src/app/adapters.py: lo tapa el paquete src/app/adapters/__init__.py; ningún import "
        "llega a él\n"
        "- src/app/vacio.py: no tiene código, solo su docstring"
    )


def test_one_dead_module_is_said_in_singular() -> None:
    assert structure_reason(Structure((_EMPTY,))).startswith("Un módulo no tiene código")


def test_a_structure_command_that_failed_is_never_a_pass() -> None:
    verdict = structure_verdict(StructureReport(()), Execution(1, 60))

    assert verdict == Failed("El comando de estructura falló con el código 1")


def test_a_long_list_names_the_first_and_counts_the_rest() -> None:
    modules = [DeadModule(f"src/m{i:02}.py", "empty") for i in range(NAMED + 3)]

    lines = named_modules(modules)

    assert len(lines) == NAMED + 1
    assert lines[-1] == "- y 3 más"


def test_the_modules_are_sorted_by_file() -> None:
    assert structure_of(StructureReport((_EMPTY, _SHADOWED))).modules == (_SHADOWED, _EMPTY)


def test_a_structure_measure_is_said_in_one_phrase() -> None:
    assert describe_structure(0) == "ningún módulo muerto"
    assert describe_structure(1) == "1 módulo muerto"
    assert describe_structure(3) == "3 módulos muertos"


# The refactor's prompt.


def test_the_refactor_is_asked_to_delete_the_modules_with_their_ids() -> None:
    text = refactor_structure_text(Structure((_EMPTY,)), [_EMPTY], "medir", ("M1",))

    assert "- M1 src/app/vacio.py: no tiene código, solo su docstring" in text
    assert "Bórralos: nada los importa." in text
    assert "más módulos muertos que el verde en todo el proyecto (1)" in text
    assert "`medir`" in text


def test_the_refactors_block_on_dead_modules_is_said_whole() -> None:
    text = refactor_structure_text(Structure((_EMPTY, _SHADOWED)), [_EMPTY], "medir", ("M1",))

    assert text == "\n".join(
        [
            "Módulos muertos en lo que cambió este escenario, medidos en la verificación del "
            "verde (un módulo sin más código que su docstring, o tapado por un paquete con su "
            "mismo nombre):",
            "- M1 src/app/vacio.py: no tiene código, solo su docstring",
            "Bórralos: nada los importa. Si uno tapado tenía código que el paquete aún necesita, "
            "muévelo al paquete antes de borrarlo.",
            "La verificación descarta el refactor si deja más módulos muertos que el verde en "
            "todo el proyecto (2).",
            "Mídelo tú con `medir`, sola y no detrás de otras órdenes con `&&`: una vez antes de "
            "editar y otra al terminar. Mide todo el proyecto y sirve para comprobar el total; lo "
            "que se te pide es solo lo nombrado arriba.",
        ]
    )


def test_without_a_dead_module_in_the_change_the_prompt_says_so() -> None:
    text = refactor_structure_text(Structure((_EMPTY,)), [], None)

    assert text == "\n".join(
        [
            "Módulos muertos en lo que cambió este escenario, medidos en la verificación del "
            "verde (un módulo sin más código que su docstring, o tapado por un paquete con su "
            "mismo nombre):",
            "- Ningún módulo muerto en lo que cambió este escenario.",
            "La verificación descarta el refactor si deja más módulos muertos que el verde en "
            "todo el proyecto (1).",
        ]
    )


def test_without_a_measure_the_prompt_says_nothing_of_modules() -> None:
    assert refactor_structure_text(None, [], "medir") == ""


# The journal (0.36.0): how many dead modules, which `report.md` and `check` say in one phrase.


def test_the_journal_keeps_how_many_modules_are_dead() -> None:
    control = CommandControl(id="structure", level="L1", run="s {out}", report="structure")
    report = StructureReport((_EMPTY, _SHADOWED))
    entry = CommandEntry(
        control, Executed(Ran(("s",), Execution(0, 60), "log"), Judged(report, Passed()))
    )

    record = control_record(entry)

    assert record["structure"] == {"modules": 2}
    recorded = control_from_record(record)
    assert isinstance(recorded, RecordedExecuted)
    assert isinstance(recorded.judgement, RecordedJudged)
    assert recorded.judgement.structure == 2
    assert control_from_record({**record, "structure": {"modules": "2"}}) is None
    assert control_from_record({**record, "structure": 2}) is None
