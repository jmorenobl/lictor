"""What a refactor leaves open, and the reasons it declares (0.36.0, ADR-0010)."""

from dataclasses import replace

import pytest

from lictor.domain.declared_open import (
    REASON_CHARS,
    judged_open,
    open_declaration_in,
    reasons_by_key,
)
from lictor.domain.marked_line import json_object, marked_text, unquoted
from lictor.domain.model import OpenDeclaration
from lictor.domain.open_findings import (
    UNMEASURED_DESIGN,
    Design,
    OpenFinding,
    counts_text,
    design_gap,
    design_line,
    design_of,
    design_record,
    findings_of,
    with_reasons,
)

_FUNCTION = OpenFinding(
    "complexity", "complexity", "src/a.py", "`f`", "src/a.py::f", 3, 20, "12 (límite 10)"
)
_CLONE = OpenFinding(
    "duplication",
    "duplication",
    "src/a.py",
    "src/a.py:1-9 y src/b.py:1-9",
    "clon:src/a.py,src/b.py",
)
_MODULE = OpenFinding("shadowed", "structure", "src/x.py", "src/x.py: lo tapa", "src/x.py")
_SCRATCH = OpenFinding(
    "scratch", None, "tests/test_tmp.py", "tests/test_tmp.py", "tests/test_tmp.py"
)


# The line that declares them.


def test_the_last_open_line_is_read_as_its_pairs() -> None:
    answer = (
        'LICTOR: OPEN {"C1": "antes"}\n'
        "hecho\n"
        '`LICTOR: OPEN {"C1": "baja más y rompe la API", "D1": "son datos"}`\n'
    )

    assert open_declaration_in(answer) == OpenDeclaration(
        (("C1", "baja más y rompe la API"), ("D1", "son datos"))
    )


def test_without_the_line_nothing_is_declared() -> None:
    assert open_declaration_in("hecho, sin más") is None


@pytest.mark.parametrize(
    "line",
    ["LICTOR: OPEN", "LICTOR: OPEN no es json", 'LICTOR: OPEN ["C1"]'],
)
def test_a_line_without_an_object_declares_nothing_in_it(line: str) -> None:
    assert open_declaration_in(line) == OpenDeclaration(())


def test_a_value_that_isnt_text_is_dropped_alone() -> None:
    found = open_declaration_in('LICTOR: OPEN {"C1": 3, "C2": "motivo"}')

    assert found == OpenDeclaration((("C2", "motivo"),))


def test_only_the_ids_the_prompt_listed_are_kept_each_in_one_line_and_cut() -> None:
    declaration = OpenDeclaration(
        (("C1", "una\n  razón  "), ("Z9", "inventado"), (" D1 ", "x" * 400), ("N1", "   "))
    )

    judged = judged_open(declaration, {"C1", "D1", "N1"})

    assert judged == {"C1": "una razón", "D1": "x" * REASON_CHARS}


def test_no_declaration_is_no_reason() -> None:
    assert judged_open(None, {"C1"}) == {}


def test_reasons_go_to_the_key_of_the_finding_each_id_named() -> None:
    keys = {"C1": "src/a.py::f", "D1": "clon:src/a.py,src/b.py"}

    assert reasons_by_key({"C1": "r", "M1": "s"}, keys) == {"src/a.py::f": "r"}


def test_the_marked_line_is_the_last_one_with_its_mark() -> None:
    assert marked_text("X: 1\nX: 2\nY: 3", "X:") == " 2"
    assert marked_text("nada", "X:") is None
    assert json_object('`{"a": 1}`') == {"a": 1}
    assert json_object("[1]") is None


@pytest.mark.parametrize(
    ("text", "read"),
    [("`X`", "X"), ("``", ""), ("`", "`"), ("`a", "`a"), ("a`", "a`"), ("a b", "a b")],
)
def test_only_the_backticks_that_wrap_a_text_are_taken_off(text: str, read: str) -> None:
    assert unquoted(text) == read


# The findings, kept and read back.


@pytest.mark.parametrize("finding", [_FUNCTION, _CLONE, _MODULE, _SCRATCH])
def test_a_finding_reads_back_what_it_kept(finding: OpenFinding) -> None:
    assert OpenFinding.of(finding.record()) == finding


@pytest.mark.parametrize(
    ("change", "read"),
    [
        ({"key": None}, replace(_FUNCTION, key="src/a.py")),
        ({"control": 3}, replace(_FUNCTION, control=None)),
        ({"line": True, "end_line": "20"}, replace(_FUNCTION, line=None, end_line=None)),
        ({"amount": 12}, replace(_FUNCTION, amount="")),
        ({"reason": ["x"]}, _FUNCTION),
        ({"reason": "porque sí"}, replace(_FUNCTION, reason="porque sí")),
    ],
)
def test_a_field_out_of_its_shape_reads_as_its_default(
    change: dict[str, object], read: OpenFinding
) -> None:
    assert OpenFinding.of({**_FUNCTION.record(), **change}) == read


@pytest.mark.parametrize(
    "change", [{"path": None}, {"subject": 1}, {"kind": None}, {"kind": "complejidad"}]
)
def test_a_finding_without_its_kind_path_or_subject_is_dropped(change: dict[str, object]) -> None:
    assert OpenFinding.of({**_FUNCTION.record(), **change}) is None


def test_a_finding_that_cant_be_read_is_dropped() -> None:
    assert OpenFinding.of({"kind": "otro", "path": "a", "subject": "a"}) is None
    assert OpenFinding.of("texto") is None
    assert findings_of([_FUNCTION.record(), {"kind": "complexity"}]) == (_FUNCTION,)


def test_no_list_is_nothing_measured_and_an_empty_one_is_nothing_open() -> None:
    assert findings_of(None) is None
    assert findings_of([]) == ()


def test_a_reason_goes_to_its_key() -> None:
    found = with_reasons([_FUNCTION, _CLONE], {"src/a.py::f": "es la tabla del BOE"})

    assert found[0].reason == "es la tabla del BOE"
    assert found[1].reason is None


def test_a_finding_is_named_with_its_reason_or_without_one() -> None:
    assert (
        OpenFinding.text(with_reasons([_FUNCTION], {"src/a.py::f": "motivo"})[0])
        == "complejidad: `src/a.py:3` `f`: 12 (límite 10) (motivo: motivo)"
    )
    assert _SCRATCH.text() == "nombre provisional: `tests/test_tmp.py` (sin motivo)"


# The run's last line.


def test_the_findings_are_counted_by_kind() -> None:
    assert counts_text([_FUNCTION], [10]) == "1 función por encima de 10"
    assert (
        counts_text([_FUNCTION, _FUNCTION, _CLONE, _MODULE, _SCRATCH], [10, 10])
        == "2 funciones por encima de 10, 1 clon, 1 módulo muerto y "
        "1 fichero con nombre provisional"
    )
    assert counts_text([_FUNCTION], [10, 15]) == "1 función por encima del límite"
    assert counts_text([]) == ""


def test_each_kind_is_counted_in_the_plural_and_modules_together() -> None:
    empty = OpenFinding("empty", "structure", "src/e.py", "src/e.py", "src/e.py")
    scratch = OpenFinding("scratch", None, "src/tmp.py", "src/tmp.py", "src/tmp.py")

    assert counts_text([_CLONE, _CLONE]) == "2 clones"
    assert counts_text([_MODULE, empty]) == "2 módulos muertos"
    assert counts_text([empty]) == "1 módulo muerto"
    assert counts_text([_SCRATCH, scratch]) == "2 ficheros con nombre provisional"
    assert counts_text([_FUNCTION, _FUNCTION]) == "2 funciones por encima del límite"
    assert counts_text([_CLONE, _SCRATCH]) == "1 clon y 1 fichero con nombre provisional"
    assert counts_text([_FUNCTION, _CLONE, _MODULE], [12]) == (
        "1 función por encima de 12, 1 clon y 1 módulo muerto"
    )


def test_the_last_line_names_what_stays_open_since_the_base() -> None:
    line = design_line((_FUNCTION, _CLONE), told=True, limits=[10], ref="master")

    assert line == (
        "Diseño del trabajo desde master: sigue abierto en 1 función por encima de 10 y 1 clon "
        "(en report.md, con el motivo de cada uno si el refactor lo dio)."
    )
    assert design_line((_CLONE,), told=True) == (
        "Diseño del trabajo: sigue abierto en 1 clon "
        "(en report.md, con el motivo de cada uno si el refactor lo dio)."
    )
    assert design_line((_CLONE,), told=False) == (
        "Diseño del trabajo: sigue abierto en 1 clon "
        "(en report.md, con el motivo de cada uno si el refactor lo dio)."
    )


def test_nothing_open_says_nothing() -> None:
    assert design_line((), told=True) == ""


def test_nothing_measured_says_why_only_when_the_run_did_something() -> None:
    assert design_line("unmeasured", told=True) == UNMEASURED_DESIGN
    assert design_line("no_controls", told=True) == "Diseño: ningún control mide el código."
    assert design_line("unmeasured", told=False) == ""
    assert design_line("no_controls", told=False) == ""


def test_run_finished_keeps_each_finding_or_null_and_why() -> None:
    assert design_record("unmeasured") is None
    assert design_record("no_controls") is None
    assert design_record((_CLONE,)) == [_CLONE.record()]
    assert design_record(()) == []
    assert design_gap("no_controls") == "no_controls"
    assert design_gap("unmeasured") == "unmeasured"
    assert design_gap((_CLONE,)) is None
    assert design_gap(()) is None


@pytest.mark.parametrize("design", [(), (_CLONE,), "unmeasured", "no_controls"])
def test_the_design_reads_back_what_run_finished_kept(design: Design) -> None:
    assert design_of(design_record(design), design_gap(design)) == design


def test_a_design_with_nothing_kept_was_not_measured() -> None:
    assert design_of(None, None) == "unmeasured"
    assert design_of(None, "otro") == "unmeasured"
