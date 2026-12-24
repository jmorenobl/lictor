"""Unit tests for what the second run of the blocking controls proves (ADR-0026, point 3)."""

from collections.abc import Sequence
from pathlib import Path
from typing import Literal

import pytest

from lictor.domain.controls import CommandControl, Control, ReaderControl
from lictor.domain.model import TestCaseResult
from lictor.domain.person_tests import (
    HELD_ABSENT,
    HELD_AGAIN,
    HELD_FAILED,
    HELD_UNATTRIBUTED,
    WaitingTest,
    WaitRules,
    judge_person_tests,
)
from lictor.domain.reports import JUnitReport
from lictor.domain.results import (
    CommandEntry,
    ControlEntry,
    Executed,
    Judged,
    Ran,
    Skipped,
    Unjudged,
)
from lictor.domain.stages import CHECK
from lictor.domain.verdicts import Execution, Failed, Passed, Verdict
from lictor.domain.waited_proof import (
    WaitedRequest,
    all_waits,
    covers,
    held_in_run,
    junit_blocking,
    untold,
    untold_reason,
    waited_candidates,
    waited_controls,
    waits_found,
)

UNIT = CommandControl(id="unit", level="L2", run="t {out}", report="junit")
ARCH = CommandControl(id="arch", level="L4", run="a {out}", report="junit")
Status = Literal["passed", "failure", "error", "skipped"]
RULES = WaitRules.of(["MAX-001"], ["MAX-001", "MAX-002", "MAX-003"])
_RAN = Ran(("t",), Execution(0, 60), "log")


def _case(
    name: str, status: Status = "passed", classname: str = "tests.a", message: str | None = None
) -> TestCaseResult:
    return TestCaseResult(
        name=name,
        classname=classname,
        status=status,
        message=message,
        skip_type="pytest.skip" if status == "skipped" else None,
    )


def _entry(
    cases: Sequence[TestCaseResult],
    verdict: Verdict | None = None,
    *,
    control: CommandControl = UNIT,
    rules: WaitRules = RULES,
) -> CommandEntry:
    people = judge_person_tests(cases, rules)
    judged = Judged(JUnitReport(tuple(cases)), verdict or Passed(), people)
    return CommandEntry(control, Executed(_RAN, judged))


def _waits(*tests: tuple[str, str, str]) -> list[WaitingTest]:
    return [WaitingTest(sid, "unit", classname, name) for sid, classname, name in tests]


def test_only_the_blocking_junit_controls_of_the_attempt_hold_a_green() -> None:
    controls: list[Control] = [
        UNIT,
        CommandControl(id="lint", level="L1", run="l", report="exit-code"),
        CommandControl(id="measure", level="L2", run="w", report="junit", mode="measure"),
        CommandControl(id="late", level="L2", run="w", report="junit", stage=CHECK),
        ReaderControl(id="cov", level="L4", reads="unit", adds="x"),
        ARCH,
    ]

    assert junit_blocking(controls) == ("unit", "arch")
    waits = [
        WaitingTest("MAX-002", "arch", "tests.b", "t"),
        WaitingTest("MAX-003", "unit", "", "m"),
    ]
    assert waited_controls(waits, ["MAX-002"], controls) == ("arch",)
    assert waited_controls(waits, ["MAX-002", "MAX-003"], controls) == ("unit", "arch")


def test_only_the_candidates_a_test_waits_for_need_a_second_run() -> None:
    waits = _waits(("MAX-003", "tests.a", "t"), ("MAX-002", "tests.a", "u"))

    assert waited_candidates(["MAX-002", "MAX-004", "MAX-003", "MAX-002"], waits) == (
        "MAX-002",
        "MAX-003",
    )
    assert waited_candidates(["MAX-004"], waits) == ()


def test_a_verification_finds_what_waits_in_its_blocking_junit_controls_only() -> None:
    waiting = _case("t", "skipped", message="lictor: espera a MAX-002")
    measure = CommandControl(id="measure", level="L2", run="w", report="junit", mode="measure")
    no_people = CommandEntry(ARCH, Executed(_RAN, Judged(JUnitReport(()), Passed())))
    entries: list[ControlEntry] = [
        _entry([waiting]),
        _entry([waiting], control=measure),
        no_people,
        CommandEntry(UNIT, Skipped("no está")),
    ]

    assert waits_found(entries) == {"unit": (WaitingTest("MAX-002", "unit", "tests.a", "t"),)}
    assert all_waits(entries) == (WaitingTest("MAX-002", "unit", "tests.a", "t"),)


@pytest.mark.parametrize(
    ("identity", "case", "expected"),
    [
        (("tests.a", "t"), ("tests.a", "t"), True),
        (("tests.a", "t"), ("tests.a", "u"), False),
        (("", "tests.a"), ("tests.a", "t"), True),
        (("", "tests.a"), ("tests.a.Klass", "t"), True),
        (("", "tests.a"), ("tests.ab", "t"), False),
        (("tests.a", "t"), ("", "tests.a"), True),
        (("tests.ab", "t"), ("", "tests.a"), False),
        (("", "tests.a"), ("", "tests.b"), False),
    ],
)
def test_a_case_tells_of_a_test_when_it_is_it_or_its_whole_module(
    identity: tuple[str, str], case: tuple[str, str], expected: bool
) -> None:
    assert covers(identity, case) is expected


def test_a_pass_where_each_waiting_test_passed_proves_its_candidates() -> None:
    waits = _waits(("MAX-002", "tests.a", "t"), ("MAX-003", "", "tests.a"))
    entry = _entry([_case("t"), _case("u")])

    assert held_in_run([entry], waits, ["MAX-002", "MAX-003"]) == {}


@pytest.mark.parametrize(
    ("cases", "held"),
    [
        ([_case("t")], {}),
        ([_case("t"), _case("t")], {}),
        ([_case("t"), _case("t", "skipped", message="otra razón")], {"MAX-002": HELD_ABSENT}),
        ([_case("t", "skipped", message="otra razón"), _case("t")], {"MAX-002": HELD_ABSENT}),
        ([_case("t"), _case("t", "failure")], {"MAX-002": HELD_FAILED}),
        ([_case("t", "skipped", message="otra razón")], {"MAX-002": HELD_ABSENT}),
    ],
    ids=["one", "both-passed", "skip-after", "skip-before", "one-fails", "only-skip"],
)
def test_a_test_is_proved_only_if_every_case_with_its_name_passed(
    cases: list[TestCaseResult], held: dict[str, str]
) -> None:
    waits = _waits(("MAX-002", "tests.a", "t"))
    failed = any(case.status == "failure" for case in cases)
    entry = _entry(cases, Failed("1 falla") if failed else None)

    assert held_in_run([entry], waits, ["MAX-002"]) == held


def test_a_reporter_that_gives_no_class_name_asks_every_case_of_the_name_too() -> None:
    waits = _waits(("MAX-002", "", "t"))
    skipped = _case("t", "skipped", classname="", message="otra razón")

    assert held_in_run([_entry([_case("t", classname="")])], waits, ["MAX-002"]) == {}
    assert held_in_run([_entry([_case("t", classname=""), skipped])], waits, ["MAX-002"]) == {
        "MAX-002": HELD_ABSENT
    }
    assert held_in_run([_entry([skipped, _case("x", classname="t")])], waits, ["MAX-002"]) == {
        "MAX-002": HELD_ABSENT
    }


def test_a_whole_module_is_proved_by_one_passed_case_of_it() -> None:
    waits = _waits(("MAX-002", "", "tests.a"))
    entry = _entry([_case("t"), _case("u", "skipped", message="otra razón"), _case("v")])

    assert held_in_run([entry], waits, ["MAX-002"]) == {}


def test_a_waiting_test_that_didnt_run_proves_nothing() -> None:
    waits = _waits(("MAX-002", "tests.a", "t"), ("MAX-003", "tests.b", "t"))
    entry = _entry([_case("t")])

    assert held_in_run([entry], waits, ["MAX-002", "MAX-003"]) == {"MAX-003": HELD_ABSENT}


def test_a_control_that_didnt_run_proves_none_of_its_tests() -> None:
    waits = _waits(("MAX-002", "tests.a", "t"))

    assert held_in_run([], waits, ["MAX-002"]) == {"MAX-002": HELD_ABSENT}
    skipped = CommandEntry(UNIT, Skipped("no está"))
    assert held_in_run([skipped], waits, ["MAX-002"]) == {"MAX-002": HELD_ABSENT}


def test_a_case_that_skips_again_with_its_mark_holds_only_its_candidate() -> None:
    rules = RULES.proving_with(["MAX-002", "MAX-003"])
    waits = _waits(("MAX-002", "tests.a", "t"), ("MAX-003", "tests.a", "u"))
    entry = _entry(
        [_case("t", "skipped", message="lictor: espera a MAX-002"), _case("u")], rules=rules
    )

    assert held_in_run([entry], waits, ["MAX-002", "MAX-003"]) == {"MAX-002": HELD_AGAIN}


def test_a_failure_holds_the_candidate_whose_test_it_is() -> None:
    waits = _waits(("MAX-002", "tests.a", "t"), ("MAX-003", "tests.a", "u"))
    entry = _entry([_case("t", "failure"), _case("u")], Failed("1 falla"))

    assert held_in_run([entry], waits, ["MAX-002", "MAX-003"]) == {"MAX-002": HELD_FAILED}


def test_a_module_that_failed_to_collect_holds_the_candidates_of_its_tests() -> None:
    waits = _waits(("MAX-002", "tests.a", "t"), ("MAX-003", "tests.b", "u"))
    entry = _entry([_case("tests.a", "error", classname=""), _case("u", classname="tests.b")])

    assert held_in_run([entry], waits, ["MAX-002", "MAX-003"]) == {"MAX-002": HELD_FAILED}


def test_a_failure_no_mark_attributes_holds_every_candidate() -> None:
    waits = _waits(("MAX-002", "tests.a", "t"), ("MAX-003", "tests.a", "u"))
    entry = _entry(
        [_case("t"), _case("u"), _case("v", "failure", classname="tests.c")], Failed("1 falla")
    )

    assert held_in_run([entry], waits, ["MAX-002", "MAX-003"]) == {
        "MAX-002": HELD_UNATTRIBUTED,
        "MAX-003": HELD_UNATTRIBUTED,
    }


def test_a_failed_control_without_a_failing_case_holds_every_candidate() -> None:
    waits = _waits(("MAX-002", "tests.a", "t"))
    entry = _entry([_case("t")], Failed("la suite se cayó"))

    assert held_in_run([entry], waits, ["MAX-002"]) == {"MAX-002": HELD_UNATTRIBUTED}


def test_an_overdue_mark_in_a_second_run_holds_every_candidate_but_keeps_its_own_reason() -> None:
    rules = RULES.proving_with(["MAX-002"])
    waits = _waits(("MAX-002", "tests.a", "t"), ("MAX-003", "tests.a", "u"))
    overdue = _case("w", "skipped", message="lictor: espera a MAX-001")
    entry = _entry([_case("t", "failure"), _case("u"), overdue], Failed("vencido"), rules=rules)

    assert held_in_run([entry], waits, ["MAX-002", "MAX-003"]) == {
        "MAX-002": HELD_FAILED,
        "MAX-003": HELD_UNATTRIBUTED,
    }


def test_a_waiting_test_of_another_control_is_judged_in_its_own() -> None:
    waits = [
        WaitingTest("MAX-002", "unit", "tests.a", "t"),
        WaitingTest("MAX-003", "arch", "tests.b", "t"),
    ]
    unit = _entry([_case("t")])
    arch = _entry([_case("t", "failure", classname="tests.b")], Failed("1"), control=ARCH)

    assert held_in_run([unit, arch], waits, ["MAX-002", "MAX-003"]) == {"MAX-003": HELD_FAILED}


def test_what_isnt_accepted_any_more_is_not_expected() -> None:
    waits = _waits(("MAX-002", "tests.a", "t"), ("MAX-003", "tests.b", "t"))
    entry = _entry([_case("t")])

    assert held_in_run([entry], waits, ["MAX-002"]) == {}


def test_a_request_without_tests_finds_them_itself() -> None:
    request = WaitedRequest("r", "abc", ["MAX-002"], [UNIT], RULES, Path("e"))

    assert request.waits is None


def test_a_control_that_tells_who_waits_ran_and_was_read_whole() -> None:
    waiting = _case("t", "skipped", message="lictor: espera a MAX-002")
    failing = _entry([waiting, _case("u", "failure")], Failed("Fallaron 1 casos de test"))

    assert untold([_entry([waiting]), failing]) == ()
    assert untold([CommandEntry(UNIT, Skipped("no está tests/"))]) == ()


def test_a_control_that_fell_tells_no_one_waits_and_says_so() -> None:
    crashed = _entry([], Failed("La suite falló con el código 2"), control=ARCH)
    module = _entry([_case("tests.a", "error", classname="")], Failed("Fallaron 1 casos de test"))
    unread = CommandEntry(UNIT, Executed(_RAN, Judged(None, Failed("sin informe"))))
    cut = Ran(("t",), Execution(-9, 60, timed_out=True), "log")
    people = judge_person_tests([_case("t")], RULES)
    late = CommandEntry(UNIT, Executed(cut, Judged(JUnitReport((_case("t"),)), Passed(), people)))

    assert untold([crashed, module, unread]) == ("arch", "unit", "unit")
    assert untold([late]) == ("unit",)


# What the mutation found unsaid (0.38.2): what can't be judged, and the reason told whole.


def test_a_control_that_doesnt_block_leaves_the_next_one_its_turn() -> None:
    waiting = _case("t", "skipped", message="lictor: espera a MAX-002")
    measure = CommandControl(id="measure", level="L2", run="w", report="junit", mode="measure")

    found = waits_found([_entry([waiting], control=measure), _entry([waiting])])

    assert found == {"unit": (WaitingTest("MAX-002", "unit", "tests.a", "t"),)}


def test_why_a_pass_that_cant_tell_who_waits_proves_nothing_reads_whole() -> None:
    assert untold_reason(["unit", "arch"]) == (
        "No se pudo saber qué tests de la persona esperan a un escenario: unit, arch no dejó un "
        "informe JUnit que se pueda juzgar (la suite cayó, se cortó o un módulo no cargó). "
        "Corrige la causa y relanza."
    )


def test_a_failure_is_told_by_a_failing_case_or_an_overdue_mark_never_by_a_pass() -> None:
    module = _entry(
        [_case("tests.a", "error", classname=""), _case("u", classname="tests.b")],
        Failed("Fallaron 1 casos de test"),
    )
    passing = _entry([_case("u")], Failed("La suite falló con el código 2"))
    overdue = _entry([_case("w", "skipped", message="lictor: espera a MAX-001")], Failed("vencido"))

    assert untold([module, passing, overdue]) == ("unit", "unit")


def test_a_control_whose_report_wasnt_read_proves_nothing_and_tells_nothing() -> None:
    unjudged = CommandEntry(UNIT, Executed(_RAN, Unjudged(("lictor.json",))))
    waits = _waits(("MAX-002", "tests.a", "t"))

    assert held_in_run([unjudged], waits, ["MAX-002"]) == {"MAX-002": HELD_ABSENT}
    assert untold([unjudged]) == ("unit",)


def test_a_control_that_didnt_run_holds_only_its_own_candidates() -> None:
    waits = [
        WaitingTest("MAX-002", "unit", "tests.a", "t"),
        WaitingTest("MAX-003", "arch", "tests.b", "t"),
    ]
    arch = _entry([_case("t", classname="tests.b")], control=ARCH)

    assert held_in_run([arch], waits, ["MAX-002", "MAX-003"]) == {"MAX-002": HELD_ABSENT}


def test_a_report_judged_without_marks_holds_by_its_cases_alone() -> None:
    plain = CommandEntry(UNIT, Executed(_RAN, Judged(JUnitReport((_case("t"),)), Passed())))
    waits = _waits(("MAX-002", "tests.a", "t"))

    assert held_in_run([plain], waits, ["MAX-002"]) == {}
