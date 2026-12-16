"""The suite's budget (0.38.0): the seconds a command should take. It says; only check fails it."""

import pytest

from lictor.domain.durations import NO_BUDGET, Budgets, BudgetUse, OverBudget, head_budget_lines
from lictor.domain.person_tests import WaitRules
from lictor.domain.verdicts import (
    Failed,
    Passed,
    Verdict,
    budget_reason,
    budget_seconds,
    enforce_budget,
    over_budget,
)

_S = 1000


@pytest.mark.parametrize(
    ("duration_ms", "budget_s", "over"),
    [
        (30 * _S, 30, False),  # exactly the budget is within it
        (30 * _S + 1, 30, True),
        (29 * _S, 30, False),
        (10**9, None, False),  # without a budget nothing is ever over
        (1, 0, True),
    ],
)
def test_over_budget_is_strictly_above_it(
    duration_ms: int, budget_s: int | None, over: bool
) -> None:
    assert over_budget(duration_ms, budget_s) is over


def test_a_budget_says_whole_seconds_rounded_up() -> None:
    assert budget_seconds(41_000) == "41 s"
    assert budget_seconds(41_001) == "42 s"
    assert budget_seconds(41_999) == "42 s"
    # What is above its budget never reads as within it.
    assert budget_seconds(30_400) == "31 s"
    assert budget_reason(41_000, 39_000, 30) == (
        "Pasó de su presupuesto de la suite en dos ejecuciones: 41 s y 39 s de 30 s"
    )


@pytest.mark.parametrize(
    ("verdict", "first", "second", "budget", "expected"),
    [
        # Passed and above it twice: it fails, saying both runs.
        (Passed(), 41 * _S, 39 * _S, 30, Failed(budget_reason(41 * _S, 39 * _S, 30))),
        # Above it once: noise, it passes.
        (Passed(), 41 * _S, 29 * _S, 30, Passed()),
        (Passed(), 29 * _S, 41 * _S, 30, Passed()),
        # No second run: nothing changes.
        (Passed(), 41 * _S, None, 30, Passed()),
        # No budget: nothing changes.
        (Passed(), 41 * _S, 41 * _S, None, Passed()),
        # It already failed: it keeps its own reason.
        (
            Failed("Fallaron 2 casos de test"),
            41 * _S,
            41 * _S,
            30,
            Failed("Fallaron 2 casos de test"),
        ),
    ],
)
def test_enforce_budget_only_fails_what_passed_and_was_above_twice(
    verdict: Verdict, first: int, second: int | None, budget: int | None, expected: Verdict
) -> None:
    assert enforce_budget(verdict, first, second, budget) == expected


def test_budgets_count_each_controls_runs_above_its_budget_and_the_slowest() -> None:
    budgets = Budgets()
    budgets.add("unit", 10 * _S, 30)
    budgets.add("unit", 41 * _S, 30)
    budgets.add("unit", 35 * _S, 30)
    budgets.add("acceptance", 20 * _S, 60)
    budgets.add("lint", 99 * _S, None)  # no budget: not any budget's

    assert budgets.uses() == [
        BudgetUse("acceptance", 60, 1, 0, 20 * _S),
        BudgetUse("unit", 30, 3, 2, 41 * _S),
    ]
    assert budgets.lines()[:4] == [
        "| Control | Presupuesto | Ejecuciones | Por encima | La más lenta |",
        "|---|---|---|---|---|",
        "| acceptance | 60 s | 1 | 0 | 20 s |",
        "| unit | 30 s | 3 | 2 | 41 s |",
    ]
    assert budgets.lines()[4:] == [
        "",
        "*Un run nunca falla por tiempo: `lictor check`, con el trabajo cerrado, ejecuta otra "
        "vez lo que pasa de su presupuesto y falla solo si las dos ejecuciones pasan.*",
    ]
    assert budgets.summary_lines() == [
        "- **Por encima del presupuesto de la suite**: unit (2 de 3, la más lenta 41 s de 30 s)"
    ]


def test_the_summary_names_every_control_that_went_above_its_budget() -> None:
    budgets = Budgets()
    budgets.add("unit", 41 * _S, 30)
    budgets.add("acceptance", 61 * _S, 60)

    assert budgets.summary_lines() == [
        "- **Por encima del presupuesto de la suite**: acceptance (1 de 1, la más lenta 61 s de "
        "60 s), unit (1 de 1, la más lenta 41 s de 30 s)"
    ]


def test_budgets_without_any_budget_say_so_and_add_nothing_to_the_summary() -> None:
    budgets = Budgets()
    budgets.add("unit", 41 * _S, None)

    assert budgets.lines() == [NO_BUDGET]
    assert budgets.summary_lines() == []


def test_a_use_within_its_budget_adds_nothing_to_the_summary() -> None:
    budgets = Budgets()
    budgets.add("unit", 10 * _S, 30)
    assert budgets.summary_lines() == []


def test_the_budget_a_use_reports_is_the_last_it_ran_with() -> None:
    budgets = Budgets()
    budgets.add("unit", 41 * _S, 30)
    budgets.add("unit", 41 * _S, 60)

    assert budgets.uses() == [BudgetUse("unit", 60, 2, 1, 41 * _S)]


@pytest.mark.parametrize(
    ("over", "line"),
    [
        (
            OverBudget("unit", 30, 41 * _S),
            "por encima de su presupuesto de la suite (41 s de 30 s): con el trabajo cerrado "
            "fallaría",
        ),
        (
            OverBudget("unit", 30, 41 * _S, 28 * _S),
            "por encima de su presupuesto de la suite (41 s de 30 s); la segunda ejecución, "
            "28 s, no: pasa",
        ),
        (OverBudget("unit", 30, 41 * _S, 39 * _S, failed=True), None),
    ],
)
def test_what_check_prints_of_a_control_above_its_budget(
    over: OverBudget, line: str | None
) -> None:
    assert over.line() == line


def test_doctor_tells_each_run_on_head_within_or_above_its_budget() -> None:
    within, over = head_budget_lines([("unit", 4 * _S, 30), ("lint", 41 * _S, 30)])

    assert within == ["unit 4 s de 30 s"]
    assert over == [
        "lint tardó 41 s, por encima de su presupuesto de la suite de 30 s: un run no falla por "
        "ello; `lictor check`, con el trabajo cerrado, sí"
    ]


@pytest.mark.parametrize(
    ("rules", "open_work"),
    [
        (WaitRules.of(["A"], ["A", "B"]), True),  # B has no green yet
        (WaitRules.of(["A", "B"], ["A", "B"]), False),
        (WaitRules.of(["A", "B", "Z"], ["A"]), False),  # more due than specified: closed
        (WaitRules.of(None, ["A", "B"]), False),  # nothing says what is due: every one is
        (WaitRules.of([], []), False),
    ],
)
def test_the_work_is_open_while_a_scenario_isnt_due(rules: WaitRules, open_work: bool) -> None:
    assert rules.open_work is open_work
