"""What a run's journal says of the entry points its scenarios name (0.39.0, ADR-0029).

`EntryJournal` folds the events into one outcome per scenario: what the red check of the sealed
driver observed, and what the run's end observed of the steps the red didn't reach. What HEAD
showed at the end counts over the red's, since it ran the code and not the stubs, except where it
told nothing. A journal without entry points folds into nothing.
"""

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field, replace
from typing import Final, Literal

from lictor.domain.entry_points import UNTOLD, worst_finding
from lictor.domain.entry_texts import RUN_ENTRIES, names_in, steps_in
from lictor.domain.model import Event

type ObservedAt = Literal["red", "end", "never"]


@dataclass(frozen=True)
class StepTold:
    """A step that names entry points, what became of it and when that was observed."""

    index: int
    kind: str
    line: int
    entries: tuple[str, ...]
    finding: str
    entered: tuple[str, ...] = ()
    read_from: int | None = None
    outside: tuple[str, ...] = ()
    observed: ObservedAt = "never"

    @property
    def untold(self) -> bool:
        return self.finding in UNTOLD

    @property
    def inside(self) -> tuple[str, ...]:
        """The points in process it names: the only ones a run can observe."""
        return tuple(entry for entry in self.entries if entry not in self.outside)


@dataclass(frozen=True)
class ScenarioTold:
    """What the journal says of a scenario: its steps that name a point, none if it names none,
    and the points its test entered from a When or a Then."""

    steps: tuple[StepTold, ...] = ()
    entered: tuple[str, ...] = ()
    # What only a list of the seal says of it, with no record of its steps.
    listed: str = ""

    @property
    def outcome(self) -> str:
        return self.listed or worst_finding(step.finding for step in self.steps)


@dataclass
class EntryJournal:
    """The entry points of a run, gathered event by event."""

    declared: bool = False  # the project has entry points
    sealed: bool = False  # a red check closed, so what it observed counts
    watched: bool = False  # the red check of the sealed driver ran its tests observed
    # The greens of HEAD that went in beneath their point when the run started.
    below_at_start: list[str] = field(default_factory=list)
    end_ran: bool = False
    problem: str = ""  # why the observation of the end told nothing, if so
    # The tests the seal left for nobody to observe: the profile can't.
    blind: set[str] = field(default_factory=set)
    _measured: Mapping[str, object] = field(default_factory=dict)
    _attempt: object = None
    _red: dict[str, ScenarioTold] = field(default_factory=dict)
    _end: dict[str, ScenarioTold] = field(default_factory=dict)
    _listed: dict[str, ScenarioTold] = field(default_factory=dict)

    def observe(self, event: Event) -> None:
        if event.type == "lictor.run.started.v1":
            self._started(event.data.get("entry_points"))
        elif event.type == "lictor.driver.measured.v1":
            entry = event.data.get("entry")
            self._measured = entry if isinstance(entry, Mapping) else {}
            self._attempt = event.data.get("attempt")
        elif event.type in ("lictor.driver.sealed.v1", "lictor.driver.checked.v1"):
            self._closed(event)
        elif event.type == RUN_ENTRIES:
            self._ended(event.data)

    def ended(self, sid: str) -> bool:
        """Whether the run's end ran its test over HEAD."""
        return sid in self._end

    def scenarios(self) -> dict[str, ScenarioTold]:
        """Each scenario this run observed or tried to, by its ID."""
        known = dict.fromkeys([*self._red, *self._end, *self._listed])
        return {sid: self._told(sid) for sid in sorted(known)}

    def outcomes(self) -> dict[str, str] | None:
        """Each scenario's outcome, as `status --json` gives it; None without entry points."""
        if not self.declared:
            return None
        return {sid: told.outcome for sid, told in self.scenarios().items()}

    def _started(self, raw: object) -> None:
        if isinstance(raw, Mapping):
            self.declared = True
            self.below_at_start = names_in(raw.get("below"))

    def _closed(self, event: Event) -> None:
        """The red check's end: what the attempt it seals had measured is what counts."""
        if "unobserved" not in event.data:
            return
        self.declared = self.sealed = True
        waiting = names_in(event.data.get("unobserved"))
        if event.type == "lictor.driver.sealed.v1" and event.data.get("attempt") == self._attempt:
            self._seen_in_the_red(event.data.get("phases"), waiting)
        self._listed |= {
            **{sid: ScenarioTold(listed="fuera") for sid in names_in(event.data.get("outside"))},
            **{sid: ScenarioTold(listed="sin_medir") for sid in waiting},
        }

    def _seen_in_the_red(self, phases: object, waiting: Collection[str]) -> None:
        """What the sealed attempt measured, whether a run observed it (`phases`), and the tests
        that nothing did nor will: those unmeasured that don't wait for the run's end."""
        red = {str(sid): _scenario(raw, "red") for sid, raw in self._measured.items()}
        self._red.update(red)
        self.watched |= isinstance(phases, Mapping) and "entry" in phases
        self.blind |= {sid for sid, told in red.items() if sid not in waiting and _unmeasured(told)}

    def _ended(self, data: Mapping[str, object]) -> None:
        self.declared = self.end_ran = True
        self.problem = str(data.get("problem") or "")
        scenarios = data.get("scenarios")
        for sid, raw in (scenarios if isinstance(scenarios, Mapping) else {}).items():
            self._end[str(sid)] = _scenario(raw, "end")

    def _told(self, sid: str) -> ScenarioTold:
        red, end = self._red.get(sid), self._end.get(sid)
        if red is None or end is None:
            return end or red or self._listed[sid]
        before = {step.index: step for step in red.steps}
        steps = tuple(_later(before.get(step.index, step), step) for step in end.steps)
        return ScenarioTold(steps, tuple(dict.fromkeys([*red.entered, *end.entered])))


def _later(red: StepTold, end: StepTold) -> StepTold:
    """What stands of a step observed twice: the end's, unless it told nothing or says the
    same as the red, which saw it first."""
    return red if end.untold or end.finding == red.finding else end


def _unmeasured(told: ScenarioTold) -> bool:
    return any(step.finding == "sin_medir" for step in told.steps)


# What a run didn't see happen in the step.
_NEVER: Final = (*UNTOLD, "fuera")


def _scenario(raw: object, observed: ObservedAt) -> ScenarioTold:
    """A record of `EntryOutcome`, as an event kept it, and when it was observed."""
    steps = tuple(_step(step, observed) for step in steps_in(raw))
    entered = raw.get("entered") if isinstance(raw, Mapping) else None
    return ScenarioTold(steps, tuple(names_in(entered)))


def _step(raw: Mapping[str, object], observed: ObservedAt) -> StepTold:
    index, line, read_from = (raw.get(name) for name in ("index", "line", "read_from"))
    finding = str(raw.get("finding"))
    told = StepTold(
        index if isinstance(index, int) else 0,
        str(raw.get("kind")),
        line if isinstance(line, int) else 0,
        tuple(names_in(raw.get("entries"))),
        finding,
        tuple(names_in(raw.get("entered"))),
        read_from if isinstance(read_from, int) else None,
        tuple(names_in(raw.get("outside"))),
    )
    return told if finding in _NEVER else replace(told, observed=observed)
