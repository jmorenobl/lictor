"""The turns of each role's calls against their limit, and what the cut ones cost."""

from lictor.domain.turns import NEAR_SHARE, Turns, TurnsCall


def _turns(*calls: TurnsCall) -> Turns:
    turns = Turns()
    for call in calls:
        turns.add(call)
    return turns


def test_each_role_says_its_calls_its_most_turns_and_what_the_cut_ones_cost() -> None:
    lines = _turns(
        TurnsCall("implement", 25, 40, cut=False, cost_usd=0.9, whole_acceptance=1),
        TurnsCall("implement", 40, 40, cut=True, cost_usd=1.87, whole_acceptance=3),
        TurnsCall("implement", 40, 40, cut=True, cost_usd=1.87),
        TurnsCall("driver", 78, 80, cut=False, cost_usd=2.5),
    ).lines()

    assert lines[2:4] == [
        "| driver | 1 | 78 | 80 | 1 | 0 | 0,00 $ | 0 |",
        "| implementación | 3 | 40 | 40 | 2 | 2 | 3,74 $ | 4 |",
    ]
    assert lines[-1].startswith("- ⚠ 3 llamadas llegaron al 80 % de su límite de turnos")
    assert "`backend.max_turns`" in lines[-1]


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

    assert lines[2] == "| implementación | 1 | 39 | — | 0 | 0 | 0,00 $ | 0 |"
    assert not lines[-1].startswith("- ⚠")


def test_without_calls_it_says_so() -> None:
    assert Turns().lines() == ["- *Ninguna llamada al agente.*"]
