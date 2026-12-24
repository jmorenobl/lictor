"""Whether a Then compares the value its scenario gives it (ADR-0016).

The impostor of the interface proves a test reads what the code returns; this proves it reads the
value of the scenario. The profile's impostor of the Gherkin numbers, in each test, the values the
Then steps receive from the Gherkin, and says which the step's code never reads: a fact of its
code, from the control, that needs no run. For a test the interface couldn't prove, each value it
can change is changed alone, once per mode, the interface wrapped and tracing the driver's calls:
the value is read when the test then fails by an assertion of the driver in a Then in every mode,
and it is an input when the driver's calls to the interface change with it (the scenario's value
went into the code, not into the check). Two controls tell which arguments of a call change by
themselves (the time), and those don't count. A run of a value holds only the tests with a value of
that number, so the second control of its group, run with the same tests, is what it's compared
with: a count or an order that depends on which tests ran before isn't the value's doing. These
rules judge what the impostor reported; the plugin decides nothing.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal

from lictor.domain.departures import Names, ValuesSeen
from lictor.domain.model import Statement, StepValue, TestCaseResult
from lictor.domain.rules import path_within

ASSERTION_KIND = "assertion"
THEN: Literal["then"] = "then"

ValueOutcome = Literal[
    "cazado",  # the test failed by an assertion of the driver in a Then
    "pasa",  # it passed with the value changed
    "entrada",  # the changed value reached a call of the driver's to the interface
    "error",  # it failed otherwise
    "sin_cambiar",  # the run didn't change it
    "sin_resultado",  # the run told nothing of the test
]


@dataclass(frozen=True)
class GherkinFacts:
    """What the impostor of the Gherkin saw of one test's Then steps.

    `read`, `inputs`, `survived` and `errors` are numbers of values, and empty when no value was
    changed: the interface proved the test, or nothing could be changed.
    """

    values: int
    unread: tuple[StepValue, ...] = ()
    unreceived: int = 0
    read: tuple[int, ...] = ()
    inputs: tuple[int, ...] = ()
    survived: tuple[int, ...] = ()
    errors: tuple[int, ...] = ()
    place: str = ""  # where the test's assertion caught a changed value: `file:line`
    # The statements, from the step's own, of each assertion that caught a value read (F85).
    read_at: tuple[tuple[Statement, ...], ...] = ()
    # Values whose second control didn't end as the first: the test depends on what the tests it
    # ran beside leave, and nothing its runs said counts (amendment of 0.29.0).
    unsettled: tuple[int, ...] = ()
    # The text of each value that could be changed, by number; empty when the profile didn't tell
    # them all, and then none is named (0.39.0).
    shown: Mapping[int, str] = field(default_factory=dict)

    @property
    def every_value_read(self) -> bool:
        """Each value that isn't an input is read, and at least one is, all beside a second
        control that ended as the first."""
        return bool(self.read) and not self.survived and not self.unsettled

    def seen(self) -> ValuesSeen:
        """What the test did with another value in place of each one, by its text."""
        return ValuesSeen(
            self._names(self.read), self._names(self.survived), self._names(self.errors)
        )

    def _names(self, numbers: Sequence[int]) -> Names:
        if not numbers:
            return None
        return tuple(self.shown[n] for n in numbers) if self.shown else ()


def static_facts(control: TestCaseResult) -> GherkinFacts:
    """What the control alone says: how many values, and which the step never reads."""
    return GherkinFacts(control.gherkin_values, control.gherkin_unread, control.gherkin_unreceived)


def to_change(control: TestCaseResult) -> tuple[int, ...]:
    """The values of a test the impostor of the Gherkin can change, by number."""
    return control.gherkin_alterable


def gherkin_facts(
    control: TestCaseResult,
    again: Mapping[int, TestCaseResult | None],
    runs: Mapping[tuple[str, int], TestCaseResult | None],
    modes: Sequence[str],
    driver: Sequence[str],
) -> GherkinFacts:
    """Judge each value of one test by the runs that changed it (`runs`: by mode and number).

    `again` is, by number, the second control of the runs that changed it, with the same tests:
    it tells what changes in the driver's calls by itself. Without it, those runs tell nothing.
    """
    by_value = {
        number: _outcomes(
            control, again.get(number), [runs.get((m, number)) for m in modes], driver
        )
        for number in to_change(control)
    }
    unsettled = tuple(n for n in to_change(control) if not settled(control, again.get(n)))
    read, inputs, survived, errors = _sorted_values(by_value)
    place, read_at = _where_read(
        [case for n in read for m in modes if (case := runs.get((m, n))) is not None], driver
    )
    return GherkinFacts(
        control.gherkin_values,
        control.gherkin_unread,
        control.gherkin_unreceived,
        read,
        inputs,
        survived,
        errors,
        place,
        read_at,
        unsettled,
        _shown(control),
    )


def _shown(control: TestCaseResult) -> dict[int, str]:
    """The text of each value that can be changed, by number; none unless all were told."""
    values = control.gherkin_shown
    if len(values) != len(to_change(control)):
        return {}
    return {n: told.value for n, told in zip(to_change(control), values, strict=True)}


def _where_read(
    found: Sequence[TestCaseResult], driver: Sequence[str]
) -> tuple[str, tuple[tuple[Statement, ...], ...]]:
    """Where the test's assertion caught a value read, and the statements of each that did."""
    place = next((_place(case) for case in found), "")
    chains = (driver_statements(case, driver) for case in found)
    return place, tuple(dict.fromkeys(chain for chain in chains if chain))


def _outcomes(
    control: TestCaseResult,
    again: TestCaseResult | None,
    changed: Sequence[TestCaseResult | None],
    driver: Sequence[str],
) -> list[ValueOutcome]:
    """What each mode's run of one value says, beside that value's second control."""
    return [
        value_outcome(with_control(case, control, again), control, again, driver)
        for case in changed
    ]


def _sorted_values(
    by_value: Mapping[int, Sequence[ValueOutcome]],
) -> tuple[tuple[int, ...], tuple[int, ...], tuple[int, ...], tuple[int, ...]]:
    """The values read (caught in every mode), the inputs, those that survived a change and the
    rest, which failed otherwise or told nothing."""
    kinds: dict[str, list[int]] = {"read": [], "inputs": [], "survived": [], "errors": []}
    for number, outcomes in by_value.items():
        kinds[_kind_of_value(outcomes)].append(number)
    return (
        tuple(kinds["read"]),
        tuple(kinds["inputs"]),
        tuple(kinds["survived"]),
        tuple(kinds["errors"]),
    )


def _kind_of_value(outcomes: Sequence[ValueOutcome]) -> str:
    if "entrada" in outcomes:
        return "inputs"
    if "pasa" in outcomes:
        return "survived"
    return "read" if all(o == "cazado" for o in outcomes) else "errors"


def value_outcome(
    case: TestCaseResult | None,
    control: TestCaseResult,
    again: TestCaseResult | None,
    driver: Sequence[str],
) -> ValueOutcome:
    """What one run that changed a value of the Gherkin says of it."""
    if case is None or case.status == "skipped":
        return "sin_resultado"
    if not case.gherkin_altered:
        return "sin_cambiar"
    if reached_the_interface(case, control, again):
        return "entrada"
    if case.status == "passed":
        return "pasa"
    own = case.failure_kind == ASSERTION_KIND and path_within(case.frame, driver)
    return "cazado" if own and case.failed_step == THEN else "error"


def settled(control: TestCaseResult, again: TestCaseResult | None) -> bool:
    """Whether the second control, run with fewer tests, ended as the first: if it didn't, the
    test depends on what the others leave, and a failure beside it isn't the value's doing."""
    if again is None:
        return False
    return (again.status, again.failed_step) == (control.status, control.failed_step)


def with_control(
    case: TestCaseResult | None, control: TestCaseResult, again: TestCaseResult | None
) -> TestCaseResult | None:
    """A changed run counts only beside a second control with the same tests that ended as the
    first: compared with the first, run with others, what the other tests did would look like
    the value's doing, and beside one that ended otherwise, the test's own end isn't the value's."""
    return case if settled(control, again) else None


def reached_the_interface(
    case: TestCaseResult, control: TestCaseResult, again: TestCaseResult | None
) -> bool:
    """Whether the driver's calls to the interface aren't the second control's, in what doesn't
    change between the two controls: then the changed value went into the code.

    The second control (`again`) ran the same tests as the change, so it is the base; the first,
    with other tests, only tells what changes by itself. Without a second, the first is the base.
    A test that failed may have stopped before some calls, never made more of them.
    """
    base, masks = (again, control) if again is not None else (control, None)
    mine, theirs = case.interface_trace, base.interface_trace
    other = masks.interface_trace if masks is not None else ()
    if len(mine) > len(theirs) or (case.status == "passed" and len(mine) != len(theirs)):
        return True
    return any(
        not _same_call(entry, theirs[i], other[i] if i < len(other) else None)
        for i, entry in enumerate(mine)
    )


def _same_call(mine: str, theirs: str, again: str | None) -> bool:
    """The same call as the control's, but in the arguments that differ between two controls."""
    (where, args), (their_where, their_args) = _call(mine), _call(theirs)
    if where != their_where or len(args) != len(their_args):
        return False
    # The first control ran other tests: its call at the same index masks only if it's the same.
    mask_where, masks = _call(again) if again is not None else (where, their_args)
    if mask_where != where or len(masks) != len(their_args):
        masks = their_args
    return all(a == b or b != c for a, b, c in zip(args, their_args, masks, strict=True))


def _call(entry: str) -> tuple[tuple[str, str], list[str]]:
    step, _, rest = entry.partition(":")
    name, _, args = rest.partition(":")
    return (step, name), args.split(".") if args else []


def _place(case: TestCaseResult) -> str:
    if not case.frame:
        return ""
    return f"{case.frame}:{case.frame_line}" if case.frame_line is not None else case.frame


def driver_statements(case: TestCaseResult, driver: Sequence[str]) -> tuple[Statement, ...]:
    """The statements of a failure inside the driver, from the step's own, up to the first that
    isn't: what the test's own code was doing when it failed."""
    chain: list[Statement] = []
    for statement in case.statements:
        if not path_within(statement.path, driver):
            break
        chain.append(statement)
    return tuple(chain)


def reads_what_broke(broke: Sequence[Statement], read: Sequence[Statement]) -> bool:
    """Whether the statement that couldn't read an altered result is the one that compares the
    scenario's value, or feeds it (F85).

    Both chains start at the step's own statement. Where one is a prefix of the other, the failure
    and the comparison were the same statement being evaluated. Where they part, the statement
    that broke binds a name the comparison loads, in the same function: `root = parse(r.xml)`
    and, below it, `assert root.findtext(…) == v`. Anything else, as a helper that parses on one
    line and compares a Given's value on another, isn't joined.
    """
    common = 0
    for mine, theirs in zip(broke, read, strict=False):
        if (mine.path, mine.line) != (theirs.path, theirs.line):
            break
        common += 1
    if common in (len(broke), len(read)):
        return common > 0
    mine, theirs = broke[common], read[common]
    return mine.path == theirs.path and theirs.line in mine.feeds
