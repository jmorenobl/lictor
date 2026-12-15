"""Unit tests for what each role's calls spent by model and effort (aip §6.7)."""

from lictor.domain.model_spend import UNKNOWN_MODEL, ModelSpend, SpendByModel


def _spend(*calls: dict[str, object]) -> SpendByModel:
    spend = SpendByModel()
    for call in calls:
        spend.add(call)
    return spend


def test_calls_add_up_by_role_model_and_effort_in_the_order_of_the_roles() -> None:
    spend = _spend(
        {"role": "refactor", "model": "m-r-1", "turns": 3, "cost_usd": 0.5},
        {"role": "implement", "model": "m-i-1", "effort": "low", "turns": 4, "cost_usd": 1.0},
        {"role": "implement", "model": "m-i-1", "effort": "low", "turns": 6, "cost_usd": 0.25},
        {"role": "implement", "model": "m-i-1", "turns": 1, "cost_usd": 0.125},
        {"role": "driver", "model": "m-d-1", "effort": "max", "turns": 9, "cost_usd": 2.0},
    )

    assert spend.rows() == [
        (("driver", "m-d-1", "max"), ModelSpend(calls=1, turns=9, cost_usd=2.0)),
        (("implement", "m-i-1", ""), ModelSpend(calls=1, turns=1, cost_usd=0.125)),
        (("implement", "m-i-1", "low"), ModelSpend(calls=2, turns=10, cost_usd=1.25)),
        (("refactor", "m-r-1", ""), ModelSpend(calls=1, turns=3, cost_usd=0.5)),
    ]
    assert spend.models() == ["m-d-1", "m-i-1", "m-r-1"]


def test_a_call_that_never_started_counts_nowhere() -> None:
    spend = _spend({"role": "implement", "model": "m-1", "status": "not_started", "turns": 2})

    assert spend.rows() == []
    assert spend.record() == []


def test_a_call_without_a_model_or_numbers_is_told_as_unknown() -> None:
    spend = _spend({"role": "driver", "turns": "x", "cost_usd": True})

    assert spend.rows() == [(("driver", UNKNOWN_MODEL, ""), ModelSpend(calls=1))]


def test_a_role_no_type_lists_goes_after_the_known_ones() -> None:
    spend = _spend({"role": "otro", "model": "a-1"}, {"role": "refactor", "model": "z-1"})

    assert [role for (role, _, _), _ in spend.rows()] == ["refactor", "otro"]


def test_the_record_gives_each_row_as_json_values() -> None:
    spend = _spend(
        {"role": "driver", "model": "m-d-1", "effort": "high", "turns": 2, "cost_usd": 0.1234567},
        {"role": "implement", "model": "m-i-1", "turns": 1, "cost_usd": 0.5},
    )

    assert spend.record() == [
        {
            "role": "driver",
            "model": "m-d-1",
            "effort": "high",
            "calls": 1,
            "turns": 2,
            "cost_usd": 0.123457,
        },
        {
            "role": "implement",
            "model": "m-i-1",
            "effort": None,
            "calls": 1,
            "turns": 1,
            "cost_usd": 0.5,
        },
    ]
