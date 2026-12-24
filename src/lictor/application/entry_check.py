"""Which entry points each test goes in through, observed (0.39.0, ADR-0029).

An observation is one run of some tests alone, in the control of the impostor of the interface,
told the project's entry points: it alters nothing. The red check observes a fresh driver's new
tests before its impostors, and the run's end what the red didn't reach. What a run saw
(`Observation`) is kept apart from what the domain says of it (`EntryOutcome`), so the same facts
can be judged again without running anything.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

from lictor.application.interface_check import (
    AcceptanceSetup,
    InterfaceCheck,
    Proving,
    RunBroken,
    ToProve,
)
from lictor.domain.driver_measures import ENTRY_RUN
from lictor.domain.entry_points import (
    EntryFacts,
    EntryOutcome,
    EntryPoint,
    ScenarioStep,
    best_state,
    entry_outcome,
    names_in_process,
)
from lictor.domain.interface_proof import InterfaceImpostor
from lictor.domain.model import TestCaseResult


@dataclass(frozen=True)
class Observation:
    """What a run saw, judging nothing: each test's entries, and the best state each point's
    call had in any test. A test it didn't observe has no facts."""

    facts: Mapping[str, EntryFacts] = field(default_factory=dict)
    states: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Observed:
    """An observation and what it says of each asked test, with the cases it was read from.

    `untold` is why the run told nothing, if it didn't: then no test of it was observed.
    """

    outcomes: Mapping[str, EntryOutcome]
    observation: Observation
    control: Mapping[str, TestCaseResult] = field(default_factory=dict)
    untold: str = ""


@dataclass(frozen=True)
class HeadAcceptance:
    """How the acceptance runs over HEAD, for an observation with no red check around it."""

    setup: AcceptanceSetup
    impostor: InterfaceImpostor


def observes(impostor: InterfaceImpostor | None, points: Sequence[EntryPoint]) -> bool:
    """Whether there is anything to observe, and a profile whose impostor can."""
    return impostor is not None and impostor.entries and any(p.in_process for p in points)


def observation(cases: Mapping[str, TestCaseResult]) -> Observation:
    """What the cases of a run in control saw of the entry points."""
    facts = {sid: seen for sid, case in cases.items() if (seen := case.entry_facts()) is not None}
    states: dict[str, list[str]] = {}
    for case in cases.values():
        for entry, state in case.interface_entry_states.items():
            states.setdefault(entry, []).append(state)
    return Observation(facts, {entry: best_state(found) for entry, found in states.items()})


def joined(one: Observation, other: Observation) -> Observation:
    """What two observations saw together: a test of both counts as the second saw it."""
    entries = dict.fromkeys([*one.states, *other.states])
    found = (
        (entry, [o.states[entry] for o in (one, other) if entry in o.states]) for entry in entries
    )
    return Observation(
        {**one.facts, **other.facts}, {entry: best_state(states) for entry, states in found}
    )


class EntryCheck:
    """Observe the entry points some tests go in through, and judge them."""

    def __init__(
        self,
        interface: InterfaceCheck,
        steps: Mapping[str, tuple[ScenarioStep, ...]],
        points: Sequence[EntryPoint],
        head: HeadAcceptance | None = None,
    ) -> None:
        self.interface = interface
        self.steps = steps
        self.points = tuple(points)
        self.head = head

    def naming(self, ids: Iterable[str]) -> tuple[str, ...]:
        """The scenarios of `ids` with a step that names a point in process."""
        return tuple(sid for sid in ids if names_in_process(self.steps.get(sid, ()), self.points))

    def judged(self, seen: Observation, ids: Iterable[str]) -> dict[str, EntryOutcome]:
        """What an observation says of each of `ids`, running nothing."""
        return {
            sid: entry_outcome(self.steps.get(sid, ()), seen.facts.get(sid), self.points)
            for sid in ids
        }

    def observe(self, proving: Proving, where: Path, ids: Sequence[str]) -> Observed | RunBroken:
        """One run of `ids` alone, in control, over what `proving` says, its evidence in
        `where`. With the impostor of the Gherkin it is told as the Given values' control, which
        it also is (S55)."""
        told = {"mode": proving.impostor.control, "given": True}
        ran = self.interface.observing_run(
            replace(proving, entries=self.points), where, told, tuple(ids)
        )
        if isinstance(ran, RunBroken):
            return ran
        cases, untold = ({}, ran) if isinstance(ran, str) else (ran, "")
        seen = observation(cases)
        return Observed(self.judged(seen, ids), seen, cases, untold)

    def observe_head(self, run_id: str, evidence: Path, ids: Sequence[str]) -> Observed | RunBroken:
        """`observe` over a clean clone of HEAD, its code as it is; each run keeps its own
        snapshot and checks the environment after it. One that had changed before anything ran
        is told apart: no test is to blame."""
        if self.head is None:
            return Observed(self.judged(Observation(), ids), Observation())
        changed = self.interface.environment.ensure(run_id)
        if changed is not None:
            return RunBroken("L0-entorno", changed, ran=False)
        proving = Proving(
            replace(self.head.setup, run_id=run_id),
            tuple(self.steps),
            evidence,
            "HEAD",
            self.head.impostor,
            ToProve(tuple(ids)),
        )
        return self.observe(proving, evidence / ENTRY_RUN, ids)
