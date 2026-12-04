"""Which tests each run of a value holds, so that a test with few values doesn't pay for one with
many (ADR-0016, S55).

The impostor of the Gherkin changes, in each run, the value of one number in every test it runs.
A number only needs the tests that have a value with it, and the test with the most values sets
how many runs there are: in a real project, 59 runs of 65 tests each, for a test with 57 Given
values. Each run holds the tests of its number, and a run is compared with a second control of
the same tests (`gherkin_proof.reached_the_interface`): numbers whose tests are about the same
share a group, the tests of the widest of them, and one second control, so a group doesn't cost
a control per number.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

# A number joins a group whose tests include its own while it needs at least this share of them:
# below it, a group of its own costs one control and saves running the rest.
_SHARE_OF_THE_GROUP = 2


@dataclass(frozen=True)
class ValueGroup:
    """The tests some runs of values hold, one run per number, and the one second control."""

    tests: tuple[str, ...]
    numbers: tuple[int, ...]


def value_groups(values: Mapping[str, Iterable[int]]) -> tuple[ValueGroup, ...]:
    """Group the numbers of the values each test can change (`values`, by test).

    The widest number opens the first group; each next one, in order of how many tests it needs,
    joins the first group that holds every test it needs while it needs at least half of them,
    or opens one of its own. The tests keep the order of `values`; the numbers go up.
    """
    order = list(values)
    having: dict[int, set[str]] = {}
    for sid, numbers in values.items():
        for number in set(numbers):
            having.setdefault(number, set()).add(sid)
    groups: list[tuple[set[str], list[int]]] = []
    for number in sorted(having, key=lambda n: (-len(having[n]), n)):
        joined = _joined(groups, having[number])
        if joined is None:
            groups.append((having[number], [number]))
        else:
            joined.append(number)
    return tuple(
        ValueGroup(tuple(sid for sid in order if sid in tests), tuple(sorted(numbers)))
        for tests, numbers in groups
    )


def _joined(groups: list[tuple[set[str], list[int]]], needs: set[str]) -> list[int] | None:
    """The numbers of the first group that holds every test of `needs`, at least half of its own."""
    return next(
        (
            numbers
            for tests, numbers in groups
            if needs <= tests and len(needs) * _SHARE_OF_THE_GROUP >= len(tests)
        ),
        None,
    )
