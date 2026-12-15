"""Dead modules and scratch names (0.36.0, ADR-0010): the report, the verdict, the prompt."""

import pytest

from lictor.domain.code_measures import NAMED
from lictor.domain.reports import DeadModule, InvalidReport, StructureReport, structure_report
from lictor.domain.scratch import is_scratch, name_tokens, scratch_paths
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
    ],
)
def test_a_scratch_word_inside_another_or_outside_the_stem_is_not(path: str) -> None:
    assert not is_scratch(path)


def test_the_tokens_split_at_separators_and_camel_case() -> None:
    assert name_tokens("a/b/test_myProbe-file.v2.py") == ["test", "my", "probe", "file"]


def test_scratch_paths_are_sorted_once_each() -> None:
    paths = ["b/tmp.py", "a/debug.py", "b/tmp.py", "a/real.py"]

    assert scratch_paths(paths) == ("a/debug.py", "b/tmp.py")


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
        ({"modules": ["x"]}, "el módulo 1 no es un objeto"),
        ({"modules": [{"file": "/abs/x.py", "kind": "empty"}]}, "fuera del árbol medido"),
        ({"modules": [{"file": "src/x.txt", "kind": "empty"}]}, "fuera del árbol medido"),
        ({"modules": [{"file": "src/x.py", "kind": "raro"}]}, "no dice qué le pasa"),
        ({"modules": [{"file": "src/x.py", "kind": "shadowed"}]}, "no nombra el paquete"),
        (
            {"modules": [{"file": "src/x.py", "kind": "shadowed", "by": "src/y/__init__.py"}]},
            "no nombra el paquete que lo tapa: 'src/y/__init__.py'",
        ),
    ],
)
def test_a_structure_report_that_cant_be_what_a_command_found_is_invalid(
    data: object, reason: str
) -> None:
    found = structure_report(data)

    assert isinstance(found, InvalidReport)
    assert reason in found.reason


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


def test_without_a_dead_module_in_the_change_the_prompt_says_so() -> None:
    text = refactor_structure_text(Structure((_EMPTY,)), [], None)

    assert "- Ningún módulo muerto en lo que cambió este escenario." in text
    assert "Bórralos" not in text


def test_without_a_measure_the_prompt_says_nothing_of_modules() -> None:
    assert refactor_structure_text(None, [], "medir") == ""
