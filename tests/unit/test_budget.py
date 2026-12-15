"""Whether an invocation of `lictor run` went past its budget, and what it says then (S61)."""

from datetime import UTC, datetime, timedelta

import pytest

from lictor.domain.budget import Budget, budget_exceeded, budget_pause_text

_START = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("budget", "spent", "minutes"),
    [
        (Budget(), 100.0, 600),
        (Budget(cost_usd=5.0), 4.99, 600),
        (Budget(minutes=30), 100.0, 29),
        (Budget(cost_usd=5.0, minutes=30), 4.0, 20),
    ],
    ids=["sin presupuesto", "coste justo", "tiempo justo", "los dos dentro"],
)
def test_an_invocation_within_its_budget_goes_on(
    budget: Budget, spent: float, minutes: int
) -> None:
    assert budget_exceeded(budget, spent, _START, _START + timedelta(minutes=minutes)) is None


def test_the_cost_of_this_invocation_past_its_budget_stops_it() -> None:
    reason = budget_exceeded(Budget(cost_usd=5.0), 5.0, _START, _START + timedelta(minutes=3))

    assert reason == "esta invocación lleva 5,00 $ y su presupuesto es de 5,00 $"


def test_the_minutes_of_this_invocation_past_its_budget_stop_it() -> None:
    reason = budget_exceeded(Budget(minutes=30), 0.5, _START, _START + timedelta(minutes=31))

    assert reason == "esta invocación lleva 31 min y su presupuesto es de 30 min"


def test_both_past_are_both_told() -> None:
    reason = budget_exceeded(Budget(6.0, 30), 7.25, _START, _START + timedelta(minutes=45))

    assert reason == (
        "esta invocación lleva 7,25 $ y su presupuesto es de 6,00 $, y lleva 45 min y su "
        "presupuesto es de 30 min"
    )


@pytest.mark.parametrize(
    ("before_driver", "where"),
    [(True, "se detuvo antes de llamar al driver"), (False, "terminó el escenario en curso")],
)
def test_a_pause_for_the_budget_says_where_it_stopped(before_driver: bool, where: str) -> None:
    text = budget_pause_text("esta invocación lleva 1,00 $", before_driver)

    assert text == (
        f"Ejecución pausada por presupuesto, sin penalizar ningún escenario: {where} y esta "
        "invocación lleva 1,00 $. Vuelve a lanzar `lictor run` para seguir, con otro presupuesto "
        "si hace falta."
    )
