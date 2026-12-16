"""The turns of each role's calls against their limit, and what the lost cut ones cost."""

from dataclasses import replace

from lictor.domain.model import TurnLimits
from lictor.domain.turns import NEAR_SHARE, Turns, TurnsCall, limits_detail


def _turns(*calls: TurnsCall) -> Turns:
    turns = Turns()
    for call in calls:
        turns.add(call)
    return turns


def _implement(turns: int, attempt: int, *, cut: bool, cost: float, whole: int = 0) -> TurnsCall:
    return TurnsCall("implement", turns, 40, cut, cost, whole, "IVA-001", attempt)


def test_each_role_says_its_calls_its_most_turns_and_what_the_lost_ones_cost() -> None:
    turns = _turns(
        _implement(25, 1, cut=False, cost=0.9, whole=1),
        _implement(40, 2, cut=True, cost=1.87, whole=3),
        replace(_implement(40, 3, cut=True, cost=1.87), subagent_turns=5),
        TurnsCall("driver", 78, 80, cut=True, cost_usd=2.5),
    )
    turns.verified("implement", "IVA-001", 3)  # the third attempt's tree passed: not lost

    lines = turns.lines()

    assert lines[2:4] == [
        "| driver | 1 | 78 | 80 | 1 | 1 | — | — | 0 | 0 |",
        "| implementación | 3 | 40 | 40 | 2 | 2 | 1 | 1,87 $ | 4 | 5 |",
    ]
    assert lines[-1].startswith("- ⚠ 3 llamadas llegaron al 80 % de su límite de turnos")
    assert lines[-1].endswith(
        "valora subir `backend.max_turns.driver` y `backend.max_turns.implement`."
    )


def test_each_roles_runs_of_the_whole_acceptance_say_about_what_they_cost() -> None:
    turns = _turns(
        _implement(25, 1, cut=False, cost=0.9, whole=4),
        TurnsCall("driver", 10, 80, cut=False, cost_usd=0.5),
    )

    lines = turns.lines(whole_ms=45_000)  # what one run of it took in the run's verifications

    assert lines[2:] == [
        "| driver | 1 | 10 | 80 | 0 | 0 | — | — | 0 | 0 |",  # none ran: nothing to estimate
        "| implementación | 1 | 25 | 40 | 0 | 0 | 0 | 0,00 $ | 4 (unos 3 min) | 0 |",
    ]
    # Without a verification that timed the acceptance, only the count.
    assert turns.lines()[3] == "| implementación | 1 | 25 | 40 | 0 | 0 | 0 | 0,00 $ | 4 | 0 |"


def test_the_warning_names_only_the_limit_of_the_role_that_came_close() -> None:
    """Each role has its own limit: a turn is a model call, and the warning says so."""
    turns = _turns(
        TurnsCall("driver", 57, 100, cut=False, cost_usd=1.0),
        TurnsCall("refactor", 32, 40, cut=False, cost_usd=0.2),
    )

    warning = turns.lines()[-1]

    assert warning.startswith("- ⚠ 1 llamada llegó")
    assert "un turno es una llamada al modelo" in warning
    assert warning.endswith("valora subir `backend.max_turns.refactor`.")


def test_a_verification_of_another_role_or_scenario_saves_nothing() -> None:
    turns = _turns(_implement(40, 1, cut=True, cost=2.0))
    turns.verified("refactor", "IVA-001", 1)
    turns.verified("implement", "IVA-002", 1)

    assert turns.lines()[2] == "| implementación | 1 | 40 | 40 | 1 | 1 | 1 | 2,00 $ | 0 | 0 |"


def test_a_call_is_near_from_its_share_of_the_limit_on() -> None:
    at = int(NEAR_SHARE * 40)

    assert (
        _turns(TurnsCall("refactor", at, 40, cut=False, cost_usd=0))
        .lines()[-1]
        .startswith("- ⚠ 1 llamada llegó")
    )
    assert (
        not _turns(TurnsCall("refactor", at - 1, 40, cut=False, cost_usd=0))
        .lines()[-1]
        .startswith("- ⚠")
    )


def test_a_journal_without_the_limit_shows_none_and_warns_only_of_cuts() -> None:
    lines = _turns(TurnsCall("implement", 39, 0, cut=False, cost_usd=0.5)).lines()

    assert lines[2] == "| implementación | 1 | 39 | — | 0 | 0 | 0 | 0,00 $ | 0 | 0 |"
    assert not lines[-1].startswith("- ⚠")


def test_without_calls_it_says_so() -> None:
    assert Turns().lines() == ["- *Ninguna llamada al agente.*"]


def test_doctor_names_each_roles_limit_as_the_report_names_the_roles() -> None:
    assert limits_detail(TurnLimits(driver=1, implement=2, refactor=3)) == (
        "driver 1 · implementación 2 · refactor 3"
    )
