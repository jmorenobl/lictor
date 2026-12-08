"""Each asked scenario's test in a report, one ID at a time (0.33.0).

The red check and every verification map the whole specification at once, and one scenario
without its test stops them. What a person asserts is asked by ID: a scenario with no test says
so (`no_test`), one whose test can't be told apart from another's says so (`ambiguous`), and the
rest get their test. A test is a scenario's only when no other scenario of the specification
claims it too: asserting it would assert the other one's.
"""

from collections.abc import Mapping, Sequence
from typing import Final, Literal

from lictor.domain.model import TestCaseResult
from lictor.domain.rules import MapLink, named_ids

NO_TEST: Final = "no_test"
AMBIGUOUS: Final = "ambiguous"

MappingGap = Literal["no_test", "ambiguous"]
ScenarioTest = TestCaseResult | MappingGap


def map_scenario_tests(
    cases: Sequence[TestCaseResult],
    asked: Sequence[str],
    scenario_ids: Sequence[str],
    link: MapLink = "name",
    files: Mapping[str, str] | None = None,
) -> dict[str, ScenarioTest]:
    """Each of `asked`, with its one test in `cases`, or why it has none.

    By `name`, a test is the scenario's whose ID its name or class carries; by `scenario`, the one
    its runner says it executed from that scenario's own file. Either way a test that also belongs
    to another scenario of `scenario_ids` is no one's alone.
    """
    known = list(dict.fromkeys([*scenario_ids, *asked]))
    found: dict[str, ScenarioTest] = {}
    for sid in asked:
        claiming = [case for case in cases if sid in _claimed_by(case, known, link)]
        if not claiming:
            found[sid] = NO_TEST
        elif len(claiming) > 1 or not _alone(claiming[0], sid, known, link, files or {}):
            found[sid] = AMBIGUOUS
        else:
            found[sid] = claiming[0]
    return found


def _claimed_by(case: TestCaseResult, known: Sequence[str], link: MapLink) -> list[str]:
    """The scenarios a test is of: by its name, or by what its runner says it executed."""
    if link == "name":
        return named_ids(case, known)
    return [sid for sid in known if sid in case.scenario_tags]


def _alone(
    case: TestCaseResult,
    sid: str,
    known: Sequence[str],
    link: MapLink,
    files: Mapping[str, str],
) -> bool:
    """Whether the test is that scenario's and no other's, read from the scenario's own file."""
    others = [other for other in known if other != sid]
    if named_ids(case, others):
        return False
    if link == "name":
        return True
    tagged = [other for other in others if other in case.scenario_tags]
    return not tagged and bool(files.get(sid)) and case.feature == files.get(sid)
