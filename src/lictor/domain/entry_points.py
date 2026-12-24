"""The project's entry points, and whether each step that names one went in through it (0.39.0).

A person declares in `entry_points` how a test enters the project: the call that is entering it
when the acceptance runs it in its own process (`enters`), or the services that carry it when it
runs outside (`needs`). `named_by` holds the literals a step names it with. A green promises the
interface its scenario names: a When that names a point in process enters through it in that
step, and a Then enters through it or reads what an earlier step got by entering (ADR-0029).

What a run observed arrives as facts (`EntryFacts`); this module only judges them.
"""

import re
import unicodedata
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

FORMS: Final = ("cli", "http", "worker", "ui", "mcp")
# The kinds of step that can name an entry point: a Given prepares, and never names one.
JUDGED_STEPS: Final = ("when", "then")
# What became of each `enters` in a run that observes, from the best to the worst.
STATES: Final = ("envuelta", "fija", "sin_nombre", "sin_cargar")
ENTRY_ID: Final = re.compile(r"[a-z][a-z0-9_-]{0,31}")
# The call that enters a point: `module:qualified.name`.
ENTERS: Final = re.compile(r"[A-Za-z_]\w*(\.\w+)*:[A-Za-z_]\w*(\.\w+)*")

# What a test keeps of its steps, the first that any of them has.
_WORST_FIRST: Final = (
    "por_debajo",
    "sin_medir",
    "sin_observar",
    "entra_antes",
    "entra",
    "fuera",
)
# What a run that didn't reach a step, or didn't observe its test, leaves to be told.
UNTOLD: Final = ("sin_observar", "sin_medir")
_ENTERED: Final = re.compile(rf"(-1|[0-9]+):(given|when|then|):({ENTRY_ID.pattern})")


@dataclass(frozen=True)
class EntryTarget:
    """The function or method whose call, made from a step of the driver, is entering."""

    module: str
    name: str

    def __str__(self) -> str:
        return f"{self.module}:{self.name}"


@dataclass(frozen=True)
class EntryPoint:
    """An entry point as the project declares it: with `enters` it runs in process, and without
    it the services of `needs`, named by their ids, carry it outside."""

    id: str
    form: str
    enters: EntryTarget | None
    needs: tuple[str, ...]
    named_by: tuple[str, ...]
    how: str

    @property
    def in_process(self) -> bool:
        """Whether the acceptance enters it in its own process, where a run can observe it."""
        return self.enters is not None


@dataclass(frozen=True)
class ScenarioStep:
    """A step in the order the scenario runs it, its backgrounds' first, with `index` from 0."""

    index: int
    kind: str
    line: int
    text: str


@dataclass(frozen=True)
class NamedStep:
    """A step that names entry points, with their ids in the order they are declared."""

    step: ScenarioStep
    entries: tuple[str, ...]


@dataclass(frozen=True)
class Entered:
    """One entry a run saw: the step it happened in, or `-1` and no kind outside of any."""

    index: int
    kind: str
    entry: str


@dataclass(frozen=True)
class EntryFacts:
    """What a run saw of one test: its entries, and the last step that began (`-1`, none)."""

    entered: tuple[Entered, ...]
    last_step: int


@dataclass(frozen=True)
class StepFinding:
    """What became of a step that names entry points.

    `entra`, `entra_antes`, `por_debajo` or `sin_observar` when it names one in process, or
    `sin_medir` if nothing observed its test; `fuera` when it names only points outside.
    """

    named: NamedStep
    finding: str
    entered: tuple[str, ...] = ()  # every point that step entered, named or not
    read_from: int | None = None  # the line of the earlier step that entered, with `entra_antes`
    outside: tuple[str, ...] = ()  # the points outside the process it names

    def record(self) -> dict[str, object]:
        step = self.named.step
        return {
            "index": step.index,
            "kind": step.kind,
            "line": step.line,
            "entries": list(self.named.entries),
            "finding": self.finding,
            "entered": list(self.entered),
            "read_from": self.read_from,
            "outside": list(self.outside),
        }


@dataclass(frozen=True)
class EntryOutcome:
    """What a test showed of the entry points its scenario names: the worst of its steps, or
    `sin_nombrar` when none names one.

    `entered` has the points a When or a Then of the test entered, named or not: an entry from a
    Given or outside of any step fulfils nothing, and only the facts keep it.
    """

    outcome: str
    steps: tuple[StepFinding, ...] = ()
    entered: tuple[str, ...] = ()

    def having(self, *findings: str) -> tuple[StepFinding, ...]:
        """The steps that ended in one of `findings`, in order."""
        return tuple(step for step in self.steps if step.finding in findings)

    @property
    def below(self) -> bool:
        """Whether a step that names a point in process went in beneath it: the only verdict."""
        return bool(self.having("por_debajo"))

    @property
    def untold(self) -> tuple[int, ...]:
        """The steps nothing could tell of yet, by their index: the end of the run observes them."""
        return tuple(step.named.step.index for step in self.having(*UNTOLD))

    @property
    def outside(self) -> bool:
        """Whether a step names a point outside the process, whatever the test's outcome: its
        green doesn't prove that step."""
        return any(step.outside for step in self.steps)

    @property
    def outside_points(self) -> tuple[str, ...]:
        """The points outside the process its steps name, each once and in order."""
        return tuple(dict.fromkeys(entry for step in self.steps for entry in step.outside))

    def record(self) -> dict[str, object]:
        """The outcome as every event carries it."""
        return {
            "outcome": self.outcome,
            "entered": list(self.entered),
            "steps": [finding.record() for finding in self.steps],
        }


def told_entries(points: Iterable[EntryPoint]) -> list[dict[str, str]]:
    """The points in process as a run that observes them is told: each one's id and its call."""
    return [
        {"id": point.id, "module": point.enters.module, "name": point.enters.name}
        for point in points
        if point.enters is not None
    ]


def names(text: str, literal: str) -> bool:
    """Whether a step's text, without its keyword, holds the literal: as written, case included,
    once both are in NFC."""
    return unicodedata.normalize("NFC", literal) in unicodedata.normalize("NFC", text)


def named_steps(
    steps: Iterable[ScenarioStep], points: Sequence[EntryPoint]
) -> tuple[NamedStep, ...]:
    """The When and Then steps that name an entry point, in process or not."""
    found: list[NamedStep] = []
    for step in steps:
        if step.kind not in JUDGED_STEPS:
            continue
        entries = tuple(
            point.id
            for point in points
            if any(names(step.text, literal) for literal in point.named_by)
        )
        if entries:
            found.append(NamedStep(step, entries))
    return tuple(found)


def entry_outcome(
    steps: Sequence[ScenarioStep], facts: EntryFacts | None, points: Sequence[EntryPoint]
) -> EntryOutcome:
    """What a test showed of the entry points its scenario names, from all of its steps.

    `facts` is None when nothing observed the test. Every step is needed, not only the ones that
    name a point: a Then may read what an earlier step that names none got by entering.
    """
    in_process = {point.id for point in points if point.in_process}
    findings = tuple(
        _step_finding(named, steps, facts, in_process) for named in named_steps(steps, points)
    )
    outcome = worst_finding(f.finding for f in findings)
    return EntryOutcome(outcome, findings, _entries(_judged(facts)))


def worst_finding(findings: Iterable[str]) -> str:
    """What a test keeps of its steps: the worst of them, or `sin_nombrar` without any."""
    return min(findings, key=_WORST_FIRST.index, default="sin_nombrar")


def names_in_process(steps: Iterable[ScenarioStep], points: Sequence[EntryPoint]) -> bool:
    """Whether a When or a Then of the scenario names a point a run can observe."""
    in_process = [point for point in points if point.in_process]
    return bool(named_steps(steps, in_process))


def entries_record(
    outcomes: Mapping[str, EntryOutcome], *, awaited: bool = True
) -> dict[str, object]:
    """What the event that closes a red check says of its tests: by which points each one
    entered, and which ones went in beneath, are still to be told, or name a point outside.
    Not `awaited`, nothing will observe them: none is told as waiting."""
    return {
        "entered": {sid: list(o.entered) for sid, o in outcomes.items()},
        "below": [sid for sid, o in outcomes.items() if o.below],
        "unobserved": [sid for sid, o in outcomes.items() if awaited and o.untold],
        "outside": [sid for sid, o in outcomes.items() if o.outside],
    }


def _judged(facts: EntryFacts | None) -> tuple[Entered, ...]:
    """The entries that count: those made from a When or a Then."""
    if facts is None:
        return ()
    return tuple(entered for entered in facts.entered if entered.kind in JUDGED_STEPS)


def _entries(entered: Iterable[Entered]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(found.entry for found in entered))


def _step_finding(
    named: NamedStep,
    steps: Sequence[ScenarioStep],
    facts: EntryFacts | None,
    in_process: Collection[str],
) -> StepFinding:
    """What became of one step, with what it entered and what it read."""
    counted = _judged(facts)
    here = _entries(entered for entered in counted if entered.index == named.step.index)
    outside = tuple(entry for entry in named.entries if entry not in in_process)
    wanted = tuple(entry for entry in named.entries if entry in in_process)
    earlier = _before(counted, named.step.index, wanted)
    finding = _finding(named.step, wanted, facts, here, bool(earlier))
    read_from = _line_of(steps, earlier) if finding == "entra_antes" else None
    return StepFinding(named, finding, here, read_from, outside)


def _finding(
    step: ScenarioStep,
    wanted: Collection[str],
    facts: EntryFacts | None,
    here: Collection[str],
    earlier: bool,
) -> str:
    """The table of ADR-0029: `wanted` are the points in process the step names, `here` those it
    entered, and `earlier` whether a When or a Then before it entered one of `wanted`."""
    if not wanted:
        return "fuera"
    if facts is None:
        return "sin_medir"
    if step.index > facts.last_step:
        return "sin_observar"
    if set(wanted) & set(here):
        return "entra"
    return "entra_antes" if step.kind == "then" and earlier else "por_debajo"


def _before(counted: Iterable[Entered], index: int, wanted: Collection[str]) -> tuple[Entered, ...]:
    """The entries of the steps before `index` in one of `wanted`."""
    return tuple(found for found in counted if found.index < index and found.entry in wanted)


def _line_of(steps: Sequence[ScenarioStep], earlier: Sequence[Entered]) -> int | None:
    """The line of the last of the steps that entered."""
    last = max(entered.index for entered in earlier)
    return next((step.line for step in steps if step.index == last), None)


def unmatched_literals(
    scenarios: Iterable[Sequence[ScenarioStep]], points: Sequence[EntryPoint]
) -> tuple[tuple[str, str], ...]:
    """Each point's literal that no When or Then of any scenario holds: `(id, literal)`."""
    texts = [step.text for steps in scenarios for step in steps if step.kind in JUDGED_STEPS]
    return tuple(
        (point.id, literal)
        for point in points
        for literal in point.named_by
        if not any(names(text, literal) for text in texts)
    )


def leading_space_literals(points: Sequence[EntryPoint]) -> tuple[tuple[str, str], ...]:
    """Each literal that begins with a space, which never matches the beginning of a step."""
    return tuple(
        (point.id, literal)
        for point in points
        for literal in point.named_by
        if literal[:1].isspace()
    )


def parse_entered(text: str) -> tuple[Entered, ...]:
    """The entries a run wrote, `<index>:<kind>:<id>` between commas; what isn't one is left out."""
    matches = (_ENTERED.fullmatch(piece) for piece in text.split(","))
    return tuple(Entered(int(m[1]), m[2], m[3]) for m in matches if m is not None)


def parse_states(text: str) -> dict[str, str]:
    """Each point's state as a run wrote it, `<id>:<state>` between commas; what isn't one is
    left out."""
    pairs = (piece.partition(":") for piece in text.split(","))
    return {
        entry: state for entry, _, state in pairs if ENTRY_ID.fullmatch(entry) and state in STATES
    }


def best_state(states: Iterable[str]) -> str:
    """The best state a point had in any test; with none, nobody loaded its module."""
    return min(states, key=STATES.index, default=STATES[-1])
