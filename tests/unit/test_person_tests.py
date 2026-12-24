"""Unit tests for a person's tests that wait for a scenario (ADR-0026)."""

from dataclasses import replace
from typing import Literal

import pytest

from lictor.domain.model import TestCaseResult
from lictor.domain.person_tests import (
    DUE_MAX_BYTES,
    DUE_VARIABLE,
    HELD_ABSENT,
    HELD_AGAIN,
    HELD_FAILED,
    HELD_UNATTRIBUTED,
    PERSON_CASES_KEPT,
    InvalidMark,
    PersonCase,
    PersonTests,
    WaitedProof,
    WaitingTest,
    WaitRules,
    Waits,
    attempt_due,
    case_key,
    due_hash,
    due_ids,
    due_size_problem,
    due_value,
    held_text,
    judge_person_tests,
    merged_waits,
    never_ran_note,
    overdue_reason,
    overdue_why,
    person_tests_line,
    person_tests_record,
    person_tests_status,
    read_mark,
    shared_why,
    skip_reason,
    unproved_note,
    waited_from_record,
    waiting_at_end,
    waiting_in,
    waiting_lines,
    waiting_modules,
    waits_for,
    waits_from_record,
    waits_record,
    with_overdue,
    without_scenarios,
)
from lictor.domain.verdicts import Failed, Passed

Status = Literal["passed", "failure", "error"]
RULES = WaitRules.of(["MAX-001"], ["MAX-001", "MAX-002"], ["OLD-001"])


def _skip(
    message: str | None = None,
    details: str | None = None,
    *,
    name: str = "test_y",
    skip_type: str | None = "pytest.skip",
) -> TestCaseResult:
    return TestCaseResult(
        name=name,
        classname="tests.architecture.test_x",
        status="skipped",
        message=message,
        details=details,
        skip_type=skip_type,
    )


def test_the_due_list_is_sorted_and_separated_by_single_spaces() -> None:
    assert due_value(["MAX-002", "ABC-010", "MAX-002"]) == "ABC-010 MAX-002"
    assert due_value([]) == ""
    assert due_ids(" ABC-010  MAX-002 ") == frozenset({"ABC-010", "MAX-002"})
    assert due_ids("") == frozenset()


def test_the_hash_names_the_list_and_none_without_the_variable() -> None:
    assert due_hash(None) is None
    assert due_hash(["B-1", "A-1"]) == due_hash(["A-1", "B-1"])
    assert due_hash([]) != due_hash(["A-1"])
    assert len(due_hash([]) or "") == 64


def test_an_attempt_is_due_with_its_scenario_and_a_refactor_only_with_the_greens() -> None:
    assert attempt_due(["B-1", "A-1"], "C-1") == ("A-1", "B-1", "C-1")
    assert attempt_due(["B-1", "A-1"]) == ("A-1", "B-1")
    assert attempt_due(["A-1"], "A-1") == ("A-1",)


def test_empty_is_not_absent() -> None:
    assert WaitRules.of([], ["A-1"]).env == {DUE_VARIABLE: ""}
    assert WaitRules.of(None, ["A-1"]).env == {}
    assert WaitRules.of(["B-1", "A-1"], []).env == {DUE_VARIABLE: "A-1 B-1"}
    assert WaitRules.of(None, []).hash is None


def test_a_due_list_too_large_for_one_variable_stops_before_spending() -> None:
    fits = [f"A-{n}" for n in range(1000)]
    assert due_size_problem(fits) is None
    exact = ["A-" + "1" * (DUE_MAX_BYTES - 2)]
    assert due_size_problem(exact) is None
    over = ["A-" + "1" * (DUE_MAX_BYTES - 1)]
    problem = due_size_problem(over)
    assert problem is not None
    assert DUE_VARIABLE in problem
    assert str(DUE_MAX_BYTES) in problem


@pytest.mark.parametrize(
    ("message", "details", "expected"),
    [
        ("lictor: espera a MAX-001", None, Waits("MAX-001")),
        ("lictor: espera a MAX-001: falta el comando", None, Waits("MAX-001")),
        (
            "lictor: espera a MAX-001",
            "tests/x.py:3: lictor: espera a MAX-001",
            Waits("MAX-001"),
        ),
        (
            "collection skipped",
            "('/c/tests/x.py', 3, 'Skipped: lictor: espera a MAX-001')",
            Waits("MAX-001"),
        ),
        (
            "collection skipped",
            '("/c/tests/x.py", 3, "Skipped: lictor: espera a MAX-001: it\'s")',
            Waits("MAX-001"),
        ),
        (None, "lictor: espera a MAX-001\notra línea", Waits("MAX-001")),
        ("Lictor espera a MAX-001", None, None),
        ("no hay pieza", None, None),
        (None, None, None),
    ],
)
def test_a_mark_is_read_from_the_message_or_the_text(
    message: str | None, details: str | None, expected: Waits | None
) -> None:
    assert read_mark(_skip(message, details)) == expected


@pytest.mark.parametrize(
    "message",
    [
        "lictor: espera a",
        "lictor: espera al final del run",
        "lictor: espera a MAX-001 MAX-002",
        "lictor: espera a MAX-001, MAX-002",
        "lictor: espera a @MAX-001",
        "lictor: espera a max-001",
        "lictor: espera a MAX-001.",
        "lictor: espera a MAX-001 y lictor: espera a MAX-002",
    ],
)
def test_a_mark_without_one_scenario_is_invalid(message: str) -> None:
    mark = read_mark(_skip(message))

    assert isinstance(mark, InvalidMark)
    assert "mal formada" in mark.why


def test_two_texts_that_name_different_scenarios_are_invalid() -> None:
    mark = read_mark(_skip("lictor: espera a MAX-001", "lictor: espera a MAX-002"))

    assert isinstance(mark, InvalidMark)


def test_a_mark_on_an_expected_failure_is_invalid() -> None:
    mark = read_mark(_skip("lictor: espera a MAX-001", skip_type="pytest.xfail"))

    assert isinstance(mark, InvalidMark)
    assert "fallo esperado" in mark.why


@pytest.mark.parametrize("status", ["passed", "failure", "error"])
def test_only_a_skipped_case_carries_a_mark(status: Status) -> None:
    assert read_mark(TestCaseResult("t", status=status, message="lictor: espera a MAX-001")) is None


def test_the_reason_of_a_skip_is_where_it_says_it() -> None:
    assert skip_reason(_skip("lictor: espera a MAX-001: x", "p:1: otra")) == (
        "lictor: espera a MAX-001: x"
    )
    module = _skip("collection skipped", "('/c/x.py', 3, 'Skipped: lictor: espera a MAX-001')")
    assert skip_reason(module) == "lictor: espera a MAX-001"
    assert skip_reason(_skip("collection skipped", "  sin marca ")) == "sin marca"
    assert skip_reason(_skip("collection skipped", None)) == "collection skipped"
    assert skip_reason(_skip(None, None)) == ""


def test_a_case_is_named_by_its_class_name_and_name() -> None:
    assert case_key("tests.a", "test_b") == "tests.a::test_b"
    assert case_key("", "test_b") == "test_b"


def test_a_scenario_not_due_may_wait() -> None:
    assert overdue_why("MAX-002", RULES) is None


def test_a_due_scenario_says_the_test_skipped_without_looking_at_the_variable() -> None:
    why = overdue_why("MAX-001", RULES)

    assert why is not None
    assert "saltó cuando ya le tocaba" in why
    assert "que ya debe cumplirse, y tiene que correr" in why
    assert DUE_VARIABLE in why


def test_without_the_variable_every_scenario_is_due() -> None:
    why = overdue_why("MAX-002", WaitRules.of(None, ["MAX-002"]))

    assert why is not None
    assert f"sin {DUE_VARIABLE} todo test tiene que correr" in why


def test_a_retired_scenario_or_none_of_features_is_overdue() -> None:
    retired = overdue_why("OLD-001", RULES)
    unknown = overdue_why("NEW-001", RULES)

    assert retired is not None
    assert "se retiró de features/" in retired
    assert unknown == "espera a NEW-001, que no es un escenario de features/"


def test_a_report_is_judged_case_by_case() -> None:
    cases = [
        TestCaseResult("test_ok", classname="tests.a"),
        _skip("otra razón", name="test_plain"),
        _skip("lictor: espera a MAX-002: falta", name="test_waits"),
        _skip("lictor: espera a MAX-001", name="test_due"),
        _skip("lictor: espera a", name="test_bad"),
    ]

    judged = judge_person_tests(cases, RULES)

    assert judged.due_hash == RULES.hash
    assert [case.name for case in judged.waiting] == ["test_waits"]
    assert [case.name for case in judged.overdue] == ["test_due", "test_bad"]
    assert judged.waiting[0].reason == "lictor: espera a MAX-002: falta"
    assert judged.overdue[1].scenario is None
    assert judged.waiting_identities == frozenset({("tests.architecture.test_x", "test_waits")})
    assert judged.by_scenario() == {"MAX-002": 1}


_WAITING = _skip("lictor: espera a MAX-002")
_MODULE = TestCaseResult(
    name="tests.architecture.test_x",
    status="skipped",
    message="collection skipped",
    details="('x.py', 3, 'Skipped: lictor: espera a MAX-002')",
    skip_type="pytest.skip",
)


@pytest.mark.parametrize(
    ("others", "overdue"),
    [
        ([], None),
        ([_skip("lictor: espera a MAX-002", name="test_z")], None),
        ([replace(_WAITING, classname="tests.other")], None),
        ([_WAITING], shared_why(2)),
        ([replace(_WAITING, status="passed", message=None, skip_type=None)], shared_why(2)),
        ([_skip("otra razón")], shared_why(2)),
        ([_skip("otra razón"), _skip("otra más")], shared_why(3)),
    ],
    ids=["alone", "other-name", "other-class", "marked", "passed", "plain-skip", "three"],
)
def test_a_mark_on_a_name_another_case_of_its_report_has_fails_its_control(
    others: list[TestCaseResult], overdue: str | None
) -> None:
    judged = judge_person_tests([_WAITING, *others], RULES)

    first = judged.cases[0]
    assert first.overdue == overdue
    assert first.scenario == (None if overdue else "MAX-002")
    assert (first.identity in judged.waiting_identities) is (overdue is None)


def test_the_shared_name_says_how_many_cases_have_it_and_how_to_make_it_unique() -> None:
    reason = overdue_reason(judge_person_tests([_WAITING, _skip("otra razón")], RULES))

    assert reason == (
        "1 casos de tests de la persona saltaron cuando no debían:\n"
        "  - tests.architecture.test_x::test_y comparte clase y nombre con otro caso de este "
        "informe (2 con ese nombre): Lictor no puede saber cuál de ellos corre después. Dale un "
        "nombre único en el proyecto, p. ej. con la ruta de su fichero."
    )


@pytest.mark.parametrize(
    ("rules", "expected"),
    [
        (WaitRules.of(["MAX-002"], ["MAX-002"]), "MAX-002, que ya debe cumplirse"),
        (RULES.proving_with(["MAX-002"]), None),
    ],
    ids=["due", "proving"],
)
def test_an_invalid_mark_says_its_own_reason_first_and_a_shared_name_before_its_scenario(
    rules: WaitRules, expected: str | None
) -> None:
    bad = _skip("lictor: espera a", name="test_bad")
    alone = judge_person_tests([_WAITING], rules).cases[0]
    shared = judge_person_tests([_WAITING, _WAITING], rules).cases[0]
    invalid = judge_person_tests([bad, bad], rules).cases[0]

    assert (alone.overdue is None) is (expected is None)
    assert expected is None or expected in str(alone.overdue)
    assert shared.overdue == shared_why(2)
    assert not shared.holds
    assert read_mark(bad) == InvalidMark(str(invalid.overdue))
    assert "mal formada" in str(invalid.overdue)


def test_a_shared_name_in_a_second_run_fails_its_control_instead_of_holding() -> None:
    rules = RULES.proving_with(["MAX-002"])

    judged = judge_person_tests([_WAITING, _skip("otra razón")], rules)

    assert judged.held == ()
    assert [case.overdue for case in judged.overdue] == [shared_why(2)]
    assert isinstance(with_overdue(Passed(), judged), Failed)


def test_a_case_that_fails_its_control_keeps_what_it_said_and_the_rest_is_still_judged() -> None:
    bad = _skip("lictor: espera a", name="test_bad")
    last = _skip("lictor: espera a MAX-002", name="test_z")

    judged = judge_person_tests([bad, _WAITING, _WAITING, last], RULES)

    assert [(case.key, case.reason, case.overdue) for case in judged.cases] == [
        ("tests.architecture.test_x::test_bad", "lictor: espera a", read_mark_why(bad)),
        ("tests.architecture.test_x::test_y", "lictor: espera a MAX-002", shared_why(2)),
        ("tests.architecture.test_x::test_y", "lictor: espera a MAX-002", shared_why(2)),
        ("tests.architecture.test_x::test_z", "lictor: espera a MAX-002", None),
    ]


def read_mark_why(case: TestCaseResult) -> str:
    mark = read_mark(case)
    assert isinstance(mark, InvalidMark)
    return mark.why


def test_a_whole_module_that_skips_is_counted_by_its_own_name() -> None:
    judged = judge_person_tests([_MODULE, _WAITING], RULES)

    assert [case.name for case in judged.waiting] == ["tests.architecture.test_x", "test_y"]
    assert judged.overdue == ()


def test_counts_per_scenario_are_sorted() -> None:
    rules = WaitRules.of([], ["B-1", "A-1"])
    cases = [
        _skip("lictor: espera a B-1", name="t1"),
        _skip("lictor: espera a A-1", name="t2"),
        _skip("lictor: espera a B-1", name="t3"),
    ]

    judged = judge_person_tests(cases, rules)

    assert list(judged.by_scenario().items()) == [("A-1", 1), ("B-1", 2)]
    assert waiting_lines(judged) == [
        "1 esperan a A-1; A-1 no está en verde",
        "2 esperan a B-1; B-1 no está en verde",
    ]


def test_overdue_cases_fail_a_control_that_passed_and_join_one_that_failed() -> None:
    judged = judge_person_tests([_skip("lictor: espera a MAX-001")], RULES)

    failed = with_overdue(Passed(), judged)
    joined = with_overdue(Failed("Fallaron 2 casos"), judged)

    assert isinstance(failed, Failed)
    assert failed.reason.startswith("1 casos de tests de la persona saltaron cuando no debían:")
    assert "tests.architecture.test_x::test_y saltó cuando ya le tocaba" in failed.reason
    assert isinstance(joined, Failed)
    assert joined.reason.startswith("Fallaron 2 casos\n1 casos")


def test_cases_that_only_wait_leave_the_verdict_alone() -> None:
    judged = judge_person_tests([_skip("lictor: espera a MAX-002")], RULES)

    assert overdue_reason(judged) is None
    assert with_overdue(Passed(), judged) == Passed()
    assert with_overdue(Failed("x"), judged) == Failed("x")


def test_the_overdue_reason_counts_what_it_doesnt_name() -> None:
    many = [_skip("lictor: espera a MAX-001", name=f"t{n}") for n in range(PERSON_CASES_KEPT + 2)]

    reason = overdue_reason(judge_person_tests(many, RULES))

    assert reason is not None
    assert reason.endswith("  - y 2 más")
    assert reason.count("saltó cuando ya le tocaba") == PERSON_CASES_KEPT


def test_the_record_keeps_totals_counts_the_first_cases_and_the_hash() -> None:
    cases = [_skip("lictor: espera a MAX-002", name=f"w{n}") for n in range(PERSON_CASES_KEPT)]
    cases.append(_skip("lictor: espera a MAX-001", name="due"))
    judged = judge_person_tests(cases, RULES)

    record = person_tests_record(judged)

    assert record["due_hash"] == RULES.hash
    assert (record["waiting"], record["overdue"]) == (PERSON_CASES_KEPT, 1)
    assert record["by_scenario"] == {"MAX-002": PERSON_CASES_KEPT}
    kept = record["cases"]
    assert isinstance(kept, list)
    assert len(kept) == PERSON_CASES_KEPT
    assert kept[0]["name"] == "due"  # the overdue go first
    assert kept[1]["reason"] == "lictor: espera a MAX-002"  # the real reason, not the name


def test_a_record_without_the_variable_keeps_no_hash() -> None:
    record = person_tests_record(PersonTests(None))

    assert record == {
        "due_hash": None,
        "waiting": 0,
        "overdue": 0,
        "by_scenario": {},
        "cases": [],
    }


def test_a_person_case_is_named_as_a_person_reads_it() -> None:
    case = PersonCase("tests.a", "test_b", "A-1", "r")

    assert case.key == "tests.a::test_b"
    assert case.identity == ("tests.a", "test_b")


# The second run, and what the run keeps of what waits (ADR-0026, points 3 and 5).


def test_a_second_run_has_its_candidates_due_and_a_skip_again_holds_without_failing() -> None:
    rules = RULES.proving_with(["MAX-002"])

    assert rules.due == frozenset({"MAX-001", "MAX-002"})
    assert rules.proving == frozenset({"MAX-002"})
    assert rules.env == {DUE_VARIABLE: "MAX-001 MAX-002"}
    tests = judge_person_tests([_skip("lictor: espera a MAX-002")], rules)
    assert tests.overdue == ()
    assert tests.waiting == ()
    assert [case.scenario for case in tests.held] == ["MAX-002"]
    assert with_overdue(Passed(), tests) == Passed()


def test_a_second_run_without_the_variable_keeps_it_absent() -> None:
    rules = WaitRules.of(None, ["MAX-002"]).proving_with(["MAX-002"])

    assert rules.due is None
    assert rules.env == {}
    assert judge_person_tests([_skip("lictor: espera a MAX-002")], rules).held


def test_a_second_run_still_fails_what_isnt_its_candidate() -> None:
    rules = RULES.proving_with(["MAX-002"])
    tests = judge_person_tests(
        [_skip("lictor: espera a MAX-001"), _skip("lictor: espera a OLD-001", name="t2")], rules
    )

    assert [case.scenario for case in tests.overdue] == ["MAX-001", "OLD-001"]
    assert tests.held == ()


def test_what_waits_is_kept_by_control_and_read_back() -> None:
    tests = judge_person_tests(
        [
            _skip("lictor: espera a MAX-002"),
            _skip("lictor: espera a MAX-001", name="due"),
            TestCaseResult(
                name="tests.architecture.test_z",
                status="skipped",
                message="collection skipped",
                details="('x.py', 3, 'Skipped: lictor: espera a MAX-002')",
                skip_type="pytest.skip",
            ),
        ],
        RULES,
    )
    found = waiting_in("unit", tests)

    assert found == (
        WaitingTest("MAX-002", "unit", "tests.architecture.test_x", "test_y"),
        WaitingTest("MAX-002", "unit", "", "tests.architecture.test_z"),
    )
    assert [test.module for test in found] == [
        "tests.architecture.test_x",
        "tests.architecture.test_z",
    ]
    record = waits_record(found)
    assert record == {
        "MAX-002": [
            {"control": "unit", "classname": "", "name": "tests.architecture.test_z"},
            {"control": "unit", "classname": "tests.architecture.test_x", "name": "test_y"},
        ]
    }
    assert waits_from_record(record) == tuple(sorted(found))


@pytest.mark.parametrize(
    "raw",
    [
        None,
        [],
        {"MAX-002": "x"},
        {"MAX-002": [{"control": "unit", "classname": 1, "name": "t"}]},
        {"MAX-002": ["x"]},
        {3: []},
    ],
)
def test_a_record_of_what_waits_that_doesnt_follow_its_shape_reads_as_nothing(raw: object) -> None:
    assert waits_from_record(raw) == ()


def test_a_verification_replaces_what_the_controls_it_ran_found_and_keeps_the_rest() -> None:
    old_unit = WaitingTest("MAX-002", "unit", "tests.a", "t")
    old_arch = WaitingTest("MAX-003", "arch", "tests.b", "t")
    new_unit = WaitingTest("MAX-004", "unit", "tests.c", "t")

    merged = merged_waits([old_unit, old_arch], {"unit": (new_unit,)})

    assert merged == (old_arch, new_unit)
    assert without_scenarios(merged, ["MAX-003"]) == (new_unit,)
    assert waits_for(merged, "MAX-004") == (new_unit,)
    assert waiting_modules(merged, ["MAX-003", "MAX-004"]) == ["tests.b", "tests.c"]


def test_the_end_of_a_run_names_the_tests_that_wait_under_each_scenario_not_green() -> None:
    waits = [
        WaitingTest("MAX-002", "unit", "tests.a", "t1"),
        WaitingTest("MAX-002", "unit", "tests.a", "t2"),
        WaitingTest("MAX-002", "unit", "", "tests.b"),
        WaitingTest("MAX-003", "unit", "tests.c", "t"),
    ]

    lines = waiting_at_end({"MAX-002": "quarantined", "MAX-003": "green"}, waits)

    assert lines == ["MAX-002 no está en verde, y lo esperan tests.a, tests.b."]


def test_a_second_run_tells_what_it_proved_and_why_it_held_the_rest() -> None:
    proof = WaitedProof(("MAX-002", "MAX-003"), {"MAX-003": HELD_FAILED}, "abc", 2, "runs/x/2")

    assert proof.proved == ("MAX-002",)
    assert proof.record() == {
        "candidates": ["MAX-002", "MAX-003"],
        "due_hash": "abc",
        "held": {"MAX-003": "falla"},
        "passes": 2,
        "evidence": "runs/x/2",
    }


def test_a_second_run_reads_back_as_the_state_kept_it() -> None:
    proof = WaitedProof(("MAX-002", "MAX-003"), {"MAX-003": HELD_FAILED}, "abc", 2, "runs/x/2")

    assert waited_from_record(proof.record()) == proof
    assert waited_from_record({**proof.record(), "due_hash": None}) == replace(proof, due_hash=None)


@pytest.mark.parametrize(
    "broken",
    [
        None,
        {"candidates": "A", "held": {}, "passes": 1},
        {"candidates": [], "held": [], "passes": 1},
        {"candidates": [], "held": {}, "passes": "1"},
        {"candidates": [], "held": {}, "passes": 1, "evidence": 3},
        {"candidates": [], "held": {}, "passes": 1, "due_hash": 3},
    ],
)
def test_a_second_run_out_of_shape_reads_as_none(broken: object) -> None:
    assert waited_from_record(broken) is None


@pytest.mark.parametrize(
    ("why", "told"),
    [
        (HELD_AGAIN, "volvió a saltar"),
        (HELD_FAILED, "falla"),
        (HELD_ABSENT, "ausente no es probado"),
        (HELD_UNATTRIBUTED, "no se puede atribuir"),
        ("otro", "otro"),
    ],
)
def test_each_reason_to_hold_reads_as_a_clause(why: str, told: str) -> None:
    assert told in held_text(why)


def test_a_quarantine_says_the_second_run_couldnt_prove_it_and_the_test_never_ran() -> None:
    unproved = unproved_note("MAX-002", HELD_UNATTRIBUTED)
    never = never_ran_note("MAX-002", ["tests.a", "tests.b"])

    assert "segunda pasada" in unproved
    assert "no se puede atribuir" in unproved
    assert "MAX-002" in unproved
    assert never.startswith("Los tests de la persona tests.a, tests.b esperaban a MAX-002")
    assert "nunca habían corrido" in never
    assert "nunca habían corrido" in never_ran_note("MAX-002", ["tests.a"], HELD_AGAIN)
    # M10 of the review of 0.34.0 B: a second run that saw it fail ran it.
    failed = never_ran_note("MAX-002", ["tests.a"], HELD_FAILED)
    assert "nunca" not in failed
    assert "solo habían corrido en la segunda pasada, donde fallaron" in failed


def test_status_names_what_still_waits_by_class_name_with_why_a_second_run_held_it() -> None:
    raw = {
        "B": [
            {"control": "personas", "classname": "tests.p.test_b", "name": "test_uno"},
            {"control": "personas", "classname": "tests.p.test_b", "name": "test_dos"},
        ],
        "C": [{"control": "arq", "classname": "", "name": "tests.p.test_c"}],
        "A": [{"control": "personas", "classname": "tests.p.test_a", "name": "test_a"}],
    }
    status = {"A": "green", "B": "pending", "C": "quarantined"}

    found = person_tests_status(raw, status, {"B": "falla"})

    assert found == [
        {"classname": "tests.p.test_b", "control": "personas", "waits": "B", "held": "falla"},
        {"classname": "tests.p.test_c", "control": "arq", "waits": "C", "held": None},
    ]
    assert person_tests_line(found) == "Tests de la persona: 2 módulos esperan a B, C"
    assert person_tests_line(found[:1]) == "Tests de la persona: 1 módulo esperan a B"
    assert person_tests_line([]) is None
    assert person_tests_status(None, status, {}) == []


def test_without_the_variable_every_mark_fails_for_that_even_one_features_doesnt_name() -> None:
    """Scenarios that don't load tell nothing of what the mark names (M3, review of 0.34.0 B)."""
    unloaded = WaitRules.of(None, ())

    found = judge_person_tests([_skip("lictor: espera a MAX-002")], unloaded)

    assert [case.overdue for case in found.cases] == [
        "saltó cuando ya le tocaba: espera a MAX-002, y sin LICTOR_DUE todo test tiene que correr"
    ]


def test_a_due_list_too_large_says_how_big_it_is_and_what_to_do() -> None:
    over = ["A-" + "1" * (DUE_MAX_BYTES - 1)]

    assert due_size_problem(over) == (
        f"Los ID de los escenarios ocupan {DUE_MAX_BYTES + 1} bytes y LICTOR_DUE, que los lleva a "
        f"cada control, admite {DUE_MAX_BYTES}: el sistema no deja pasar una variable mayor. "
        "Reparte los escenarios en proyectos más pequeños o acorta sus ID."
    )


def test_the_rules_keep_the_retired_scenarios_and_none_by_default() -> None:
    assert WaitRules.of([], ["A-1"]).retired == frozenset()
    assert WaitRules.of([], ["A-1"], ["OLD-1", "OLD-1"]).retired == frozenset({"OLD-1"})


def test_the_reason_of_a_module_skip_keeps_an_id_that_ends_in_a_letter() -> None:
    module = _skip("collection skipped", "('/c/x.py', 3, 'Skipped: lictor: espera a MAX-X')")

    assert skip_reason(module) == "lictor: espera a MAX-X"


def test_each_overdue_case_says_why_in_whole_sentences() -> None:
    unset = WaitRules.of(None, ["MAX-002"])

    assert overdue_why("MAX-002", unset) == (
        "saltó cuando ya le tocaba: espera a MAX-002, y sin LICTOR_DUE todo test tiene que correr"
    )
    assert overdue_why("MAX-001", RULES) == (
        "saltó cuando ya le tocaba: espera a MAX-001, que ya debe cumplirse, y tiene que correr. "
        "Un test que espera salta solo si su escenario no está en LICTOR_DUE; este saltó sin "
        "mirarla, y eso se arregla en el test, no en el código"
    )
    assert overdue_why("OLD-001", RULES) == (
        "espera a OLD-001, que se retiró de features/: átalo a otro escenario o quítale el salto"
    )


def test_exactly_as_many_overdue_cases_as_are_kept_names_them_all_without_more() -> None:
    cases = [_skip("lictor: espera a MAX-001", name=f"t{n}") for n in range(PERSON_CASES_KEPT)]

    reason = overdue_reason(judge_person_tests(cases, RULES))

    assert reason is not None
    assert reason.splitlines()[0] == (
        f"{PERSON_CASES_KEPT} casos de tests de la persona saltaron cuando no debían:"
    )
    assert len(reason.splitlines()) == PERSON_CASES_KEPT + 1
    assert "más" not in reason


def test_a_record_of_what_waits_skips_what_is_out_of_shape_and_reads_the_rest() -> None:
    case = {"control": "unit", "classname": "tests.a", "name": "t"}

    found = waits_from_record({"MAX-001": "x", 3: [case], "MAX-002": [case]})

    assert found == (WaitingTest("MAX-002", "unit", "tests.a", "t"),)


def test_the_end_of_a_run_skips_a_green_scenario_and_tells_the_ones_after_it() -> None:
    waits = [
        WaitingTest("MAX-001", "unit", "tests.a", "t"),
        WaitingTest("MAX-002", "unit", "tests.b", "t"),
    ]

    lines = waiting_at_end({"MAX-001": "green", "MAX-002": "pending"}, waits)

    assert lines == ["MAX-002 no está en verde, y lo esperan tests.b."]


def test_a_quarantine_note_of_a_second_run_reads_whole() -> None:
    assert unproved_note("MAX-002", HELD_AGAIN) == (
        "El árbol ya cumplía la aceptación de MAX-002, pero la segunda pasada de los controles no "
        "pudo probarlo (un test que lo espera volvió a saltar), así que no se dio por verde sin su "
        "implementador; su intento no cambió nada. Mira los tests de la persona que lo esperan."
    )
    assert never_ran_note("MAX-002", ["tests.a"]) == (
        "Los tests de la persona tests.a esperaban a MAX-002 y nunca habían corrido antes de este "
        "escenario: pueden estar rotos por algo que no es la pieza."
    )
    assert never_ran_note("MAX-002", ["tests.a"], HELD_FAILED) == (
        "Los tests de la persona tests.a esperaban a MAX-002 y antes de este escenario solo "
        "habían corrido en la segunda pasada, donde fallaron: pueden estar rotos por algo que no "
        "es la pieza."
    )


def test_the_record_of_a_case_with_the_mark_keeps_every_field_by_its_name() -> None:
    judged = judge_person_tests([_skip("lictor: espera a MAX-001", name="due")], RULES)

    cases = person_tests_record(judged)["cases"]

    assert cases == [
        {
            "classname": "tests.architecture.test_x",
            "name": "due",
            "scenario": "MAX-001",
            "reason": "lictor: espera a MAX-001",
            "overdue": overdue_why("MAX-001", RULES),
        }
    ]
