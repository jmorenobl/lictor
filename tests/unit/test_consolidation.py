"""The consolidation of the work's design at the end of the run (0.36.0, ADR-0010, point 3)."""

import pytest

from lictor.domain.code_measures import WORK_SUBJECT, outside_text
from lictor.domain.complexity import OverLimit
from lictor.domain.consolidation import (
    BUDGET_STOP_TEXT,
    CONSOLIDATION_SUBJECT,
    ConsolidationRecord,
    applied_stop,
    closed_any,
    closed_text,
    consolidation_lines,
    consolidation_rule,
    consolidation_scope,
    consolidation_stop,
    green_target,
    is_stop,
    outcome_text,
    previous_failure_text,
    run_consolidation,
    run_target,
    stop_line,
    stop_text,
    told_record,
    told_stop,
    work_since,
)
from lictor.domain.duplication import Duplication
from lictor.domain.line_span import LineSpan
from lictor.domain.model import TreeChange
from lictor.domain.open_findings import OpenFinding
from lictor.domain.refactor import refactor_subject
from lictor.domain.refactor_scope import (
    CodePaths,
    RefactorNeed,
    RefactorScope,
    out_of_scope,
    out_of_scope_reason,
    refactor_scope,
)
from lictor.domain.reports import Clone, CloneOccurrence, DeadModule, FunctionComplexity
from lictor.domain.rewritten import Rewritten
from lictor.domain.structure import Structure

_CODE = CodePaths(("src/",))


def _f(file: str, line: int, last: int, name: str = "f") -> FunctionComplexity:
    return FunctionComplexity(file, name, line, 12, last)


def _clone(*places: tuple[str, int, int]) -> Clone:
    return Clone(tuple(CloneOccurrence(f, a, b, 0, 60) for f, a, b in places))


def _finding(key: str) -> OpenFinding:
    return OpenFinding("complexity", "complexity", "src/a.py", "`f`", key)


# The target: what a refactor's verification is about.


def test_a_greens_target_is_its_commit_with_the_refactor_subject_and_trailers() -> None:
    target = green_target("run-1", "IVA-001", "green", "parent")

    assert (target.base, target.head) == ("parent", "green")
    assert target.subject == refactor_subject("IVA-001")
    assert target.trailer_map == {"Lictor-Run": "run-1", "Lictor-Refactor-Of": "green"}
    assert not target.whole_run
    assert target.step == "refactor-verify"


def test_the_consolidations_target_is_the_work_since_its_base() -> None:
    target = run_target("run-1", 2, "base", "head")

    assert (target.base, target.head) == ("base", "head")
    assert target.subject == CONSOLIDATION_SUBJECT
    assert target.trailer_map == {"Lictor-Run": "run-1", "Lictor-Consolidation": "2"}
    assert "Scenario" not in target.trailer_map
    assert "Lictor-Refactor-Of" not in target.trailer_map
    assert target.whole_run
    assert target.step == "verify"


# The scope: the files holding a finding of the work, and the other places of their clones.


def test_the_scope_is_the_files_holding_a_finding_not_every_file_of_the_work() -> None:
    changed = {
        "src/a.py": (LineSpan(10, 12),),
        "src/b.py": (LineSpan(1, 3),),
        "src/quiet.py": (LineSpan(1, 50),),
    }
    over = OverLimit(10, (_f("src/a.py", 5, 20),))
    clones = Duplication(50, 120, (_clone(("src/b.py", 1, 9), ("src/old.py", 40, 48)),))

    scope = consolidation_scope(refactor_scope(changed, _CODE, [over, clones]), _CODE)

    assert scope.files == frozenset({"src/a.py"})
    assert scope.clone_files == frozenset({"src/b.py", "src/old.py"})
    assert "src/quiet.py" not in scope.allowed


def test_a_clone_of_the_work_opens_every_place_but_a_clone_it_never_touched_none() -> None:
    changed = {"src/a.py": (LineSpan(10, 12),)}
    touched = _clone(("src/a.py", 10, 20), ("src/b.py", 1, 9))
    untouched = _clone(("src/c.py", 1, 9), ("src/d.py", 1, 9))

    scope = consolidation_scope(
        refactor_scope(changed, _CODE, [Duplication(50, 240, (touched, untouched))]), _CODE
    )

    assert scope.clones == (touched,)
    assert scope.allowed == frozenset({"src/a.py", "src/b.py"})


def test_an_empty_module_and_a_scratch_file_are_editable_a_shadowed_one_only_deletable() -> None:
    empty = DeadModule("src/pkg/empty.py", "empty")
    shadowed = DeadModule("src/pkg.py", "shadowed", "src/pkg/__init__.py")
    changed = {"src/pkg/empty.py": (), "src/pkg/__init__.py": (LineSpan(1, 1),)}
    added = ["src/tmp_probe.py", "tests/test_tmp.py"]

    scope = consolidation_scope(
        refactor_scope(changed, _CODE, [Structure((empty, shadowed))], added), _CODE
    )

    assert scope.files == frozenset({"src/pkg/empty.py", "src/tmp_probe.py"})
    assert scope.deletable == frozenset({"src/pkg.py"})
    edit = TreeChange("src/pkg.py", "100644", "100644")
    delete = TreeChange("src/pkg.py", "000000", "100644")
    assert out_of_scope(scope, [edit], _CODE) == ["src/pkg.py"]
    assert out_of_scope(scope, [delete], _CODE) == []


def test_a_new_file_is_always_allowed_and_an_old_one_outside_is_not() -> None:
    changed = {"src/a.py": (LineSpan(10, 12),)}
    scope = consolidation_scope(
        refactor_scope(changed, _CODE, [OverLimit(10, (_f("src/a.py", 5, 20),))]), _CODE
    )
    new = TreeChange("src/helpers.py", "100644", "000000")
    old = TreeChange("src/other.py", "100644", "100644")

    assert out_of_scope(scope, [new, old], _CODE) == ["src/other.py"]


# When it stops.


@pytest.mark.parametrize(
    ("need", "attempt", "over", "expected"),
    [
        ("nothing", 0, False, "nothing"),
        ("nothing", 2, True, "nothing"),
        ("no_controls", 0, False, "no_measures"),
        ("unmeasured", 0, False, "unmeasured"),
        ("asked", 0, False, None),
        ("asked", 1, False, None),
        ("asked", 2, False, "spent"),
        ("asked", 2, True, "spent"),
        ("asked", 1, True, "budget"),
    ],
)
def test_the_consolidation_stops_with_nothing_open_unmeasured_spent_or_past_budget(
    need: RefactorNeed, attempt: int, over: bool, expected: str | None
) -> None:
    assert consolidation_stop(need, attempt=attempt, attempts=2, over_budget=over) == expected


def test_no_attempts_means_no_call() -> None:
    assert consolidation_stop("asked", attempt=0, attempts=0, over_budget=False) == "spent"


def test_an_attempt_closed_something_only_if_a_key_it_was_asked_is_gone() -> None:
    asked = (_finding("a::f"), _finding("a::g"))

    assert closed_any(asked, (_finding("a::g"),))
    assert closed_any(asked, ())
    assert not closed_any(asked, asked)
    assert not closed_any(asked, (*asked, _finding("a::h")))
    assert not closed_any((), ())


def test_an_applied_attempt_is_the_last_if_it_closed_nothing_or_nothing_measured_it() -> None:
    asked = (_finding("a::f"), _finding("a::g"))

    assert applied_stop(asked, (_finding("a::g"),)) is None
    assert applied_stop(asked, asked) == "closed_none"
    assert applied_stop((), ()) == "closed_none"
    # What stays open couldn't be read: nothing claims it closed none (Fable's review of P3b).
    assert applied_stop(asked, None) == "closed_unmeasured"
    assert applied_stop((), None) == "closed_unmeasured"


def test_a_stop_is_one_of_the_reasons_and_an_attempt_outcome_is_not() -> None:
    stops = ("nothing", "spent", "closed_none", "closed_unmeasured", "unchanged", "budget")
    for stop in (*stops, "unmeasured", "no_measures"):
        assert is_stop(stop)
    for going_on in (None, "applied", "discarded", 3):
        assert not is_stop(going_on)


def test_a_stop_before_any_attempt_is_told_only_for_the_budget() -> None:
    assert not told_stop("nothing", 0)
    assert not told_stop("no_measures", 0)
    assert told_stop("budget", 0)
    assert told_stop("spent", 2)
    assert told_stop("nothing", 1)


def test_the_last_line_says_only_that_the_budget_stopped_it() -> None:
    assert stop_line("budget") == BUDGET_STOP_TEXT == "Consolidación detenida por presupuesto."
    assert stop_line("spent") == ""
    assert stop_line(None) == ""


def test_stops_and_outcomes_have_words() -> None:
    assert stop_text("closed_none") == "el último intento aplicado no cerró ningún hallazgo"
    assert stop_text("closed_unmeasured") == (
        "no se pudo medir lo que cerró el último intento aplicado"
    )
    assert stop_text("otro") == "otro"
    assert outcome_text("applied") == "aplicado"
    assert outcome_text("discarded") == "descartado"
    assert outcome_text("x") == "x"


# What is told.


def test_the_record_keeps_what_was_asked_and_what_stays_open() -> None:
    asked = (_finding("a::f"),)
    record = ConsolidationRecord(
        1,
        "applied",
        commit="c1",
        asked=asked,
        open=(),
        declared={"C1": "motivo"},
        collateral=("IVA-002",),
    )

    data = record.data()

    assert data["phase"] == "consolidation"
    assert data["outcome"] == "applied"
    assert data["asked"] == [asked[0].record()]
    assert data["open"] == []
    assert data["declared"] == {"C1": "motivo"}
    assert data["collateral"] == ["IVA-002"]
    assert data["rewritten"] is None
    assert ConsolidationRecord(2, "stopped", stopped="budget", open=None).data()["open"] is None


def test_the_rule_names_the_files_it_may_change_and_those_it_may_only_delete() -> None:
    shadowed = DeadModule("src/pkg.py", "shadowed", "src/pkg/__init__.py")
    changed = {"src/a.py": (LineSpan(10, 12),), "src/pkg/__init__.py": (LineSpan(1, 1),)}
    over = OverLimit(10, (_f("src/a.py", 5, 20),))
    scope = consolidation_scope(
        refactor_scope(changed, _CODE, [over, Structure((shadowed,))]), _CODE
    )

    rule = consolidation_rule(scope)

    assert "(src/a.py)" in rule
    assert "(src/pkg.py) solo puedes borrarlos" in rule
    assert "descarta la consolidación" in rule


def test_what_is_outside_the_work_is_counted_never_named() -> None:
    assert outside_text(0, 0, WORK_SUBJECT) == ""
    assert outside_text(1, 2, WORK_SUBJECT) == (
        "Fuera de lo que escribió el trabajo hay 1 función por encima del límite y 2 clones: "
        "no son de esta tarea."
    )
    assert "3 funciones" in outside_text(3, 0, WORK_SUBJECT)
    assert "1 clon:" in outside_text(0, 1, WORK_SUBJECT)


def test_the_work_is_named_by_its_reference_or_its_base() -> None:
    assert work_since("main", "a" * 40) == "desde `main`"
    assert work_since(None, "a" * 40) == f"desde `{'a' * 12}`"


def test_the_next_attempt_hears_why_the_previous_was_discarded() -> None:
    assert previous_failure_text(None) == ""
    text = previous_failure_text({"failed_at": "L0-alcance", "error": "fuera del alcance"})
    assert text.startswith("El intento anterior se descartó en L0-alcance:\nfuera del alcance")
    assert "desde HEAD" in text
    assert "en la verificación." in previous_failure_text({"error": ""})


# What `report.md` says of each attempt (`consolidation_lines`).

_REWRITTEN = Rewritten(prior={"src/a.py": (LineSpan(1, 2),)}, base="b" * 40).record()


def _data(**fields: object) -> dict[str, object]:
    return {"attempt": 1, **fields}


@pytest.mark.parametrize(
    ("data", "first"),
    [
        (
            _data(
                outcome="applied",
                commit="c" * 40,
                asked=[_finding("a").record(), _finding("b").record()],
                open=[_finding("b").record()],
            ),
            "- Intento 1: aplicado en `cccccccccccc`; cerró 1 de 2; 1 queda abierto.",
        ),
        (
            _data(outcome="applied", asked=[_finding("a").record()], open=[]),
            "- Intento 1: aplicado; cerró 1 de 1; 0 quedan abiertos.",
        ),
        (
            _data(outcome="applied", commit="c" * 40, asked=[_finding("a").record()], open=None),
            "- Intento 1: aplicado en `cccccccccccc`; lo que queda, sin medir.",
        ),
        (
            _data(
                outcome="applied",
                stopped="closed_none",
                asked=[_finding("a").record()],
                open=[_finding("a").record()],
            ),
            "- Intento 1: aplicado; cerró 0 de 1; 1 queda abierto; no cerró ninguno, y fue el "
            "último.",
        ),
        (
            _data(outcome="applied", asked=[], open=None, open_error="OSError: git"),
            "- Intento 1: aplicado; lo que queda, sin medir (OSError: git).",
        ),
        (
            _data(
                outcome="applied",
                stopped="closed_unmeasured",
                asked=[],
                open=None,
                open_error="OSError: git",
            ),
            "- Intento 1: aplicado; lo que queda, sin medir (OSError: git); fue el último, "
            "porque no se pudo medir lo que cerró.",
        ),
        (
            _data(outcome="discarded", failed_at="L0-alcance"),
            "- Intento 1: descartado (L0-alcance).",
        ),
        (_data(outcome="discarded"), "- Intento 1: descartado."),
        (_data(outcome="unchanged"), "- Intento 1: sin cambios."),
        (_data(outcome="stopped", stopped="spent"), "- Terminada: intentos agotados."),
    ],
)
def test_the_report_tells_each_attempt_and_why_it_stopped(
    data: dict[str, object], first: str
) -> None:
    assert consolidation_lines(data)[0] == first


def test_an_applied_attempt_names_what_it_rewrote_of_earlier_code() -> None:
    lines = consolidation_lines(_data(outcome="applied", asked=[], open=[], rewritten=_REWRITTEN))

    assert len(lines) > 1
    assert any("src/a.py" in line for line in lines[1:])


def test_what_stays_open_is_never_counted_against_what_was_asked() -> None:
    """New findings may appear: «quedan» counts them apart, never «N de M» with N > M."""
    left = [_finding("b"), _finding("c"), _finding("d")]

    assert closed_text([_finding("a")], left) == "cerró 1 de 1; 3 quedan abiertos"


def test_a_consolidation_out_of_its_scope_is_told_of_the_work() -> None:
    scope = consolidation_scope(refactor_scope({}, _CODE, []), _CODE)

    reason = out_of_scope_reason(["src/x.py"], scope, WORK_SUBJECT)

    assert reason.startswith(
        "La consolidación cambia ficheros de código sin ningún hallazgo del trabajo: src/x.py."
    )


def test_the_rule_names_every_file_by_its_kind_in_order() -> None:
    scope = RefactorScope(
        files=frozenset({"src/b.py", "src/a.py"}),
        clone_files=frozenset({"src/d.py", "src/c.py"}),
        modules=(DeadModule("src/f.py", "shadowed"), DeadModule("src/e.py", "shadowed")),
    )

    assert consolidation_rule(scope) == (
        "- Esta consolidación cierra lo que el trabajo dejó abierto. De código solo puedes "
        "modificar los ficheros con un hallazgo de los que se nombran abajo (src/a.py, src/b.py), "
        "y los que comparten con ellos un clon de los que se nombran abajo (src/c.py, src/d.py). "
        "Los módulos tapados que se nombran abajo (src/e.py, src/f.py) solo puedes borrarlos, no "
        "editarlos. Puedes crear ficheros nuevos para lo que saques de ellos, y los tests "
        "unitarios pueden seguir al código que muevas. Modificar, mover o borrar cualquier otro "
        "fichero de código que ya exista descarta la consolidación. Si un cambio te obligaría a "
        "tocar otro fichero de código, por ejemplo a quien importa lo que mueves, no hagas ese "
        "cambio."
    )
    assert consolidation_rule(RefactorScope(frozenset(), frozenset())).startswith(
        "- Esta consolidación cierra lo que el trabajo dejó abierto. De código solo puedes "
        "modificar los ficheros con un hallazgo de los que se nombran abajo (ninguno). Puedes "
    )


def test_the_next_attempt_hears_the_whole_reason() -> None:
    assert previous_failure_text({"failed_at": "L1", "error": "x"}) == (
        "El intento anterior se descartó en L1:\nx\nEmpiezas de nuevo desde HEAD: no repitas lo "
        "que lo hizo fallar."
    )


def test_the_record_keeps_each_field_by_its_name() -> None:
    data = ConsolidationRecord(3, "discarded", failed_at="L0-alcance", commit="c").data()

    assert (data["attempt"], data["failed_at"], data["commit"]) == (3, "L0-alcance", "c")
    assert "open_error" not in data
    assert ConsolidationRecord(1, "applied", open_error="e").data()["open_error"] == "e"


# What the terminal and the report tell, and what `run.finished` says (0.38.2, H8 of P7)


@pytest.mark.parametrize(
    ("data", "told"),
    [
        ({"outcome": "stopped", "stopped": "nothing", "attempt": 0}, False),
        ({"outcome": "stopped", "stopped": "no_measures", "attempt": 0}, False),
        ({"outcome": "stopped", "stopped": "unmeasured", "attempt": 0}, False),
        ({"outcome": "stopped", "stopped": "budget", "attempt": 0}, True),
        ({"outcome": "stopped", "stopped": "nothing", "attempt": 1}, True),
        ({"outcome": "stopped", "stopped": "spent", "attempt": 2}, True),
        ({"outcome": "stopped", "stopped": "nothing", "attempt": "1"}, False),
        ({"outcome": "stopped", "stopped": "nothing"}, False),
        ({"outcome": "applied", "attempt": 1}, True),
        ({"outcome": "discarded", "attempt": 1}, True),
        ({"outcome": "unchanged", "attempt": 2, "stopped": "unchanged"}, True),
        ({"attempt": 0}, True),
    ],
)
def test_a_stop_before_any_attempt_is_recorded_and_told_only_for_the_budget(
    data: dict[str, object], told: bool
) -> None:
    """The journal keeps every stop; the terminal and the report say nothing of a consolidation
    the run never needed."""
    assert told_record(data) is told


@pytest.mark.parametrize(
    ("outcome", "on", "said"),
    [
        ("nothing", True, "nothing"),
        ("no_measures", True, "no_measures"),
        ("unmeasured", True, "unmeasured"),
        ("spent", True, "spent"),
        ("budget", True, "budget"),
        ("closed_none", True, "done"),
        ("closed_unmeasured", True, "done"),
        ("unchanged", True, "done"),
        (None, True, "not_reached"),
        ("applied", True, "not_reached"),
        ("discarded", True, "not_reached"),
        ("nothing", False, "off"),
        (None, False, "off"),
    ],
)
def test_the_runs_end_says_how_the_consolidation_ended(
    outcome: object, on: bool, said: str
) -> None:
    assert run_consolidation(outcome, on=on) == said
