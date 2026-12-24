"""The accepted tests no constant of the stubs moved from their red (0.39.0, R1)."""

import pytest

from lictor.domain.model import Event
from lictor.domain.unmoved_tests import UnmovedTests

ACCEPTED = {"verdict": "accepted", "kind": "red"}
UNCHECKED = {"verdict": "unchecked", "kind": "stub_unchecked"}
TO_ASSERT = {"verdict": "to_assert", "kind": "respecified"}


def _event(name: str, **data: object) -> Event:
    return Event(
        id=name, type=f"lictor.{name}.v1", source="t", time="2026-12-24T10:00:00Z", data=data
    )


def _unmoved(same: object, stubs: int | None, **scenarios: object) -> UnmovedTests:
    found = UnmovedTests()
    found.observe(_event("driver.measured", same_as_red=same))
    found.observe(_event("driver.sealed", stub_impostors=stubs, scenarios=scenarios))
    return found


def _lists(found: UnmovedTests) -> tuple[list[str], list[str], list[str]]:
    return found.red_only, found.unchecked, found.same


def test_with_stubs_only_what_every_constant_left_as_the_red_is_unmoved() -> None:
    found = _unmoved(
        ["A", "C", "D"], 2, A=ACCEPTED, B=ACCEPTED, C=UNCHECKED, D=TO_ASSERT, E=UNCHECKED
    )

    assert _lists(found) == ([], ["C"], ["A"])
    assert (found.sealed, found.known, found.count()) == (True, True, 2)


def test_without_stubs_no_constant_could_move_any() -> None:
    interface = {"verdict": "accepted", "kind": "interface"}
    found = _unmoved(None, 0, B=ACCEPTED, A=ACCEPTED, C=UNCHECKED, D=interface, E="x")

    assert _lists(found) == (["A", "B"], ["C"], [])
    assert (found.known, found.count()) == (True, 3)


def test_a_test_is_in_one_list() -> None:
    assert _lists(_unmoved(["A"], 0, A=ACCEPTED)) == (["A"], [], [])


def test_with_no_constant_and_stubs_it_isnt_known() -> None:
    assert _unmoved(None, None, A=ACCEPTED).known is False
    assert _unmoved([], 1, A=ACCEPTED).known is True
    assert _unmoved("A", 1, A=ACCEPTED).known is False
    assert UnmovedTests().sealed is False


def test_the_last_measure_before_the_seal_is_the_one_that_counts() -> None:
    found = UnmovedTests()
    found.observe(_event("driver.measured", same_as_red=["A"]))
    found.observe(_event("driver.measured", same_as_red=[]))
    found.observe(_event("driver.sealed", stub_impostors=1, scenarios={"A": ACCEPTED}))

    assert found.count() == 0


def test_only_the_greens_of_each_list_are_told() -> None:
    found = UnmovedTests(["A", "B"], ["C", "D"], ["E", "F"], sealed=True, known=True)

    assert found.among({"A", "D", "F"}) == UnmovedTests(["A"], ["D"], ["F"], True, True)


@pytest.mark.parametrize(
    ("found", "lines"),
    [
        (UnmovedTests(), []),
        (UnmovedTests(unchecked=["A"]), []),
        (UnmovedTests(["A"]), ["1 test aceptado sin que ninguna constante lo moviera."]),
        (
            UnmovedTests(["A"], ["C"], ["B"]),
            ["2 tests aceptados sin que ninguna constante los moviera."],
        ),
    ],
)
def test_the_seal_counts_them_without_those_that_have_a_warning(
    found: UnmovedTests, lines: list[str]
) -> None:
    assert found.sealed_lines() == lines
