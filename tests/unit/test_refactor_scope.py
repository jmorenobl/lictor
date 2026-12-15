"""The scope of a refactor (F84): what it is asked, and what `L0-alcance` lets it change."""

import json
from pathlib import Path
from typing import Any

import pytest

from lictor.domain.complexity import OverLimit
from lictor.domain.controls import CommandControl
from lictor.domain.duplication import Duplication, clone_line
from lictor.domain.line_span import LineSpan, hunk_span
from lictor.domain.model import TreeChange
from lictor.domain.open_findings import OpenFinding
from lictor.domain.refactor import Findings, Measure, Outside
from lictor.domain.refactor_scope import (
    NO_CODE,
    CodePaths,
    RefactorScope,
    clone_key,
    code_paths_problem,
    excluded_everything,
    function_key,
    out_of_scope,
    out_of_scope_reason,
    outside_counts,
    outside_scope,
    outside_scope_text,
    refactor_need,
    refactor_scope,
    scope_findings,
    scope_rule,
    skip_reason,
)
from lictor.domain.reports import Clone, CloneOccurrence, DeadModule, FunctionComplexity
from lictor.domain.structure import Structure

_CODE = CodePaths(("src/",))
_FIXTURE = Path(__file__).parents[1] / "fixtures" / "refactors_pyverifactu_0_20_0.json"


def _f(file: str, line: int, last: int, name: str = "f", value: int = 12) -> FunctionComplexity:
    return FunctionComplexity(file, name, line, value, last)


def _clone(*places: tuple[str, int, int]) -> Clone:
    return Clone(tuple(CloneOccurrence(f, a, b, 0, 60) for f, a, b in places))


def _changed(path: str, old: str = "100644", new: str = "100644") -> TreeChange:
    return TreeChange(path, new, old)


# The span of a hunk.


def test_a_hunk_that_adds_or_changes_lines_is_those_lines() -> None:
    assert hunk_span(4, 3) == LineSpan(4, 6)
    assert hunk_span(4, 1) == LineSpan(4, 4)


def test_a_hunk_that_only_deletes_is_the_line_before_it() -> None:
    """Deleting a whole function between `f` and `g` touches the end of `f`, not `g`."""
    assert hunk_span(9, 0) == LineSpan(9, 9)
    assert hunk_span(0, 0) == LineSpan(1, 1)


def test_a_span_overlaps_the_lines_it_shares() -> None:
    span = LineSpan(5, 8)

    assert span.overlaps(8, 12)
    assert span.overlaps(1, 5)
    assert span.overlaps(6, 7)
    assert not span.overlaps(9, 12)
    assert not span.overlaps(1, 4)


# What is asked: the functions and clones on the green's lines.


def _scope(changed: dict[str, tuple[LineSpan, ...]], *findings: Findings) -> RefactorScope:
    return refactor_scope(changed, _CODE, findings)


def test_a_function_is_named_when_the_green_changed_one_of_its_lines() -> None:
    inside, before, after = _f("src/a.py", 10, 20), _f("src/a.py", 1, 9), _f("src/a.py", 21, 30)
    elsewhere = _f("src/b.py", 10, 20)

    scope = _scope(
        {"src/a.py": (LineSpan(20, 20),)}, OverLimit(10, (inside, before, after, elsewhere))
    )

    assert scope.functions == (inside,)


def test_deleting_the_end_of_a_function_names_it_and_not_the_next_one() -> None:
    f, g = _f("src/a.py", 1, 9, "f"), _f("src/a.py", 10, 20, "g")

    scope = _scope({"src/a.py": (hunk_span(9, 0),)}, OverLimit(10, (f, g)))

    assert scope.functions == (f,)


def test_deleting_lines_inside_a_function_names_it() -> None:
    """A hunk `+12,0` deleted what came after line 12, inside `g`."""
    f, g = _f("src/a.py", 1, 9, "f"), _f("src/a.py", 10, 20, "g")

    scope = _scope({"src/a.py": (hunk_span(12, 0),)}, OverLimit(10, (f, g)))

    assert scope.functions == (g,)


def test_a_change_in_a_nested_function_names_it_and_the_one_that_holds_it() -> None:
    outer, inner = _f("src/a.py", 1, 30, "f"), _f("src/a.py", 5, 9, "f.g")

    scope = _scope({"src/a.py": (LineSpan(6, 6),)}, OverLimit(10, (outer, inner)))

    assert scope.functions == (outer, inner)


def test_a_clone_is_named_when_one_of_its_places_is_on_the_green_lines() -> None:
    mine = _clone(("src/a.py", 1, 9), ("src/b.py", 40, 48))
    same_file = _clone(("src/a.py", 50, 60), ("src/a.py", 70, 80))
    theirs = _clone(("src/c.py", 1, 9), ("src/d.py", 1, 9))

    scope = _scope(
        {"src/a.py": (LineSpan(5, 5), LineSpan(75, 75))},
        Duplication(50, 360, (mine, same_file, theirs)),
    )

    assert scope.clones == (mine, same_file)
    assert scope.files == frozenset({"src/a.py"})
    assert scope.clone_files == frozenset({"src/b.py"})
    assert scope.allowed == frozenset({"src/a.py", "src/b.py"})


def test_without_measures_nothing_is_named_and_the_files_come_from_the_diff() -> None:
    scope = _scope({"src/a.py": (), "tests/unit/test_a.py": (LineSpan(1, 3),)})

    assert scope == RefactorScope(frozenset({"src/a.py"}), frozenset())


def test_a_file_the_green_changed_with_no_lines_is_in_its_scope() -> None:
    """An empty `__init__.py` it added has no hunk, and the refactor may write its exports."""
    scope = _scope({"src/p/__init__.py": ()})

    assert out_of_scope(scope, [_changed("src/p/__init__.py")], _CODE) == []


# What the gate lets the refactor change.


def test_a_code_file_the_green_didnt_change_is_out_of_scope() -> None:
    scope = _scope({"src/a.py": (LineSpan(1, 1),)})

    changes = [_changed("src/a.py"), _changed("src/b.py"), _changed("src/c.py")]

    assert out_of_scope(scope, changes, _CODE) == ["src/b.py", "src/c.py"]


def test_new_files_and_what_isnt_code_are_never_out_of_scope() -> None:
    """F84: was `test_a_refactor_of_its_scenarios_file_and_a_new_one_is_applied` in
    `test_v0_21_0_refactor_scope.py`, a whole run; its scenario's own file is the case above."""
    scope = _scope({"src/a.py": (LineSpan(1, 1),)})

    changes = [_changed("src/nuevo.py", old="000000"), _changed("tests/unit/test_otro.py")]

    assert out_of_scope(scope, changes, _CODE) == []


def test_deleting_or_moving_a_file_the_green_didnt_change_is_out_of_scope() -> None:
    scope = _scope({"src/a.py": (LineSpan(1, 1),)})
    moved = [_changed("src/b.py", new="000000"), _changed("src/movido.py", old="000000")]

    assert out_of_scope(scope, moved, _CODE) == ["src/b.py"]


def test_moving_a_file_of_the_scenario_stays_in_scope() -> None:
    scope = _scope({"src/a.py": (LineSpan(1, 1),)})
    moved = [_changed("src/a.py", new="000000"), _changed("src/nuevo/a.py", old="000000")]

    assert out_of_scope(scope, moved, _CODE) == []


def test_the_other_side_of_a_named_clone_may_change() -> None:
    clone = _clone(("src/a.py", 1, 9), ("src/b.py", 40, 48))
    scope = _scope({"src/a.py": (LineSpan(5, 5),)}, Duplication(50, 120, (clone,)))

    assert out_of_scope(scope, [_changed("src/a.py"), _changed("src/b.py")], _CODE) == []


def test_a_clone_past_those_a_message_names_still_opens_its_file() -> None:
    """F84, B1: the checkpoint keeps every clone, so the twenty-first one counts too."""
    others = tuple(_clone((f"src/x{i}.py", 1, 9), (f"src/y{i}.py", 1, 9)) for i in range(20))
    mine = _clone(("src/a.py", 1, 9), ("src/b.py", 40, 48))
    scope = _scope({"src/a.py": (LineSpan(5, 5),)}, Duplication(50, 9999, (*others, mine)))

    assert scope.clones == (mine,)
    assert out_of_scope(scope, [_changed("src/b.py")], _CODE) == []


def test_without_code_paths_nothing_is_out_of_scope() -> None:
    scope = refactor_scope({"src/a.py": ()}, NO_CODE, ())

    assert out_of_scope(scope, [_changed("src/b.py")], NO_CODE) == []


# The 21 refactors of pyverifactu with the 0.20.0 (F84): 9 left their scenario, 12 didn't.

_LEFT = {
    "NIF-001": ["services/xml_generator.py"],
    "ALM-001": ["cli/__init__.py"],
    "CLI-001": ["clients/aeat_soap.py"],
    "CLI-002": ["services/qr_generator.py"],
    "AEAT-001": [
        "models/customer.py",
        "models/issuer.py",
        "services/xml_validator.py",
        "utils/validators.py",
    ],
    "AEAT-003": ["models/customer.py", "models/issuer.py"],
    "PRE-001": ["clients/auth.py"],
    "COR-001": ["clients/aeat_soap.py"],
    "COR-002": ["clients/soap_envelope.py", "services/chain_check.py"],
}
_ROWS: list[dict[str, Any]] = json.loads(_FIXTURE.read_text(encoding="utf-8"))
_PKG = "src/verifactu_py/"


def _row_scope(row: dict[str, Any]) -> RefactorScope:
    changed = {
        p: tuple(LineSpan(a, b) for a, b in spans) for p, spans in row["green_lines"].items()
    }
    over = OverLimit(10, tuple(_f(f, a, b, n, v) for f, n, a, b, v in row["functions"]))
    clones = tuple(_clone(*(tuple(place) for place in c)) for c in row["clones"])
    return refactor_scope(changed, _CODE, (over, Duplication(50, 1, clones)))


def _row_changes(row: dict[str, Any]) -> list[TreeChange]:
    return [TreeChange(path, new, old) for path, old, new in row["changes"]]


def test_the_table_has_every_refactor_of_the_pass() -> None:
    assert len(_ROWS) == 21
    assert set(_LEFT) <= {row["refactor"] for row in _ROWS}


@pytest.mark.parametrize("row", _ROWS, ids=[row["refactor"] for row in _ROWS])
def test_the_gate_discards_the_nine_that_left_their_scenario_and_no_other(
    row: dict[str, Any],
) -> None:
    outside = out_of_scope(_row_scope(row), _row_changes(row), _CODE)

    assert outside == [_PKG + path for path in _LEFT.get(row["refactor"], [])]


def test_enr_001_isnt_asked_for_the_old_sending_it_left_alone() -> None:
    """Its file holds the old sending; by file it would have been told to lower 3 of them."""
    [row] = [row for row in _ROWS if row["refactor"] == "ENR-001"]

    scope = _row_scope(row)

    assert scope.functions == ()
    assert _PKG + "clients/aeat_soap.py" in scope.files


@pytest.mark.parametrize("refactor", ["REG-001", "VER-001"])
def test_the_two_with_a_clone_on_their_lines_are_asked_for_it(refactor: str) -> None:
    [row] = [row for row in _ROWS if row["refactor"] == refactor]

    assert _row_scope(row).clones


# What the prompt and the discard say.


_RULE_TAIL = (
    ". Puedes crear ficheros nuevos para lo que saques de ellos, y los tests unitarios pueden "
    "seguir al código que muevas. Modificar, mover o borrar cualquier otro fichero de código que "
    "ya exista descarta el refactor. Si un cambio te obligaría a tocar otro fichero de código, por "
    "ejemplo a quien importa lo que mueves, no hagas ese cambio."
)


def test_the_rule_names_the_files_of_the_scenario_and_of_its_clones() -> None:
    clone = _clone(("src/a.py", 1, 9), ("src/c.py", 40, 48), ("src/b.py", 1, 9))
    scope = _scope({"src/z.py": (), "src/a.py": (LineSpan(5, 5),)}, Duplication(50, 1, (clone,)))

    assert scope_rule(scope) == (
        "- Este refactor mejora lo que cambió el escenario. De código solo puedes modificar los "
        "ficheros que cambió el escenario (src/a.py, src/z.py), y los que comparten con ellos un "
        "clon de los que se nombran abajo (src/b.py, src/c.py)" + _RULE_TAIL
    )


def test_the_rule_says_when_the_scenario_changed_no_code() -> None:
    assert scope_rule(_scope({"tests/unit/test_a.py": ()})) == (
        "- Este refactor mejora lo que cambió el escenario. De código solo puedes modificar "
        "ninguno de los que ya existen, porque el escenario no cambió ningún fichero de código"
        + _RULE_TAIL
    )


def test_the_discard_names_what_it_changed_and_what_it_may() -> None:
    scope = _scope({"src/b.py": (), "src/a.py": ()})

    reason = out_of_scope_reason(["src/c.py", "src/d.py"], scope)

    assert reason == (
        "El refactor cambia ficheros de código que este escenario no cambió: src/c.py, src/d.py. "
        "De código solo puede cambiar los que ya existen entre estos: src/a.py, src/b.py; y crear "
        "ficheros nuevos."
    )
    assert "entre estos: ninguno;" in out_of_scope_reason(["src/b.py"], _scope({}))


@pytest.mark.parametrize(
    ("functions", "clones", "text"),
    [
        (0, 0, ""),
        (1, 0, "hay 1 función por encima del límite: no"),
        (2, 0, "hay 2 funciones por encima del límite: no"),
        (0, 1, "hay 1 clon: no"),
        (0, 2, "hay 2 clones: no"),
        (2, 3, "hay 2 funciones por encima del límite y 3 clones: no"),
    ],
)
def test_what_is_outside_is_counted_in_one_line(functions: int, clones: int, text: str) -> None:
    expected = f"Fuera de lo que cambió este escenario {text} son de este refactor." if text else ""

    assert outside_scope_text(functions, clones) == expected


# Where the code is, against what the agent may write.


def test_code_paths_must_reach_what_the_agent_may_write() -> None:
    assert code_paths_problem(("src/",), ("src/", "tests/unit/")) is None
    assert code_paths_problem(("src/",), ("src/paquete/",)) is None
    assert code_paths_problem(("src/paquete/",), ("src/",)) is None
    assert code_paths_problem(("lib/", "src/"), ("src/",)) is None
    assert code_paths_problem(("src/", "lib/"), ("lib/x/",)) is None
    assert code_paths_problem(("src/", "lib/"), ("lib/", "tests/unit/")) is None
    assert code_paths_problem(("src/", "app/"), ("lib/", "tests/unit/")) == (
        "paths.writable (lib/, tests/unit/) no incluye ninguna ruta de código "
        "(src/, app/): la puerta L0-alcance del refactor no comprobaría nada. Añade a "
        "paths.writable la ruta donde está el código."
    )
    assert code_paths_problem((), ("src/",)) == (
        "ni el perfil ni lictor.json declaran code_paths: la puerta L0-alcance no sabría qué "
        "es código. Escribe en lictor.json code_paths con las rutas de código."
    )


def test_what_the_project_excludes_from_its_code_paths_isnt_code() -> None:
    code = CodePaths(("iva/", "main.go"), ("*_test.go",))

    assert code.holds("iva/iva.go")
    assert code.holds("main.go")
    assert not code.holds("iva/iva_test.go")
    assert not code.holds("acceptance/x.go")
    assert not NO_CODE.holds("iva/iva.go")


def test_a_test_beside_the_code_may_follow_it_when_excluded() -> None:
    code = CodePaths(("iva/",), ("*_test.go",))
    scope = refactor_scope({"iva/iva.go": ()}, code, ())
    changes = [_changed("iva/iva.go"), _changed("iva/otro_test.go")]

    assert out_of_scope(scope, changes, code) == []
    assert out_of_scope(scope, changes, CodePaths(("iva/",))) == ["iva/otro_test.go"]
    assert refactor_scope({"iva/iva_test.go": ()}, code, ()).files == frozenset()


def test_what_is_outside_counts_every_measure_less_what_the_scope_names() -> None:
    near, far = _f("src/a.py", 1, 9, "f"), _f("src/b.py", 1, 9, "g")
    mine, theirs = _clone(("src/a.py", 1, 9), ("src/c.py", 1, 9)), _clone(("src/d.py", 1, 9))
    findings: list[Findings] = [
        OverLimit(10, (near, far)),
        OverLimit(5, (far,)),
        Duplication(50, 1, (mine, theirs)),
    ]
    scope = refactor_scope({"src/a.py": (LineSpan(3, 3),)}, _CODE, findings)

    assert scope.functions_of(OverLimit(10, (far, near))) == [near]
    assert scope.functions_of(None) == []
    assert scope.clones_of(Duplication(50, 1, (theirs, mine))) == [mine]
    assert scope.clones_of(None) == []
    assert outside_scope(findings, scope) == (
        "Fuera de lo que cambió este escenario hay 2 funciones por encima del límite y 1 clon: no "
        "son de este refactor."
    )
    assert outside_scope([], RefactorScope(frozenset(), frozenset())) == ""


def test_an_exclusion_that_leaves_no_code_is_named() -> None:
    files = ["go.mod", "iva/iva.go", "iva/iva_test.go", "acceptance/x_test.go"]

    assert excluded_everything(files, CodePaths(("iva/",), ("*_test.go",))) is None
    assert excluded_everything(files, CodePaths(("iva/",))) is None
    assert excluded_everything([], CodePaths(("iva/",), ("*",))) is None
    assert excluded_everything(["go.mod"], CodePaths(("iva/",), ("*",))) is None
    problem = excluded_everything(files, CodePaths(("iva/", "cmd/"), ("*.go", "x")))
    assert problem == (
        "code_exclude (*.go, x) excluye todos los ficheros de code_paths (iva/, cmd/): la "
        "puerta L0-alcance del refactor no comprobaría nada. Deja en code_exclude solo lo que no "
        "es código, como los tests junto a él (*_test.go); si ahí solo hay tests todavía, quita "
        "code_exclude hasta que haya código."
    )


# Whether there is anything to ask (amendment of 0.31.0 of ADR-0010).

_COMPLEXITY = CommandControl("complexity", "L1", "medir", "complexity", mode="measure", limit=10)
_DUPLICATION = CommandControl("duplication", "L1", "medir", "duplication", mode="measure")
_MEASURED: dict[str, Measure] = {
    "complexity": Measure(findings=OverLimit(10)),
    "duplication": Measure(findings=Duplication(50, 0)),
}


def test_without_controls_of_the_code_there_is_nothing_that_measures() -> None:
    scope = _scope({"src/a.py": (LineSpan(1, 5),)}, OverLimit(10, (_f("src/a.py", 1, 5),)))

    assert refactor_need(scope, _MEASURED, ()) == "no_controls"
    assert skip_reason("no_controls") == "no_measures"


def test_a_control_of_the_code_that_left_no_findings_is_unmeasured() -> None:
    """It fell, or its report wasn't valid: nobody knows there is nothing to do."""
    scope = _scope({"src/a.py": (LineSpan(1, 5),)})
    no_findings = {**_MEASURED, "duplication": Measure(misses=())}

    assert refactor_need(scope, no_findings, (_COMPLEXITY, _DUPLICATION)) == "unmeasured"
    missing = {"complexity": _MEASURED["complexity"]}
    assert refactor_need(scope, missing, (_COMPLEXITY, _DUPLICATION)) == "unmeasured"
    assert skip_reason("unmeasured") is None


def test_everything_measured_and_nothing_named_is_nothing() -> None:
    scope = _scope({"src/a.py": (LineSpan(1, 5),)}, OverLimit(10), Duplication(50, 0))

    assert refactor_need(scope, _MEASURED, (_COMPLEXITY, _DUPLICATION)) == "nothing"
    assert skip_reason("nothing") == "no_findings"


def test_a_function_named_is_asked() -> None:
    over = OverLimit(10, (_f("src/a.py", 1, 5),))
    scope = _scope({"src/a.py": (LineSpan(2, 2),)}, over)
    measured = {**_MEASURED, "complexity": Measure(findings=over)}

    assert refactor_need(scope, measured, (_COMPLEXITY, _DUPLICATION)) == "asked"
    assert skip_reason("asked") is None


def test_a_clone_named_is_asked() -> None:
    duplication = Duplication(50, 120, (_clone(("src/a.py", 1, 5), ("src/b.py", 1, 5)),))
    scope = _scope({"src/a.py": (LineSpan(2, 2),)}, duplication)
    measured = {**_MEASURED, "duplication": Measure(findings=duplication)}

    assert refactor_need(scope, measured, (_COMPLEXITY, _DUPLICATION)) == "asked"


def test_findings_only_outside_the_scope_are_nothing_and_are_counted() -> None:
    over = OverLimit(10, (_f("src/b.py", 1, 5), _f("src/c.py", 1, 5)))
    duplication = Duplication(50, 120, (_clone(("src/b.py", 1, 5), ("src/c.py", 1, 5)),))
    scope = _scope({"src/a.py": (LineSpan(2, 2),)}, over, duplication)
    measured = {"complexity": Measure(findings=over), "duplication": Measure(findings=duplication)}

    assert refactor_need(scope, measured, (_COMPLEXITY, _DUPLICATION)) == "nothing"
    assert outside_counts([over, duplication], scope) == Outside(2, 1)


# Dead modules and scratch names (0.36.0).

_STRUCTURE = CommandControl("structure", "L1", "medir", "structure", mode="measure")
_SHADOWED = DeadModule("src/app/adapters.py", "shadowed", "src/app/adapters/__init__.py")
_EMPTY = DeadModule("src/app/vacio.py", "empty")


def test_a_module_shadowed_by_a_package_the_green_touched_may_only_be_deleted() -> None:
    """GAT-001: the green wrote `adapters/`, and left `adapters.py` beside it (aip §6.1)."""
    structure = Structure((_SHADOWED, _EMPTY))
    scope = refactor_scope({"src/app/adapters/http.py": (LineSpan(1, 9),)}, _CODE, [structure])

    assert scope.modules == (_SHADOWED,)
    assert scope.deletable == frozenset({"src/app/adapters.py"})
    deleted = TreeChange("src/app/adapters.py", "000000", "100644")
    edited = _changed("src/app/adapters.py")
    assert out_of_scope(scope, [deleted], _CODE) == []
    assert out_of_scope(scope, [edited], _CODE) == ["src/app/adapters.py"]
    assert "borrar sin editarlos: src/app/adapters.py" in out_of_scope_reason(["x"], scope)
    assert "(src/app/adapters.py) solo puedes borrarlos, no editarlos" in scope_rule(scope)


def test_a_dead_module_the_green_changed_is_named_and_may_be_edited() -> None:
    scope = refactor_scope({"src/app/vacio.py": (LineSpan(1, 1),)}, _CODE, [Structure((_EMPTY,))])

    assert scope.modules == (_EMPTY,)
    assert scope.deletable == frozenset()
    measured = {**_MEASURED, "structure": Measure(findings=Structure((_EMPTY,)))}
    assert refactor_need(scope, measured, (_COMPLEXITY, _DUPLICATION, _STRUCTURE)) == "asked"


def test_a_scratch_name_the_change_added_is_asked_even_with_no_control() -> None:
    scope = refactor_scope(
        {"tests/test_tmp_probe.py": (LineSpan(1, 3),)},
        _CODE,
        [],
        scratch=["tests/test_tmp_probe.py"],
    )

    assert scope.scratch == ("tests/test_tmp_probe.py",)
    assert refactor_need(scope, {}, ()) == "asked"


def test_every_finding_gets_its_id_in_the_prompts_order() -> None:
    over = OverLimit(10, (_f("src/app/a.py", 1, 5, "g", 14), _f("src/app/a.py", 8, 9, "g", 11)))
    duplication = Duplication(50, 120, (_clone(("src/app/a.py", 1, 5), ("src/b.py", 1, 5)),))
    structure = Structure((_SHADOWED,))
    changed = {"src/app/a.py": (LineSpan(1, 9),), "src/app/adapters/x.py": (LineSpan(1, 1),)}
    scope = refactor_scope(changed, _CODE, [over, duplication, structure], scratch=["src/tmp.py"])
    measures = {
        "complexity": Measure(findings=over),
        "duplication": Measure(findings=duplication),
        "structure": Measure(findings=structure),
    }

    found = scope_findings(scope, measures)

    assert [i for i, _ in found] == ["C1", "C2", "D1", "M1", "N1"]
    assert [f.key for _, f in found] == [
        "src/app/a.py::g@1",
        "src/app/a.py::g@8",
        "clon:src/app/a.py,src/b.py",
        "src/app/adapters.py",
        "src/tmp.py",
    ]
    assert found[0][1].amount == "14 (límite 10)"
    assert (found[3][1].path, found[3][1].kind, found[3][1].control) == (
        "src/app/adapters.py",
        "shadowed",
        "structure",
    )
    assert found[4][1] == OpenFinding("scratch", None, "src/tmp.py", "src/tmp.py", "src/tmp.py")


def test_a_function_key_has_its_line_only_when_its_name_repeats() -> None:
    one, other = _f("src/a.py", 1, 5, "f"), _f("src/a.py", 8, 9, "g")

    assert function_key(one, [one, other]) == "src/a.py::f"
    clone = _clone(("src/b.py", 1, 5), ("src/a.py", 1, 5))
    assert clone_key(clone, [clone]) == "clon:src/a.py,src/b.py"


def test_two_clone_families_between_the_same_files_get_their_own_id_and_key() -> None:
    """Keyed by their files alone, both showed as `D2` and `D1` never appeared."""
    first = _clone(("src/a.py", 1, 5), ("src/b.py", 1, 5))
    second = _clone(("src/a.py", 20, 30), ("src/b.py", 40, 50))
    other = _clone(("src/a.py", 60, 70), ("src/c.py", 1, 9))
    duplication = Duplication(50, 300, (first, second, other))
    changed = {"src/a.py": (LineSpan(1, 70),)}
    scope = refactor_scope(changed, _CODE, [duplication])

    found = scope_findings(scope, {"duplication": Measure(findings=duplication)})

    assert [(i, f.key) for i, f in found] == [
        ("D1", "clon:src/a.py,src/b.py@src/a.py:1"),
        ("D2", "clon:src/a.py,src/b.py@src/a.py:20"),
        ("D3", "clon:src/a.py,src/c.py"),
    ]
    assert [(f.path, f.line, f.end_line, f.control) for _, f in found] == [
        ("src/a.py", 1, 5, "duplication"),
        ("src/a.py", 20, 30, "duplication"),
        ("src/a.py", 60, 70, "duplication"),
    ]
    assert found[0][1].subject == clone_line(first)
    assert found[0][1].kind == "duplication"


def test_a_function_finding_says_where_what_and_by_how_much() -> None:
    over = OverLimit(10, (_f("src/a.py", 3, 20, "f", 14),))
    scope = refactor_scope({"src/a.py": (LineSpan(4, 4),)}, _CODE, [over])

    [(label, found)] = scope_findings(scope, {"cx": Measure(findings=over)})

    assert label == "C1"
    assert found == OpenFinding(
        "complexity", "cx", "src/a.py", "`f`", "src/a.py::f", 3, 20, "14 (límite 10)"
    )


def test_a_finding_belongs_to_the_control_whose_measure_holds_it() -> None:
    over = OverLimit(10, (_f("src/a.py", 3, 20, "f", 14),))
    structure = Structure((_EMPTY,))
    changed = {"src/a.py": (LineSpan(4, 4),), "src/app/vacio.py": ()}
    scope = refactor_scope(changed, _CODE, [over, structure])
    measures = {
        "lint": Measure(),
        "estructura": Measure(findings=structure),
        "cx": Measure(findings=over),
    }

    found = scope_findings(scope, measures)

    assert [(i, f.control, f.kind, f.key) for i, f in found] == [
        ("C1", "cx", "complexity", "src/a.py::f"),
        ("M1", "estructura", "empty", "src/app/vacio.py"),
    ]
    assert found[1][1].subject == "src/app/vacio.py: no tiene código, solo su docstring"


def test_a_module_whose_package_the_change_didnt_touch_is_neither_named_nor_deletable() -> None:
    """The package's own prefix, not its parent's: a change elsewhere under `src/app/` doesn't
    open a shadowed module to deletion."""
    structure = Structure((_SHADOWED,))
    changed = {"src/app/otro.py": (LineSpan(1, 2),), "src/app/adapters.pyx": ()}

    scope = refactor_scope(changed, _CODE, [structure])

    assert scope.modules == ()
    assert scope.deletable == frozenset()
    deleted = TreeChange("src/app/adapters.py", "000000", "100644")
    assert out_of_scope(scope, [deleted], _CODE) == ["src/app/adapters.py"]


def test_an_empty_module_the_change_didnt_touch_is_not_named() -> None:
    scope = refactor_scope({"src/app/otro.py": ()}, _CODE, [Structure((_EMPTY,))])

    assert scope.modules == ()
