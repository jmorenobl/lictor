"""What the second run of the blocking controls proves before a green without its implementer.

ADR-0026, point 3: before a scenario some person's test waits for turns green without the agent
that would implement it (a collateral, already met at the seal, proved by the interface,
asserted or registered), Lictor runs the blocking JUnit controls of the attempt again with
exactly the accepted candidates due. A candidate is green only if that run passes whole with at
least one passed case for each test that waited for it: a case that didn't run proves nothing.
A failure is attributed to the candidates whose tests it is, by the marks the tests carried
when they waited; one that can't be attributed holds them all.

The tests are named by class name and name, all a JUnit report gives. A test is proved only if
every case of the report with its class name and name passed: a case of another file with the
same ones proves nothing of it. A whole module's skip or collection error has no class name and
names the module: it stands for every case in it.
"""

from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from lictor.domain.controls import CommandControl, Control
from lictor.domain.model import TestCaseResult
from lictor.domain.person_tests import (
    HELD_ABSENT,
    HELD_AGAIN,
    HELD_FAILED,
    HELD_UNATTRIBUTED,
    PersonTests,
    WaitedProof,
    WaitingTest,
    WaitRules,
    waiting_in,
)
from lictor.domain.results import CommandEntry, ControlEntry, Executed, Judged, Skipped
from lictor.domain.services import ServiceDown, ServiceUse
from lictor.domain.stages import ATTEMPT
from lictor.domain.verdicts import Failed

_FAILING = frozenset({"failure", "error"})
# Where a pass that finds the tests that wait couldn't tell who waits (`lictor register`).
SUITE_CRASHED = "suite_caida"


@dataclass(frozen=True)
class WaitedRequest:
    """What a second run proves: these candidates, over the commit `rev`, with the controls of
    the attempt and what was due in the verification that accepted them.

    `waits` are the tests that waited for them, from the run's state and that verification;
    None when nothing tells, as in `lictor register`: a pass with the list alone finds them.
    """

    run_id: str
    rev: str
    candidates: Sequence[str]
    controls: Sequence[Control]
    rules: WaitRules
    evidence_dir: Path
    waits: Sequence[WaitingTest] | None = None


@dataclass(frozen=True)
class WaitedOutcome:
    """What the second run left: what it proved, or where it changed what no test result may,
    the run's state (`L0-estado`) or its environment (`L0-entorno`), which still reject.

    Without the tests that wait, a pass that finds them and can't tell who waits is
    `suite_caida`: nothing is proved, and the caller judges nothing (fail closed).

    `services` is what the services of all its passes did, whatever it says (0.38.3). `downs` are
    the ones Lictor doesn't start that kept a pass from telling anything (0.39.0): then
    `failed_at` is `external_service`, and the caller settles what it costs.
    """

    proof: WaitedProof
    failed_at: str | None = None
    reason: str = ""
    services: tuple[ServiceUse, ...] = ()
    downs: tuple[ServiceDown, ...] = ()


def waited_candidates(candidates: Iterable[str], waits: Iterable[WaitingTest]) -> tuple[str, ...]:
    """The candidates some test waits for, in their order: only those need a second run."""
    waited = {test.scenario for test in waits}
    return tuple(dict.fromkeys(sid for sid in candidates if sid in waited))


def junit_blocking(controls: Sequence[Control]) -> tuple[str, ...]:
    """The blocking JUnit controls of the attempt: the only ones whose cases may hold a green."""
    return tuple(
        control.id
        for control in controls
        if isinstance(control, CommandControl)
        and control.mode == "block"
        and control.report == "junit"
        and control.stage == ATTEMPT
    )


def waited_controls(
    waits: Iterable[WaitingTest], candidates: Collection[str], controls: Sequence[Control]
) -> tuple[str, ...]:
    """The blocking JUnit controls where a test waits for one of the candidates: the ones a
    pass repeats, in the order they run."""
    waited = {test.control for test in waits if test.scenario in candidates}
    return tuple(cid for cid in junit_blocking(controls) if cid in waited)


def waits_found(entries: Sequence[ControlEntry]) -> dict[str, tuple[WaitingTest, ...]]:
    """What each blocking JUnit control that ran and was judged found waiting: what a
    verification tells of them. A control that was skipped found nothing either way."""
    found: dict[str, tuple[WaitingTest, ...]] = {}
    for entry in entries:
        judged = _judged(entry)
        if entry.control.mode != "block" or judged is None or judged.people is None:
            continue
        found[entry.control.id] = waiting_in(entry.control.id, judged.people)
    return found


def all_waits(entries: Sequence[ControlEntry]) -> tuple[WaitingTest, ...]:
    """Every case that waits, in every blocking JUnit control that ran and was judged."""
    return tuple(test for tests in waits_found(entries).values() for test in tests)


def untold(entries: Sequence[ControlEntry]) -> tuple[str, ...]:
    """The blocking controls of a pass that had their turn and can't tell who waits: a crash,
    a timeout, no report or one that can't be read, or a module that didn't load. A test that
    waits there wasn't seen, so a pass that finds the tests that wait proves nothing with one
    (a suite that crashed proves nothing). One skipped for its path or its plugin ran none."""
    return tuple(
        entry.control.id
        for entry in entries
        if entry.control.mode == "block"
        and not isinstance(entry.outcome, Skipped)
        and not _tells(entry)
    )


def untold_reason(controls: Sequence[str]) -> str:
    """Why a pass that finds the tests that wait proves nothing."""
    return (
        f"No se pudo saber qué tests de la persona esperan a un escenario: {', '.join(controls)} "
        "no dejó un informe JUnit que se pueda juzgar (la suite cayó, se cortó o un módulo no "
        "cargó). Corrige la causa y relanza."
    )


def _tells(entry: ControlEntry) -> bool:
    judged = _judged(entry)
    if judged is None or judged.people is None or not isinstance(entry.outcome, Executed):
        return False
    return not entry.outcome.ran.execution.timed_out and _read_whole(judged, judged.people)


def _read_whole(judged: Judged, people: PersonTests) -> bool:
    """Whether a judged report saw every module: none failed to load, and a failure is told by
    a failing case or an overdue mark, not by the exit code alone."""
    failing = [case for case in judged.cases if case.status in _FAILING]
    if any(not case.classname for case in failing):
        return False  # a whole module that didn't load: its tests weren't seen
    return not isinstance(judged.verdict, Failed) or bool(failing) or bool(people.overdue)


def _judged(entry: ControlEntry | None) -> Judged | None:
    if not isinstance(entry, CommandEntry) or not isinstance(entry.outcome, Executed):
        return None
    judgement = entry.outcome.judgement
    return judgement if isinstance(judgement, Judged) else None


def covers(identity: tuple[str, str], case: tuple[str, str]) -> bool:
    """Whether a case of the report tells of a test: the same one, or one of them is a whole
    module (no class name, the module as its name) and the other is in it."""
    if identity == case:
        return True
    if not identity[0]:
        return _within(case[0], identity[1])
    if not case[0]:
        return _within(identity[0], case[1])
    return False


def _within(classname: str, module: str) -> bool:
    return bool(classname) and (classname == module or classname.startswith(f"{module}."))


def held_in_run(
    entries: Sequence[ControlEntry], waits: Sequence[WaitingTest], accepted: Collection[str]
) -> dict[str, str]:
    """Which candidates one pass holds, and why; none if it proved them all.

    `entries` are the controls the pass ran, judged with the candidates as `proving`; `waits`
    are the tests that waited for them before. A failure no mark attributes holds them all.
    """
    expected = [test for test in waits if test.scenario in accepted]
    by_control = {entry.control.id: entry for entry in entries}
    held: dict[str, str] = {}
    attributed = [
        _hold_in(by_control.get(control), _in_control(expected, control), held)
        for control in sorted({test.control for test in expected})
    ]
    if all(attributed):
        return held
    return {sid: held.get(sid, HELD_UNATTRIBUTED) for sid in accepted}


def _in_control(waits: Sequence[WaitingTest], control: str) -> list[WaitingTest]:
    return [test for test in waits if test.control == control]


def _hold_in(entry: ControlEntry | None, mine: Sequence[WaitingTest], held: dict[str, str]) -> bool:
    """Hold what one control's report holds; False if it failed for what no mark attributes.

    A control skipped or not run ran none of its tests, which proves nothing.
    """
    judged = _judged(entry)
    if judged is None:
        _hold_absent(mine, (), held)
        return True
    _hold_again(judged, held)
    attributed = _hold_failing(judged, mine, held)
    _hold_absent(mine, judged.cases, held)
    return attributed


def _hold_again(judged: Judged, held: dict[str, str]) -> None:
    """A case that skipped again with the mark holds its candidate."""
    for again in judged.people.held if judged.people is not None else ():
        if again.scenario is not None:
            held.setdefault(again.scenario, HELD_AGAIN)


def _hold_failing(judged: Judged, mine: Sequence[WaitingTest], held: dict[str, str]) -> bool:
    """A failing case holds the candidates whose tests it is; False if one is no one's, or if
    the control failed for what no failing case says (no report, an overdue mark)."""
    failing = [case for case in judged.cases if case.status in _FAILING]
    owners = [_owners(case, mine) for case in failing]
    for sid in (sid for found in owners for sid in found):
        held.setdefault(sid, HELD_FAILED)
    return all(owners) and _explained(judged, bool(failing))


def _explained(judged: Judged, failing: bool) -> bool:
    if not isinstance(judged.verdict, Failed):
        return True
    overdue = judged.people is not None and bool(judged.people.overdue)
    return failing and not overdue


def _hold_absent(
    mine: Sequence[WaitingTest], cases: Sequence[TestCaseResult], held: dict[str, str]
) -> None:
    """Absent is not proved: a test with no passed case holds its candidate."""
    for test in mine:
        if not _passed(test, cases):
            held.setdefault(test.scenario, HELD_ABSENT)


def _owners(case: TestCaseResult, mine: Sequence[WaitingTest]) -> set[str]:
    identity = (case.classname, case.name)
    return {test.scenario for test in mine if covers(test.identity, identity)}


def _passed(test: WaitingTest, cases: Sequence[TestCaseResult]) -> bool:
    """Whether the report proves the test ran and passed: every case with its exact identity
    passed, or, with none and a whole module on either side, one case it covers did.

    A class name isn't asked of the identity: a reporter that gives none names every case by
    its name alone, and two of one name are as much two tests there.
    """
    exact = [case for case in cases if (case.classname, case.name) == test.identity]
    if exact:
        return all(case.status == "passed" for case in exact)
    return any(
        case.status == "passed" and covers(test.identity, (case.classname, case.name))
        for case in cases
    )
