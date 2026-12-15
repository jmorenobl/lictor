"""The refactor after each implemented green (ADR-0010): how it ends, and what it may not lower."""

from dataclasses import replace

import pytest

from lictor.domain.complexity import OverLimit
from lictor.domain.controls import CommandControl, ReaderControl
from lictor.domain.duplication import Duplication
from lictor.domain.model import (
    AgentSignal,
    AgentStatus,
    CoverageScore,
    MutationScore,
    TestCaseResult,
)
from lictor.domain.refactor import (
    NOTHING_ADDED,
    NOTHING_OUTSIDE,
    SKIPPED_TEXT,
    Added,
    Measure,
    Outside,
    RefactorRecord,
    complexity_misses,
    discards_text,
    guards_tests,
    measures_from_record,
    measures_record,
    oracle_measures,
    refactor_additions,
    refactor_regressions,
    refactor_subject,
    regression_reason,
    score_misses,
    settled_without_verifying,
    skip_reason_of,
    structure_misses,
    unit_tests_rule,
)
from lictor.domain.reports import (
    Clone,
    CloneOccurrence,
    CodeFile,
    ComplexityReport,
    CoverageReport,
    DeadModule,
    DuplicationReport,
    FunctionComplexity,
    JUnitReport,
    StructureReport,
)
from lictor.domain.results import (
    CommandEntry,
    Executed,
    Judged,
    NotExecuted,
    Ran,
    Read,
    ReaderEntry,
    Skipped,
    Unjudged,
)
from lictor.domain.structure import Structure
from lictor.domain.verdicts import Execution, Failed, Passed

_RAN = Ran(("cmd",), Execution(0, 60), "log")
_UNIT = CommandControl(id="unit", level="L2", run="u {out}", report="junit", mode="block")
_LINT = CommandControl(id="lint", level="L1", run="l", report="exit-code", mode="block")
_COV = ReaderControl(id="coverage", level="L2", reads="unit", adds="--cov", mode="measure")
_PASS = TestCaseResult(name="a")
_FAIL = TestCaseResult(name="b", status="failure")


def _unit(*cases: TestCaseResult) -> CommandEntry:
    return CommandEntry(_UNIT, Executed(_RAN, Judged(JUnitReport(cases), Passed())))


def test_the_subject_is_lictors_and_names_the_scenario() -> None:
    assert refactor_subject("A-001") == (
        "refactor(A-001): mejorar el código sin cambiar el comportamiento"
    )


def test_a_junit_control_measures_the_cases_that_passed() -> None:
    assert oracle_measures([_unit(_PASS, _PASS, _FAIL)]) == {"unit": Measure(passed=2)}


def test_a_reader_measures_its_score_and_an_exit_code_control_nothing() -> None:
    read = ReaderEntry(_COV, Read("unit", CoverageReport(3, 4), Passed()))
    lint = CommandEntry(_LINT, Executed(_RAN, Judged(None, Passed())))

    assert oracle_measures([read, lint]) == {
        "coverage": Measure(misses=(("lines", 1), ("branches", 0)))
    }


@pytest.mark.parametrize(
    "outcome",
    [Skipped("sin plugin"), NotExecuted("borrado"), Executed(_RAN, Unjudged(("seal.json",)))],
)
def test_a_control_that_wasnt_judged_measures_nothing(
    outcome: Skipped | NotExecuted | Executed,
) -> None:
    assert oracle_measures([CommandEntry(_UNIT, outcome)]) == {}


def test_a_reader_without_score_measures_nothing() -> None:
    read = ReaderEntry(_COV, Read("unit", CoverageReport(0, 0), Passed()))
    assert oracle_measures([read]) == {}


def test_a_failed_junit_control_still_counts_what_passed() -> None:
    entry = CommandEntry(_UNIT, Executed(_RAN, Judged(JUnitReport((_PASS,)), Failed("falló"))))
    assert oracle_measures([entry]) == {"unit": Measure(passed=1)}


_COVERED = (("lines", 2), ("branches", 2))


def test_measures_go_through_the_checkpoint_as_they_were() -> None:
    measures = {
        "unit": Measure(passed=4),
        "coverage": Measure(misses=_COVERED),
        "mutation": Measure(misses=(("mutants", 7),)),
    }
    assert measures_from_record(measures_record(measures)) == measures


@pytest.mark.parametrize("bad", ["4", True, None, 1.5])
def test_a_count_of_another_type_reads_as_absent(bad: object) -> None:
    record = {"unit": {"passed": bad, "misses": {"lines": bad, "branches": 3, "otra": 1}}}
    assert measures_from_record(record) == {"unit": Measure(misses=(("branches", 3),))}


@pytest.mark.parametrize("record", [{}, {"misses": None}, {"misses": [1]}, {"score": 80.0}])
def test_misses_of_another_shape_read_as_no_score(record: dict[str, object]) -> None:
    # A 0.7.0 checkpoint kept the percentage under `score`: it reads as no measure at all.
    assert measures_from_record({"c": record}) == {"c": Measure()}


def test_what_a_coverage_leaves_untested_is_its_lines_and_branches_not_run() -> None:
    score = CoverageScore(
        covered_lines=126, num_statements=128, covered_branches=48, num_branches=50
    )
    assert score_misses(score) == (("lines", 2), ("branches", 2))


def test_what_a_mutation_leaves_untested_is_every_tried_mutant_not_killed() -> None:
    score = MutationScore(killed=90, survived=4, timeout=2, no_tests=1, skipped=5, total=102)
    assert score_misses(score) == (("mutants", 7),)


def test_fewer_passing_cases_than_the_green_is_a_regression() -> None:
    assert refactor_regressions({"unit": Measure(passed=3)}, {"unit": Measure(passed=2)}) == [
        "unit: pasan 2 casos, y en el verde pasaban 3"
    ]


def test_as_many_or_more_cases_is_no_regression() -> None:
    baseline = {"unit": Measure(passed=3)}
    assert refactor_regressions(baseline, {"unit": Measure(passed=3)}) == []
    assert refactor_regressions(baseline, {"unit": Measure(passed=5)}) == []


def _coverage(lines: int, statements: int, branches: int, all_branches: int) -> Measure:
    score = CoverageScore(
        covered_lines=lines,
        num_statements=statements,
        covered_branches=branches,
        num_branches=all_branches,
    )
    return Measure(misses=score_misses(score))


@pytest.mark.parametrize(
    ("green", "refactor"),
    [
        # The three refactors F61 discarded in the second pass of phase 2: the percentage went
        # down by a tenth (97,8 → 97,7 %, 98,4 → 98,3 %, 96,7 → 96,6 %) because they removed
        # covered code, and they left untested exactly what the green did.
        ((128, 130, 52, 54), (126, 128, 48, 50)),
        ((178, 180, 72, 74), (176, 178, 68, 70)),
        ((205, 210, 89, 94), (203, 208, 85, 90)),
    ],
)
def test_removing_covered_code_is_no_regression(
    green: tuple[int, int, int, int], refactor: tuple[int, int, int, int]
) -> None:
    baseline = {"coverage": _coverage(*green)}
    assert refactor_regressions(baseline, {"coverage": _coverage(*refactor)}) == []


def test_more_lines_or_branches_left_uncovered_is_a_regression() -> None:
    baseline = {"coverage": _coverage(128, 130, 52, 54)}
    # More code and a higher percentage, but one more line and one more branch never run.
    now = {"coverage": _coverage(197, 200, 97, 100)}
    assert refactor_regressions(baseline, now) == [
        "coverage: líneas sin cubrir: 3, y en el verde 2",
        "coverage: ramas sin cubrir: 3, y en el verde 2",
    ]


def test_deleting_the_unit_tests_leaves_everything_uncovered() -> None:
    baseline = {"unit": Measure(passed=20), "coverage": _coverage(128, 130, 52, 54)}
    now = {"unit": Measure(passed=0), "coverage": _coverage(0, 130, 0, 54)}
    assert refactor_regressions(baseline, now) == [
        "unit: pasan 0 casos, y en el verde pasaban 20",
        "coverage: líneas sin cubrir: 130, y en el verde 2",
        "coverage: ramas sin cubrir: 54, y en el verde 2",
    ]


def test_no_score_at_all_or_a_kind_it_no_longer_counts_is_a_regression() -> None:
    baseline = {"coverage": Measure(misses=_COVERED)}
    assert refactor_regressions(baseline, {}) == ["coverage: sin medida, y en el verde la tenía"]
    assert refactor_regressions(baseline, {"coverage": Measure(misses=(("lines", 2),))}) == [
        "coverage: no cuenta ramas sin cubrir, y en el verde sí"
    ]
    assert refactor_regressions(baseline, {"coverage": Measure(misses=_COVERED)}) == []


def test_fewer_mutants_alive_is_no_regression_and_more_is() -> None:
    baseline = {"mutation": Measure(misses=(("mutants", 7),))}
    assert refactor_regressions(baseline, {"mutation": Measure(misses=(("mutants", 5),))}) == []
    assert refactor_regressions(baseline, {"mutation": Measure(misses=(("mutants", 8),))}) == [
        "mutation: mutantes sin matar: 8, y en el verde 7"
    ]


def test_a_control_that_measured_nothing_in_the_green_demands_nothing() -> None:
    assert refactor_regressions({}, {"unit": Measure(passed=0)}) == []
    assert refactor_regressions({"unit": Measure()}, {}) == []


def test_a_control_gone_counts_as_zero_cases() -> None:
    assert refactor_regressions({"unit": Measure(passed=2)}, {}) == [
        "unit: pasan 0 casos, y en el verde pasaban 2"
    ]


# S42, amendment of 0.28.0 of ADR-0010: a layer that removes nothing raises the total.


def _complexity(total: int, excess: int = 0) -> Measure:
    over = OverLimit(
        10, (FunctionComplexity("src/p.py", "f", 1, 10 + excess, 9),) if excess else ()
    )
    return Measure(misses=complexity_misses(over), findings=replace(over, total=total))


def _clones(tokens: int) -> Measure:
    return Measure(misses=(("duplicated", tokens),))


def test_a_higher_total_complexity_that_removes_nothing_is_a_regression() -> None:
    baseline = {"complejidad": _complexity(40), "duplicacion": _clones(120)}

    found = refactor_regressions(
        baseline, {"complejidad": _complexity(42), "duplicacion": _clones(120)}
    )

    assert found == [
        "complejidad: complejidad total 42, y en el verde 40: solo puede subir si el refactor "
        "quita código repetido o complejidad por encima del límite"
    ]
    assert refactor_regressions(baseline, {**baseline, "complejidad": _complexity(40)}) == []
    assert refactor_regressions(baseline, {**baseline, "complejidad": _complexity(31)}) == []


@pytest.mark.parametrize(
    "now",
    [
        {"complejidad": _complexity(43), "duplicacion": _clones(60)},
        {"complejidad": _complexity(43, excess=1), "duplicacion": _clones(120)},
    ],
)
def test_a_higher_total_may_pay_for_fewer_clones_or_less_excess(now: dict[str, Measure]) -> None:
    baseline = {"complejidad": _complexity(40, excess=3), "duplicacion": _clones(120)}

    assert refactor_regressions(baseline, now) == []


def test_a_green_measured_without_a_total_compares_none() -> None:
    """A checkpoint of 0.27.0 kept no total: nothing to compare with, as with no measure."""
    old = Measure(misses=(("excess", 0), ("peak", 0)), findings=OverLimit(10))

    assert refactor_regressions({"complejidad": old}, {"complejidad": _complexity(90)}) == []


def test_the_total_goes_to_the_checkpoint_and_back() -> None:
    measures = {"complejidad": _complexity(40, excess=2)}

    record = measures_record(measures)

    findings = record["complejidad"]["findings"]
    assert isinstance(findings, dict)
    assert findings["total"] == 40
    assert measures_from_record(record) == measures


# What a refactor adds to the public interface: told, never judged (S42).


def _api(*public: tuple[str, str]) -> Measure:
    return Measure(breaks=frozenset(), public=frozenset(public))


def test_a_refactor_says_the_public_names_and_modules_it_adds() -> None:
    green = {"api": _api(("src/p/prestamos.py", "p.prestar"))}
    now = {
        "api": _api(
            ("src/p/prestamos.py", "p.prestar"),
            ("src/p/prestamos.py", "p.plazo"),
            ("src/p/ayudas.py", "p.ayudas.dias"),
            ("src/p/ayudas.py", "p.ayudas.tabla"),
        )
    }

    added = refactor_additions(green, now)

    assert added == Added(("p.ayudas.dias", "p.ayudas.tabla", "p.plazo"), ("src/p/ayudas.py",))
    assert added.report_lines() == [
        "  - Nombres públicos nuevos: `p.ayudas.dias`, `p.ayudas.tabla`, `p.plazo`",
        "  - Módulos nuevos: `src/p/ayudas.py`",
    ]
    assert Added.of(added.record()) == added
    assert refactor_additions(green, green) == NOTHING_ADDED
    assert NOTHING_ADDED.report_lines() == []


def test_without_an_interface_measured_on_both_sides_nothing_is_added() -> None:
    green = {"api": _api(("src/p.py", "p.f"))}

    assert refactor_additions({}, green) == NOTHING_ADDED
    assert refactor_additions(green, {}) == NOTHING_ADDED
    assert Added.of({"names": [1], "modules": []}) == NOTHING_ADDED
    assert Added.of(None) == NOTHING_ADDED


def test_the_reason_lists_each_regression() -> None:
    assert regression_reason(["a", "b"]) == (
        "El refactor deja peor que el verde lo que miden los controles:\n- a\n- b"
    )


@pytest.mark.parametrize(
    ("signal", "status", "changed", "outcome"),
    [
        ("rejected", "ok", True, "discarded"),
        ("rejected", "ok", False, "discarded"),
        ("ok", "ok", False, "unchanged"),
        ("spec_conflict", "ok", False, "unchanged"),
        ("ok", "max_turns", False, "discarded"),
        ("error", "timeout", False, "discarded"),
        ("ok", "ok", True, None),
        ("ok", "max_turns", True, None),
        ("spec_conflict", "ok", True, None),
    ],
)
def test_what_a_call_settles_before_any_verification(
    signal: AgentSignal, status: AgentStatus, changed: bool, outcome: str | None
) -> None:
    assert settled_without_verifying(signal, status, changed) == outcome


def test_a_record_carries_everything_but_the_scenario() -> None:
    record = RefactorRecord("A-001", "applied", 2, commit="c", collateral=("A-002",))
    assert record.data() == {
        "outcome": "applied",
        "attempt": 2,
        "commit": "c",
        "failed_at": None,
        "collateral": ["A-002"],
        "rewritten": {
            "base": "",
            "ref": None,
            "prior": {},
            "prior_driver": {},
            "driver": {},
            "work": {},
        },
        "added": {"names": [], "modules": []},
        "open": [],
        "declared": {},
    }


def test_a_record_with_nothing_measured_keeps_null_open() -> None:
    """Nothing measured what it left: not «nothing open» (0.36.0)."""
    record = RefactorRecord("A-001", "skipped", 1, skipped="no_measures", open=None)

    assert record.data()["open"] is None
    assert "open_error" not in record.data()
    failed = RefactorRecord("A-001", "applied", 1, open=None, open_error="OSError: x")
    assert failed.data()["open_error"] == "OSError: x"


def test_a_skipped_record_says_why_and_what_was_outside() -> None:
    """Amendment of 0.31.0 of ADR-0010: a refactor with nothing to ask is never called."""
    record = RefactorRecord("A-001", "skipped", 1, skipped="no_findings", outside=Outside(2, 1))

    data = record.data()

    assert (data["outcome"], data["skipped"], data["outside"]) == (
        "skipped",
        "no_findings",
        {"functions": 2, "clones": 1},
    )
    assert skip_reason_of(data["skipped"]) == "no_findings"
    assert Outside.of(data["outside"]) == Outside(2, 1)


def test_what_was_outside_reads_back_and_says_itself() -> None:
    assert Outside.of(None) == NOTHING_OUTSIDE
    assert Outside.of({"functions": "2"}) == NOTHING_OUTSIDE
    assert Outside.of({"clones": 3}) == Outside(0, 3)
    assert Outside(1, 1).text() == "1 función, 1 clon"
    assert Outside(2, 0).text() == "2 funciones, 0 clones"
    assert NOTHING_OUTSIDE.text() == ""
    assert skip_reason_of("no_measures") == "no_measures"
    assert skip_reason_of("otro") is None
    assert SKIPPED_TEXT == {"no_findings": "sin hallazgos", "no_measures": "sin medidas"}


def test_a_scored_command_control_measures_its_score() -> None:
    mutation = CommandControl(id="cov", level="L2", run="c {out}", report="coverage", mode="block")
    entry = CommandEntry(mutation, Executed(_RAN, Judged(CoverageReport(1, 4), Passed())))

    assert oracle_measures([entry]) == {"cov": Measure(misses=(("lines", 3), ("branches", 0)))}


def test_one_case_gone_is_a_regression_too() -> None:
    assert refactor_regressions({"unit": Measure(passed=1)}, {}) == [
        "unit: pasan 0 casos, y en el verde pasaban 1"
    ]


def test_only_a_control_that_counts_tests_or_what_they_leave_guards_them() -> None:
    assert not guards_tests({})
    assert not guards_tests({"cx": Measure(misses=(("excess", 3), ("peak", 1)))})
    assert not guards_tests({"api": Measure(breaks=frozenset())})
    assert guards_tests({"unit": Measure(passed=0)})
    assert guards_tests({"cov": Measure(misses=(("branches", 0),))})
    assert guards_tests({"mut": Measure(misses=(("mutants", 2),))})
    assert guards_tests({"cov": Measure(misses=(("lines", 1),))})


def test_the_refactor_hears_of_tests_only_what_the_verification_guards() -> None:
    assert "se descarta" in unit_tests_rule(guarded=True)
    assert unit_tests_rule(guarded=False) == (
        "- Puedes reorganizar los tests unitarios para que sigan al código."
    )
    assert "deje más sin probar" in discards_text(guarded=True)
    assert discards_text(guarded=False) == " o salga de lo que cambió el escenario"


def test_the_guarded_texts_are_whole() -> None:
    assert unit_tests_rule(guarded=True) == (
        "- Puedes reorganizar los tests unitarios para que sigan al código, pero no quites ninguno "
        "que pase\n  ni dejes más código sin probar: un refactor que pase menos tests, o deje más "
        "sin probar que el\n  verde, se descarta. Quitar código que ya estaba probado no cuenta en "
        "contra."
    )
    assert discards_text(guarded=True) == (
        ", salga de lo que cambió el escenario o deje más sin probar que el verde; quitar código\n"
        "probado no cuenta en contra"
    )


# Dead modules (0.36.0): a count a refactor may not raise, kept through the checkpoint.

_SHADOWED = DeadModule("src/a.py", "shadowed", "src/a/__init__.py")
_EMPTY = DeadModule("src/b.py", "empty")
_STRUCTURE = CommandControl(id="estructura", level="L1", run="s {out}", report="structure")


def _structure(*modules: DeadModule) -> Measure:
    found = Structure(modules)
    return Measure(misses=structure_misses(found), findings=found)


def test_a_structure_control_measures_its_dead_modules() -> None:
    report = StructureReport((_SHADOWED, _EMPTY))
    entry = CommandEntry(_STRUCTURE, Executed(_RAN, Judged(report, Failed("muertos"))))

    assert oracle_measures([entry]) == {
        "estructura": Measure(misses=(("modules", 2),), findings=Structure((_SHADOWED, _EMPTY)))
    }
    assert structure_misses(Structure()) == (("modules", 0),)


def test_a_duplication_and_a_complexity_control_measure_their_findings() -> None:
    clone = Clone(
        (CloneOccurrence("src/a.py", 1, 5, 0, 60), CloneOccurrence("src/b.py", 1, 5, 0, 60))
    )
    duplication = DuplicationReport(50, (CodeFile("src/a.py", 100, ((0, 60),)),), (clone,))
    cx = CommandControl(id="cx", level="L1", run="c {out}", report="complexity", limit=10)
    complexity = ComplexityReport((FunctionComplexity("src/a.py", "f", 1, 12, 9),))
    dup = CommandControl(id="dup", level="L1", run="d {out}", report="duplication")
    entries = [
        CommandEntry(dup, Executed(_RAN, Judged(duplication, Passed()))),
        CommandEntry(cx, Executed(_RAN, Judged(complexity, Passed()))),
    ]

    found = oracle_measures(entries)

    assert found["dup"] == Measure(
        misses=(("duplicated", 60),), findings=Duplication(50, 60, (clone,))
    )
    assert found["cx"].misses == (("excess", 2), ("peak", 2))
    assert isinstance(found["cx"].findings, OverLimit)


def test_dead_modules_go_through_the_checkpoint_as_they_were() -> None:
    measures = {"estructura": _structure(_SHADOWED, _EMPTY), "vacia": _structure()}

    record = measures_record(measures)

    assert record["estructura"]["findings"] == {
        "kind": "structure",
        "modules": [
            ["src/a.py", "shadowed", "src/a/__init__.py"],
            ["src/b.py", "empty", None],
        ],
    }
    assert measures_from_record(record) == measures


@pytest.mark.parametrize(
    "modules",
    [
        None,
        "src/a.py",
        [["src/a.py", "empty", "src/a/__init__.py"]],
        [["src/a.py", "shadowed", None]],
        [["src/a.py", "otro", None]],
        [[1, "empty", None]],
        [["src/a.py", "empty"]],
        [["src/b.py", "empty", None], ["src/a.py"]],
    ],
)
def test_dead_modules_out_of_their_shape_read_as_unmeasured(modules: object) -> None:
    record = {
        "estructura": {
            "passed": None,
            "misses": {"modules": 1},
            "findings": {"kind": "structure", "modules": modules},
        }
    }

    assert measures_from_record(record)["estructura"] == Measure(misses=(("modules", 1),))


def test_more_dead_modules_than_the_green_is_a_regression_and_as_many_is_not() -> None:
    green = {"estructura": _structure(_EMPTY)}

    assert refactor_regressions(green, {"estructura": _structure(_EMPTY, _SHADOWED)}) == [
        "estructura: módulos muertos: 2, y en el verde 1"
    ]
    assert refactor_regressions(green, {"estructura": _structure(_SHADOWED)}) == []
    assert refactor_regressions(green, {"estructura": _structure()}) == []
