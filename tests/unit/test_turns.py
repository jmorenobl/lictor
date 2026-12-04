"""The turns of each role's calls against their limit, and what the lost cut ones cost."""

from lictor.domain.turns import NEAR_SHARE, Turns, TurnsCall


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
        _implement(40, 3, cut=True, cost=1.87),
        TurnsCall("driver", 78, 80, cut=True, cost_usd=2.5),
    )
    turns.verified("implement", "IVA-001", 3)  # the third attempt's tree passed: not lost

    lines = turns.lines()

    assert lines[2:4] == [
        "| driver | 1 | 78 | 80 | 1 | 1 | — | — | 0 |",
        "| implementación | 3 | 40 | 40 | 2 | 2 | 1 | 1,87 $ | 4 |",
    ]
    assert lines[-1].startswith("- ⚠ 3 llamadas llegaron al 80 % de su límite de turnos")
    assert "`backend.max_turns`" in lines[-1]


def test_a_verification_of_another_role_or_scenario_saves_nothing() -> None:
    turns = _turns(_implement(40, 1, cut=True, cost=2.0))
    turns.verified("refactor", "IVA-001", 1)
    turns.verified("implement", "IVA-002", 1)

    assert turns.lines()[2] == "| implementación | 1 | 40 | 40 | 1 | 1 | 1 | 2,00 $ | 0 |"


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

    assert lines[2] == "| implementación | 1 | 39 | — | 0 | 0 | 0 | 0,00 $ | 0 |"
    assert not lines[-1].startswith("- ⚠")


def test_without_calls_it_says_so() -> None:
    assert Turns().lines() == ["- *Ninguna llamada al agente.*"]
